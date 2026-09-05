# Copyright (C) 2026 Rohit Ananthan
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Slice 2 — the Life read model: "what happened?" from existing receipts.

Read-only composition of append-only sources into typed, time-ordered
events, each carrying a standing mark (witnessed / derived / unknown) and a
content-free record. Every test builds its own temp tree; nothing here reads
the live logs.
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
T0 = datetime(2026, 9, 5, 16, 36, 7, tzinfo=timezone.utc)  # 11:36:07 Chicago


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


def _write_jsonl(path: Path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row) + "\n")


def _paths(root: Path):
    from core.cockpit.life import CockpitLifePaths

    return CockpitLifePaths(logs_dir=root / "logs", memory_dir=root / "memory")


def _trace(trace_id="3a9e000000000000aaaa0000", *, at=T0, surface="telegram_surface",
           terminal="replied", latency=2104, user_text="hello maez", tools=None,
           changed=False, formation=None, error=""):
    return {
        "trace_id": trace_id,
        "created_at": _iso(at),
        "surface": surface,
        "user_text": user_text,
        "terminal_state": terminal,
        "latency_ms": latency,
        "tool_calls": tools or [],
        "audit": {"ran": True, "changed_output": changed, "flags": [], "error": ""},
        "formation_receipt": formation or {},
        "final_text_hash": "9f3a9f3a9f3a9f3a",
        "sent_text_hash": "9f3a9f3a9f3a9f3a",
        "history_stored_text_hash": "9f3a9f3a9f3a9f3a",
        "delivered_text_origin": "model_output",
        "error": error,
        "final_text_excerpt": "hey. all quiet here.",
    }


class EmptyTreeTests(unittest.TestCase):
    def test_empty_tree_reports_absent_sources_and_creates_nothing(self):
        from core.cockpit.life import build_life

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            life = build_life(paths=_paths(root), now=T0, hours=24, tz=TZ)
            self.assertFalse(any(root.iterdir()), "read model must not create files")

        self.assertEqual(life["kind"], "cockpit_v3_life")
        self.assertEqual(life["events"], [])
        self.assertTrue(life["sources"])
        for name, src in life["sources"].items():
            self.assertEqual(src["status"], "absent", name)
        self.assertNotIn("notable", json.dumps(life).lower())


class TraceEventsTests(unittest.TestCase):
    def test_owner_turn_yields_you_and_reply_events_in_local_time(self):
        from core.cockpit.life import build_life

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_jsonl(root / "logs" / "traces" / "2026-09-05.jsonl", [_trace()])
            life = build_life(paths=_paths(root), now=T0 + timedelta(minutes=5), hours=24, tz=TZ)

        kinds = [(e["kind"], e["at_local"]) for e in life["events"]]
        self.assertIn(("you", "2026-09-05T11:36:07-05:00"), kinds)
        reply = next(e for e in life["events"] if e["kind"] == "reply")
        self.assertEqual(reply["standing"], "witnessed")
        self.assertEqual(reply["summary"], "reply generated")
        self.assertIn("telegram", reply["detail"])
        self.assertIn("2.1 s", reply["detail"])
        self.assertIn("audit unchanged", reply["detail"])
        self.assertEqual(reply["source"], "logs/traces/2026-09-05.jsonl")
        self.assertEqual(reply["record_ref"]["trace_id"], "3a9e000000000000aaaa0000")
        self.assertEqual(life["sources"]["traces"]["status"], "ok")

    def test_terminal_states_are_named_not_flattened(self):
        from core.cockpit.life import build_life

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_jsonl(root / "logs" / "traces" / "2026-09-05.jsonl", [
                _trace("t1", at=T0, terminal="timed_out", error="brain call exceeded 60 s"),
                _trace("t2", at=T0 + timedelta(minutes=1), terminal="s4_intercept"),
                _trace("t3", at=T0 + timedelta(minutes=2), terminal="denied"),
                _trace("t4", at=T0 + timedelta(minutes=3), terminal="some_future_state"),
            ])
            life = build_life(paths=_paths(root), now=T0 + timedelta(hours=1), hours=24, tz=TZ)

        by_id = {e["record_ref"].get("trace_id"): e for e in life["events"] if e["kind"] != "you"}
        self.assertEqual(by_id["t1"]["kind"], "error")
        self.assertEqual(by_id["t1"]["summary"], "reply timed out")
        self.assertEqual(by_id["t2"]["summary"], "reply held by the clinical boundary (s4_intercept)")
        self.assertEqual(by_id["t3"]["summary"], "reply denied")
        self.assertEqual(by_id["t4"]["summary"], "reply ended: some_future_state")
        self.assertEqual(by_id["t4"]["standing"], "witnessed")


