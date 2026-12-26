"""TEST_ONLY. Episode integrity and held-out mechanical forecasts, never prospective E1."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import sqlite3
import subprocess
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from core.actions import execution_identity as identity
from core.actions.action_identity import execution_fingerprint
from core.plastic import transition_learner as tl
from core.transitions import hooks, projection, schema, store


def _predict(learner, root, path="future.txt"):
    return learner.predict_before_action(
        execution_root_id=root, action="workshop_write", tier=0,
        fingerprint=execution_fingerprint("workshop_write", {"path": path}),
    )


def _receipt(root, **changes):
    row = identity.build_execution_receipt(
        execution_root_id=root, action="workshop_write", params={"path": "future.txt"}, tier=0,
        authority_decision="permitted", execution_started=True, execution_completed=True,
        result_status="success", state_transition={
            "target_path": "future.txt", "pre_sha256": None, "post_sha256": "d" * 64,
        },
    )
    row.update(changes)
    return row


class _Disposable(unittest.TestCase):
    def setUp(self):
        self.td = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="witness07-")))
        # Ordinary-shaped synthetic receipts only inside this temporary tree.
        self.enterContext(mock.patch.dict(os.environ, {
            "MAEZ_PROVENANCE_CLASS": "ordinary_life",
            "MAEZ_EXECUTION_RECEIPTS_LOG": str(self.td / "receipts.jsonl"),
        }))
        self.enterContext(identity.bind_turn_root(identity.new_root_id()))
        self.learner = self.open_learner()

    def open_learner(self, name="case", *, cache=None):
        learner = tl.TransitionLearner(
            db_path=self.td / (name + ".db"),
            neural_ckpt_path=self.td / ((cache or name) + ".pt"),
        )
        self.addCleanup(learner.close)
        return learner


class EpisodeBinding(_Disposable):
    def test_same_root_is_insufficient(self):
        for key, value in [
            ("action", "workshop_read"), ("tier", 1), ("tier", False),
            ("execution_fingerprint", "b" * 32), ("execution_fingerprint", ""),
            ("turn_root_id", identity.new_root_id()), ("schema_version", "testimony"),
        ]:
            with self.subTest(key=key, value=value):
                root = identity.new_root_id()
                _predict(self.learner, root)
                self.assertIsNone(self.learner.record_outcome_and_learn(_receipt(root, **{key: value})))
        self.assertEqual(self.learner.calibration_summary()["total_scored"], 0)

    def test_no_retrospective_or_unorderable_scores(self):
        for key, value in [
            ("started_at", 500.0), ("started_at", 499.999), ("started_at", None),
            ("started_at", "bad"), ("started_at", float("nan")), ("started_at", float("inf")),
            ("ended_at", 500.5), ("ended_at", None), ("ended_at", 504.0),
        ]:
            with self.subTest(key=key, value=value), mock.patch.object(tl, "time", wraps=time) as clock:
                clock.time_ns.return_value = 500_000_000_000
                root = identity.new_root_id()
                _predict(self.learner, root)
                row = _receipt(root, started_at=501.0, ended_at=502.0)
                row[key] = value
                clock.time_ns.return_value = 503_000_000_000
                self.assertIsNone(self.learner.record_outcome_and_learn(row))
        self.assertEqual(self.learner.calibration_summary()["total_scored"], 0)

    def test_repeated_prediction_cannot_borrow_first_dispatch(self):
        root = identity.new_root_id()
        _predict(self.learner, root)
        self.learner.close()
        reopened = self.open_learner()
        self.assertIsNone(_predict(reopened, root))
        self.assertIsNone(reopened.record_outcome_and_learn(_receipt(root)))
        self.assertEqual(reopened._conn().execute("SELECT count(*) FROM predictions").fetchone(), (1,))
        self.assertEqual(reopened.calibration_summary()["total_scored"], 0)

    def test_outcome_cannot_change_prediction_provenance(self):
        root = identity.new_root_id()
        with mock.patch.dict(os.environ, {"MAEZ_PROVENANCE_CLASS": "research"}):
            _predict(self.learner, root)
        self.assertIsNone(self.learner.record_outcome_and_learn(_receipt(root)))

    def test_clock_domains_and_monotonic_order_are_required(self):
        for before, after, delta in [
            ("previous", "current", 1), ("unknown", "unknown", 1),
            ("same", "same", 0), ("same", "same", -1),
        ]:
            with self.subTest(before=before, delta=delta), mock.patch.object(tl, "time", wraps=time) as clock:
                clock.monotonic_ns.return_value = 900
                root = identity.new_root_id()
                self.learner._boot = before
                _predict(self.learner, root)
                clock.monotonic_ns.return_value += delta
                self.learner._boot = after
                self.assertIsNone(self.learner.record_outcome_and_learn(_receipt(root)))
        self.assertEqual(self.learner.exclusion_counts()["retrospective_prediction"], 4)

    def test_explicit_historical_clock_mode_keeps_episode_check(self):
        for change in [{}, {"tier": 2}, {"turn_root_id": identity.new_root_id()}, {"schema_version": "testimony"}]:
            with self.subTest(change=change):
                root = identity.new_root_id()
                _predict(self.learner, root)
                row = _receipt(root, started_at=1.0, ended_at=2.0, **change)
                score = self.learner.record_outcome_and_learn(row, enforce_started_at_wall=False)
                self.assertEqual(score is None, bool(change))

    def test_explicit_offline_archive_without_receipt_interval_still_replays(self):
        root = identity.new_root_id()
        _predict(self.learner, root)
        row = _receipt(root, turn_root_id="unknown", state_transition=None)
        del row["started_at"], row["ended_at"]
        score = self.learner.record_outcome_and_learn(row, enforce_started_at_wall=False)
        self.assertEqual(score.standing, "attempt_only")

    def test_live_engine_cannot_use_offline_clock_exception(self):
        with mock.patch.dict(os.environ, {"MAEZ_TRANSITION_LEARNER_ENABLED": "1"}):
            root = identity.new_root_id()
            _predict(self.learner, root)
            score = self.learner.record_outcome_and_learn(
                _receipt(root, started_at=1.0, ended_at=2.0), enforce_started_at_wall=False,
            )
            self.assertIsNone(score)

    def test_unknown_prediction_or_receipt_never_acquires_standing(self):
        root = identity.new_root_id()
        self.assertIsNone(self.learner.record_outcome_and_learn(_receipt(root)))
        _predict(self.learner, root)
        self.assertIsNone(self.learner.record_outcome_and_learn(_receipt(root)))
        self.assertEqual(self.learner.calibration_summary()["total_scored"], 0)

    def test_replacing_a_disqualified_receipt_cannot_rescue_its_root_after_restart(self):
        rejected = []
        for change in [{"started_at": 1.0}, {"turn_root_id": identity.new_root_id()}, {"started_at": None}]:
            root = identity.new_root_id()
            _predict(self.learner, root)
            self.assertIsNone(self.learner.record_outcome_and_learn(_receipt(root, **change)))
            rejected.append(root)
        self.learner.close()
        reopened = self.open_learner()
        for root in rejected:
            self.assertIsNone(reopened.record_outcome_and_learn(_receipt(root)))
        self.assertEqual(reopened.calibration_summary()["total_scored"], 0)

    def test_pending_does_not_disqualify_the_first_terminal_outcome(self):
        root = identity.new_root_id()
        _predict(self.learner, root)
        pending = _receipt(root, authority_decision="pending", result_status="pending",
                           execution_started=False, execution_completed=False, state_transition=None)
        self.assertIsNone(self.learner.record_outcome_and_learn(pending))
        self.learner.close()
        reopened = self.open_learner()
        self.assertEqual(reopened.exclusion_counts(), {"not_completed": 1})
        self.assertEqual(reopened.record_outcome_and_learn(_receipt(root)).actual_class, "WITNESSED_CHANGE")
        self.assertEqual(reopened.calibration_summary()["total_scored"], 1)

    def test_same_boot_does_not_identify_the_predicting_process(self):
        root = identity.new_root_id()
        _predict(self.learner, root)
        self.learner.close()
        with mock.patch.object(tl.os, "getpid", return_value=os.getpid() + 1):
            reopened = self.open_learner()
            self.assertIsNone(reopened.record_outcome_and_learn(_receipt(root)))

    def test_same_count_checkpoint_of_opposite_history_must_be_rebuilt(self):
        for learner, pre in ((self.learner, "a"), (self.open_learner("opposite"), "d")):
            root = identity.new_root_id()
            _predict(learner, root)
            row = _receipt(root)
            row["state_transition"]["pre_sha256"] = pre * 64
            self.assertIsNotNone(learner.record_outcome_and_learn(row))
            learner.close()
        expected = _predict(self.open_learner(cache="no-cache"), identity.new_root_id())
        actual = _predict(self.open_learner(cache="opposite"), identity.new_root_id())
        self.assertEqual(actual.empirical_probs, expected.empirical_probs)
        self.assertEqual(actual.neural_probs, expected.neural_probs)

    def test_legacy_flat_feature_replay_and_warm_cache_agree(self):
        root = identity.new_root_id()
        _predict(self.learner, root)
        self.assertIsNotNone(self.learner.record_outcome_and_learn(_receipt(root)))
        with closing(sqlite3.connect(self.td / "flat.db")) as con:
            con.executescript(tl._DDL)
            con.execute("ATTACH DATABASE ? AS original", (str(self.learner.db_path),))
            con.execute(
                "INSERT INTO predictions SELECT seq,execution_root_id,action,tier,fingerprint,prev_outcome,"
                "boot_id,recorded_wall_ns,recorded_mono_ns,?,marginal_json,empirical_json,neural_json,"
                "pred_duration_ms FROM original.predictions", (json.dumps([0.] * 30),),
            )
            con.execute("INSERT INTO scores SELECT * FROM original.scores")
            con.commit()
        replay = self.open_learner("flat")
        expected = _predict(replay, identity.new_root_id())
        replay.close()
        with mock.patch.object(tl.TransitionLearner, "_neural_step", side_effect=AssertionError("cache missed")):
            warm = self.open_learner("flat")
        actual = _predict(warm, identity.new_root_id())
        self.assertEqual(actual.neural_probs, expected.neural_probs)
        self.assertEqual(actual.empirical_probs, expected.empirical_probs)
        self.assertEqual(warm.calibration_summary()["total_scored"], 1)


class WorkshopWitness(_Disposable):
    """Real workshop writes, receipt append, shadow hooks and learner. No inference or live sinks."""

    def setUp(self):
        super().setUp()
        # Even on a standalone first import the engine opens its own trackers
        # and file handlers. Bind those before constructing the fixture.
        (self.td / "memory").mkdir()
        with mock.patch.dict(os.environ, {
            "MAEZ_HOME": str(self.td), "MAEZ_DATA": str(self.td), "MAEZ_PROVENANCE_CLASS": "test",
        }):
            from core import consequence_memory
            from core.actions import action_engine
            from core.self_dev import workshop_runtime

        self.ae = action_engine
        self.wr = workshop_runtime
        self.workshop = self.td / "workshop"
        self.workshop.mkdir()
        self.shadow = self.td / "shadow.db"
        self.receipts = self.td / "receipts.jsonl"
        self.enterContext(mock.patch.dict(os.environ, {
            hooks.FLAG_ENV: "1", "MAEZ_TRANSITION_LEARNER_ENABLED": "1",
            "MAEZ_PLASTIC_BODY_ENABLED": "0",
        }))
        for module, name, value in (
            (store, "_LIVE_SINK", self.shadow),
            (hooks, "LOSSES", {}),
            (tl, "get_live_transition_learner", lambda: self.learner),
            (workshop_runtime, "DEFAULT_WORKSHOP_DIR", self.workshop),
            (consequence_memory, "DB_PATH", self.td / "consequences.db"),
            (action_engine, "_quality_tracker", mock.Mock()),
            (action_engine, "_trust_tracker", mock.Mock()),
            (action_engine, "PENDING_FILE", self.td / "pending.json"),
            (action_engine, "BACKUP_DIR", self.td / "backup"),
            (action_engine.action_logger, "handlers", [logging.NullHandler()]),
            (action_engine._covenant_logger, "handlers", [logging.NullHandler()]),
        ):
            self.enterContext(mock.patch.object(module, name, value))
        self.enterContext(mock.patch(
            "core.plastic.senses.sense_body", return_value=SimpleNamespace(to_vector=lambda: [0.] * 12),
        ))
        self.addCleanup(store._drop_writer, self.shadow)
        self.engine = action_engine.ActionEngine()

    def committed(self, sql):
        with closing(sqlite3.connect(self.learner.db_path)) as con:
            return con.execute(sql).fetchall()

    def test_actual_retry_after_interrupted_dispatch_is_conflict_not_training(self):
        root = identity.new_root_id()
        params = {"path": "redo.txt", "content": "willow"}
        with mock.patch.object(self.wr, "workshop_write", side_effect=SystemExit(7)):
            with self.assertRaises(SystemExit):
                self.engine._execute_action("workshop_write", params, "", tier=0, action_id=root)
        self.learner.close()
        self.learner = self.open_learner()
        store._drop_writer(self.shadow)
        self.assertEqual(projection.project(store.read_atoms(self.shadow))[root]["status"], "UNRESOLVED")
        result = self.engine._execute_action("workshop_write", params, "", tier=0, action_id=root)
        self.assertTrue(result.success, result.error)
        self.assertEqual(projection.project(store.read_atoms(self.shadow))[root]["status"], "CONFLICT")
        self.assertEqual(self.committed("SELECT actual_class FROM scores"), [])
        self.assertEqual(self.learner.exclusion_counts()["duplicate_prediction"], 1)

    def test_missing_receipt_never_becomes_a_failure_or_a_success(self):
        with mock.patch.object(self.ae, "_record_execution_receipt", return_value=False):
            result = self.engine.workshop_write("unsettled.txt", "fir")
        self.assertTrue(result.success, result.error)
        self.assertEqual((self.workshop / "unsettled.txt").read_text(), "fir")
        self.assertFalse(self.receipts.exists())
        self.assertEqual(self.committed("SELECT execution_root_id FROM predictions"), [(result.execution_root_id,)])
        self.assertEqual(self.committed("SELECT * FROM scores"), [])
        self.assertEqual(hooks.LOSSES, {"channel_outcome_receipt_not_persisted": 1})
        self.assertEqual(projection.project(store.read_atoms(self.shadow))[result.execution_root_id]["status"],
                         "UNRESOLVED")

    def test_process_timeout_without_corresponding_exception_remains_an_attempt(self):
        from core.actions.os_witness import ProcessChannelWitness, ProcessExecutionError

        token = ProcessChannelWitness.from_timeout(subprocess.TimeoutExpired(["fixture"], 1))
        error = ProcessExecutionError("unrelated failure", channel=token)
        with mock.patch.object(self.engine, "_do_workshop_exec", side_effect=error):
            result = self.engine.workshop_exec(command="fixture")
        self.assertFalse(result.success)
        self.assertEqual(projection.project(store.read_atoms(self.shadow))[result.execution_root_id]["status"],
                         "ATTEMPT_RESOLVED")
        self.assertEqual(self.committed("SELECT actual_class FROM scores"), [("ATTEMPT_ERROR",)])

    def test_no_prediction_means_no_score_even_when_the_file_change_was_witnessed(self):
        with mock.patch("core.plastic.senses.sense_body", side_effect=OSError("fixture")), \
                mock.patch.object(self.ae, "_TL_HOOK_LOSSES", {}) as losses:
            result = self.engine.workshop_write("test.txt", "iris")
            self.assertEqual(losses, {"predict_before_action": 1})
        self.assertTrue(result.success, result.error)
        self.assertEqual(projection.project(store.read_atoms(self.shadow))[result.execution_root_id]["status"],
                         "WITNESSED")
        self.assertEqual(self.committed("SELECT * FROM predictions"), [])
        self.assertEqual(self.committed("SELECT actual_class FROM scores"), [])

    def test_unrelated_join_metadata_cannot_retain_standing(self):
        result = self.engine.workshop_write("note.txt", "cedar")
        self.assertTrue(result.success, result.error)
        frame, outcome, join = store.read_atoms(self.shadow)
        for key, value in [
            ("ordering", dict(join["ordering"], frame_mono_ns=0)),
            ("clock_domain", "mono:node:previous"), ("recorded_mono_ns", frame["recorded_mono_ns"]),
            ("process_instance", "other:pid"), ("provenance_class", "research"),
            ("turn_root_id", identity.new_root_id()), ("frame_atom_id", []),
        ]:
            with self.subTest(key=key):
                atoms = [frame, outcome, dict(join, **{key: value})]
                self.assertEqual(projection.project(atoms)[result.execution_root_id]["status"], "CONFLICT")
                self.assertEqual(projection.joins_of_class(atoms, schema.JOIN_WITNESSED), [])

    def test_readdressed_outcome_must_belong_to_its_frame(self):
        result = self.engine.workshop_write("note.txt", "cedar")
        self.assertTrue(result.success, result.error)
        frame, outcome, join = store.read_atoms(self.shadow)
        missing_pre = dict(outcome["state_transition"])
        del missing_pre["pre_sha256"]
        for change in [
            {"tier": 2}, {"receipt_turn_root_id": identity.new_root_id()},
            {"receipt_provenance_class": "research"}, {"execution_started": "false"},
            {"recorded_mono_ns": None}, {"returncode": False, "returncode_origin": "channel"},
            {"raised_exception": ["unknown"], "state_transition": None, "execution_boundary": "none"},
            {"state_transition": missing_pre}, {"source_sha256": "unbound"},
        ]:
            with self.subTest(change=change):
                forged = dict(outcome, **change)
                atoms = [frame, forged, dict(join, outcome_atom_id=schema.atom_id(forged))]
                self.assertEqual(projection.project(atoms)[result.execution_root_id]["status"], "CONFLICT")

    def test_matching_but_impossible_monotonic_ordering_is_refused(self):
        result = self.engine.workshop_write("note.txt", "spruce")
        frame, outcome, join = store.read_atoms(self.shadow)
        forged = dict(frame, recorded_mono_ns=-1)
        join = dict(join, frame_atom_id=schema.atom_id(forged), ordering=dict(join["ordering"], frame_mono_ns=-1))
        self.assertEqual(projection.project([forged, outcome, join])[result.execution_root_id]["status"], "CONFLICT")

    def test_hook_does_not_coerce_malformed_channel_values_into_evidence(self):
        for change in [{"returncode": 0.5}, {"returncode": True}, {"execution_started": "false"}]:
            root = identity.new_root_id()
            hooks.frame_before_action(execution_root_id=root, action="workshop_write", tier=0,
                                      params={"path": "future.txt"})
            row = _receipt(root, state_transition=None, returncode=0)
            row.update(change)
            hooks.outcome_from_receipt(row, persisted=True)
        self.assertEqual(projection.joins_of_class(store.read_atoms(self.shadow), schema.JOIN_WITNESSED), [])

    def test_one_receipt_reference_cannot_support_two_different_roots(self):
        for content in ("aspen", "poplar"):
            self.assertTrue(self.engine.workshop_write("same.txt", content).success)
        first, observed, joined, second, other, joined_other = store.read_atoms(self.shadow)
        replayed = dict(other, source_sha256=observed["source_sha256"])
        atoms = [first, observed, joined, second, replayed,
                 dict(joined_other, outcome_atom_id=schema.atom_id(replayed))]
        self.assertEqual([p["status"] for p in projection.project(atoms).values()], ["CONFLICT"] * 2)
        self.assertEqual(projection.joins_of_class(atoms, schema.JOIN_WITNESSED), [])

    def test_unaddressable_atom_cannot_crash_class_reader(self):
        self.assertTrue(self.engine.workshop_write("note.txt", "oak").success)
        atoms = store.read_atoms(self.shadow)
        self.assertEqual(projection.joins_of_class([None, *atoms], schema.JOIN_WITNESSED), [atoms[-1]])

    def test_prediction_and_score_are_committed_before_write_and_update(self):
        real_write = self.wr.workshop_write
        real_step = self.learner._neural_step
        events = []

        def at_write(*args, **kwargs):
            events.append(("before", self.committed("SELECT execution_root_id FROM predictions"),
                           self.committed("SELECT * FROM scores"), (self.workshop / "file.txt").exists()))
            return real_write(*args, **kwargs)

        def at_update(*args, **kwargs):
            events.append(("after", self.committed("SELECT execution_root_id, actual_class FROM scores"),
                           (self.workshop / "file.txt").read_bytes()))
            return real_step(*args, **kwargs)

        with mock.patch.object(self.wr, "workshop_write", at_write), \
                mock.patch.object(self.learner, "_neural_step", at_update):
            result = self.engine.workshop_write("file.txt", "ash")
        self.assertTrue(result.success, result.error)
        root = result.execution_root_id
        self.assertEqual(events, [
            ("before", [(root,)], [], False), ("after", [(root, "WITNESSED_CHANGE")], b"ash"),
        ])
        receipt = json.loads(self.receipts.read_text())
        frame, outcome, join = store.read_atoms(self.shadow)
        self.assertEqual(outcome["source_sha256"], hashlib.sha256(self.receipts.read_bytes()).hexdigest())
        self.assertEqual(frame["predictions"], [])
        self.assertEqual(outcome["state_transition"]["post_sha256"], hashlib.sha256(b"ash").hexdigest())
        self.assertEqual(join["standing"], "lived_witnessed")
        [(pred_seq, pred_time, fp, score_ref)] = self.committed(
            "SELECT p.seq, p.recorded_wall_ns, p.fingerprint, s.pred_seq "
            "FROM predictions p JOIN scores s USING(execution_root_id)"
        )
        self.assertEqual((pred_seq, fp), (score_ref, receipt["execution_fingerprint"]))
        self.assertLess(pred_time, int(receipt["started_at"] * 1e9))
        atoms = [frame, outcome, join]
        hooks.outcome_from_receipt(receipt, persisted=True)
        self.assertIsNone(self.learner.record_outcome_and_learn(receipt))
        self.assertEqual(self.learner.calibration_summary()["total_scored"], 1)
        self.assertEqual(store.read_atoms(self.shadow), atoms)
        self.assertEqual(projection.project(atoms), projection.project(atoms[::-1] * 2))

    def test_crash_after_score_before_update_replays_once_on_cold_start(self):
        result = self.engine.workshop_write("first.txt", "ivy")
        self.assertTrue(result.success, result.error)
        with mock.patch.object(self.learner, "_neural_step", side_effect=SystemExit(7)):
            with self.assertRaises(SystemExit):
                self.engine.workshop_write("first.txt", "ivy")
        self.learner.close()
        self.assertEqual(self.committed("SELECT actual_class FROM scores ORDER BY seq"),
                         [("WITNESSED_CHANGE",), ("WITNESSED_NO_CHANGE",)])
        self.learner = self.open_learner()
        other = self.open_learner(cache="no-cache")
        a, b = [_predict(l, identity.new_root_id()) for l in (self.learner, other)]
        self.assertEqual(a.empirical_probs, b.empirical_probs)
        self.assertEqual(a.neural_probs, b.neural_probs)
        self.assertEqual(self.learner.calibration_summary()["total_scored"], 2)
        self.assertEqual(a.prev_same_action_outcome, "WITNESSED_NO_CHANGE")
        self.assertIsNone(self.learner.record_outcome_and_learn(json.loads(self.receipts.read_text().splitlines()[-1])))
        self.assertEqual(self.learner.calibration_summary()["total_scored"], 2)

    def test_cold_matched_change_unchanged_withheld_and_unrelated(self):
        rows = {}
        for arm in ("change", "unchanged", "withheld", "unrelated", "failed"):
            self.learner = self.open_learner(arm)
            target = self.workshop / "same.txt"
            target.write_text("birch" if arm == "unchanged" else "pine")
            if arm == "unrelated":
                self.assertTrue(self.engine.workshop_read("same.txt").success)
            elif arm == "failed":
                self.assertFalse(self.engine.workshop_write("same.txt", "birch", mode="invalid").success)
                self.assertEqual(target.read_text(), "pine")
            elif arm != "withheld":
                result = self.engine.workshop_write("same.txt", "birch")
                self.assertTrue(result.success, result.error)
                self.assertEqual(target.read_text(), "birch")
            self.learner.close()
            self.learner = self.open_learner(arm)
            held = _predict(self.learner, identity.new_root_id())
            rows[arm] = (held.empirical_probs, held.neural_probs)
            self.assertEqual(self.learner.calibration_summary()["lived_witnessed"]["count"],
                             int(arm in ("change", "unchanged")))
            if arm == "failed":
                self.assertEqual(self.committed("SELECT actual_class FROM scores"), [("ATTEMPT_ERROR",)])

        def conditional(probs):
            total = sum(probs[c] for c in tl.WITNESSED_CLASSES)
            return {c: round(probs[c] / total, 7) for c in tl.WITNESSED_CLASSES}

        for index in (0, 1):
            for arm in ("unrelated", "failed"):
                self.assertEqual(conditional(rows[arm][index]), conditional(rows["withheld"][index]))
            self.assertNotEqual(conditional(rows["change"][index]), conditional(rows["unchanged"][index]))
        self.assertEqual(conditional(rows["withheld"][0])["WITNESSED_CHANGE"], 0.25)
        self.assertEqual(conditional(rows["change"][0])["WITNESSED_CHANGE"], 0.6)
        self.assertEqual(conditional(rows["unchanged"][0])["WITNESSED_NO_CHANGE"], 0.6)

    def test_different_process_retry_never_mints_a_second_frame_join(self):
        root = identity.new_root_id()
        with mock.patch.object(hooks, "_process_instance", return_value="123:100"):
            hooks.frame_before_action(execution_root_id=root, action="workshop_write", tier=0,
                                      params={"path": "future.txt"})
        hooks.frame_before_action(execution_root_id=root, action="workshop_write", tier=0,
                                  params={"path": "future.txt"})
        hooks.outcome_from_receipt(_receipt(root), persisted=True)
        atoms = store.read_atoms(self.shadow)
        self.assertEqual(projection.project(atoms)[root]["status"], "CONFLICT")
        self.assertEqual([a["kind"] for a in atoms], [schema.KIND_FRAME] * 2 + [schema.KIND_OUTCOME])

    def test_insert_or_replace_cannot_rewrite_history_under_another_key(self):
        result = self.engine.workshop_write("note.txt", "oak")
        self.assertTrue(result.success, result.error)
        for db, sql in [
            (self.shadow, "INSERT OR REPLACE INTO chain SELECT seq,'other',prev_head,head FROM chain WHERE seq=1"),
            (self.shadow, "INSERT OR REPLACE INTO atoms SELECT 'other',kind,execution_root_id,process_instance,"
                          "recorded_mono_ns,source_sha256,join_key,content FROM atoms WHERE kind='channel_outcome'"),
            (self.shadow, "INSERT OR REPLACE INTO atoms SELECT 'other',kind,execution_root_id,process_instance,"
                          "recorded_mono_ns,source_sha256,join_key,content FROM atoms WHERE kind='witnessed_join'"),
            (self.learner.db_path, "INSERT OR REPLACE INTO predictions SELECT * FROM predictions"),
            (self.learner.db_path, "INSERT OR REPLACE INTO scores SELECT * FROM scores"),
        ]:
            with self.subTest(sql=sql), closing(sqlite3.connect(db)) as con:
                with self.assertRaises(sqlite3.IntegrityError):
                    con.execute(sql)


class ScoreEvidence(_Disposable):
    def test_ambiguous_facts_are_not_mechanical_evidence(self):
        for change in [
            {"returncode": 0.5}, {"returncode": True}, {"execution_started": "false"},
            {"execution_completed": "false"}, {"duration_ms": float("inf")},
            {"state_transition": {"target_path": "file", "post_sha256": "d" * 64}},
        ]:
            with self.subTest(change=change):
                root = identity.new_root_id()
                _predict(self.learner, root)
                row = _receipt(root, state_transition=None, returncode=0)
                row.update(change)
                self.assertIsNone(self.learner.record_outcome_and_learn(row))

    def test_channel_result_is_independent_of_later_handler_failure(self):
        for rc, expected in [(None, "ATTEMPT_ERROR"), (2, "CHANNEL_FAILURE"), (0, "CHANNEL_SUCCESS")]:
            root = identity.new_root_id()
            _predict(self.learner, root)
            row = _receipt(root, execution_completed=False, result_status="runtime_error",
                           state_transition=None, returncode=rc)
            score = self.learner.record_outcome_and_learn(row)
            self.assertEqual(score.actual_class, expected)
            self.assertEqual(score.standing, "attempt_only" if rc is None else "lived_witnessed")

    def test_interleaved_predictions_keep_the_context_available_at_dispatch(self):
        a, b = identity.new_root_id(), identity.new_root_id()
        _predict(self.learner, a)
        _predict(self.learner, b)
        self.assertIsNotNone(self.learner.record_outcome_and_learn(_receipt(b)))
        self.assertIsNotNone(self.learner.record_outcome_and_learn(_receipt(a)))
        for learner in (self.learner, self.open_learner(cache="rebuilt")):
            part = learner._witnessed
            self.assertEqual(part.ctx_counts[("workshop_write", 0, "NONE")].sum(), 2)
            self.assertEqual(part.last_action_outcome["workshop_write"], "WITNESSED_CHANGE")

    def test_forged_score_reference_rejected_by_store(self):
        first, second = identity.new_root_id(), identity.new_root_id()
        _predict(self.learner, first)
        _predict(self.learner, second)
        self.assertIsNotNone(self.learner.record_outcome_and_learn(_receipt(first)))
        with closing(sqlite3.connect(self.learner.db_path)) as con, self.assertRaises(sqlite3.IntegrityError):
            con.execute(
                "INSERT INTO scores SELECT NULL, ?, pred_seq, action, tier, actual_class, standing, boot_id, "
                "pred_mono_ns, outcome_mono_ns, recorded_wall_ns, duration_ms, marginal_logloss, "
                "empirical_logloss, neural_logloss, marginal_brier, empirical_brier, neural_brier, "
                "surprise FROM scores", (second,),
            )

    def test_preexisting_inconsistent_score_references_never_enter_either_fold(self):
        for _ in range(3):
            root = identity.new_root_id()
            _predict(self.learner, root)
            self.assertIsNotNone(self.learner.record_outcome_and_learn(_receipt(root)))
        # An older unguarded DB with one valid record, a crossed boot, and a
        # mismatched class/standing. The raw rows must survive unchanged.
        with closing(sqlite3.connect(self.td / "prior.db")) as con:
            con.executescript(tl._DDL)
            con.execute("ATTACH DATABASE ? AS original", (str(self.learner.db_path),))
            con.execute("INSERT INTO predictions SELECT * FROM original.predictions")
            con.execute(
                "INSERT INTO scores SELECT seq, execution_root_id, pred_seq, action, tier, "
                "CASE WHEN seq=3 THEN 'ATTEMPT_ERROR' ELSE actual_class END, standing, "
                "CASE WHEN seq=2 THEN 'other-boot' ELSE boot_id END, pred_mono_ns, outcome_mono_ns, "
                "recorded_wall_ns, duration_ms, marginal_logloss, empirical_logloss, neural_logloss, "
                "marginal_brier, empirical_brier, neural_brier, surprise FROM original.scores"
            )
            con.commit()
        cold = self.open_learner("prior")
        self.assertEqual(cold.calibration_summary()["total_scored"], 1)
        self.assertEqual(cold._witnessed.total_scored, 1)
        self.assertEqual(cold._attempt.total_scored, 0)
        self.assertEqual(cold.exclusion_counts()["invalid_score_reference"], 2)
        self.assertEqual(cold._conn().execute("SELECT count(*) FROM scores").fetchone(), (3,))
        control = self.open_learner("control")
        root = identity.new_root_id()
        _predict(control, root)
        control.record_outcome_and_learn(_receipt(root))
        self.assertEqual(_predict(cold, identity.new_root_id()).neural_probs,
                         _predict(control, identity.new_root_id()).neural_probs)
