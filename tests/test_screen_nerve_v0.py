"""Screen Nerve V0 — sensor-truth slice (owner-authorized 2026-09-12).

The isolated research sensor from
`docs/superpowers/specs/2026-09-12-digital-body-native-vision-v0-qualification.md`
(revised). This slice is the nerve only: no browser body, no research learner,
no Qwen vision, no attention, no acquisition, no canonical integration.

What these tests pin:

* **Two identities, two promises.** `transport_buffer_sha256` covers the mapped
  bytes exactly as delivered, stride padding included. `canonical_pixel_sha256`
  covers a deterministic packing (`mech.canon_pack@1(rgb8)`), rows top-to-bottom,
  pixels left-to-right, no padding. Changing only padding must move one hash and
  not the other.
* **No fabricated time.** Every clock the source actually provides is kept in its
  own field; an invalid PTS is null, not zero; a host capture instant exists only
  under a named versioned derivation contract.
* **Missing stays unknown.** An unsupported pixel format yields no canonical hash
  and a mechanical reason, never a guess.
* **Research isolation.** The sink resolves under the research root only, refuses
  every canonical store, and fails closed when the process is not research-class.
* **No semantics.** The record carries no label, no description, no interpretation.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from research.digital_body_v0 import screen_nerve as sn  # noqa: E402

CLOCK_NONE = (1 << 64) - 1

# A 2x2 BGRx frame whose row stride carries four padding bytes per row.
W, H, STRIDE = 2, 2, 12
ROW0 = bytes([1, 2, 3, 4, 5, 6, 7, 8]) + bytes([0xAA] * 4)
ROW1 = bytes([9, 10, 11, 12, 13, 14, 15, 16]) + bytes([0xBB] * 4)
TRANSPORT = ROW0 + ROW1
# rows top-to-bottom, pixels left-to-right, BGRx -> RGB8, padding dropped
CANONICAL = bytes([3, 2, 1, 7, 6, 5, 11, 10, 9, 15, 14, 13])


def _sha(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


class CanonicalPacking(unittest.TestCase):
    def test_known_answer_bgrx_with_stride_padding(self):
        packed, reason = sn.canonical_pack(
            TRANSPORT, width=W, height=H, stride=STRIDE, pixel_format="BGRx"
        )
        self.assertIsNone(reason)
        self.assertEqual(packed, CANONICAL)
        self.assertEqual(len(packed), W * H * 3)

    def test_packing_is_deterministic(self):
        a, _ = sn.canonical_pack(TRANSPORT, width=W, height=H, stride=STRIDE, pixel_format="BGRx")
        b, _ = sn.canonical_pack(TRANSPORT, width=W, height=H, stride=STRIDE, pixel_format="BGRx")
        self.assertEqual(a, b)

    def test_every_supported_format_orders_channels_correctly(self):
        # one pixel, four bytes, no padding: the packing must read the channel
        # order from the NEGOTIATED format, never assume one
        cases = {
            "BGRx": (bytes([10, 20, 30, 99]), bytes([30, 20, 10])),
            "BGRA": (bytes([10, 20, 30, 99]), bytes([30, 20, 10])),
            "RGBx": (bytes([10, 20, 30, 99]), bytes([10, 20, 30])),
            "RGBA": (bytes([10, 20, 30, 99]), bytes([10, 20, 30])),
            "xRGB": (bytes([99, 10, 20, 30]), bytes([10, 20, 30])),
            "ARGB": (bytes([99, 10, 20, 30]), bytes([10, 20, 30])),
            "xBGR": (bytes([99, 10, 20, 30]), bytes([30, 20, 10])),
            "ABGR": (bytes([99, 10, 20, 30]), bytes([30, 20, 10])),
        }
        for fmt, (raw, expected) in cases.items():
            with self.subTest(fmt=fmt):
                packed, reason = sn.canonical_pack(raw, width=1, height=1, stride=4, pixel_format=fmt)
                self.assertIsNone(reason)
                self.assertEqual(packed, expected)
        for fmt, raw, expected in (
            ("RGB", bytes([10, 20, 30]), bytes([10, 20, 30])),
            ("BGR", bytes([10, 20, 30]), bytes([30, 20, 10])),
        ):
            with self.subTest(fmt=fmt):
                packed, reason = sn.canonical_pack(raw, width=1, height=1, stride=3, pixel_format=fmt)
                self.assertIsNone(reason)
                self.assertEqual(packed, expected)

    def test_unsupported_format_is_unknown_never_guessed(self):
        packed, reason = sn.canonical_pack(
            bytes(64), width=2, height=2, stride=16, pixel_format="NV12"
        )
        self.assertIsNone(packed)
        self.assertEqual(reason, "unsupported_pixel_format:NV12")

    def test_short_buffer_is_refused_not_padded(self):
        packed, reason = sn.canonical_pack(
            TRANSPORT[:19], width=W, height=H, stride=STRIDE, pixel_format="BGRx"
        )
        self.assertIsNone(packed)
        self.assertEqual(reason, "buffer_shorter_than_declared_layout")


class StrideIsEstablishedOrUnknown(unittest.TestCase):
    """`GstVideoMeta` is unreadable without the GstVideo typelib, so the row
    stride is only ever KNOWN when the buffer size admits exactly one packed
    layout. Otherwise it stays null and the canonical packing is refused —
    a padded buffer packed as if it were tight would silently corrupt every
    row after the first."""

    def test_exactly_packed_buffer_yields_a_named_derivation(self):
        stride, source = sn.derive_stride(buffer_size=2 * 2 * 4, width=2, height=2, pixel_format="BGRx")
        self.assertEqual(stride, 8)
        self.assertEqual(source, "derived.packed_exact@1")

    def test_a_larger_buffer_leaves_stride_unknown(self):
        # 24 bytes over 2 rows could be stride 12, or stride 8 with 8 trailing
        # bytes; the buffer size does not decide between them
        stride, source = sn.derive_stride(buffer_size=24, width=2, height=2, pixel_format="BGRx")
        self.assertIsNone(stride)
        self.assertIsNone(source)

    def test_unknown_format_leaves_stride_unknown(self):
        self.assertEqual(sn.derive_stride(buffer_size=16, width=2, height=2, pixel_format="NV12"), (None, None))

    def test_canonical_identity_is_refused_when_stride_is_unknown(self):
        rec = _make_record(
            stride_bytes=None,
            stride_source=None,
            canonical_pixel_sha256=None,
            canonical_pack_reason="stride_unknown",
            retained_canonical=False,
            stored_ref={"transport": "transport/000000.bin"},
        )
        self.assertIsNone(rec["stride_bytes"])
        self.assertIsNone(rec["canonical_pixel_sha256"])
        self.assertEqual(rec["canonical_pack_reason"], "stride_unknown")
        self.assertFalse(rec["retained_canonical"])
        self.assertTrue(rec["retained_transport"])

    def test_stride_source_is_recorded_when_known(self):
        for src in sn.STRIDE_SOURCES:
            self.assertEqual(_make_record(stride_source=src)["stride_source"], src)
        self.assertIsNone(
            _make_record(stride_bytes=None, stride_source=None, canonical_pixel_sha256=None,
                         canonical_pack_reason="stride_unknown", retained_canonical=False,
                         stored_ref={"transport": "t/0.bin"})["stride_source"])


class SourceSequenceSignals(unittest.TestCase):
    """The delivery counter is ours and is contiguous by construction. Any
    real evidence of a source-side gap has to come from the source: its own
    buffer offsets, or its DISCONT flag."""

    def test_offset_sentinels_are_null_not_zero(self):
        rec = _make_record(buffer_offset=CLOCK_NONE, buffer_offset_end=CLOCK_NONE)
        self.assertIsNone(rec["buffer_offset"])
        self.assertIsNone(rec["buffer_offset_end"])

    def test_real_offsets_are_kept(self):
        rec = _make_record(buffer_offset=0, buffer_offset_end=1)
        self.assertEqual((rec["buffer_offset"], rec["buffer_offset_end"]), (0, 1))

    def test_buffer_flags_are_recorded_verbatim_as_names(self):
        rec = _make_record(buffer_flags=["DISCONT"])
        self.assertEqual(rec["buffer_flags"], ["DISCONT"])
        self.assertEqual(_make_record()["buffer_flags"], [])

    def test_the_three_counters_are_named_apart(self):
        rec = _make_record(delivery_sequence=7, sample_slot_sequence=9, buffer_offset=41)
        self.assertEqual(rec["delivery_sequence"], 7)
        self.assertEqual(rec["sample_slot_sequence"], 9)
        self.assertEqual(rec["buffer_offset"], 41)
        self.assertNotIn("sequence", rec, "an unqualified 'sequence' invites exactly the conflation 1A removes")
        self.assertNotIn("frame_number", rec)


class TwoIdentitiesTwoPromises(unittest.TestCase):
    def test_transport_hash_covers_padding_and_canonical_does_not(self):
        other_padding = ROW0[:8] + bytes([0x11] * 4) + ROW1[:8] + bytes([0x22] * 4)
        self.assertNotEqual(TRANSPORT, other_padding)

        t1 = sn.transport_buffer_sha256(TRANSPORT)
        t2 = sn.transport_buffer_sha256(other_padding)
        self.assertNotEqual(t1, t2, "transport identity must include stride padding")

        c1, _ = sn.canonical_pixel_sha256(TRANSPORT, width=W, height=H, stride=STRIDE, pixel_format="BGRx")
        c2, _ = sn.canonical_pixel_sha256(other_padding, width=W, height=H, stride=STRIDE, pixel_format="BGRx")
        self.assertEqual(c1, c2, "canonical identity must cover pixels only")

    def test_hashes_match_independent_recomputation(self):
        self.assertEqual(sn.transport_buffer_sha256(TRANSPORT), _sha(TRANSPORT))
        canonical, _ = sn.canonical_pixel_sha256(
            TRANSPORT, width=W, height=H, stride=STRIDE, pixel_format="BGRx"
        )
        self.assertEqual(canonical, _sha(CANONICAL))

    def test_canonical_hash_is_null_when_packing_is_unsupported(self):
        digest, reason = sn.canonical_pixel_sha256(
            bytes(64), width=2, height=2, stride=16, pixel_format="NV12"
        )
        self.assertIsNone(digest)
        self.assertEqual(reason, "unsupported_pixel_format:NV12")


def _make_record(**over):
    base = dict(
        sensor_id="rehearsal:videotestsrc",
        segment_id="seg-1",
        delivery_sequence=0,
        sample_slot_sequence=0,
        buffer_pts_ns=1234,
        buffer_dts_ns=None,
        buffer_duration_ns=33_000_000,
        running_time_ns=1234,
        base_time_ns=None,
        pipeline_clock_type=None,
        source_clock_meta=None,
        dequeue_mono_ns=999,
        dequeue_wall_ns=1_700_000_000_000_000_000,
        negotiated_caps="video/x-raw, format=(string)BGRx, width=(int)2, height=(int)2",
        width=W,
        height=H,
        pixel_format="BGRx",
        stride_bytes=STRIDE,
        stride_source="video_meta",
        buffer_size_bytes=len(TRANSPORT),
        colorimetry=None,
        range_=None,
        transport_buffer_sha256=_sha(TRANSPORT),
        canonical_pixel_sha256=_sha(CANONICAL),
        canonical_pack_reason=None,
        retained_transport=True,
        retained_canonical=True,
        retention_policy_id="policy.sensor_truth@1",
        stored_ref={"transport": "transport/000000.bin", "canonical": "canonical/000000.png"},
        capture_status="ok",
    )
    base.update(over)
    return sn.frame_record(**base)


class ClocksAreNeverFabricated(unittest.TestCase):
    def _record(self, **over):
        return _make_record(**over)

    def test_invalid_pts_is_null_not_zero(self):
        rec = self._record(buffer_pts_ns=CLOCK_NONE)
        self.assertIsNone(rec["buffer_pts_ns"])
        self.assertFalse(rec["buffer_pts_valid"])

    def test_valid_pts_is_flagged_valid(self):
        rec = self._record(buffer_pts_ns=1234)
        self.assertEqual(rec["buffer_pts_ns"], 1234)
        self.assertTrue(rec["buffer_pts_valid"])

    def test_zero_pts_is_valid_and_kept(self):
        rec = self._record(buffer_pts_ns=0)
        self.assertEqual(rec["buffer_pts_ns"], 0)
        self.assertTrue(rec["buffer_pts_valid"])

    def test_no_capture_instant_without_a_derivation_contract(self):
        rec = self._record()
        self.assertNotIn("captured_mono_ns", rec)
        self.assertIsNone(rec["capture_mono_ns_derived"])
        self.assertIsNone(rec["capture_time_derivation_id"])

    def test_derived_capture_instant_requires_a_named_versioned_contract(self):
        rec = self._record(
            capture_mono_ns_derived=555,
            capture_time_derivation_id="derive.pipeline_clock_is_monotonic@1",
        )
        self.assertEqual(rec["capture_mono_ns_derived"], 555)
        self.assertEqual(rec["capture_time_derivation_id"], "derive.pipeline_clock_is_monotonic@1")

    def test_a_derived_instant_without_a_contract_is_refused(self):
        with self.assertRaises(ValueError):
            self._record(capture_mono_ns_derived=555)

    def test_absent_source_clock_metadata_stays_null(self):
        rec = self._record(source_clock_meta=None, base_time_ns=None, pipeline_clock_type=None)
        for field in ("source_clock_meta", "base_time_ns", "pipeline_clock_type", "buffer_dts_ns"):
            self.assertIsNone(rec[field], field)

    def test_present_source_clock_metadata_is_kept_verbatim(self):
        meta = [{"reference": "timestamp/x-pipewire-stream-time", "timestamp": 42, "duration": None}]
        rec = self._record(source_clock_meta=meta)
        self.assertEqual(rec["source_clock_meta"], meta)


class RecordSchema(unittest.TestCase):
    def _rec(self, **over):
        return _make_record(**over)

    def test_schema_version_and_pack_id(self):
        rec = self._rec()
        self.assertEqual(rec["schema_version"], "screen_nerve.v0.1")
        self.assertEqual(rec["canon_pack_id"], "mech.canon_pack@1(rgb8)")

    def test_provenance_class_is_research_and_nothing_else(self):
        self.assertEqual(self._rec()["provenance_class"], "research")
        with self.assertRaises(ValueError):
            self._rec(provenance_class="ordinary_life")

    def test_the_record_carries_no_semantic_content(self):
        rec = self._rec()
        blob = json.dumps(rec).lower()
        for banned in ("label", "caption", "description", "object", "window_title",
                       "app", "text", "person", "interesting", "important", "salien"):
            self.assertNotIn(banned, blob, banned)

    def test_record_is_json_serializable_and_round_trips(self):
        rec = self._rec()
        self.assertEqual(json.loads(json.dumps(rec)), rec)

    def test_capture_status_vocabulary_is_closed(self):
        for status in ("ok", "dropped", "portal_denied", "curtain_drawn"):
            self.assertEqual(self._rec(capture_status=status)["capture_status"], status)
        self.assertEqual(self._rec(capture_status="error:gst")["capture_status"], "error:gst")
        with self.assertRaises(ValueError):
            self._rec(capture_status="looked_interesting")

    def test_retention_flags_must_match_the_stored_refs(self):
        with self.assertRaises(ValueError):
            self._rec(retained_transport=True, stored_ref={"canonical": "c/0.png"})
        with self.assertRaises(ValueError):
            self._rec(retained_canonical=True, stored_ref={"transport": "t/0.bin"})
        rec = self._rec(retained_transport=False, retained_canonical=False, stored_ref={})
        self.assertEqual(rec["stored_ref"], {})


class SequenceAndGaps(unittest.TestCase):
    def test_contiguous_segment_has_no_gaps(self):
        recs = [{"delivery_sequence": i, "segment_id": "s"} for i in range(5)]
        self.assertEqual(sn.sequence_gaps(recs, key="delivery_sequence"), [])

    def test_a_missing_sequence_is_reported_with_its_span(self):
        recs = [{"delivery_sequence": i, "segment_id": "s"} for i in (0, 1, 4, 5)]
        self.assertEqual(
            sn.sequence_gaps(recs, key="delivery_sequence"),
            [{"after_sequence": 1, "before_sequence": 4, "missing_count": 2}],
        )

    def test_the_two_sequences_are_counted_separately_and_never_collapsed(self):
        # three slots; slot 1 produced nothing, so delivery runs 0,1 while
        # slots run 0,1,2. Neither may be read as the other.
        recs = [
            {"segment_id": "s", "record_kind": "frame", "sample_slot_sequence": 0, "delivery_sequence": 0},
            {"segment_id": "s", "record_kind": "missed_sample", "sample_slot_sequence": 1},
            {"segment_id": "s", "record_kind": "frame", "sample_slot_sequence": 2, "delivery_sequence": 1},
        ]
        self.assertEqual(sn.sequence_gaps(recs, key="delivery_sequence"), [])
        self.assertEqual(sn.sequence_gaps(recs, key="sample_slot_sequence"), [])
        summary = sn.reconstruct_interval(recs, segment_id="s")
        self.assertEqual(summary["frames_recorded"], 2)
        self.assertEqual(summary["slots_scheduled_seen"], 3)
        self.assertEqual(summary["slots_missed"], 1)
        self.assertTrue(summary["delivery_contiguous"])
        self.assertFalse(summary["every_slot_produced_a_buffer"])
        self.assertNotIn("contiguous", summary,
                         "one undifferentiated 'contiguous' would hide which stream it described")


class DeliveryOrderIsNotGapEvidence(unittest.TestCase):
    """The delivery index orders the buffers that reached the consumer. It
    cannot establish that no expected observation was missed."""

    def test_a_missed_slot_is_its_own_record_not_an_absence(self):
        rec = sn.missed_sample_record(
            sensor_id="s", segment_id="seg-1", sample_slot_sequence=4,
            slot_scheduled_mono_ns=1000, slot_deadline_mono_ns=2000,
            slot_opened_mono_ns=1001, slot_closed_mono_ns=2000,
            miss_class="missed_sample",
        )
        self.assertEqual(rec["record_kind"], "missed_sample")
        self.assertEqual(rec["sample_slot_sequence"], 4)
        self.assertIsNone(rec["delivery_sequence"])
        self.assertEqual(rec["capture_status"], "dropped")
        self.assertEqual(rec["miss_class"], "missed_sample")

    def test_miss_class_vocabulary_is_closed(self):
        for cls in ("missed_sample", "consumer_drop", "upstream_drop", "unknown"):
            rec = sn.missed_sample_record(
                sensor_id="s", segment_id="g", sample_slot_sequence=0,
                slot_scheduled_mono_ns=0, slot_deadline_mono_ns=1, miss_class=cls,
            )
            self.assertEqual(rec["miss_class"], cls)
        with self.assertRaises(ValueError):
            sn.missed_sample_record(
                sensor_id="s", segment_id="g", sample_slot_sequence=0,
                slot_scheduled_mono_ns=0, slot_deadline_mono_ns=1, miss_class="probably_fine",
            )

    def test_source_frame_loss_is_unknown_never_zero(self):
        recs = [_make_record(delivery_sequence=i, sample_slot_sequence=i) for i in range(3)]
        acct = sn.sampling_account(recs, cadence_hz=1.0, slots_scheduled=3)
        self.assertEqual(acct["source_frame_loss"], "UNKNOWN")
        self.assertNotIn(0, (acct["source_frame_loss"],))
        self.assertEqual(acct["slots_scheduled"], 3)
        self.assertEqual(acct["slots_with_buffer"], 3)
        self.assertEqual(acct["slots_missed"], 0)
        self.assertEqual(acct["intentional_sampling"], "UNCOUNTED_BY_POLICY")

    def test_the_account_states_what_the_claim_is_bounded_to(self):
        acct = sn.sampling_account([], cadence_hz=1.0, slots_scheduled=0)
        self.assertIn("sampled sensory stream", acct["continuity_claim_scope"])
        self.assertIn("not every display refresh", acct["continuity_claim_scope"])

    def test_buffer_offsets_are_observations_not_loss_until_semantics_are_shown(self):
        recs = [_make_record(delivery_sequence=i, sample_slot_sequence=i, buffer_offset=o)
                for i, o in enumerate((10, 11, 40))]
        obs = sn.source_offset_observations(recs)
        self.assertEqual(obs["deltas"], [1, 29])
        self.assertEqual(obs["semantics"], "unknown")
        self.assertEqual(obs["inferred_source_loss"], "UNKNOWN")
        blob = json.dumps(obs).lower()
        self.assertNotIn("dropped_frames", blob)
        self.assertNotIn("lost", blob)

    def test_absent_offsets_stay_unknown(self):
        recs = [_make_record(delivery_sequence=i, sample_slot_sequence=i) for i in range(2)]
        obs = sn.source_offset_observations(recs)
        self.assertEqual(obs["offsets_available"], 0)
        self.assertEqual(obs["semantics"], "unknown")
        self.assertEqual(obs["inferred_source_loss"], "UNKNOWN")


class StrideComesFromRealInstrumentation(unittest.TestCase):
    def test_the_stride_source_vocabulary_is_closed_and_ordered(self):
        self.assertEqual(
            sn.STRIDE_SOURCES,
            ("video_meta", "video_info_from_caps", "derived.packed_exact@1"),
        )

    def test_video_info_stride_is_only_trusted_when_the_size_agrees(self):
        # GStreamer's contract: a buffer with no VideoMeta carries the default
        # layout for its caps. That holds only if the sizes actually agree.
        self.assertEqual(
            sn.stride_from_video_info(info_stride=196, info_size=6272, buffer_size=6272),
            (196, "video_info_from_caps"),
        )
        self.assertEqual(
            sn.stride_from_video_info(info_stride=196, info_size=6272, buffer_size=9999),
            (None, None),
        )

    def test_a_recorded_stride_must_name_a_source_in_the_vocabulary(self):
        with self.assertRaises(ValueError):
            _make_record(stride_bytes=STRIDE, stride_source="looked_right")
        with self.assertRaises(ValueError):
            _make_record(stride_bytes=STRIDE, stride_source=None)

    def test_canonical_identity_still_fails_closed_when_stride_is_unknown(self):
        rec = _make_record(
            stride_bytes=None, stride_source=None,
            canonical_pixel_sha256=None, canonical_pack_reason="stride_unknown",
            retained_canonical=False, stored_ref={"transport": "transport/000000.bin"},
        )
        self.assertIsNone(rec["stride_bytes"])
        self.assertIsNone(rec["canonical_pixel_sha256"])


class ResearchIsolation(unittest.TestCase):
    def test_under_pytest_the_default_sink_fails_closed(self):
        # a test process is provenance class `test`, not `research`
        env = {k: v for k, v in os.environ.items() if k != "MAEZ_PROVENANCE_CLASS"}
        with mock.patch.dict(os.environ, env, clear=True):
            os.environ["PYTEST_CURRENT_TEST"] = "x"
            with self.assertRaises(sn.NotResearchClass):
                sn.default_sink_dir()

    def test_research_class_resolves_under_the_research_root(self):
        env = {k: v for k, v in os.environ.items() if k != "PYTEST_CURRENT_TEST"}
        env["MAEZ_PROVENANCE_CLASS"] = "research"
        with mock.patch.dict(os.environ, env, clear=True):
            root = sn.default_sink_dir()
        self.assertTrue(str(root).startswith(str(sn.RESEARCH_ROOT)), root)

    def test_canonical_stores_are_refused_as_sinks(self):
        for bad in ("logs", "memory", "data", "config", "core", "daemon", "skills"):
            with self.subTest(bad=bad):
                with self.assertRaises(sn.SinkOutsideResearchRoot):
                    sn.assert_isolated(REPO / bad / "x.jsonl")
        with self.assertRaises(sn.SinkOutsideResearchRoot):
            sn.assert_isolated(Path("/tmp/elsewhere/x.jsonl"))
        with self.assertRaises(sn.SinkOutsideResearchRoot):
            sn.assert_isolated(sn.RESEARCH_ROOT / ".." / "logs" / "x.jsonl")

    def test_a_path_inside_the_research_root_is_accepted(self):
        sn.assert_isolated(sn.RESEARCH_ROOT / "segments" / "s" / "frames.jsonl")

    def test_the_nerve_is_not_importable_from_canonical_code(self):
        hits = []
        for sub in ("core", "daemon", "skills", "memory"):
            for path in (REPO / sub).rglob("*.py"):
                text = path.read_text(encoding="utf-8", errors="replace")
                if "digital_body_v0" in text or "screen_nerve" in text:
                    hits.append(str(path.relative_to(REPO)))
        self.assertEqual(hits, [], "canonical code must not reference the research nerve")

    def test_the_writer_refuses_a_canonical_path_at_write_time(self):
        with self.assertRaises(sn.SinkOutsideResearchRoot):
            sn.write_record({"delivery_sequence": 0}, sink_path=REPO / "logs" / "traces" / "x.jsonl")


class RecoverabilityContract(unittest.TestCase):
    """The retained bytes must reproduce the identity they were retained under —
    and only that identity."""

    def test_retained_transport_bytes_reproduce_the_transport_identity(self):
        self.assertEqual(sn.transport_buffer_sha256(TRANSPORT), _sha(TRANSPORT))

    def test_canonical_png_round_trip_reproduces_the_canonical_identity(self):
        png = sn.encode_canonical_png(CANONICAL, width=W, height=H)
        recovered = sn.decode_canonical_png(png)
        self.assertEqual(recovered, CANONICAL)
        self.assertEqual(_sha(recovered), _sha(CANONICAL))

    def test_a_canonical_retention_proves_pixels_and_not_transport_layout(self):
        png = sn.encode_canonical_png(CANONICAL, width=W, height=H)
        recovered = sn.decode_canonical_png(png)
        # the padding bytes are simply not in the canonical representation
        self.assertNotIn(bytes([0xAA] * 4), recovered)
        self.assertNotEqual(_sha(recovered), _sha(TRANSPORT))

    def test_verifier_confirms_a_segment_end_to_end(self, ):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            seg = Path(d) / "segments" / "seg-1"
            (seg / "transport").mkdir(parents=True)
            (seg / "canonical").mkdir(parents=True)
            (seg / "transport" / "000000.bin").write_bytes(TRANSPORT)
            (seg / "canonical" / "000000.png").write_bytes(
                sn.encode_canonical_png(CANONICAL, width=W, height=H)
            )
            rec = _make_record()
            (seg / "frames.jsonl").write_text(json.dumps(rec) + "\n", encoding="utf-8")
            report = sn.verify_segment(seg)
            self.assertTrue(report["ok"], report)
            self.assertEqual(report["frames"], 1)
            self.assertEqual(report["transport_verified"], 1)
            self.assertEqual(report["canonical_verified"], 1)
            self.assertEqual(report["failures"], [])

    def test_verifier_fails_loudly_on_a_corrupted_retained_frame(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            seg = Path(d) / "segments" / "seg-1"
            (seg / "transport").mkdir(parents=True)
            (seg / "transport" / "000000.bin").write_bytes(TRANSPORT[:-1] + b"\x00")
            rec = _make_record(
                retained_canonical=False,
                stored_ref={"transport": "transport/000000.bin"},
            )
            (seg / "frames.jsonl").write_text(json.dumps(rec) + "\n", encoding="utf-8")
            report = sn.verify_segment(seg)
            self.assertFalse(report["ok"])
            self.assertEqual(len(report["failures"]), 1)
            self.assertIn("transport_buffer_sha256", report["failures"][0]["reason"])


class TheHelperIsCurtainedAndUsesItsOwnGrant(unittest.TestCase):
    def test_the_helper_never_names_the_live_eye_token(self):
        src = (REPO / "research" / "digital_body_v0" / "capture_segment.py").read_text()
        self.assertNotIn("screencast_restore_token", src,
                         "the research nerve must not reuse the live-eye restore token")
        self.assertIn("screen_nerve_research_restore_token", src)

    def test_the_helper_honours_both_curtains(self):
        src = (REPO / "research" / "digital_body_v0" / "capture_segment.py").read_text()
        self.assertIn("screen_perception.curtain", src, "the live privacy curtain must be honoured")
        self.assertIn("screen_nerve_research.curtain", src, "a research curtain must exist")

    def test_the_helper_refuses_to_run_outside_research_class(self):
        src = (REPO / "research" / "digital_body_v0" / "capture_segment.py").read_text()
        self.assertIn("MAEZ_PROVENANCE_CLASS", src)

    def test_no_sink_is_created_for_a_session_the_helper_does_not_have(self):
        # a portal refusal must leave no orphan segment directory behind:
        # the session is obtained BEFORE any sink exists
        src = (REPO / "research" / "digital_body_v0" / "capture_segment.py").read_text()
        body = src[src.index("def run_segment("):]
        self.assertLess(
            body.index("open_portal_session("),
            body.index("default_sink_dir("),
            "the portal session must be opened before the segment directory is created",
        )

    def test_an_empty_segment_never_reports_ok(self):
        import tempfile
        from research.digital_body_v0 import sensor_truth as st
        with tempfile.TemporaryDirectory() as d:
            seg = Path(d) / "seg-empty"
            seg.mkdir()
            self.assertFalse(sn.verify_segment(seg)["ok"])
            rep = st.report(seg)
            self.assertFalse(rep["ok"])
            self.assertEqual(rep["frames_recorded"], 0)

    def test_the_helper_uses_the_owning_videoinfo_constructor(self):
        # `GstVideo.VideoInfo.from_caps` fills a caller-allocated struct that
        # PyGObject then frees with the wrong allocator: reading a stride
        # through it aborts the process with `free(): invalid size` on this
        # host. `new_from_caps` is transfer-full and survives 200 allocations
        # under forced GC. A sensor may not corrupt the heap to read a layout.
        import ast as _ast
        src = (REPO / "research" / "digital_body_v0" / "capture_segment.py").read_text()
        called = set()
        for node in _ast.walk(_ast.parse(src)):
            if isinstance(node, _ast.Attribute) and isinstance(node.value, _ast.Attribute):
                if node.value.attr == "VideoInfo":
                    called.add(node.attr)
        self.assertIn("new_from_caps", called, "the owning constructor must be the one called")
        self.assertNotIn(
            "from_caps", called,
            "VideoInfo.from_caps aborts the process on this host; use new_from_caps",
        )

    def test_the_helper_emits_no_semantic_vocabulary(self):
        src = (REPO / "research" / "digital_body_v0" / "capture_segment.py").read_text().lower()
        for banned in ("caption", "describe(", "ocr", "detect", "classif", "salien", "interesting"):
            self.assertNotIn(banned, src, banned)


if __name__ == "__main__":
    unittest.main()