class FormationRecognitionDeliveryTests(unittest.TestCase):
    def test_formation_outcomes_render_verbatim_and_join_untimed_rows_to_traces(self):
        from core.cockpit.life import build_life

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_jsonl(root / "logs" / "traces" / "2026-09-05.jsonl", [_trace("t1")])
            _write_jsonl(root / "logs" / "interpretation_candidates.jsonl", [
                {"armed_at": _iso(T0 - timedelta(hours=2)), "record": "formation_epoch"},
                {"outcome": "nominated_none", "nominated_at": _iso(T0 + timedelta(seconds=20)),
                 "source_artifact_id": "t1", "source_sha256": "ab", "candidate_id": None, "detail": None},
                {"outcome": "ineligible_source", "source_artifact_id": "t1", "source_sha256": "ab",
                 "detail": "audit_rewrote_output"},
                {"outcome": "candidate_created", "nominated_at": _iso(T0 + timedelta(seconds=30)),
                 "source_artifact_id": "t1", "source_sha256": "ab", "candidate_id": "c1",
                 "candidate": {"candidate_id": "c1", "text": "SECRET-INTERPRETATION", "content_digest": "dd"}},
            ])
            life = build_life(paths=_paths(root), now=T0 + timedelta(hours=1), hours=24, tz=TZ)

        formation = [e for e in life["events"] if e["kind"] == "formation"]
        summaries = sorted(e["summary"] for e in formation)
        self.assertEqual(summaries, sorted([
            "Formation epoch stamped",
            "Formation returned NONE",
            "Formation: source ineligible (audit_rewrote_output)",
            "Formation: candidate formed",
        ]))
        ineligible = next(e for e in formation if "ineligible" in e["summary"])
        self.assertEqual(ineligible["at"], _iso(T0), "untimed row joins its trace's time")
        self.assertEqual(ineligible["time_basis"], "joined:traces.created_at")
        self.assertEqual(ineligible["standing"], "derived", "a borrowed time is a derivation")
        timed = next(e for e in formation if e["summary"] == "Formation returned NONE")
        self.assertEqual(timed["standing"], "witnessed")
        self.assertNotIn("SECRET-INTERPRETATION", json.dumps(life))

    def test_recognition_and_delivery_state_outcomes_verbatim_without_causal_story(self):
        from core.cockpit.life import build_life

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_jsonl(root / "logs" / "traces" / "2026-09-05.jsonl", [_trace("t1")])
            _write_jsonl(root / "logs" / "pre_planner_recognition.jsonl", [
                {"recorded_at": _iso(T0 + timedelta(seconds=2)), "percept_trace_id": "t1",
                 "candidate_count": 10, "coverage": "complete", "recognizer": "c1b",
                 "nominations": [{"artifact_id": "5f0c", "rank": 1, "score": 0.71, "has_revision_ancestry": False}],
                 "selection_refused": None},
            ])
            _write_jsonl(root / "logs" / "candidate_delivery.jsonl", [
                {"stage": "pre_planner_delivery", "outcome": "unresolved_candidate", "revision_standing": "unknown",
                 "nominated_artifact_id": "5f0c", "percept_trace_id": "t1", "recognizer": "c1b",
                 "population_coverage": "complete", "may_be_causal_root": False,
                 "is_independently_grounded_evidence": False},
            ])
            life = build_life(paths=_paths(root), now=T0 + timedelta(hours=1), hours=24, tz=TZ)

        recog = next(e for e in life["events"] if e["kind"] == "recognition")
        self.assertEqual(recog["summary"], "candidate recognized (1 nomination of 10)")
        deliv = next(e for e in life["events"] if e["kind"] == "delivery")
        self.assertEqual(deliv["summary"], "Delivery: unresolved_candidate · revision_standing: unknown")
        self.assertEqual(deliv["time_basis"], "joined:traces.created_at")
        dump = json.dumps(life).lower()
        for causal in ("fails closed", "because", "could not be established", "so delivery"):
            self.assertNotIn(causal, dump)


