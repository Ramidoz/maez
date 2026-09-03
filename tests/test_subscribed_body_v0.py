# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""What the machine did, and when — the body's own environment sense.

Polled snapshots rendered into prose are being TOLD about the world.
Subscribing to the machine's own event stream is feeling it.

    A sensory gap is an experience of missing input, not permission to
    fabricate continuity.

Checks S1-S8. S9 is the live capture.
"""
from __future__ import annotations

import ast
import tempfile
import unittest
from pathlib import Path

from core.body.subscribed import event_stream as es


def _ev(seq, kind, subject, segment="seg1"):
    sha = es.payload_hash({"raw": f"{kind}:{subject}"})
    return es.BodyEvent(
        segment_id=segment, event_id=es.event_identity(segment, seq, sha),
        sequence=seq, monotonic_ns=1_000 * seq,
        wall_clock_utc=f"2026-09-03T12:00:{seq:02d}+00:00",
        source="test", kind=kind, subject=subject, payload_sha256=sha,
    ).to_dict()


class EventsCarryTheirIdentity(unittest.TestCase):
    def test_s1_required_fields(self):
        e = _ev(0, es.KIND_PROCESS_STARTED, "llama-server")
        for f in ("event_id", "sequence", "monotonic_ns", "wall_clock_utc",
                  "source", "kind", "payload_sha256"):
            self.assertIn(f, e)
            self.assertTrue(str(e[f]).strip() or e[f] == 0)

    def test_identity_is_bound_to_payload_not_just_position(self):
        a = es.event_identity("s", 4, es.payload_hash({"raw": "a"}))
        b = es.event_identity("s", 4, es.payload_hash({"raw": "b"}))
        self.assertNotEqual(a, b)

    def test_every_kind_is_declared(self):
        for kind in (es.KIND_PROCESS_STARTED, es.KIND_FILE_CHANGED,
                     es.KIND_SOCKET_OPENED, es.KIND_SERVICE_STOPPED,
                     es.KIND_DEVICE_APPEARED, es.KIND_WINDOW_CHANGED):
            self.assertIn(kind, es.EVENT_KINDS)


class ContinuityIsNeverInvented(unittest.TestCase):
    def test_s3_a_missing_event_is_a_gap(self):
        events = [_ev(i, es.KIND_FILE_CHANGED, "x") for i in (0, 1, 3)]
        gaps = es.sequence_gaps(events)
        self.assertEqual(len(gaps), 1)
        self.assertEqual(gaps[0]["missing_count"], 1)

    def test_s4_segments_are_never_joined(self):
        events = ([_ev(i, es.KIND_FILE_CHANGED, "x", "a") for i in range(2)]
                  + [_ev(i, es.KIND_FILE_CHANGED, "x", "b") for i in range(2)])
        self.assertEqual(es.sequence_gaps(events), [],
                         "no gap is invented between segments")
        t = es.fold_topology(events)
        self.assertEqual(t["segments"], ["a", "b"])

    def test_s5_bounded_ingest_accounts_what_it_drops(self):
        buf = es.BoundedIngest(capacity=2)
        for i in range(5):
            buf.push({"sequence": i})
        d = buf.to_dict()
        self.assertEqual(d["dropped_count"], 3)
        self.assertEqual(d["first_dropped_sequence"], 0)
        self.assertEqual(d["last_dropped_sequence"], 2)


class TheFoldIsAClaimAboutTheLog(unittest.TestCase):
    def test_the_fold_tracks_appearance_and_disappearance(self):
        events = [
            _ev(0, es.KIND_PROCESS_STARTED, "llama-server"),
            _ev(1, es.KIND_SERVICE_STARTED, "maez.service"),
            _ev(2, es.KIND_PROCESS_EXITED, "llama-server"),
        ]
        t = es.fold_topology(events)
        self.assertEqual(t["processes"], [], "an exited process is not present")
        self.assertEqual(t["services"], ["maez.service"])

    def test_s6_refold_is_deterministic(self):
        events = [_ev(i, es.KIND_FILE_CHANGED, f"f{i}") for i in range(6)]
        self.assertTrue(es.refold_matches(events))
        self.assertEqual(es.fold_topology(events)["topology_sha256"],
                         es.fold_topology(list(events))["topology_sha256"])

    def test_s7_a_gapped_log_cannot_look_complete(self):
        full = [_ev(i, es.KIND_FILE_CHANGED, f"f{i}") for i in range(5)]
        holed = [e for e in full if e["sequence"] != 2]
        a, b = es.fold_topology(full), es.fold_topology(holed)
        self.assertEqual(a["coverage"], "complete")
        self.assertEqual(b["coverage"], "gapped")
        self.assertTrue(b["gaps"])
        self.assertNotEqual(a["topology_sha256"], b["topology_sha256"],
                            "coverage is part of the state, not a footnote")


class NothingSemanticAndNothingCognitive(unittest.TestCase):
    def test_s2_the_sink_is_append_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            sink = Path(tmp) / "subscribed_body.jsonl"
            for i in range(3):
                es.record(_ev(i, es.KIND_FILE_CHANGED, "x"), sink_path=sink)
            self.assertEqual(len(es.read_all(sink_path=sink)), 3)
        src = Path("core/body/subscribed/event_stream.py").read_text()
        self.assertIn('"a"', src, "append mode")
        self.assertNotIn('"w"', src, "the sense must never truncate its log")

    def test_s8_no_model_and_no_cognition_in_the_path(self):
        tree = ast.parse(Path("core/body/subscribed/event_stream.py").read_text())
        imported = set()
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                imported.update(a.name for a in n.names)
            elif isinstance(n, ast.ImportFrom):
                imported.add(n.module or "")
        for banned in ("llm_client", "torch", "transformers",
                       "core.routing.brain_gateway", "memory.memory_manager"):
            self.assertNotIn(banned, imported, f"no model or cognition ({banned})")
        src = Path("core/body/subscribed/event_stream.py").read_text()
        for banned in ("chat(", "with_purpose", "store_telegram", "subprocess"):
            self.assertNotIn(banned, src, f"v0 must not reach {banned}")


if __name__ == "__main__":
    unittest.main()
