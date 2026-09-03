# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""What light reached the body, and when — never what it meant.

THE ARCHITECTURE THIS REFUSES

    camera -> vision model -> English description -> Maez

would hand Maez someone else's ontology as its eyesight. Success here is
not "Maez recognizes me"; it is that the body can prove what signal
existed, when, whether frames were dropped, and reconstruct a contiguous
interval WITHOUT INVENTING CONTINUITY.

Checks W1-W8. W9 is live and waits for the device.
"""
from __future__ import annotations

import ast
import tempfile
import unittest
from pathlib import Path

from core.body.vision import camera_nerve as cn


def _frame(seq, segment="s1", content=b"x"):
    sha = cn.content_hash(content)
    return cn.FrameRecord(
        segment_id=segment,
        frame_id=cn.frame_identity(segment, seq, sha),
        sequence=seq,
        monotonic_ns=1_000_000 * seq,
        wall_clock_utc=f"2026-09-03T12:00:{seq:02d}+00:00",
        width=1280, height=720, pixel_format="NV12",
        exposure_us=8000, gain=1.5, fps_configured=30.0,
        camera_identity="cam0", calibration_id="calib-v1",
        content_sha256=sha, transport_status="delivered",
    )


class EveryFrameCarriesItsIdentity(unittest.TestCase):
    def test_w1_all_required_fields_are_present(self):
        d = _frame(0).to_dict()
        for key in cn.FRAME_FIELDS:
            self.assertIn(key, d, f"missing {key}")
            if key in ("monotonic_ns", "wall_clock_utc", "frame_id",
                       "segment_id", "pixel_format"):
                self.assertTrue(str(d[key]).strip(), f"{key} must not be empty")

    def test_two_clocks_are_both_recorded(self):
        d = _frame(3).to_dict()
        self.assertIsInstance(d["monotonic_ns"], int)
        self.assertTrue(d["wall_clock_utc"].endswith("+00:00"))

    def test_frame_identity_is_bound_to_content_not_just_position(self):
        a = cn.frame_identity("s1", 5, cn.content_hash(b"aaa"))
        b = cn.frame_identity("s1", 5, cn.content_hash(b"bbb"))
        self.assertNotEqual(a, b, "same slot, different bytes, different frame")
        self.assertEqual(a, cn.frame_identity("s1", 5, cn.content_hash(b"aaa")),
                         "a re-sent frame is the same frame")


class ContinuityIsNeverInvented(unittest.TestCase):
    def test_w2_a_contiguous_run_reconstructs_in_order(self):
        frames = [_frame(i).to_dict() for i in range(5)]
        out = cn.reconstruct_interval(frames, segment_id="s1")
        self.assertTrue(out["contiguous"])
        self.assertEqual(out["frame_count"], 5)
        self.assertEqual(out["gaps"], [])
        self.assertEqual(out["frame_ids"], [f["frame_id"] for f in frames])

    def test_w3_a_dropped_frame_is_a_gap_not_false_continuity(self):
        frames = [_frame(i).to_dict() for i in (0, 1, 2, 4, 5)]
        out = cn.reconstruct_interval(frames, segment_id="s1")
        self.assertFalse(out["contiguous"], "the hole must be visible")
        self.assertEqual(len(out["gaps"]), 1)
        gap = out["gaps"][0]
        self.assertEqual(gap["after_sequence"], 2)
        self.assertEqual(gap["before_sequence"], 4)
        self.assertEqual(gap["missing_count"], 1)

    def test_w5_a_reconnect_opens_a_new_segment_and_is_not_joined(self):
        frames = ([_frame(i, segment="s1").to_dict() for i in range(3)]
                  + [_frame(i, segment="s2").to_dict() for i in range(3)])
        # no gap is invented BETWEEN segments
        self.assertEqual(cn.sequence_gaps(frames), [])
        first = cn.reconstruct_interval(frames, segment_id="s1")
        second = cn.reconstruct_interval(frames, segment_id="s2")
        self.assertTrue(first["contiguous"] and second["contiguous"])
        self.assertEqual(first["frame_count"], 3)
        self.assertNotEqual(first["frame_ids"], second["frame_ids"])

    def test_w4_the_clock_relationship_is_measured_not_assumed(self):
        off = cn.measure_clock_offset(device_monotonic_ns=1_000, host_wall_ns=9_500)
        self.assertEqual(off["clock_offset_ns"], 8_500)
        self.assertTrue(off["clock_offset_measured"])
        seg = cn.SegmentRecord(
            segment_id="s1", opened_wall_clock_utc="2026-09-03T12:00:00+00:00",
            opened_monotonic_ns=1_000, camera_identity="cam0",
            calibration_id="calib-v1",
        )
        self.assertFalse(seg.clock_offset_measured,
                         "unmeasured must default to NOT measured")


class BoundedStorageCannotHideLoss(unittest.TestCase):
    def test_w6_eviction_is_accounted_and_its_span_stated(self):
        buf = cn.RingBufferAccount(capacity=3)
        for i in range(6):
            buf.push({"sequence": i})
        acct = buf.to_dict()
        self.assertEqual(acct["dropped_count"], 3)
        self.assertEqual(acct["first_dropped_sequence"], 0)
        self.assertEqual(acct["last_dropped_sequence"], 2)
        self.assertEqual([f["sequence"] for f in buf.held()], [3, 4, 5])

    def test_an_unbounded_zero_capacity_buffer_still_accounts(self):
        buf = cn.RingBufferAccount(capacity=0)
        buf.push({"sequence": 7})
        self.assertEqual(buf.to_dict()["dropped_count"], 1)


class ReplayIsFaithful(unittest.TestCase):
    def test_w7_replay_reproduces_order_and_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            sink = Path(tmp) / "camera_nerve.jsonl"
            frames = [_frame(i) for i in range(4)]
            for f in frames:
                cn.record(f, sink_path=sink)
            back = cn.read_all(sink_path=sink)
            self.assertEqual(len(back), 4)
            self.assertEqual([r["sequence"] for r in back], [0, 1, 2, 3])
            self.assertEqual(back[2], frames[2].to_dict(), "metadata byte-identical")


class TheNerveNamesNothing(unittest.TestCase):
    def test_w8_no_semantic_field_may_exist_in_a_payload(self):
        ok, offenders = cn.payload_is_nonsemantic(_frame(0).to_dict())
        self.assertTrue(ok, f"offenders: {offenders}")
        bad = _frame(0).to_dict()
        bad["object_label"] = "person"
        ok2, offenders2 = cn.payload_is_nonsemantic(bad)
        self.assertFalse(ok2)
        self.assertTrue(offenders2)

    def test_w8_the_module_imports_no_model_and_calls_no_brain(self):
        tree = ast.parse(Path("core/body/vision/camera_nerve.py").read_text())
        imported = set()
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                imported.update(a.name for a in n.names)
            elif isinstance(n, ast.ImportFrom):
                imported.add(n.module or "")
        for banned in ("llm_client", "torch", "cv2", "clip", "transformers",
                       "core.routing.brain_gateway"):
            self.assertNotIn(banned, imported,
                             f"the nerve must not reach a model ({banned})")

    def test_v0_writes_no_memory_and_no_cognition(self):
        src = Path("core/body/vision/camera_nerve.py").read_text()
        for banned in ("store_telegram", "memory.store", "recall",
                       "with_purpose", "chat("):
            self.assertNotIn(banned, src, f"V0 must not reach cognition ({banned})")


if __name__ == "__main__":
    unittest.main()