class CycleAndSpeechTests(unittest.TestCase):
    def test_reasoning_pass_and_skipped_heartbeat_are_distinct_cycle_events(self):
        from core.cockpit.life import build_life

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_jsonl(root / "logs" / "inference_passes.jsonl", [
                {"pass_id": "ip_1", "producer_id": "daemon.cycle_reasoning", "purpose": "daemon_cycle_generation",
                 "started_at_wall": _iso(T0), "model_served": "qwen38-27b", "model_requested": "qwen36-27b",
                 "schema_version": "inference_pass.v1", "raw_output_sha256": "aa"},
                {"pass_id": "ip_2", "producer_id": "brain_loop.tool_planner", "purpose": "owner_reply",
                 "started_at_wall": _iso(T0), "model_served": "qwen38-27b"},
            ])
            (root / "logs").mkdir(exist_ok=True)
            (root / "logs" / "maez.log").write_text(
                "2026-09-05 11:49:39 [INFO] Cycle 42: HEARTBEAT_OK — doorman skipped (skip_nothing_salient)\n"
                "2026-09-05 11:50:09 [INFO] something else entirely\n",
                encoding="utf-8",
            )
            life = build_life(paths=_paths(root), now=T0 + timedelta(hours=1), hours=24, tz=TZ)

        cycles = [e for e in life["events"] if e["kind"] == "cycle"]
        self.assertEqual(len(cycles), 2, cycles)
        pass_ev = next(e for e in cycles if e["record_ref"].get("pass_id") == "ip_1")
        self.assertEqual(pass_ev["summary"], "autonomous cycle: reasoning pass ran")
        self.assertIn("server-reported qwen38-27b", pass_ev["detail"])
        self.assertIn("requested qwen36-27b", pass_ev["detail"])
        hb = next(e for e in cycles if e["record_ref"].get("cycle") == 42)
        self.assertEqual(hb["summary"], "autonomous cycle: no reasoning pass ran")
        self.assertIn("skip_nothing_salient", hb["detail"])
        self.assertEqual(hb["at"], "2026-09-05T16:49:39+00:00", "log lines are owner-local")
        self.assertEqual(hb["time_basis"], "log_line_local")

    def test_proactive_decisions_and_runtime_boundaries(self):
        from core.cockpit.life import build_life

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_jsonl(root / "logs" / "proactive_speech_transitions.jsonl", [
                {"cycle": 40, "decision": "nothing", "delivery_state": "not_needed", "delivery_reason": "decision_nothing",
                 "clock_fact": {"observed_at_utc": _iso(T0)}, "draft_text": "SECRET-DRAFT", "final_text": ""},
                {"cycle": 41, "decision": "speak", "delivery_state": "delivered", "delivery_reason": "sent",
                 "clock_fact": {"observed_at_utc": _iso(T0 + timedelta(minutes=1))}, "draft_text": "x", "final_text": "SECRET-FINAL"},
            ])
            _write_jsonl(root / "memory" / "runtime_boundaries.jsonl", [
                {"event": "clean_shutdown", "at": _iso(T0 - timedelta(hours=3)), "instance_id": "7b02", "schema_version": "runtime_boundary.v1"},
                {"event": "instance_start", "started_at": _iso(T0 - timedelta(hours=3) + timedelta(seconds=41)),
                 "instance_id": "9c1d", "previous_instance_id": "7b02", "continuity_break": True,
                 "shutdown_time_known": True, "offline_seconds_exact": 41, "offline_seconds_upper_bound": None,
                 "classification": "break_shutdown_known", "schema_version": "runtime_boundary.v1"},
            ])
            life = build_life(paths=_paths(root), now=T0 + timedelta(hours=1), hours=24, tz=TZ)

        summaries = {e["summary"] for e in life["events"]}
        self.assertIn("decided not to speak", summaries)
        self.assertIn("spoke proactively", summaries)
        self.assertIn("Maez stopped (clean shutdown)", summaries)
        start = next(e for e in life["events"] if e["summary"] == "Maez started")
        self.assertIn("offline 41 s (exact)", start["detail"])
        self.assertEqual(start["kind"], "body")
        dump = json.dumps(life)
        self.assertNotIn("SECRET-DRAFT", dump)
        self.assertNotIn("SECRET-FINAL", dump)


