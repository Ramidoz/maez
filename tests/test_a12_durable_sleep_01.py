# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""A12 shadow durability witnesses. Only fictional rows and a local call double."""
from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import unquote, urlsplit

from core.consolidation import citation_lock, digester, span_planner as planner
from core.ledger import migrate, span_reader, writer
from core.routing.brain_gateway import BrainPurpose

GATES = {
    "MAEZ_TEST_MODE": "1",
    "MAEZ_LEDGER_WRITES": "1",
    "MAEZ_CONSOLIDATION_SHADOW": "1",
    "MAEZ_LLM_BACKEND": "llamacpp",
    "MAEZ_PRIMARY_BASE_URL": "http://127.0.0.1:8080",
    "MAEZ_LLAMACPP_URL": "",
}
IDLE = {"no_interaction_secs": 7200, "activity_known": True, "camera": "absent"}


def _paths(root):
    return planner.ConsolidationPaths(
        root / "ledger.db", root / "spine.db", root / "digests.db", root / "receipts.jsonl"
    )


def _query(db, sql, args=()):
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.row_factory = sqlite3.Row
        return [dict(row) for row in conn.execute(sql, args)]


def _seed(paths):
    migrate.run(str(paths.ledger_db_path))
    with closing(writer.LedgerWriter(str(paths.ledger_db_path))) as ledger:
        def add(kind, text, *taints, privacy="public", **kwargs):
            turn_id = ledger.write_turn(
                kind, text, surface="test", privacy_access=privacy,
                taint_labels=list(taints), **kwargs,
            )
            assert turn_id
            return turn_id

        add("user_message", "Before the opening", "owner_utterance")
        add("system_event", '{"event":"birth"}', "self_generated", birth_anchor=True)
        add("user_message", "I might take the ferry on Tuesday.", "owner_utterance")
        add("user_message", "Sealed fixture", "owner_utterance", privacy="sealed_adjacent")
        tool = add("tool_call", "Check sailing times", "self_generated",
                   action_proposal={"tool": "fixture"})
        add("tool_result", "No timetable available", "tool_output", "internet_derived",
            parent_turn_id=tool, audit_verdict={"outcome": "unknown"})


def _proposal(**kwargs):
    assert kwargs["purpose"] is BrainPurpose.DIGESTION and kwargs["stream"] is False
    text = kwargs["messages"][-1]["content"]
    rows = json.loads(text.split("LEDGER_ROWS_JSON:\n")[1].split("\nSKELETON_JSON:")[0])
    citations = [{"turn_id": r["turn_id"], "chain_position": r["chain_position"]}
                 for r in rows]
    return {
        "episode_digest": "I saw a possible plan. The crossing is unconfirmed.",
        "row_citations": citations,
        "wondering_candidates": [
            {"text": "Was it rescheduled?", "row_citations": citations[:1], "taint_labels": []}
        ],
    }


def _local(**kwargs):
    return json.dumps(_proposal(**kwargs))


def _run(paths, call=_local, **kwargs):
    return planner.run_consolidation_pass(paths=paths, idle_inputs=IDLE, llm_callable=call, **kwargs)


class DurableSleepTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, GATES))
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.paths = _paths(self.root)
        _seed(self.paths)
        self.spine = self.paths.spine_db_path
        self.digests = self.paths.episode_digests_db_path
        self.ledger = self.paths.ledger_db_path

    def _progress(self):
        return int(_query(self.spine, "SELECT value FROM state "
                          "WHERE key='last_digested_chain_position'")[0]["value"])

    def _assert_refused(self, result, code):
        self.assertEqual(result.status, "deferred")
        self.assertEqual(result.refusals[0]["refusal_code"], code)
        self.assertEqual(result.artifacts_committed, 0)

    def _assert_no_commit(self):
        self.assertFalse(_query(self.spine, "SELECT * FROM completed_artifacts"))
        self.assertFalse(_query(self.spine, "SELECT * FROM shadow_wondering_candidates"))
        if self.digests.exists():
            self.assertFalse(_query(self.digests, "SELECT * FROM episode_digest_shadow"))
        self.assertEqual(self._progress(), 1)

    def test_one_cold_artifact_keeps_every_public_citation_and_candidate_workset_taint(self):
        call = Mock(side_effect=_local)
        first = _run(self.paths, call)
        self.assertEqual((first.status, first.artifacts_committed), ("completed", 1))
        self.assertEqual(first.high_water, 6)
        self.assertEqual(call.call_count, 1)
        prompt = str(call.call_args.kwargs["messages"])
        self.assertNotIn("Before the opening", prompt)
        self.assertNotIn("Sealed fixture", prompt)
        digest, = _query(self.digests, "SELECT * FROM episode_digest_shadow")
        candidate, = _query(self.spine, "SELECT * FROM shadow_wondering_candidates")
        sources = _query(self.ledger, "SELECT turn_id, chain_position FROM turns "
                         "WHERE chain_position >= 2 AND privacy_access='public' ORDER BY chain_position")
        self.assertEqual(json.loads(digest["row_citations_json"]), sources)
        self.assertEqual(json.loads(candidate["row_citations_json"]), sources[:1])
        for artifact in (digest, candidate):
            self.assertEqual(json.loads(artifact["taint_labels_json"]),
                             ["owner_utterance", "self_generated", "tool_output", "internet_derived"])
        cold = _paths(self.root)
        self.assertEqual(_run(cold, call).status, "empty")
        self.assertEqual(call.call_count, 1)
        self.assertEqual(_query(self.digests, "SELECT * FROM episode_digest_shadow"), [digest])
        self.assertEqual(_query(self.spine, "SELECT * FROM shadow_wondering_candidates"), [candidate])
        self.assertEqual(self._progress(), 6)
        receipts = [json.loads(line) for line in cold.receipts_path.read_text().splitlines()]
        self.assertEqual(sum(r["event"] == "episode_artifact_committed" for r in receipts), 1)

    def _mutated(self, mutation):
        def altered(**kwargs):
            proposal = _proposal(**kwargs)
            mutation(proposal)
            return json.dumps(proposal)
        return _run(self.paths, altered)

    def test_caps_must_reach_the_lock_before_cleanup(self):
        result = self._mutated(lambda p: p["row_citations"][0].update(summary="+17 more"))
        self._assert_refused(result, "citations_capped")
        self._assert_no_commit()

    def test_invalid_sibling_cannot_be_dropped_from_candidate(self):
        result = self._mutated(lambda p: p["wondering_candidates"][0]["row_citations"].append({}))
        self._assert_refused(result, "citation_missing_row")
        self._assert_no_commit()

    def test_bogus_position_with_genuine_id_is_not_a_citation(self):
        result = self._mutated(lambda p: p["row_citations"][0].update(chain_position=3))
        self._assert_refused(result, "citation_chain_invalid")
        self._assert_no_commit()

    def test_missing_chunk_is_not_a_verified_partial_chain(self):
        rows = span_reader.read_span(self.ledger, after_chain_position=1).rows
        broken = [rows[0], *rows[2:]]
        span = dict(after_chain_position=1, high_water=6, rows=broken, anchor_chain_position=2)
        verdict = citation_lock.validate(
            {"text": "observation", "row_citations": [rows[0]["turn_id"]],
             "taint_labels": ["self_generated"]}, span, broken,
        )
        self.assertFalse(verdict.ok)
        self.assertEqual(verdict.refusal_code, "citation_chain_invalid")

    def test_one_chunk_cannot_claim_evidence_from_another(self):
        rows = span_reader.read_span(self.ledger, after_chain_position=1).rows
        episode, = planner.selector.select(rows).episodes
        span = dict(after_chain_position=1, high_water=6, rows=rows, anchor_chain_position=2)

        def wrong_chunk(**kwargs):
            payload = _proposal(**kwargs)
            payload["row_citations"] = [rows[-1]["turn_id"]]
            return json.dumps(payload)

        result = digester.digest_episode(
            episode, rows=rows, span=span, ledger_db_path=self.ledger,
            llm_callable=wrong_chunk, max_rows_per_call=2,
        )
        self.assertEqual(result.refusal_code, "citation_outside_span")

    def _redirect_anchor(self):
        _query(self.ledger, "UPDATE meta SET value=(SELECT turn_id FROM turns WHERE "
               "chain_position=1) WHERE key='birth_event_turn_id'")

    def test_prebirth_pointer_is_refused_before_a_prompt(self):
        self._redirect_anchor()
        call = Mock(side_effect=_local)
        result = _run(self.paths, call)
        call.assert_not_called()
        self._assert_refused(result, "lived_status_unanchored")

    def _after_digestion(self, change):
        real = digester.digest_episode

        def change_result(*args, **kwargs):
            valid = real(*args, **kwargs)
            self.assertEqual(valid.status, "ok")
            return change(valid)

        with patch.object(digester, "digest_episode", side_effect=change_result):
            return _run(self.paths)

    def test_last_write_rechecks_birth_after_digestion(self):
        result = self._after_digestion(lambda valid: self._redirect_anchor() or valid)
        self._assert_refused(result, "lived_status_unanchored")
        self._assert_no_commit()

    def test_last_write_rejects_taint_loss_even_on_an_uncited_row(self):
        def lose_taint(valid):
            return replace(valid, row_citations=valid.row_citations[:1], taint_labels=("self_generated",))

        self._assert_refused(self._after_digestion(lose_taint), "taint_not_inherited")
        self._assert_no_commit()

    def test_last_write_revalidates_even_a_previously_accepted_candidate(self):
        def invalid_candidate(valid):
            candidate, = valid.wondering_candidates
            bad = replace(candidate, row_citations=({"turn_id": "unrecorded"},))
            return replace(valid, wondering_candidates=(bad,))

        self._assert_refused(self._after_digestion(invalid_candidate), "citation_missing_row")
        self._assert_no_commit()

    def test_stale_digest_under_completion_marker_does_not_authorize_empty(self):
        self.assertEqual(_run(self.paths).status, "completed")
        _query(self.digests, "UPDATE episode_digest_shadow SET digest_text='not what committed'")
        call = Mock(side_effect=_local)
        self._assert_refused(_run(self.paths, call), "artifact_inconsistent")
        call.assert_not_called()

    def test_completion_marker_with_a_missing_candidate_cannot_move_a_lagging_cursor(self):
        self.assertEqual(_run(self.paths).status, "completed")
        _query(self.spine, "UPDATE state SET value='1' WHERE key='last_digested_chain_position'")
        _query(self.spine, "UPDATE shadow_wondering_candidates SET episode_key='stale'")
        self._assert_refused(_run(self.paths), "artifact_inconsistent")
        self.assertEqual(self._progress(), 1)

    def test_cursor_alone_cannot_skip_input(self):
        _run(self.paths, window_still_open=lambda: False)
        _query(self.spine, "UPDATE state SET value='6' WHERE key='last_digested_chain_position'")
        self._assert_refused(_run(self.paths), "progress_unverified")

    def test_interrupted_candidate_write_rolls_back_digest_then_retry_writes_once(self):
        _run(self.paths, window_still_open=lambda: False)
        _query(self.spine, """CREATE TRIGGER interrupt BEFORE INSERT ON shadow_wondering_candidates
                            BEGIN SELECT RAISE(ABORT, 'fixture interrupted'); END""")
        try:
            result = _run(self.paths)
        finally:
            self._assert_no_commit()
        self._assert_refused(result, "artifact_write_failed")
        _query(self.spine, "DROP TRIGGER interrupt")
        self.assertEqual(_run(self.paths).status, "completed")
        self.assertEqual(_run(self.paths).status, "empty")
        self.assertEqual(len(_query(self.digests, "SELECT * FROM episode_digest_shadow")), 1)
        self.assertEqual(len(_query(self.spine, "SELECT * FROM completed_artifacts")), 1)
        self.assertEqual(len(_query(self.spine, "SELECT * FROM shadow_wondering_candidates")), 1)

    def test_invalid_candidate_cannot_disappear_at_parse_time(self):
        result = self._mutated(lambda p: p["wondering_candidates"].append({"text": None}))
        self._assert_refused(result, "digestion_parse_failure")
        self._assert_no_commit()

    def test_duplicate_citation_key_cannot_hide_capped_ancestry(self):
        def duplicate(**kwargs):
            return '{"row_citations":["a,+14"],' + _local(**kwargs)[1:]

        self._assert_refused(_run(self.paths, duplicate), "digestion_parse_failure")
        self._assert_no_commit()

    def test_projection_trace_cannot_be_laundered_by_sparse_citations(self):
        from core.cognition import audit_policy

        with closing(writer.LedgerWriter(str(self.ledger))) as ledger:
            ledger.write_turn(
                "user_message", "Derived input", surface="test", taint_labels=["owner_utterance"],
                privacy_access="public",
                audit_trace_label=audit_policy.PROJECTION_INFLUENCED_TRACE_LABEL,
                audit_trace_value_schema=audit_policy.TRACE_LABEL_VALUE_SCHEMA,
                audit_trace_metadata_shape=audit_policy.TRACE_METADATA_SHAPE,
                audit_trace_lineage={"rule_id": "test", "source_ids": ["fixture"],
                                     "policy_doc_sha256": "0" * 64, "applied_at": 1.0},
            )
        call = Mock(side_effect=_local)
        self._assert_refused(_run(self.paths, call), "projection_trace_row")
        self.assertEqual(call.call_count, 0)
        self._assert_no_commit()

    def test_unmarked_old_candidate_is_preserved_but_never_counted_as_a_new_one(self):
        _run(self.paths, window_still_open=lambda: False)
        _query(self.spine, """INSERT INTO shadow_wondering_candidates
            (span_id, episode_key, candidate_index, text, row_citations_json, taint_labels_json,
             receipt_id, created_at) VALUES ('span-cp2-cp6','cp2-cp6',1,'old partial','[]','[]','old',1)""")
        result = _run(self.paths)
        self.assertEqual(result.status, "completed")
        marker, = _query(self.spine, "SELECT * FROM completed_artifacts")
        self.assertEqual(marker["wondering_candidate_count"], 1)
        partial, = _query(self.spine, "SELECT text FROM shadow_wondering_candidates WHERE receipt_id='old'")
        self.assertEqual(partial["text"], "old partial")
        self.assertEqual(_run(self.paths).status, "empty")

    def test_silent_candidate_write_failure_rolls_back_the_whole_episode(self):
        _run(self.paths, window_still_open=lambda: False)
        _query(self.spine, """CREATE TRIGGER silent BEFORE INSERT ON shadow_wondering_candidates
                            BEGIN SELECT RAISE(IGNORE); END""")
        self._assert_refused(_run(self.paths), "artifact_inconsistent")
        self._assert_no_commit()

    def test_receipt_interruption_resumes_from_committed_state_without_regeneration(self):
        original = planner._append_receipt
        call = Mock(side_effect=_local)

        def interrupt(path, row):
            if row["event"] == "episode_artifact_committed":
                raise RuntimeError("fixture receipt interruption")
            original(path, row)

        with patch.object(planner, "_append_receipt", side_effect=interrupt):
            with self.assertRaisesRegex(RuntimeError, "fixture receipt interruption"):
                _run(self.paths, call)
        self.assertEqual(self._progress(), 1)
        self.assertEqual(_run(self.paths, call).status, "empty")
        self.assertEqual(call.call_count, 1)
        self.assertEqual(len(_query(self.spine, "SELECT * FROM episode_outcomes")), 1)
        receipts = [json.loads(line) for line in self.paths.receipts_path.read_text().splitlines()]
        self.assertEqual(sum(r["event"] == "episode_artifact_committed" for r in receipts), 1)

    def test_late_concurrent_planner_cannot_replace_a_committed_digest(self):
        def another_pass_finishes_first(**kwargs):
            self.assertEqual(_run(self.paths).status, "completed")
            return json.dumps(dict(_proposal(**kwargs), episode_digest="stale result"))

        stale = _run(self.paths, another_pass_finishes_first)
        self.assertEqual(stale.status, "deferred")
        digest, = _query(self.digests, "SELECT * FROM episode_digest_shadow")
        self.assertNotEqual(digest["digest_text"], "stale result")
        self.assertEqual(_query(self.spine, "SELECT status FROM spans"), [{"status": "completed"}])
        self.assertEqual(len(_query(self.spine, "SELECT * FROM episode_outcomes")), 1)

    def test_default_writer_and_phase_resolver_use_the_same_explicit_ledger(self):
        with patch.dict(os.environ, {"MAEZ_LEDGER_DB_PATH": str(self.ledger)}):
            self.assertEqual(planner.default_paths().ledger_db_path, self.ledger)

    def _late_row(self):
        clock = _query(self.ledger, "SELECT max(timestamp) AS t FROM turns")[0]["t"] + 86400
        with closing(writer.LedgerWriter(str(self.ledger))) as ledger, \
             patch("core.ledger.writer.time.time", return_value=clock):
            return ledger.write_turn("user_message", "There was a change of plan.", surface="test",
                                     taint_labels=["owner_utterance"], privacy_access="public")

    def test_reader_rechecks_outcome_and_rejects_partial_completion(self):
        _run(self.paths)
        marker, = planner.read_verified_artifacts(_paths(self.root))
        self.assertEqual((marker.start_chain_position, marker.end_chain_position), (2, 6))
        _query(self.spine, "UPDATE episode_outcomes SET outcome='deferred_same_span'")
        with self.assertRaises(planner.ArtifactVerificationError) as failure:
            planner.read_verified_artifacts(_paths(self.root))
        self.assertEqual(failure.exception.refusal_code, "artifact_inconsistent")

    def test_a_changed_frozen_bound_is_not_a_valid_plan(self):
        _run(self.paths)
        self._late_row()
        _query(self.spine, "UPDATE spans SET high_water=7, row_count=6")
        with self.assertRaises(planner.ArtifactVerificationError):
            planner.read_verified_artifacts(self.paths)

    def test_the_writer_does_not_silently_truncate_validated_citations(self):
        result = self._after_digestion(lambda r: replace(r, row_citations=r.row_citations[:1]))
        self._assert_refused(result, "artifact_inconsistent")
        self._assert_no_commit()

    def test_the_writer_does_not_silently_drop_a_validated_candidate(self):
        result = self._after_digestion(lambda r: replace(r, wondering_candidates=()))
        self._assert_refused(result, "artifact_inconsistent")
        self._assert_no_commit()

    def test_anchor_changes_while_acquiring_write_connection(self):
        attach = planner._attach_digests

        def changed(*args, **kwargs):
            attach(*args, **kwargs)
            self._redirect_anchor()

        with patch.object(planner, "_attach_digests", side_effect=changed):
            self._assert_refused(_run(self.paths), "lived_status_unanchored")
        self._assert_no_commit()

    def test_post_readback_damage_cannot_advance_progress(self):
        def changed(marker):
            _query(self.spine, "UPDATE shadow_wondering_candidates SET text='changed' "
                   "WHERE receipt_id=?", (marker.receipt_id,))

        self._assert_refused(_run(self.paths, after_artifact_re_read=changed), "artifact_inconsistent")
        self.assertEqual(self._progress(), 1)

    def test_late_arrival_does_not_reset_a_lock_failure_for_an_unchanged_episode(self):
        def capped(**kwargs):
            return json.dumps(dict(_proposal(**kwargs), row_citations=["x,+2"]))

        self._assert_refused(_run(self.paths, capped), "citations_capped")
        self._late_row()

        def first_still_capped(**kwargs):
            if _proposal(**kwargs)["row_citations"][0]["chain_position"] == 2:
                return capped(**kwargs)
            return _local(**kwargs)

        result = _run(self.paths, first_still_capped)
        self.assertEqual(result.status, "completed")
        self.assertEqual([a.end_chain_position for a in planner.read_verified_artifacts(self.paths)], [6, 7])
        self.assertEqual([r["outcome"] for r in _query(self.spine,
                         "SELECT outcome FROM episode_outcomes ORDER BY id")],
                         ["deferred_same_span", "dead_letter_skeleton_only", "committed"])

    def test_parse_failure_is_not_a_prior_lock_refusal(self):
        self._assert_refused(_run(self.paths, lambda **kw: "{"), "digestion_parse_failure")
        self._assert_refused(self._mutated(lambda p: p.update(row_citations=["x,+2"])), "citations_capped")
        self._assert_no_commit()

    def test_a_new_episode_needs_its_own_lock_failures(self):
        self._late_row()
        seen = []

        def invalid(**kwargs):
            first = _proposal(**kwargs)["row_citations"][0]["chain_position"]
            seen.append(first)
            if first == 7 and seen.count(7) >= 2:
                return _local(**kwargs)
            return json.dumps(dict(_proposal(**kwargs), row_citations=["missing"]))

        self._assert_refused(_run(self.paths, invalid), "citation_missing_row")
        result = _run(self.paths, invalid)
        if result.status == "deferred":
            result = _run(self.paths, invalid)
        self.assertEqual(result.status, "completed")
        self.assertEqual(seen.count(7), 2)
        last = _query(self.spine, "SELECT outcome FROM episode_outcomes ORDER BY id")[-1]
        self.assertEqual(last["outcome"], "committed")

    def test_dead_letter_and_torn_receipt_recover_without_repeating_the_brain(self):
        def invalid(**kwargs):
            return json.dumps(dict(_proposal(**kwargs), row_citations=["missing"]))

        self._assert_refused(_run(self.paths, invalid), "citation_missing_row")
        append = planner._append_receipt

        def interrupted(path, row):
            if row["event"] == "episode_artifact_committed":
                with path.open("ab") as handle:
                    handle.write(b'{"event":"epis')
                raise RuntimeError("torn")
            append(path, row)

        with patch.object(planner, "_append_receipt", side_effect=interrupted):
            with self.assertRaisesRegex(RuntimeError, "torn"):
                _run(self.paths, invalid)
        call = Mock(side_effect=_local)
        self.assertEqual(_run(self.paths, call).status, "empty")
        self.assertEqual(call.call_count, 0)
        lines = self.paths.receipts_path.read_text().splitlines()
        self.assertIn('{"event":"epis', lines)
        receipts = [json.loads(line) for line in lines if line != '{"event":"epis']
        self.assertEqual(sum(r["event"] == "episode_artifact_committed" for r in receipts), 1)
        dead, = [r for r in receipts if r.get("dead_letter")]
        self.assertEqual(dead["refusal_code"], "citation_missing_row")

    def test_candidate_summary_outside_citation_list_does_not_vanish(self):
        result = self._mutated(lambda p: p["wondering_candidates"][0].update(citation_summary="+25"))
        self._assert_refused(result, "citations_capped")
        self._assert_no_commit()

    def test_gate_closed_during_digestion_cannot_authorize_a_write(self):
        def disable(**kwargs):
            os.environ["MAEZ_CONSOLIDATION_SHADOW"] = "0"
            return _local(**kwargs)

        self._assert_refused(_run(self.paths, disable), "consolidation_disabled")
        self._assert_no_commit()

    def test_call_contract_supplies_the_citation_item_shape(self):
        call = Mock(side_effect=_local)
        _run(self.paths, call)
        schema = call.call_args.kwargs["messages"][0]["content"]
        for field in ("turn_id", "chain_position", "taint_labels"):
            self.assertIn(field, schema)

    def test_mutable_citation_cannot_change_between_freeze_and_fingerprint(self):
        pending = {}
        attach = planner._attach_digests

        def swap(valid):
            item = valid.wondering_candidates[0].row_citations[0]
            pending.update(item=item, before=dict(item))
            item.update(valid.row_citations[-1])
            return valid

        def restore(*args, **kwargs):
            pending["item"].update(pending["before"])
            attach(*args, **kwargs)

        with patch.object(planner, "_attach_digests", side_effect=restore):
            self._assert_refused(self._after_digestion(swap), "artifact_inconsistent")
        self._assert_no_commit()

    def test_cold_receipt_io_error_is_typed(self):
        _run(self.paths)
        with self.assertRaises(planner.ArtifactVerificationError):
            planner.read_verified_artifacts(replace(self.paths, receipts_path=self.root))

    def test_prior_episode_damage_cannot_advance_to_a_later_episode(self):
        self._late_row()

        def damage_earlier(marker):
            if marker.start_chain_position == 7:
                _query(self.digests, "UPDATE episode_digest_shadow SET digest_text='changed' "
                       "WHERE start_chain_position=2")

        result = _run(self.paths, after_artifact_re_read=damage_earlier)
        self.assertEqual(result.status, "deferred")
        self.assertEqual(result.refusals[0]["refusal_code"], "artifact_inconsistent")
        self.assertEqual(self._progress(), 6)

    def test_earlier_damage_during_digestion_blocks_the_next_commit(self):
        self.assertEqual(_run(self.paths).status, "completed")
        self._late_row()

        def damage_prefix(**kwargs):
            _query(self.digests, "UPDATE episode_digest_shadow SET digest_text='changed'")
            return _local(**kwargs)

        self._assert_refused(_run(self.paths, damage_prefix), "artifact_inconsistent")
        self.assertEqual(self._progress(), 6)
        for db, table in ((self.spine, "completed_artifacts"), (self.spine, "episode_outcomes"),
                          (self.spine, "shadow_wondering_candidates"), (self.digests, "episode_digest_shadow")):
            self.assertEqual(len(_query(db, f"SELECT * FROM {table}")), 1, table)

    def test_missing_earlier_receipt_blocks_commit_until_prefix_recovery(self):
        self.assertEqual(_run(self.paths).status, "completed")
        self._late_row()

        def lose_receipt(**kwargs):
            self.paths.receipts_path.rename(self.root / "interrupted.jsonl")
            return _local(**kwargs)

        self._assert_refused(_run(self.paths, lose_receipt), "receipt_inconsistent")
        self.assertEqual(len(_query(self.digests, "SELECT * FROM episode_digest_shadow")), 1)
        retry = Mock(side_effect=_local)
        self.assertEqual(_run(self.paths, retry).status, "completed")
        self.assertEqual(retry.call_count, 1)
        self.assertEqual([a.end_chain_position for a in planner.read_verified_artifacts(self.paths)], [6, 7])

    def test_receipt_loss_between_readback_and_progress_blocks_the_cursor(self):
        def move_receipt(marker):
            self.paths.receipts_path.rename(self.root / "saved.jsonl")

        self._assert_refused(_run(self.paths, after_artifact_re_read=move_receipt), "receipt_inconsistent")
        self.assertEqual(self._progress(), 1)

    def test_recovery_rechecks_ledger_after_attaching_the_stores(self):
        def stop(_marker):
            raise RuntimeError("fixture crash before advance")

        with self.assertRaisesRegex(RuntimeError, "fixture crash"):
            _run(self.paths, after_artifact_re_read=stop)
        self.assertEqual(self._progress(), 1)
        attach = planner._attach_digests

        def changed(*args, **kwargs):
            attach(*args, **kwargs)
            self._redirect_anchor()

        with patch.object(planner, "_attach_digests", side_effect=changed):
            self._assert_refused(_run(self.paths), "lived_status_unanchored")
        self.assertEqual(self._progress(), 1)

    def test_missing_marker_after_commit_cannot_cause_a_second_digest(self):
        def stop(_marker):
            raise RuntimeError("fixture crash before advance")

        with self.assertRaisesRegex(RuntimeError, "fixture crash"):
            _run(self.paths, after_artifact_re_read=stop)
        _query(self.spine, "ALTER TABLE completed_artifacts RENAME TO damaged_copy")
        call = Mock(side_effect=_local)
        self._assert_refused(_run(self.paths, call), "artifact_inconsistent")
        self.assertEqual(call.call_count, 0)
        self.assertEqual(len(_query(self.digests, "SELECT * FROM episode_digest_shadow")), 1)

    def test_no_birth_no_prompt_no_shadow_stores(self):
        _query(self.ledger, "UPDATE meta SET value='' WHERE key='birth_event_turn_id'")
        call = Mock(side_effect=_local)
        self._assert_refused(_run(self.paths, call), "birth_anchor_missing")
        self.assertEqual(call.call_count, 0)
        self.assertFalse(self.spine.exists() or self.digests.exists() or self.paths.receipts_path.exists())

    def test_canonical_birth_is_eligible_even_with_phase_truth_enabled(self):
        with patch.dict(os.environ, {"MAEZ_S1_PHASE_TRUTH": "1"}):
            result = _run(self.paths)
            self.assertEqual(result.status, "completed", result.refusals)
            self.assertEqual(planner.read_verified_artifacts(self.paths)[0].start_chain_position, 2)

    def test_ledger_body_changed_after_digestion_cannot_create_an_artifact(self):
        def damaged(valid):
            _query(self.ledger, "DROP TRIGGER turns_no_update")
            _query(self.ledger, "UPDATE turns SET raw_text='wrong' WHERE chain_position=3")
            return valid

        self._assert_refused(self._after_digestion(damaged), "citation_chain_invalid")
        self._assert_no_commit()

    def test_real_selector_shallow_episode_never_goes_to_the_brain(self):
        # Fill the selector's real deep budget, then open another session.
        cap = planner.selector.DEFAULT_DEEP_ROW_CAP
        with closing(writer.LedgerWriter(str(self.ledger))) as ledger:
            for number in range(cap - 5):
                ledger.write_turn("user_message", f"Fictional entry {number}", surface="test",
                                  privacy_access="public", taint_labels=["owner_utterance"])
        last = self._late_row()
        call = Mock(side_effect=_local)
        result = _run(self.paths, call)
        self.assertEqual((result.status, result.artifacts_committed), ("completed", 2))
        self.assertFalse(any(last in str(c.kwargs["messages"]) for c in call.call_args_list))
        deep, shallow = _query(self.digests, "SELECT * FROM episode_digest_shadow ORDER BY id")
        self.assertEqual(len(json.loads(deep["row_citations_json"])), cap - 1)  # one sealed
        self.assertEqual(shallow["selection_depth"], "shallow")
        self.assertEqual(json.loads(shallow["row_citations_json"]),
                         [{"turn_id": last, "chain_position": cap + 2}])
        self.assertEqual(json.loads(shallow["digest_text"])["turn_kind_counts"], {"user_message": 1})
        self.assertEqual(planner.read_verified_artifacts(self.paths)[-1].wondering_candidate_count, 0)

    def test_ledger_is_the_only_source_and_sealed_only_episodes_do_not_advance(self):
        self.assertEqual(_run(self.paths).status, "completed")
        with closing(writer.LedgerWriter(str(self.ledger))) as ledger:
            ledger.write_turn("user_message", "Bounded sealed fixture", surface="test",
                              taint_labels=["owner_utterance"], privacy_access="sealed_adjacent")
        self._late_row()
        call = Mock(side_effect=_local)
        real_connect = sqlite3.connect
        with patch.object(sqlite3, "connect", wraps=real_connect) as opened:
            for _ in range(2):
                self._assert_refused(_run(self.paths, call), "citations_empty")
        self.assertEqual(call.call_count, 0)
        self.assertEqual(self._progress(), 6)
        allowed = [db.resolve() for db in (self.ledger, self.spine, self.digests)]
        for args, _ in opened.call_args_list:
            self.assertIn(Path(unquote(urlsplit(str(args[0])).path)), allowed)

    def test_no_private_diagnostic_text_in_durable_refusal(self):
        def unavailable(**kwargs):
            raise RuntimeError("private fixture diagnostic")

        self._assert_refused(_run(self.paths, unavailable), "brain_unavailable")
        self.assertNotIn("private fixture diagnostic", self.paths.receipts_path.read_text())
        self.assertNotIn("private fixture diagnostic", str(_query(self.spine, "SELECT * FROM episode_outcomes")))

    def test_an_absent_receipt_after_recovery_must_not_advance(self):
        def stop(_marker):
            raise RuntimeError("fixture crash")

        with self.assertRaisesRegex(RuntimeError, "fixture crash"):
            _run(self.paths, after_artifact_re_read=stop)
        self.paths.receipts_path.rename(self.root / "before.jsonl")
        with patch.object(planner, "_append_receipt", return_value=None):
            self._assert_refused(_run(self.paths), "receipt_inconsistent")
        self.assertEqual(self._progress(), 1)

    def test_shadow_output_cannot_alias_the_source_ledger(self):
        alias = self.root / "alias.db"
        alias.symlink_to(self.ledger)
        paths = replace(self.paths, spine_db_path=alias)
        before = _query(self.ledger, "SELECT name FROM sqlite_schema ORDER BY name")
        self._assert_refused(_run(paths), "store_path_conflict")
        self.assertEqual(_query(self.ledger, "SELECT name FROM sqlite_schema ORDER BY name"), before)

    def test_unknown_phase_blocks_cold_read(self):
        from core.memory import birth_phase

        _run(self.paths)
        unknown = birth_phase.PhaseResult("unknown", "structural")
        with patch.dict(os.environ, {"MAEZ_S1_PHASE_TRUTH": "1"}), \
             patch.object(birth_phase, "resolve", return_value=unknown):
            with self.assertRaises(planner.ArtifactVerificationError) as failure:
                planner.read_verified_artifacts(self.paths)
            self.assertEqual(failure.exception.refusal_code, "phase_unknown_structural")

    def test_receipt_in_a_different_store_cannot_authorize_new_work(self):
        _run(self.paths)
        paths = replace(self.paths, spine_db_path=self.root / "unrelated.db",
                        episode_digests_db_path=self.root / "unrelated-digests.db")
        call = Mock(side_effect=_local)
        self._assert_refused(_run(paths, call), "receipt_inconsistent")
        self.assertEqual(call.call_count, 0)
        self.assertFalse(paths.episode_digests_db_path.exists())
