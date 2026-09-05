# Copyright (C) 2026 Rohit Ananthan
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Slice 3 — the Reply Inspector read model, keyed by trace_id.

Replaces the log-regex "Why this reply" with a trace-backed view: what
historical material was available, what body signals were available, what
tools ran, what was written afterward, and a recorded/unknown ledger. Hash
agreement is an observation about the turn, never "proof": each hash names
a distinct artifact and support-gate turns legitimately differ (d0433f1).
Temp trees only; nothing here reads the live logs.
"""

import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

TZ = ZoneInfo("America/Chicago")
T0 = datetime(2026, 9, 5, 16, 36, 7, tzinfo=timezone.utc)


def _iso(dt):
    return dt.isoformat(timespec="seconds")


def _write_jsonl(path: Path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row) + "\n")


def _paths(root: Path):
    from core.cockpit.turn import CockpitTurnPaths

    return CockpitTurnPaths(logs_dir=root / "logs")


def _trace(trace_id, *, at=T0, terminal="replied", surface="telegram_surface",
           sent="9f3a", final="9f3a", history="9f3a", support_gate=None, tools=None):
    return {
        "trace_id": trace_id,
        "created_at": _iso(at),
        "surface": surface,
        "user_text": "hey, how was the night? " + "x" * 300,
        "memory_ids": [f"m{i}" for i in range(179)],
        "lived_recall_ids": [],
        "evidence_ancestry": {
            "schema_version": "evidence_ancestry.v1", "outcome_class": "grounded_in_recall",
            "reply_path": "focused", "citation_coverage": 0.9, "reply_grounding": 0.83,
            "exposures": [{"evidence_id": "e1", "surface": "chroma_recall", "delivered": True, "resolution": "cited"}],
        },
        "formation_receipt": {"outcome": "nominated_none", "source_artifact_id": trace_id},
        "prompt_delivery_receipts": [{
            "renderer": "chroma", "attempted": True, "disposition": "sent", "prompt_sha256": "p" * 64,
            "selected_count": 12, "delivered_count": 11, "undelivered_count": 1, "complete": True,
            "receipt_id": "pdr_1",
            "items": [
                {"item_id": "i1", "source_type": "dialogue_anchor", "selected": True, "delivered": True,
                 "content_sha256": "c" * 64, "undelivered_reason": None, "text": "SECRET-MEMORY-BODY"},
                {"item_id": "i2", "source_type": "chroma_recall", "selected": True, "delivered": False,
                 "content_sha256": "d" * 64, "undelivered_reason": "budget_exhausted"},
            ],
        }],
        "recovery_aperture_receipt": {"aperture_searched": "interpretation_candidates", "candidate_count": 3,
                                      "coverage_known": True, "cue_trace_id": trace_id},
        "runtime_continuity": {"anchor_available": True, "instances_started": 2, "continuity_breaks": 1,
                               "most_recent_break_exact": True, "most_recent_break_seconds": 41},
        "temporal_proprioception": {"chars": 240, "sha256": "t" * 64,
                                    "clock_fact": {"timezone_name": "America/Chicago", "local_human": "Friday morning"}},
        "tool_calls": tools or [],
        "audit": {"ran": True, "changed_output": False, "flags": [], "error": ""},
        "final_text_excerpt": "all quiet here. " + "y" * 400,
        "final_text_hash": final, "sent_text_hash": sent, "history_stored_text_hash": history,
        "stored_text_hash": sent,
        "delivered_text_origin": "model_output",
        "support_gate_intervention": support_gate or {},
        "latency_ms": 2104,
        "terminal_state": terminal,
        "error": "",
    }


class ListTurnsTests(unittest.TestCase):
    def test_recent_turns_newest_first_with_capped_excerpts(self):
        from core.cockpit.turn import list_turns

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_jsonl(root / "logs" / "traces" / "2026-09-05.jsonl", [
                _trace("t_old", at=T0 - timedelta(hours=1)),
                _trace("t_new", at=T0),
            ])
            turns = list_turns(paths=_paths(root), limit=10, tz=TZ)
            self.assertFalse(any((root / "logs" / "traces").glob("*.tmp")))

        self.assertEqual([t["trace_id"] for t in turns["turns"]], ["t_new", "t_old"])
        first = turns["turns"][0]
        self.assertEqual(first["at_local"], "2026-09-05T11:36:07-05:00")
        self.assertLessEqual(len(first["user_excerpt"]), 163)
        self.assertLessEqual(len(first["reply_excerpt"]), 163)
        self.assertEqual(first["terminal_state"], "replied")
        self.assertEqual(first["formation_outcome"], "nominated_none")
        self.assertNotIn("SECRET-MEMORY-BODY", json.dumps(turns))


class BuildTurnTests(unittest.TestCase):
    def _root_with_trace(self, root: Path, trace):
        # Live shape (2026-09-05): percept_trace_id is a Telegram update id, NOT a trace id;
        # the mechanical join is percept_text_sha256 == sha256(trace.user_text).
        import hashlib

        h = hashlib.sha256(trace["user_text"].encode("utf-8")).hexdigest()
        _write_jsonl(root / "logs" / "traces" / "2026-09-05.jsonl", [trace])
        _write_jsonl(root / "logs" / "pre_planner_recognition.jsonl", [
            {"recorded_at": _iso(T0 + timedelta(seconds=1)), "percept_trace_id": "update:259480405", "percept_text_sha256": h,
             "candidate_count": 10, "coverage": "complete", "recognizer": "c1b",
             "nominations": [{"artifact_id": "5f0c", "rank": 1, "score": 0.71}], "selection_refused": None},
            {"recorded_at": _iso(T0 - timedelta(days=2)), "percept_trace_id": "update:1", "percept_text_sha256": h,
             "candidate_count": 1, "coverage": "complete", "recognizer": "c1b", "nominations": [], "selection_refused": None},
        ])
        _write_jsonl(root / "logs" / "candidate_delivery.jsonl", [
            {"stage": "pre_planner_delivery", "outcome": "unresolved_candidate", "revision_standing": "unknown",
             "nominated_artifact_id": "5f0c", "percept_trace_id": "update:259480405", "percept_text_sha256": h},
            {"stage": "pre_planner_delivery", "outcome": "delivered", "still_current": "unknown",
             "nominated_artifact_id": "9999", "percept_trace_id": "update:7", "percept_text_sha256": "0" * 64},
        ])

    def test_sections_are_trace_backed_and_content_free(self):
        from core.cockpit.turn import build_turn

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._root_with_trace(root, _trace("t1"))
            turn = build_turn(paths=_paths(root), trace_id="t1", tz=TZ)

        self.assertTrue(turn["found"])
        self.assertEqual(turn["kind"], "cockpit_v3_turn")
        self.assertEqual(turn["at_local"], "2026-09-05T11:36:07-05:00")

        material = turn["material"]
        self.assertEqual(material["memory_ids_count"], 179)
        self.assertEqual(material["prompt_delivery"][0]["selected_count"], 12)
        self.assertEqual(material["prompt_delivery"][0]["delivered_count"], 11)
        self.assertEqual(material["prompt_delivery"][0]["undelivered_reasons"], {"budget_exhausted": 1})
        self.assertEqual(material["evidence_ancestry"]["outcome_class"], "grounded_in_recall")
        self.assertEqual(len(material["recognition"]), 1, "same-text row from two days earlier is outside the join window")
        self.assertEqual(material["recognition"][0]["nominations_count"], 1)
        self.assertEqual(material["delivery"][0]["outcome"], "unresolved_candidate")
        self.assertEqual(material["delivery"][0]["revision_standing"], "unknown")
        self.assertEqual(len(material["delivery"]), 1, "only this trace's rows")
        self.assertEqual(material["join_basis"], "percept_text_sha256 == sha256(trace.user_text), recognition within 15 min after the turn")
        # A hash + time-window join is a derivation, never a witnessed identity.
        self.assertEqual(material["join_state"], "joined")
        self.assertEqual(material["join_standing"], "derived")
        self.assertTrue(all(r["standing"] == "derived" for r in material["recognition"]))
        self.assertTrue(all(r["standing"] == "derived" for r in material["delivery"]))
        self.assertEqual(material["standing"], "witnessed")

        body = turn["body"]
        self.assertEqual(body["runtime_continuity"]["standing"], "witnessed")
        self.assertEqual(body["temporal_proprioception"]["standing"], "witnessed")
        self.assertEqual(body["body_packet"]["standing"], "unknown")
        self.assertNotIn("local_human", json.dumps(body))

        self.assertEqual(turn["tools"]["count"], 0)
        self.assertEqual(turn["tools"]["note"], "empty list recorded: a synthesis-only turn")

        written = turn["written"]
        self.assertEqual(written["hashes"]["final_text_hash"], "9f3a")
        self.assertTrue(written["hashes_agree"])
        self.assertEqual(written["stored_text_hash_status"], "deprecated")
        self.assertEqual(written["formation_outcome"], "nominated_none")
        self.assertFalse(written["audit_changed_output"])

        ledger = turn["ledger"]
        self.assertTrue(any("changed_output" in r for r in ledger["recorded"]))
        self.assertTrue(any("still_current" in u for u in ledger["unknown"]))
        dump = json.dumps(turn).lower()
        self.assertNotIn("secret-memory-body", dump)
        self.assertNotIn("proven", dump)
        self.assertNotIn("proof", dump)

    def test_multiple_percepts_in_window_is_ambiguous_not_nearest(self):
        from core.cockpit.turn import build_turn
        import hashlib

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            trace = _trace("t9")
            h = hashlib.sha256(trace["user_text"].encode("utf-8")).hexdigest()
            _write_jsonl(root / "logs" / "traces" / "2026-09-05.jsonl", [trace])
            _write_jsonl(root / "logs" / "pre_planner_recognition.jsonl", [
                {"recorded_at": _iso(T0 + timedelta(seconds=1)), "percept_trace_id": "update:1", "percept_text_sha256": h,
                 "candidate_count": 2, "coverage": "complete", "recognizer": "c1b", "nominations": [], "selection_refused": None},
                {"recorded_at": _iso(T0 + timedelta(minutes=3)), "percept_trace_id": "update:2", "percept_text_sha256": h,
                 "candidate_count": 2, "coverage": "complete", "recognizer": "c1b", "nominations": [], "selection_refused": None},
            ])
            _write_jsonl(root / "logs" / "candidate_delivery.jsonl", [
                {"stage": "pre_planner_delivery", "outcome": "delivered", "nominated_artifact_id": "a", "percept_trace_id": "update:1", "percept_text_sha256": h},
            ])
            turn = build_turn(paths=_paths(root), trace_id="t9", tz=TZ)

        m = turn["material"]
        self.assertEqual(m["join_state"], "ambiguous")
        self.assertEqual(m["join_standing"], "unknown")
        self.assertEqual(m["recognition"], [])
        self.assertEqual(m["delivery"], [])
        self.assertEqual(m["join_candidates"], {"recognition_rows": 2, "distinct_percepts": 2})
        self.assertTrue(any("ambiguous" in u for u in turn["ledger"]["unknown"]))

    def test_hash_disagreement_is_reported_with_the_intervention_not_as_defect(self):
        from core.cockpit.turn import build_turn

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._root_with_trace(root, _trace(
                "t2", terminal="replied", sent="aaaa", final="bbbb", history="bbbb",
                support_gate={"kind": "support_gate", "reason": "unsupported_claim_composited"},
            ))
            turn = build_turn(paths=_paths(root), trace_id="t2", tz=TZ)

        written = turn["written"]
        self.assertFalse(written["hashes_agree"])
        self.assertEqual(written["support_gate_intervention"]["reason"], "unsupported_claim_composited")
        self.assertIn("legitimately differ", written["hashes_note"])
        self.assertNotIn("defect", json.dumps(turn).lower())

    def test_s4_intercept_and_tools_with_exec_state(self):
        from core.cockpit.turn import build_turn

        tools = [{
            "name": "run_shell", "args_summary": "ls -la /tmp", "status": "denied", "elapsed_ms": 3,
            "output_summary": "SECRET-TOOL-OUTPUT", "error_summary": "",
            "exec_state": {"authority_decision": "card_created", "execution_started": False,
                           "execution_completed": False, "result_status": "pending", "failure_phase": None},
        }]
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._root_with_trace(root, _trace("t3", terminal="s4_intercept", tools=tools))
            turn = build_turn(paths=_paths(root), trace_id="t3", tz=TZ)

        self.assertEqual(turn["terminal_state"], "s4_intercept")
        self.assertEqual(turn["terminal_summary"], "reply held by the clinical boundary (s4_intercept)")
        self.assertEqual(turn["tools"]["count"], 1)
        call = turn["tools"]["calls"][0]
        self.assertEqual(call["name"], "run_shell")
        self.assertEqual(call["exec_state"]["authority_decision"], "card_created")
        self.assertEqual(call["output_chars"], len("SECRET-TOOL-OUTPUT"))
        self.assertNotIn("SECRET-TOOL-OUTPUT", json.dumps(turn))

    def test_unknown_trace_is_not_found_without_error(self):
        from core.cockpit.turn import build_turn

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._root_with_trace(root, _trace("t1"))
            turn = build_turn(paths=_paths(root), trace_id="nope", tz=TZ)

        self.assertFalse(turn["found"])
        self.assertEqual(turn["trace_id"], "nope")
        self.assertEqual(turn["sources"]["traces"]["status"], "ok")

    def test_absent_trace_dir_reports_absent(self):
        from core.cockpit.turn import build_turn, list_turns

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            turn = build_turn(paths=_paths(root), trace_id="x", tz=TZ)
            turns = list_turns(paths=_paths(root), tz=TZ)
            self.assertFalse(any(root.iterdir()))

        self.assertFalse(turn["found"])
        self.assertEqual(turn["sources"]["traces"]["status"], "absent")
        self.assertEqual(turns["turns"], [])


class RouteTests(unittest.TestCase):
    def _client(self):
        os.environ.setdefault("MAEZ_IPHONE_INGEST_TOKEN", "dummy-test")
        os.environ.setdefault("MAEZ_SECRETS_DISABLE_NEW_LOADER", "1")
        import skills.web_interface as wi

        wi.app.config["TESTING"] = True
        return wi, wi.app.test_client()

    def test_turn_routes_absent_without_v3_flag(self):
        wi, client = self._client()
        with mock.patch.dict(os.environ, {"MAEZ_COCKPIT_V3": ""}, clear=False), \
            mock.patch.object(wi, "_owner_private_auth_ok", return_value=True):
            a = client.get("/api/v3/cockpit/turns")
            b = client.get("/api/v3/cockpit/turn/abc")
        self.assertEqual((a.status_code, b.status_code), (404, 404))
        a.close(); b.close()

    def test_turn_routes_serve_read_models_and_404_unknown_trace(self):
        wi, client = self._client()
        import core.cockpit.turn as turn_mod

        with mock.patch.dict(os.environ, {"MAEZ_COCKPIT_V3": "1"}, clear=False), \
            mock.patch.object(wi, "_owner_private_auth_ok", return_value=True), \
            mock.patch.object(turn_mod, "list_turns", return_value={"kind": "cockpit_v3_turns", "turns": []}) as lt, \
            mock.patch.object(turn_mod, "build_turn", side_effect=lambda **kw: {"kind": "cockpit_v3_turn", "found": kw["trace_id"] == "known", "trace_id": kw["trace_id"]}):
            turns = client.get("/api/v3/cockpit/turns?limit=5")
            known = client.get("/api/v3/cockpit/turn/known")
            unknown = client.get("/api/v3/cockpit/turn/missing")

        self.assertEqual(turns.status_code, 200)
        self.assertEqual(lt.call_args.kwargs.get("limit"), 5)
        self.assertEqual(known.status_code, 200)
        self.assertEqual(unknown.status_code, 404)
        self.assertFalse(unknown.get_json()["found"])
        turns.close(); known.close(); unknown.close()


if __name__ == "__main__":
    unittest.main()