class HeartbeatCollapseTests(unittest.TestCase):
    def test_consecutive_heartbeats_collapse_into_one_witnessed_run(self):
        from core.cockpit.life import build_life

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_jsonl(root / "logs" / "traces" / "2026-09-05.jsonl", [
                _trace("t1", at=T0 - timedelta(minutes=10)),
                _trace("t2", at=T0 + timedelta(minutes=10)),
                _trace("t3", at=T0 + timedelta(minutes=40)),
            ])
            (root / "logs").mkdir(exist_ok=True)
            lines = []
            for i in range(5):  # a run of five between t1 and t2
                t = (T0 - timedelta(minutes=8) + timedelta(seconds=30 * i)).astimezone(TZ)
                lines.append(f"{t.strftime('%Y-%m-%d %H:%M:%S')} [INFO] Cycle {10 + i}: HEARTBEAT_OK — doorman skipped (skip_nothing_salient)")
            lone = (T0 + timedelta(minutes=20)).astimezone(TZ)  # a single one between t2 and t3
            lines.append(f"{lone.strftime('%Y-%m-%d %H:%M:%S')} [INFO] Cycle 20: HEARTBEAT_OK — silent cycle")
            (root / "logs" / "maez.log").write_text("\n".join(lines) + "\n", encoding="utf-8")
            life = build_life(paths=_paths(root), now=T0 + timedelta(hours=1), hours=24, tz=TZ)

        cycles = [e for e in life["events"] if e["kind"] == "cycle"]
        self.assertEqual(len(cycles), 2, [c["summary"] for c in cycles])
        run = next(c for c in cycles if c["record"].get("count"))
        self.assertEqual(run["summary"], "autonomous cycles: no reasoning pass ran ×5")
        self.assertEqual(run["standing"], "witnessed")
        self.assertEqual(run["record"]["first_cycle"], 10)
        self.assertEqual(run["record"]["last_cycle"], 14)
        self.assertEqual(run["record"]["verdicts"], {"doorman skipped (skip_nothing_salient)": 5})
        single = next(c for c in cycles if not c["record"].get("count"))
        self.assertEqual(single["summary"], "autonomous cycle: no reasoning pass ran")


class DeliveryJoinTests(unittest.TestCase):
    def test_delivery_joins_recognition_time_when_percept_id_is_not_a_trace_id(self):
        from core.cockpit.life import build_life

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_jsonl(root / "logs" / "pre_planner_recognition.jsonl", [
                {"recorded_at": _iso(T0), "percept_trace_id": "abcd1234abcd1234", "candidate_count": 3, "coverage": "complete",
                 "recognizer": "c1b", "nominations": [{"artifact_id": "x", "rank": 1, "score": 0.5}], "selection_refused": None},
            ])
            _write_jsonl(root / "logs" / "candidate_delivery.jsonl", [
                {"stage": "pre_planner_delivery", "outcome": "delivered", "still_current": "unknown",
                 "nominated_artifact_id": "x", "percept_trace_id": "abcd1234abcd1234"},
            ])
            life = build_life(paths=_paths(root), now=T0 + timedelta(minutes=5), hours=24, tz=TZ)

        deliv = next(e for e in life["events"] if e["kind"] == "delivery")
        self.assertEqual(deliv["at"], _iso(T0))
        self.assertEqual(deliv["time_basis"], "joined:pre_planner_recognition.recorded_at")
        self.assertEqual(deliv["standing"], "derived", "a borrowed time is a derivation")
        self.assertEqual(life["untimed_rows"], {})

    def test_percept_with_two_recognition_times_is_ambiguous_and_not_placed(self):
        from core.cockpit.life import build_life

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_jsonl(root / "logs" / "pre_planner_recognition.jsonl", [
                {"recorded_at": _iso(T0), "percept_trace_id": "update:5", "candidate_count": 3, "coverage": "complete",
                 "recognizer": "c1b", "nominations": [], "selection_refused": None},
                {"recorded_at": _iso(T0 + timedelta(minutes=9)), "percept_trace_id": "update:5", "candidate_count": 3, "coverage": "complete",
                 "recognizer": "c1b", "nominations": [], "selection_refused": None},
            ])
            _write_jsonl(root / "logs" / "candidate_delivery.jsonl", [
                {"stage": "pre_planner_delivery", "outcome": "delivered", "nominated_artifact_id": "x", "percept_trace_id": "update:5"},
            ])
            life = build_life(paths=_paths(root), now=T0 + timedelta(minutes=20), hours=24, tz=TZ)

        self.assertFalse([e for e in life["events"] if e["kind"] == "delivery"])
        self.assertEqual(life["ambiguous_rows"], {"logs/candidate_delivery.jsonl": 1})
        self.assertEqual(life["untimed_rows"], {})


