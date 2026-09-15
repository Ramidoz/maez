"""Bus predecessor selection (owner-directed 2026-09-15).

A historical `bus_interruption` terminates its segment for future predecessor
selection; nothing is rewritten; a genuinely unclosed, never-interrupted
segment is selected once; ambiguity fails closed. RED control: the research
donor bus (the old rule) against an isolated copy of the REAL retained log
selects `bus_294c3a8450ce` again and emits a duplicate interruption. GREEN:
the canonical bus opens a clean new interval with no new interruption.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from core.body.afferent import bus as cbus  # noqa: E402

NODE = {"body_node_id": "n" * 32, "boot_id": "b", "clock_domains": {"mono": "mono:n:b", "wall": "wall:utc"}}
REAL = REPO / "logs" / "body" / "bus" / "segments.jsonl"
REAL_SHA_AT_RULING = "c152f681ec268344ec21850902edc8bdaf42308da0bf683ce4c88343065dbba8"


def _rows(p: Path):
    return [json.loads(l) for l in p.read_text().splitlines() if l.strip()] if p.is_file() else []


def _seg(sid, *, closed=False, reason=None, prev=None, open_reason="start"):
    r = {"record_kind": "bus_segment", "segment_id": sid, "open_reason": open_reason, "previous_segment_id": prev,
         "closed": closed, "coverage": "complete", "provenance_class": "research"}
    if closed:
        r["close_reason"] = reason
    return r


def _intr(sid):
    return {"record_kind": "bus_interruption", "interrupted_segment_id": sid}


class PredecessorRule(unittest.TestCase):
    def test_a_historical_interruption_terminates_its_segment(self):
        segs = [_seg("a"), _intr("a"), _seg("b", prev="a", open_reason="restart_after_interruption"), _seg("b", closed=True, reason="intentional_disarm")]
        self.assertIsNone(cbus.select_predecessor(segs))

    def test_a_genuinely_unclosed_never_interrupted_segment_is_selected_once(self):
        segs = [_seg("a", closed=True, reason="x"), _seg("b")]
        self.assertEqual(cbus.select_predecessor(segs)["segment_id"], "b")
        self.assertIsNone(cbus.select_predecessor(segs + [_intr("b")]), "after its interruption it is history")

    def test_ambiguity_fails_closed(self):
        with self.assertRaises(cbus.BusPredecessorAmbiguous):
            cbus.select_predecessor([_seg("a"), _seg("b")])

    def test_a_clean_close_yields_no_predecessor(self):
        self.assertIsNone(cbus.select_predecessor([_seg("a"), _seg("a", closed=True, reason="intentional_disarm")]))


class AgainstTheRealRetainedLog(unittest.TestCase):
    def setUp(self):
        if not REAL.is_file():
            self.skipTest("no retained bus log on this host")
        self.tmp = Path(tempfile.mkdtemp(prefix="buspred-"))
        self.root = self.tmp / "logs" / "body"; (self.root / "bus").mkdir(parents=True)
        shutil.copy2(REAL, self.root / "bus" / "segments.jsonl")
        self.before = _rows(self.root / "bus" / "segments.jsonl")

    def test_real_history_is_untouched_and_pinned(self):
        self.assertEqual(hashlib.sha256(REAL.read_bytes()).hexdigest(), REAL_SHA_AT_RULING, "the retained bus log is immutable evidence")
        last = [r for r in self.before if r.get("record_kind") == "bus_segment"][-1]
        self.assertTrue(last.get("closed") and last.get("close_reason") == "intentional_disarm", "the completed interval's clean closure is preserved")

    def test_RED_the_old_rules_reinterrupt_terminated_history(self):
        terminated = ({r["segment_id"] for r in self.before if r.get("record_kind") == "bus_segment" and r.get("closed")}
                      | {r["interrupted_segment_id"] for r in self.before if r.get("record_kind") == "bus_interruption"})
        # RED control 1: the research donor still carries the ORIGINAL rule (last open row wins,
        # closes ignored). On the copy it re-interrupts the cleanly closed completed interval.
        from research.afferent_bus_v0 import bus as rbus
        from research.browser_body_v0 import isolation as riso
        with mock.patch.object(riso, "RESEARCH_ROOT", self.tmp):
            seg = rbus.Bus(node=NODE, store=self.root / "bus", capacity=4).open()
        new_intr = [r for r in _rows(self.root / "bus" / "segments.jsonl")[len(self.before):] if r.get("record_kind") == "bus_interruption"]
        self.assertEqual(len(new_intr), 1, "RED: the original rule emits an interruption on a clean start")
        self.assertEqual(new_intr[0]["interrupted_segment_id"], "bus_321733ecce3a")
        self.assertIn(new_intr[0]["interrupted_segment_id"], terminated, "the victim was already terminated in history")
        self.assertEqual(seg["open_reason"], "restart_after_interruption")
        # RED control 2: the intermediate rule (e408108: closes honoured, interruptions ignored)
        # selects the interrupted-but-unclosed first segment again.
        closed = {r["segment_id"] for r in self.before if r.get("record_kind") == "bus_segment" and r.get("closed")}
        prev = None
        for r in self.before:
            if r.get("record_kind") == "bus_segment" and not r.get("closed") and r["segment_id"] not in closed:
                prev = r
        self.assertEqual(prev["segment_id"], "bus_294c3a8450ce")
        self.assertIn("bus_294c3a8450ce", terminated, "already interrupted in history; a second interruption would duplicate it")

    def test_GREEN_the_repaired_rule_opens_a_clean_new_interval(self):
        with mock.patch.dict(os.environ, {"MAEZ_BODY_EVIDENCE_ROOT": str(self.root)}):
            b = cbus.Bus(node=NODE, store=self.root / "bus", capacity=4); seg = b.open()
        after = _rows(self.root / "bus" / "segments.jsonl")
        appended = after[len(self.before):]
        self.assertEqual(after[:len(self.before)], self.before, "append-only: prior rows byte-identical")
        self.assertEqual([r.get("record_kind") for r in appended], ["bus_segment"], "exactly one new segment, no interruption")
        self.assertEqual(seg["open_reason"], "start"); self.assertIsNone(seg["previous_segment_id"])
        self.assertNotIn(seg["segment_id"], {r.get("segment_id") for r in self.before}, "a new identity")


if __name__ == "__main__":
    unittest.main()
