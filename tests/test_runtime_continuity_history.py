# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Continuity across the interval, not just the last boundary.

THE DEFECT (proven live, 2026-09-02, trace 5a275e7a8b37)

    Owner left 10:44, returned 14:05. Between them a 3h17m absence, then
    a runtime instance that lived 33 SECONDS, then the current one. The
    organ kept exactly ONE predecessor, so the 33-second instance took
    the slot and the block said "offline interval: at most ~1m". Maez
    read it faithfully: "the gap was short — under a minute".

    Fixed-size cognition does not require fixed-size history.
    Recency answers "what happened last?"; continuity answers "what
    happened across the interval I am trying to understand?"

Checks R1-R9. R10 is live and cannot be asserted here.
"""
from __future__ import annotations

import ast
import json
import tempfile
import unittest
from pathlib import Path

from core.body import runtime_presence as rp

# The observed timeline, frozen at b1bacb4. A REPLAY FIXTURE — the real
# history log starts empty and is never backfilled.
ANCHOR = "2026-09-02T15:44:36+00:00"          # owner's message, 10:44:36 CDT
WINDOWS_GAP_S = 11839.0                        # 049e67d868e8 -> 4ea182cb9d6a
SHORT_GAP_S = 119.867403                       # 4ea182cb9d6a -> c4b2c34ab8e5


def _fixture(tmp: Path) -> Path:
    path = tmp / "runtime_boundaries.jsonl"
    rows = [
        {"event": "instance_start", "instance_id": "049e67d868e8",
         "started_at": "2026-09-02T15:40:34+00:00", "continuity_break": True,
         "offline_seconds_exact": None, "offline_seconds_upper_bound": 96.0},
        {"event": "instance_start", "instance_id": "4ea182cb9d6a",
         "started_at": "2026-09-02T19:01:58+00:00", "continuity_break": True,
         "offline_seconds_exact": None,
         "offline_seconds_upper_bound": WINDOWS_GAP_S},
        {"event": "instance_start", "instance_id": "c4b2c34ab8e5",
         "started_at": "2026-09-02T19:04:30.972743+00:00", "continuity_break": True,
         "offline_seconds_exact": None,
         "offline_seconds_upper_bound": SHORT_GAP_S},
    ]
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    return path


class HistoryStoreTests(unittest.TestCase):
    def test_r1_r2_every_instance_appends_and_nothing_is_lost(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "runtime_presence.json"
            for _ in range(5):
                rp.begin_instance(state_path=state)
            rows = rp.read_boundaries(history_path=Path(tmp) / "runtime_boundaries.jsonl")
            starts = [r for r in rows if r["event"] == "instance_start"]
            self.assertEqual(
                len(starts), 5,
                "five instances must leave five records — including short ones",
            )
            ids = [r["instance_id"] for r in starts]
            self.assertEqual(len(set(ids)), 5, "each instance keeps its identity")

    def test_a_clean_shutdown_is_recorded_too(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "runtime_presence.json"
            rp.begin_instance(state_path=state)
            rp.mark_clean_shutdown(state_path=state)
            rows = rp.read_boundaries(history_path=Path(tmp) / "runtime_boundaries.jsonl")
            self.assertEqual([r["event"] for r in rows],
                             ["instance_start", "clean_shutdown"])

    def test_r1_the_organ_never_rewrites_the_history(self):
        """Structural: append mode only, nowhere a truncating write."""
        src = Path("core/body/runtime_presence.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        modes = []
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "open"):
                for arg in list(node.args) + [k.value for k in node.keywords]:
                    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                        modes.append(arg.value)
        self.assertIn("a", modes, "history must be opened in append mode")
        self.assertNotIn("w", modes, "the organ must never truncate its history")


class OwnerGapSummaryTests(unittest.TestCase):
    def test_r6_frozen_replay_of_the_incident(self):
        with tempfile.TemporaryDirectory() as tmp:
            history = _fixture(Path(tmp))
            s = rp.summarize_since(ANCHOR, history_path=history)
        self.assertTrue(s.anchor_available)
        self.assertEqual(s.instances_started, 2)
        self.assertEqual(s.continuity_breaks, 2)
        self.assertEqual(s.longest_break_seconds, WINDOWS_GAP_S)
        self.assertEqual(s.most_recent_break_seconds, SHORT_GAP_S)
        self.assertEqual(s.coverage, "bounded")
        rendered = "\n".join(rp._describe_owner_gap(s))
        self.assertIn("continuity breaks: 2", rendered)
        self.assertIn("3h 18m", rendered)   # ceil of 197.32m; never rounds down
        self.assertIn("continuous presence across that interval: no", rendered)
        self.assertNotIn("at most ~1m\n", rendered)

    def test_r5_uncertainty_is_not_collapsed(self):
        with tempfile.TemporaryDirectory() as tmp:
            history = _fixture(Path(tmp))
            s = rp.summarize_since(ANCHOR, history_path=history)
        self.assertEqual(
            s.known_offline_lower_bound, 0.0,
            "a break with an unknown stop time proves no minimum offline time",
        )
        self.assertAlmostEqual(
            s.possible_offline_upper_bound, WINDOWS_GAP_S + SHORT_GAP_S, places=3
        )
        self.assertEqual(s.breaks_with_unknown_start, 2)
        self.assertFalse(s.longest_break_exact)

    def test_an_exact_shutdown_produces_an_exact_total(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "runtime_boundaries.jsonl"
            p.write_text("\n".join(json.dumps(r) for r in [
                {"event": "instance_start", "instance_id": "a",
                 "started_at": "2026-09-02T10:00:00+00:00", "continuity_break": False},
                {"event": "instance_start", "instance_id": "b",
                 "started_at": "2026-09-02T12:00:00+00:00", "continuity_break": True,
                 "offline_seconds_exact": 600.0, "offline_seconds_upper_bound": None},
            ]) + "\n", encoding="utf-8")
            s = rp.summarize_since("2026-09-02T11:00:00+00:00", history_path=p)
        self.assertEqual(s.coverage, "exact")
        self.assertEqual(s.known_offline_lower_bound, 600.0)
        self.assertEqual(s.possible_offline_upper_bound, 600.0)
        self.assertTrue(s.longest_break_exact)
        self.assertEqual(s.breaks_with_unknown_start, 0)

    def test_r4_the_block_is_the_same_size_for_one_break_or_fifty(self):
        def lines_for(n):
            with tempfile.TemporaryDirectory() as tmp:
                p = Path(tmp) / "runtime_boundaries.jsonl"
                rows = [{"event": "instance_start", "instance_id": "seed",
                         "started_at": "2026-09-02T09:00:00+00:00",
                         "continuity_break": False}]
                for i in range(n):
                    rows.append({
                        "event": "instance_start", "instance_id": f"i{i}",
                        "started_at": f"2026-09-02T12:{i:02d}:00+00:00",
                        "continuity_break": True, "offline_seconds_exact": None,
                        "offline_seconds_upper_bound": 30.0 + i,
                    })
                p.write_text("\n".join(json.dumps(r) for r in rows) + "\n",
                             encoding="utf-8")
                s = rp.summarize_since("2026-09-02T10:00:00+00:00", history_path=p)
                return len(rp._describe_owner_gap(s)), s
        one, s1 = lines_for(1)
        fifty, s50 = lines_for(50)
        self.assertEqual(one, fifty, "the block must not grow with history")
        self.assertEqual(s50.continuity_breaks, 50)

    def test_r8_no_anchor_says_so_instead_of_pretending(self):
        s = rp.summarize_since(None)
        self.assertFalse(s.anchor_available)
        rendered = "\n".join(rp._describe_owner_gap(s))
        self.assertIn("anchor unavailable", rendered)
        self.assertNotIn("continuity breaks", rendered)

    def test_history_not_reaching_the_anchor_reports_incomplete(self):
        """Absence of a record is not evidence of continuity.

        And an incomplete history must not publish its recorded figures as
        interval TOTALS — that would be the same erasure in a new dress:
        a small true number standing in for an interval it does not cover.
        """
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "runtime_boundaries.jsonl"
            p.write_text(json.dumps({
                "event": "instance_start", "instance_id": "late",
                "started_at": "2026-09-02T14:00:00+00:00", "continuity_break": True,
                "offline_seconds_exact": None, "offline_seconds_upper_bound": 60.0,
            }) + "\n", encoding="utf-8")
            s = rp.summarize_since("2026-09-02T09:00:00+00:00", history_path=p)
        self.assertEqual(s.coverage, "incomplete")
        rendered = "\n".join(rp._describe_owner_gap(s))
        self.assertIn("history begins after that message", rendered)
        self.assertIn("(recorded)", rendered)
        self.assertNotIn("offline total: at least", rendered)
        self.assertIn("longest absence: unknown", rendered)
        # The MOST RECENT break is genuinely known — it is the one that just
        # happened — so it is still reported. Only the figures that would
        # characterise the UNCOVERED interval are withheld.
        self.assertIn("most recent absence: at most ~1m", rendered)
        self.assertIn("continuous presence across that interval: no", rendered)

    def test_a_sub_second_gap_is_not_rendered_as_no_gap(self):
        self.assertEqual(rp._human(0.99891), "<1s")
        self.assertEqual(rp._human(0), "0s")


class RenderingTruthTests(unittest.TestCase):
    def test_r7_no_band_understates(self):
        self.assertNotEqual(rp._human(119.867403), "1m")
        self.assertEqual(rp._human(119.867403), "1m 59s")
        self.assertEqual(rp._human(45), "45s")
        self.assertEqual(rp._human(11839.0), "3h 18m")
        for seconds in (1, 59, 61, 599, 601, 3599, 5399, 100000, 300000):
            with self.subTest(seconds=seconds):
                rendered = rp._human(seconds)
                self.assertTrue(rendered, "every duration renders")


class NonInterferenceTests(unittest.TestCase):
    def test_r9_disabled_stays_empty_and_immediate_lines_survive(self):
        import os
        from unittest import mock

        with mock.patch.dict(os.environ, {rp.FLAG: "0"}, clear=False):
            self.assertEqual(rp.current_block(), "")
        with tempfile.TemporaryDirectory() as tmp:
            cont = rp.begin_instance(state_path=Path(tmp) / "runtime_presence.json")
        text = rp.describe(cont)
        self.assertIn("RUNTIME CONTINUITY", text)
        self.assertIn("current runtime began", text)


if __name__ == "__main__":
    unittest.main()


class OwnershipAndSupersession(unittest.TestCase):
    """Runtime identity is HELD by the runtime that owns it.

    THE DEFECT (self-inflicted twice, 2026-09-02)

        A throwaway probe called the lifecycle writer, minted its own
        instance, and the living daemon then heartbeated the probe's id —
        a running process woke up believing it was a different runtime.
        Identity lived in mutable shared state instead of being held by
        its owner.
    """

    def test_a_live_owner_cannot_be_displaced(self):
        import os
        from unittest import mock

        with mock.patch.dict(os.environ, {rp.FLAG: "1"}, clear=False), \
                tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "runtime_presence.json"
            first = rp.begin_runtime_instance(state_path=state)
            self.assertIsNotNone(first)
            # Pretend a DIFFERENT live process owns it (pid 1 is always up).
            data = json.loads(state.read_text())
            data["owner_pid"] = 1
            state.write_text(json.dumps(data))
            self.assertIsNone(
                rp.begin_runtime_instance(state_path=state),
                "a second process must not steal a live runtime's identity",
            )
            self.assertEqual(
                json.loads(state.read_text())["instance_id"], first.instance_id,
                "the refused open must not have rewritten the record",
            )

    def test_heartbeat_refuses_to_stamp_another_runtimes_record(self):
        import os
        from unittest import mock

        with mock.patch.dict(os.environ, {rp.FLAG: "1"}, clear=False), \
                tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "runtime_presence.json"
            handle = rp.begin_runtime_instance(state_path=state)
            before = json.loads(state.read_text())["last_seen_alive"]
            rp.heartbeat(instance_id="someone_else", state_path=state)
            self.assertEqual(
                json.loads(state.read_text())["last_seen_alive"], before,
                "a foreign id must not advance this record",
            )
            handle.heartbeat(state_path=state)
            self.assertNotEqual(
                json.loads(state.read_text())["last_seen_alive"], before,
                "the true owner still heartbeats normally",
            )

    def test_a_superseded_boundary_is_preserved_but_uncounted(self):
        with tempfile.TemporaryDirectory() as tmp:
            hist = Path(tmp) / "runtime_boundaries.jsonl"
            rows = [
                {"event": "instance_start", "instance_id": "real1",
                 "started_at": "2026-09-02T10:00:00+00:00", "continuity_break": False},
                {"event": "instance_start", "instance_id": "probe",
                 "started_at": "2026-09-02T12:00:00+00:00", "continuity_break": True,
                 "offline_seconds_exact": None, "offline_seconds_upper_bound": 9.0},
                {"event": "lifecycle_boundary_invalidated",
                 "target_instance_id": "probe", "effective_instance_id": "real1",
                 "correction_reason": rp.CORRECTION_INSTRUMENT_WRITER,
                 "continuity_effect": "no_runtime_break", "evidence": {"pid": 1}},
            ]
            hist.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
            s = rp.summarize_since("2026-09-02T11:00:00+00:00", history_path=hist)
            self.assertEqual(s.continuity_breaks, 0, "the probe was not a break")
            self.assertEqual(s.instances_started, 0)
            # and the original event is still on disk, untouched
            raw = hist.read_text()
            self.assertIn('"instance_id": "probe"', raw)
            self.assertIn("lifecycle_boundary_invalidated", raw)

    def test_an_unreadable_correction_degrades_coverage_to_unknown(self):
        """Never silently fall back to the uncorrected reading."""
        with tempfile.TemporaryDirectory() as tmp:
            hist = Path(tmp) / "runtime_boundaries.jsonl"
            hist.write_text("\n".join(json.dumps(r) for r in [
                {"event": "instance_start", "instance_id": "a",
                 "started_at": "2026-09-02T10:00:00+00:00", "continuity_break": False},
                {"event": "lifecycle_boundary_invalidated"},  # malformed
            ]) + "\n")
            s = rp.summarize_since("2026-09-02T09:00:00+00:00", history_path=hist)
        self.assertEqual(s.coverage, "unknown")