class DerivedQuietTests(unittest.TestCase):
    def test_gap_with_heartbeats_yields_content_neutral_derived_row(self):
        from core.cockpit.life import build_life

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_jsonl(root / "logs" / "traces" / "2026-09-05.jsonl", [
                _trace("t1", at=T0 - timedelta(hours=2)),
                _trace("t2", at=T0),
            ])
            (root / "logs").mkdir(exist_ok=True)
            lines = []
            for i in range(4):
                t = (T0 - timedelta(hours=2) + timedelta(minutes=30 * (i + 1))).astimezone(TZ)
                lines.append(f"{t.strftime('%Y-%m-%d %H:%M:%S')} [INFO] Cycle {i}: HEARTBEAT_OK — silent cycle")
            (root / "logs" / "maez.log").write_text("\n".join(lines) + "\n", encoding="utf-8")
            life = build_life(paths=_paths(root), now=T0 + timedelta(minutes=1), hours=24, tz=TZ, quiet_after_minutes=30)

        derived = [e for e in life["events"] if e["standing"] == "derived"]
        self.assertEqual(len(derived), 1, derived)
        row = derived[0]
        self.assertEqual(row["summary"], "no events recorded in the checked sources")
        self.assertEqual(row["kind"], "derived")
        self.assertIn("traces", row["record"]["sources_checked"])
        self.assertEqual(row["record"]["heartbeats_witnessed"], 4)
        self.assertIn("absence of receipts is not absence of attempts", row["record"]["rule"])
        self.assertNotIn("notable", json.dumps(life).lower())

    def test_gap_without_heartbeats_is_not_a_derived_row(self):
        from core.cockpit.life import build_life

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_jsonl(root / "logs" / "traces" / "2026-09-05.jsonl", [
                _trace("t1", at=T0 - timedelta(hours=2)),
                _trace("t2", at=T0),
            ])
            life = build_life(paths=_paths(root), now=T0 + timedelta(minutes=1), hours=24, tz=TZ)

        self.assertFalse([e for e in life["events"] if e["standing"] == "derived"])
        self.assertEqual(life["sources"]["maez_log"]["status"], "absent")


class SummaryTests(unittest.TestCase):
    def test_since_summary_counts_by_kind_and_names_unknown_sources(self):
        from core.cockpit.life import build_life, summarize_since

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_jsonl(root / "logs" / "traces" / "2026-09-05.jsonl", [
                _trace("t1", at=T0 - timedelta(hours=5)),
                _trace("t2", at=T0),
            ])
            life = build_life(paths=_paths(root), now=T0 + timedelta(minutes=1), hours=24, tz=TZ)
            summary = summarize_since(life, since=T0 - timedelta(minutes=10))

        self.assertEqual(summary["counts"]["you"], 1)
        self.assertEqual(summary["counts"]["reply"], 1)
        self.assertEqual(summary["counts"].get("error", 0), 0)
        self.assertIn("subscribed_body", summary["sources_unknown"])
        self.assertEqual(summary["since"], _iso(T0 - timedelta(minutes=10)))


class RouteTests(unittest.TestCase):
    def _client(self):
        os.environ.setdefault("MAEZ_IPHONE_INGEST_TOKEN", "dummy-test")
        os.environ.setdefault("MAEZ_SECRETS_DISABLE_NEW_LOADER", "1")
        import skills.web_interface as wi

        wi.app.config["TESTING"] = True
        return wi, wi.app.test_client()

    def test_life_route_is_absent_without_v3_flag(self):
        wi, client = self._client()
        with mock.patch.dict(os.environ, {"MAEZ_COCKPIT_V3": ""}, clear=False), \
            mock.patch.object(wi, "_owner_private_auth_ok", return_value=True):
            response = client.get("/api/v3/cockpit/life")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.get_json()["reason"], "cockpit_v3_off")
        response.close()

    def test_life_route_requires_owner_and_serves_read_model(self):
        wi, client = self._client()
        import core.cockpit.life as life_mod

        with mock.patch.dict(os.environ, {"MAEZ_COCKPIT_V3": "1"}, clear=False), \
            mock.patch.object(wi, "_owner_private_auth_ok", return_value=False):
            denied = client.get("/api/v3/cockpit/life")
        self.assertEqual(denied.status_code, 401)
        denied.close()

        with mock.patch.dict(os.environ, {"MAEZ_COCKPIT_V3": "1"}, clear=False), \
            mock.patch.object(wi, "_owner_private_auth_ok", return_value=True), \
            mock.patch.object(life_mod, "build_life", return_value={"kind": "cockpit_v3_life", "events": []}) as bl:
            ok = client.get("/api/v3/cockpit/life?hours=6")
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.get_json()["kind"], "cockpit_v3_life")
        self.assertEqual(bl.call_args.kwargs.get("hours"), 6)
        ok.close()


if __name__ == "__main__":
    unittest.main()
