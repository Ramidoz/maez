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
        acct = sn.sampling_account(recs, cadence_hz=1.0, planned_slots=3)
        self.assertEqual(acct["source_frame_loss"], "UNKNOWN")
        self.assertNotIn(0, (acct["source_frame_loss"],))
        self.assertEqual(acct["planned_slots"], 3)
        self.assertEqual(acct["slots_with_buffer"], 3)
        self.assertEqual(acct["slots_missed"], 0)
        self.assertEqual(acct["intentional_sampling"], "UNCOUNTED_BY_POLICY")

    def test_the_account_states_what_the_claim_is_bounded_to(self):
        acct = sn.sampling_account([], cadence_hz=1.0, planned_slots=0)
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


def _bus(slot, kind, **over):
    base = dict(
        sensor_id="s", segment_id="seg-1", sample_slot_sequence=slot,
        bus_message_type=kind, message_src="pipewiresrc0",
        observed_mono_ns=1000 + slot, observed_wall_ns=2000 + slot,
    )
    base.update(over)
    return sn.bus_message_record(**base)


def _frame(slot, delivery):
    return _make_record(delivery_sequence=delivery, sample_slot_sequence=slot)


def _miss(slot, cls="missed_sample"):
    return sn.missed_sample_record(
        sensor_id="s", segment_id="seg-1", sample_slot_sequence=slot,
        slot_scheduled_mono_ns=slot * 10, slot_deadline_mono_ns=slot * 10 + 8,
        miss_class=cls,
    )


class BusSupervision(unittest.TestCase):
    """Slice 1B. Before this, a dead pipeline and a quiet source produced
    identical records: 120 `missed_sample` rows and no way to tell them apart.
    The bus is the in-process witness that separates them."""

    def test_a_bus_error_is_recorded_with_the_evidence_it_carries(self):
        rec = _bus(
            3, "ERROR", error_domain="gst-resource-error-quark", error_code=9,
            error_message="Could not read from resource.",
            debug_string="pipewiresrc.c(1234): gst_pipewire_src_loop (): /GstPipeline:p/GstPipeWireSrc:pipewiresrc0",
        )
        self.assertEqual(rec["record_kind"], "bus_message")
        self.assertEqual(rec["bus_message_type"], "ERROR")
        self.assertTrue(rec["terminal"])
        self.assertEqual(rec["sample_slot_sequence"], 3)
        self.assertEqual(rec["message_src"], "pipewiresrc0")
        self.assertEqual(rec["error_domain"], "gst-resource-error-quark")
        self.assertEqual(rec["error_code"], 9)
        self.assertIn("Could not read", rec["error_message"])
        self.assertIn("pipewiresrc.c", rec["debug_string"])
        self.assertEqual((rec["observed_mono_ns"], rec["observed_wall_ns"]), (1003, 2003))

    def test_state_transitions_are_recorded_and_are_not_terminal(self):
        rec = _bus(0, "STATE_CHANGED", message_src="pipeline0",
                   state_old="READY", state_new="PLAYING", state_pending="VOID_PENDING")
        self.assertFalse(rec["terminal"])
        self.assertEqual((rec["state_old"], rec["state_new"]), ("READY", "PLAYING"))

    def test_eos_is_terminal_with_its_own_type(self):
        rec = _bus(5, "EOS")
        self.assertTrue(rec["terminal"])
        self.assertEqual(rec["bus_message_type"], "EOS")
        self.assertIsNone(rec["error_code"])

    def test_a_warning_is_kept_but_is_not_terminal(self):
        rec = _bus(1, "WARNING", error_message="something odd")
        self.assertFalse(rec["terminal"])

    def test_terminal_fault_is_the_first_terminal_message(self):
        recs = [_frame(0, 0), _bus(0, "STATE_CHANGED", state_new="PLAYING"),
                _miss(1), _bus(2, "ERROR", error_code=9), _bus(2, "EOS")]
        fault = sn.terminal_fault(recs)
        self.assertIsNotNone(fault)
        self.assertEqual(fault["sample_slot_sequence"], 2)
        self.assertEqual(fault["bus_message_type"], "ERROR")
        self.assertIsNone(sn.terminal_fault([_frame(0, 0), _miss(1)]))

    def test_the_classification_needs_no_journal_and_no_subprocess(self):
        src = (REPO / "research" / "digital_body_v0" / "screen_nerve.py").read_text()
        for banned in ("journalctl", "subprocess", "/var/log", "systemd"):
            self.assertNotIn(banned, src, f"core classification must not depend on {banned}")


class TerminalFaultChangesTheSamplingState(unittest.TestCase):
    def _segment(self):
        # 10 planned slots; slots 0-1 delivered, slot 2 missed while viable,
        # slot 3 hit a terminal ERROR, slots 4-9 were never attempted
        return [
            _frame(0, 0), _frame(1, 1),
            _miss(2),
            _bus(3, "ERROR", error_domain="gst-resource-error-quark", error_code=9,
                 error_message="Could not read from resource."),
            _miss(3, "stream_fault_during_slot"),
        ]

    def test_a_slot_holding_a_terminal_fault_is_not_an_ordinary_miss(self):
        acct = sn.sampling_account(self._segment(), cadence_hz=1.0, planned_slots=10)
        self.assertEqual(acct["missed_while_viable"], 1)
        self.assertEqual(acct["terminal_fault_slot"], 3)
        self.assertEqual(acct["missed_by_class"]["stream_fault_during_slot"], 1)
        self.assertEqual(acct["missed_by_class"]["missed_sample"], 1)

    def test_no_slot_after_the_fault_is_counted_as_missed_sample(self):
        acct = sn.sampling_account(self._segment(), cadence_hz=1.0, planned_slots=10)
        self.assertEqual(acct["missed_while_viable"], 1, "only slot 2 was a real missed opportunity")
        after = [r for r in self._segment()
                 if r.get("record_kind") == "missed_sample"
                 and r.get("sample_slot_sequence", -1) > 3
                 and r.get("miss_class") == "missed_sample"]
        self.assertEqual(after, [])

    def test_planned_but_never_attempted_slots_are_reported_separately(self):
        acct = sn.sampling_account(self._segment(), cadence_hz=1.0, planned_slots=10)
        self.assertEqual(acct["planned_slots"], 10)
        self.assertEqual(acct["attempted_slots"], 4)      # slots 0,1,2,3
        self.assertEqual(acct["completed_slots"], 3)      # 0,1 delivered + 2 missed
        self.assertEqual(acct["delivered_buffers"], 2)
        self.assertEqual(acct["unattempted_after_fault"], 6)
        self.assertEqual(
            acct["planned_slots"],
            acct["attempted_slots"] + acct["unattempted_after_fault"],
        )

    def test_unattempted_slots_are_not_called_sensory_opportunities(self):
        acct = sn.sampling_account(self._segment(), cadence_hz=1.0, planned_slots=10)
        self.assertNotIn(acct["unattempted_after_fault"], (acct["missed_while_viable"],))
        self.assertIn("never opened", acct["unattempted_note"].lower())

    def test_explicit_unattempted_records_are_counted_apart_when_a_policy_emits_them(self):
        recs = self._segment() + [_miss(s, "not_attempted_after_terminal_fault") for s in (4, 5)]
        acct = sn.sampling_account(recs, cadence_hz=1.0, planned_slots=10)
        self.assertEqual(acct["missed_while_viable"], 1)
        self.assertEqual(acct["missed_by_class"]["not_attempted_after_terminal_fault"], 2)
        self.assertEqual(acct["attempted_slots"], 4, "an unattempted slot is never an attempt")

    def test_a_clean_run_reports_no_fault_and_nothing_unattempted(self):
        recs = [_frame(i, i) for i in range(4)]
        acct = sn.sampling_account(recs, cadence_hz=1.0, planned_slots=4)
        self.assertIsNone(acct["terminal_fault_slot"])
        self.assertEqual(acct["unattempted_after_fault"], 0)
        self.assertEqual(acct["completed_slots"], 4)

    def test_source_frame_loss_stays_unknown_even_with_a_witnessed_fault(self):
        acct = sn.sampling_account(self._segment(), cadence_hz=1.0, planned_slots=10)
        self.assertEqual(acct["source_frame_loss"], "UNKNOWN")
        self.assertEqual(acct["upstream_drop"], "UNKNOWN")
        self.assertEqual(acct["consumer_drop"], "UNKNOWN")


class ThreeStandingsNotOneOk(unittest.TestCase):
    """`ok: true` conflated three different questions. A coherent record of a
    failed capture is good evidence and a failed qualification at the same time."""

    CLEAN_VERIFY = {"ok": True, "failures": [], "frames": 2}

    def test_a_delivered_verified_run_passes_all_three(self):
        recs = [_frame(0, 0), _frame(1, 1)]
        st = sn.segment_standings(recs, self.CLEAN_VERIFY)
        self.assertTrue(st["record_integrity_ok"])
        self.assertIs(st["capture_path_viable"], True)
        self.assertTrue(st["sensor_truth_pass"])

    def test_zero_delivered_buffers_can_never_pass_sensor_truth(self):
        for recs in (
            [_miss(i) for i in range(3)],
            [_miss(0), _bus(1, "ERROR", error_code=9), _miss(1, "stream_fault_during_slot")],
        ):
            st = sn.segment_standings(recs, {"ok": True, "failures": [], "frames": 0})
            self.assertFalse(st["sensor_truth_pass"], "no buffer, no qualification")

    def test_a_coherent_failure_log_still_has_record_integrity(self):
        recs = [_miss(0), _bus(1, "ERROR", error_code=9), _miss(1, "stream_fault_during_slot")]
        st = sn.segment_standings(recs, {"ok": True, "failures": [], "frames": 0})
        self.assertTrue(st["record_integrity_ok"], "the records are coherent even though capture failed")
        self.assertIs(st["capture_path_viable"], False)
        self.assertFalse(st["sensor_truth_pass"])

    def test_a_witnessed_eos_is_a_clean_end_with_its_own_standing(self):
        recs = [_frame(0, 0), _bus(1, "EOS")]
        st = sn.segment_standings(recs, {"ok": True, "failures": [], "frames": 1})
        self.assertTrue(st["record_integrity_ok"])
        self.assertIs(st["capture_path_viable"], False)
        self.assertEqual(st["terminal_fault_type"], "EOS")
        self.assertFalse(st["sensor_truth_pass"])

    def test_no_buffers_and_no_bus_evidence_is_unknown_not_false(self):
        # exactly the shape of the preserved RED segment, which predates the bus
        recs = [_miss(i) for i in range(120)]
        st = sn.segment_standings(recs, {"ok": True, "failures": [], "frames": 0})
        self.assertTrue(st["record_integrity_ok"])
        self.assertEqual(st["capture_path_viable"], "UNKNOWN",
                         "without in-process bus evidence the path's viability is unknown, not false")
        self.assertFalse(st["sensor_truth_pass"])

    def test_a_failed_byte_identity_breaks_record_integrity(self):
        recs = [_frame(0, 0)]
        st = sn.segment_standings(recs, {"ok": False, "failures": [{"reason": "transport_buffer_sha256_mismatch"}], "frames": 1})
        self.assertFalse(st["record_integrity_ok"])
        self.assertFalse(st["sensor_truth_pass"])

    def test_the_old_undifferentiated_ok_is_gone(self):
        st = sn.segment_standings([_frame(0, 0)], self.CLEAN_VERIFY)
        self.assertNotIn("ok", st)


class ThePreservedRedSegmentAnalysedRetrospectively(unittest.TestCase):
    RED = "seg-20260912T211442-5ddf48ce"

    def test_it_reads_as_coherent_record_unknown_viability_no_qualification(self):
        seg = sn.RESEARCH_ROOT / "segments" / self.RED
        if not (seg / "frames.jsonl").is_file():
            self.skipTest("the preserved RED segment is not on this host")
        recs = sn.read_records(seg / "frames.jsonl")
        st = sn.segment_standings(recs, sn.verify_segment(seg))
        self.assertEqual(len(recs), 120)
        self.assertTrue(st["record_integrity_ok"], "120 coherent records")
        self.assertEqual(st["capture_path_viable"], "UNKNOWN", "it predates bus supervision")
        self.assertFalse(st["sensor_truth_pass"], "zero delivered buffers")


class TargetAddressing(unittest.TestCase):
    """`pipewiresrc path=` is deprecated and addresses a node id, which PipeWire
    may reuse. `target-object=` addresses a serial, which it does not. The
    choice between them is made from what the HOST actually offers, never from
    what upstream supports."""

    PROPS_WITH_SERIAL = {"id": "0", "source_type": 1, "position": [1440, 0],
                         "size": [3440, 1440], "pipewire-serial": "246"}
    PROPS_NO_SERIAL = {"id": "0", "source_type": 1, "position": [1440, 0],
                       "size": [3440, 1440]}

    def test_a_supplied_serial_is_preserved_exactly(self):
        self.assertEqual(sn.portal_serial(self.PROPS_WITH_SERIAL), "246")
        self.assertEqual(sn.portal_serial({"pipewire-serial": 246}), "246")

    def test_no_serial_is_ever_invented_from_another_field(self):
        for props in (
            self.PROPS_NO_SERIAL,
            {"id": "117"},
            {"mapping_id": "abc"},
            {"node_id": 117},
            {"serial": 9},           # near-miss key, not the contract
            {"pipewire_serial": 9},  # underscore variant, not the contract
            {},
        ):
            with self.subTest(props=props):
                self.assertIsNone(sn.portal_serial(props))

    def test_serial_targeting_only_when_every_condition_is_mechanically_met(self):
        good = dict(screencast_version=6, stream_props=self.PROPS_WITH_SERIAL,
                    node_id=117, supports_target_object=True)
        d = sn.choose_target(**good)
        self.assertEqual(d["method"], "target_object_serial")
        self.assertEqual(d["target_object"], "246")
        self.assertEqual(d["serial"], "246")
        self.assertEqual(d["node_id"], 117)

        for override, why in (
            ({"screencast_version": 5}, "screencast_version_below_6"),
            ({"stream_props": self.PROPS_NO_SERIAL}, "no_pipewire_serial_from_portal"),
            ({"supports_target_object": False}, "pipewiresrc_lacks_target_object"),
        ):
            with self.subTest(why=why):
                d = sn.choose_target(**{**good, **override})
                self.assertEqual(d["method"], "legacy_node_path")
                self.assertIsNone(d["target_object"])
                self.assertIn(why, d["reason"])

    def test_the_legacy_fallback_is_explicit_and_still_carries_the_node_id(self):
        d = sn.choose_target(screencast_version=5, stream_props=self.PROPS_NO_SERIAL,
                             node_id=117, supports_target_object=True)
        self.assertEqual(d["method"], "legacy_node_path")
        self.assertEqual(d["node_id"], 117)
        self.assertIsNone(d["serial"])
        self.assertTrue(d["reason"], "a fallback must say why it was taken")
        self.assertIn("deprecated", d["note"].lower())

    def test_node_id_and_serial_stay_distinct_identities(self):
        d = sn.choose_target(screencast_version=6, stream_props={"pipewire-serial": "246"},
                             node_id=117, supports_target_object=True)
        self.assertEqual((d["node_id"], d["serial"]), (117, "246"))
        self.assertNotEqual(str(d["node_id"]), d["serial"])
        # the node id must survive in provenance even when it is not the target
        self.assertEqual(d["method"], "target_object_serial")
        self.assertIsNotNone(d["node_id"])

    def test_the_decision_is_written_into_the_receipt(self):
        d = sn.choose_target(screencast_version=5, stream_props=self.PROPS_NO_SERIAL,
                             node_id=117, supports_target_object=True)
        for key in ("method", "reason", "note", "node_id", "serial", "target_object",
                    "screencast_version", "supports_target_object", "stream_props"):
            self.assertIn(key, d, key)
        self.assertEqual(d["screencast_version"], 5)
        self.assertEqual(d["stream_props"], self.PROPS_NO_SERIAL,
                         "the complete portal dictionary is retained, not a subset")
        self.assertEqual(json.loads(json.dumps(d)), d)

    def test_the_pipeline_fragment_matches_the_chosen_method(self):
        serial = sn.choose_target(screencast_version=6, stream_props=self.PROPS_WITH_SERIAL,
                                  node_id=117, supports_target_object=True)
        legacy = sn.choose_target(screencast_version=5, stream_props=self.PROPS_NO_SERIAL,
                                  node_id=117, supports_target_object=True)
        self.assertEqual(sn.target_pipeline_fragment(serial, fd=8), 'fd=8 target-object="246"')
        self.assertEqual(sn.target_pipeline_fragment(legacy, fd=8), "fd=8 path=117")

    def test_the_helper_does_not_hardcode_a_target_method(self):
        import ast as _ast
        src = (REPO / "research" / "digital_body_v0" / "capture_segment.py").read_text()
        self.assertIn("choose_target", src, "the helper must ask for the decision, not assume one")
        body = src[src.index("def _build_pipeline("):]
        body = body[: body.index("\ndef ")]
        self.assertNotIn("path={", body, "no unconditional node-path targeting")


class PortalRemoteProbeContract(unittest.TestCase):
    """The probe reads identity, not the owner's session. Its record shape is
    pinned here; its live behaviour is validated against a socket the probe
    itself opens, never against the host census, which is not evidence about a
    permission-scoped remote."""

    def test_the_property_allowlist_is_narrow_and_explicit(self):
        from research.digital_body_v0 import portal_remote_probe as prp
        self.assertEqual(
            prp.PROP_ALLOWLIST,
            ("object.serial", "node.name", "media.class", "node.id", "object.path"),
        )
        for leaky in ("application.name", "window.title", "media.title", "node.description"):
            self.assertNotIn(leaky, prp.PROP_ALLOWLIST, leaky)

    def test_a_global_record_carries_identity_and_no_interpretation(self):
        from research.digital_body_v0 import portal_remote_probe as prp
        rec = prp.registry_global_record(
            global_id=117, permissions=0o7, type_name="PipeWire:Interface:Node",
            version=3, props={"object.serial": "2461", "node.name": "screencast",
                              "media.class": "Stream/Output/Video"},
            observed_mono_ns=42,
        )
        self.assertEqual(rec["record_kind"], "pw_global")
        self.assertEqual(rec["global_id"], 117)
        self.assertEqual(rec["type_short"], "Node")
        self.assertEqual(rec["object_serial"], "2461")
        self.assertEqual(rec["node_name"], "screencast")
        self.assertEqual(rec["media_class"], "Stream/Output/Video")
        self.assertEqual(rec["observed_mono_ns"], 42)
        blob = json.dumps(rec).lower()
        for banned in ("important", "interesting", "salien", "content", "title"):
            self.assertNotIn(banned, blob, banned)

    def test_a_remove_record_is_its_own_kind_with_timing(self):
        from research.digital_body_v0 import portal_remote_probe as prp
        rec = prp.registry_remove_record(global_id=117, observed_mono_ns=99)
        self.assertEqual((rec["record_kind"], rec["global_id"], rec["observed_mono_ns"]),
                         ("pw_global_remove", 117, 99))

    def test_node_id_and_object_serial_are_never_conflated(self):
        from research.digital_body_v0 import portal_remote_probe as prp
        rec = prp.registry_global_record(
            global_id=117, permissions=0, type_name="PipeWire:Interface:Node", version=3,
            props={"object.serial": "2461"}, observed_mono_ns=0)
        self.assertEqual(rec["global_id"], 117)
        self.assertEqual(rec["object_serial"], "2461")
        self.assertNotEqual(str(rec["global_id"]), rec["object_serial"])

    def test_the_probe_uses_the_documented_connect_fd_contract(self):
        src = (REPO / "research" / "digital_body_v0" / "portal_remote_probe.py").read_text()
        self.assertIn("pw_context_connect_fd", src)
        self.assertIn("pw_core_sync", src, "a census must not race initial registry delivery")
        self.assertNotIn("pw_core_steal_fd", src, "not the first implementation, by instruction")
        self.assertNotIn("dup(", src, "one socket must not be handed to two PipeWire clients")

    def test_the_probe_writes_nothing_and_starts_no_stream(self):
        # read the code, not the prose: the docstring legitimately explains why
        # GstPipeWireDeviceProvider was rejected
        import ast as _ast
        tree = _ast.parse((REPO / "research" / "digital_body_v0" / "portal_remote_probe.py").read_text())
        imported, called = set(), set()
        for node in _ast.walk(tree):
            if isinstance(node, _ast.Import):
                imported.update(a.name.split(".")[0] for a in node.names)
            elif isinstance(node, _ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
            elif isinstance(node, _ast.Call):
                f = node.func
                if isinstance(f, _ast.Name):
                    called.add(f.id)
                elif isinstance(f, _ast.Attribute):
                    called.add(f.attr)
        for banned in ("gi", "gst"):
            self.assertNotIn(banned, {i.lower() for i in imported}, banned)
        for banned in ("open", "write_bytes", "write_text", "mkdir"):
            self.assertNotIn(banned, called, f"the observer must not call {banned}")
        self.assertFalse({c for c in called if c.startswith("pw_stream")},
                         "the observer must not start a stream")


class SerialTargetPreflight(unittest.TestCase):
    """A serial worth targeting is one two independent views of the same
    session both report. Disagreement, absence or ambiguity stops the run."""

    NODE = {"type_short": "Node", "global_id": 103, "object_serial": "1433",
            "node_name": "gnome-shell", "media_class": "Stream/Output/Video"}

    def _ident(self, snap, node_id=103):
        from research.digital_body_v0 import portal_remote_probe as prp
        return prp.target_identity(snap, portal_node_id=node_id)

    def test_a_single_matching_node_yields_an_identity(self):
        ident, reason = self._ident([{"type_short": "Core"}, self.NODE])
        self.assertIsNone(reason)
        self.assertEqual(ident, {"global_id": 103, "object_serial": "1433",
                                 "node_name": "gnome-shell",
                                 "media_class": "Stream/Output/Video"})

    def test_absence_and_ambiguity_are_refused_not_resolved(self):
        for snap, why in (
            ([{"type_short": "Core"}], "no_nodes_visible"),
            ([self.NODE, dict(self.NODE, global_id=104)], "ambiguous_2_nodes_visible"),
            ([dict(self.NODE, global_id=999)], "visible_node_is_not_the_portal_node"),
        ):
            with self.subTest(why=why):
                ident, reason = self._ident(snap)
                self.assertIsNone(ident)
                self.assertEqual(reason, why)

    def test_two_agreeing_remotes_match(self):
        from research.digital_body_v0 import portal_remote_probe as prp
        a, _ = self._ident([self.NODE]); b, _ = self._ident([dict(self.NODE)])
        cmp = prp.compare_remote_identities(a, b)
        self.assertTrue(cmp["matched"])
        self.assertEqual(cmp["differing_fields"], [])

    def test_any_differing_field_stops_the_experiment(self):
        from research.digital_body_v0 import portal_remote_probe as prp
        for field, other in (("object_serial", "9999"), ("global_id", 104),
                             ("node_name", "other"), ("media_class", "Stream/Input/Video")):
            with self.subTest(field=field):
                a, _ = self._ident([self.NODE])
                b, _ = self._ident([dict(self.NODE, **{field: other})],
                                   node_id=other if field == "global_id" else 103)
                cmp = prp.compare_remote_identities(a, b)
                self.assertFalse(cmp["matched"])
                self.assertEqual(prp.classify_serial_outcome(
                    preflight_matched=False, buffers=0, terminal=None,
                    reached_streaming=False)["case"], "S5")

    def test_a_missing_identity_on_either_remote_stops_it(self):
        from research.digital_body_v0 import portal_remote_probe as prp
        a, _ = self._ident([self.NODE])
        self.assertFalse(prp.compare_remote_identities(a, None)["matched"])
        self.assertFalse(prp.compare_remote_identities(None, a)["matched"])

    def test_the_outcome_tree_is_frozen(self):
        from research.digital_body_v0 import portal_remote_probe as prp
        c = prp.classify_serial_outcome
        self.assertEqual(c(preflight_matched=True, buffers=7, terminal=None,
                           reached_streaming=True)["case"], "S1")
        self.assertEqual(c(preflight_matched=True, buffers=0, terminal=None,
                           reached_streaming=True)["case"], "S2")
        self.assertEqual(c(preflight_matched=True, buffers=0,
                           terminal={"error_message": "stream error: target not found"},
                           reached_streaming=False)["case"], "S3")
        self.assertEqual(c(preflight_matched=True, buffers=0,
                           terminal={"error_message": "Internal data stream error."},
                           reached_streaming=False)["case"], "S4")
        self.assertEqual(c(preflight_matched=False, buffers=0, terminal=None,
                           reached_streaming=False)["case"], "S5")

    def test_the_diagnostic_sets_no_path_property(self):
        import ast as _ast
        src = (REPO / "research" / "digital_body_v0" / "serial_target_diagnostic.py").read_text()
        self.assertIn("target-object=", src)
        body = src[src.index("def _attempt"):]
        body = body[: body.index("\ndef ")]
        self.assertNotIn("path=", body, "target-object and path must not both be set")

    def test_the_diagnostic_never_reuses_a_serial_across_sessions(self):
        src = (REPO / "research" / "digital_body_v0" / "serial_target_diagnostic.py").read_text()
        self.assertNotIn("1433", src, "a serial must be rediscovered, never hardcoded")

    def test_the_diagnostic_does_not_touch_buffer_contents(self):
        src = (REPO / "research" / "digital_body_v0" / "serial_target_diagnostic.py").read_text()
        for banned in (".map(", "to_ndarray", "sha256", "write_bytes", "extract_dup"):
            self.assertNotIn(banned, src, f"the counter must not {banned}")


class SpaPodParsing(unittest.TestCase):
    """No `spa_` symbols are exported by libpipewire, so PODs are parsed from
    their documented binary form. The parser is pinned against hand-built PODs
    so a live misread cannot be mistaken for a source that offered nothing."""

    def _pod(self, t, body):
        import struct
        return struct.pack("<II", len(body), t) + body + b"\x00" * ((-len(body)) % 8)

    def _format_pod(self, *, fmt_id=8, modifier=False):
        import struct
        from research.digital_body_v0 import direct_pipewire_probe as dp
        prop = lambda k, v: struct.pack("<II", k, 0) + v
        idv = lambda v: self._pod(dp.SPA_TYPE_Id, struct.pack("<I", v))
        body = struct.pack("<II", dp.SPA_TYPE_OBJECT_Format, dp.SPA_PARAM_EnumFormat)
        body += prop(dp.SPA_FORMAT_mediaType, idv(dp.SPA_MEDIA_TYPE_video))
        body += prop(dp.SPA_FORMAT_mediaSubtype, idv(dp.SPA_MEDIA_SUBTYPE_raw))
        body += prop(dp.SPA_FORMAT_VIDEO_format, idv(fmt_id))
        if modifier:
            body += prop(dp.SPA_FORMAT_VIDEO_modifier,
                         self._pod(dp.SPA_TYPE_Long, struct.pack("<q", 0)))
        body += prop(dp.SPA_FORMAT_VIDEO_size,
                     self._pod(dp.SPA_TYPE_Rectangle, struct.pack("<II", 3440, 1440)))
        body += prop(dp.SPA_FORMAT_VIDEO_framerate,
                     self._pod(dp.SPA_TYPE_Fraction, struct.pack("<II", 60, 1)))
        return self._pod(dp.SPA_TYPE_Object, body)

    def test_a_format_object_parses_to_its_identity(self):
        from research.digital_body_v0 import direct_pipewire_probe as dp
        blob = self._format_pod()
        value, consumed = dp.parse_pod(blob, 0)
        self.assertEqual(consumed, len(blob))
        s = dp.summarize_format(value)
        self.assertTrue(s["is_format_object"])
        self.assertTrue(s["is_video_raw"])
        self.assertEqual(s["video_format_ids"], [8])
        self.assertEqual(s["video_format_names_best_effort"], ["BGRx"])
        self.assertEqual(s["size"], {"width": 3440, "height": 1440})
        self.assertEqual(s["framerate"], {"num": 60, "denom": 1})
        self.assertFalse(s["has_modifier"])

    def test_a_modifier_bearing_format_is_detected(self):
        from research.digital_body_v0 import direct_pipewire_probe as dp
        value, _ = dp.parse_pod(self._format_pod(modifier=True), 0)
        self.assertTrue(dp.summarize_format(value)["has_modifier"])

    def test_a_choice_pod_yields_every_alternative(self):
        import struct
        from research.digital_body_v0 import direct_pipewire_probe as dp
        child = struct.pack("<II", 4, dp.SPA_TYPE_Id)
        body = struct.pack("<II", 3, 0) + child  # Enum choice
        body += struct.pack("<I", 8) + b"\x00" * 4
        body += struct.pack("<I", 12) + b"\x00" * 4
        value, _ = dp.parse_pod(self._pod(dp.SPA_TYPE_Choice, body), 0)
        self.assertEqual(value["choice"], "Enum")
        self.assertEqual([v["id"] for v in value["values"]], [8, 12])

    def test_the_offer_prefers_modifier_free_raw_and_refuses_otherwise(self):
        from research.digital_body_v0 import direct_pipewire_probe as dp
        def entry(**kw):
            v, _ = dp.parse_pod(self._format_pod(**kw), 0)
            return {"summary": dp.summarize_format(v), "pod_hex": "00"}
        with_mod, without = entry(modifier=True), entry(modifier=False)
        chosen, refusal = dp.choose_raw_offer([with_mod, without])
        self.assertIs(chosen, without, "the modifier-free format is the one offered")
        self.assertIsNone(refusal)
        self.assertEqual(dp.choose_raw_offer([with_mod])[1],
                         "only_modifier_bearing_raw_formats_offered")
        self.assertEqual(dp.choose_raw_offer([])[1], "no_video_raw_format_offered")

    def test_the_consumer_never_maps_or_stores_buffer_data(self):
        import ast as _ast
        src = (REPO / "research" / "digital_body_v0" / "direct_consumer_diagnostic.py").read_text()
        probe = (REPO / "research" / "digital_body_v0" / "direct_pipewire_probe.py").read_text()
        for banned in ("string_at(d.data", "memmove", "sha256", "write_bytes"):
            self.assertNotIn(banned, src, f"the consumer must not use {banned}")
        # read the code, not the comment explaining why the flag is absent
        attrs = {n.attr for n in _ast.walk(_ast.parse(src)) if isinstance(n, _ast.Attribute)}
        self.assertNotIn("PW_STREAM_FLAG_MAP_BUFFERS", attrs,
                         "no mapped image memory may exist, even unread")
        self.assertIn("PW_STREAM_FLAG_AUTOCONNECT", attrs)
        called = set()
        for node in _ast.walk(_ast.parse(probe)):
            if isinstance(node, _ast.Call) and isinstance(node.func, _ast.Attribute):
                called.add(node.func.attr)
        self.assertNotIn("mmap", called)

    def test_buffer_facts_reads_descriptors_only(self):
        from research.digital_body_v0 import direct_pipewire_probe as dp
        import inspect
        src = inspect.getsource(dp.buffer_facts)
        for field in ("chunk", "maxsize", "stride"):
            self.assertIn(field, src)
        self.assertNotIn("string_at", src, "descriptors only, never the payload")


class TransportPayloadContract(unittest.TestCase):
    """`pw.transport_payload@1`. The allocation is not the payload, and the
    Slice 1A padding lesson applies one layer lower: an inconsistent chunk
    yields no identity at all."""

    def _pt(self):
        from research.digital_body_v0 import pw_transport as pt
        return pt

    def _ok(self, **over):
        base = dict(data_type=2, data_pointer_present=True, maxsize=100,
                    chunk_offset=0, chunk_size=100, chunk_flags=0)
        base.update(over)
        return self._pt().resolve_payload_ranges(**base)

    def test_the_simple_case_is_one_range(self):
        ranges, reason = self._ok()
        self.assertIsNone(reason)
        self.assertEqual(ranges, [(0, 100)])

    def test_a_nonzero_offset_is_honoured(self):
        ranges, reason = self._ok(chunk_offset=16, chunk_size=32)
        self.assertIsNone(reason)
        self.assertEqual(ranges, [(16, 32)])

    def test_a_chunk_smaller_than_the_allocation_is_honoured(self):
        ranges, _ = self._ok(chunk_size=40)
        self.assertEqual(ranges, [(0, 40)])

    def test_wraparound_yields_two_ranges_in_order(self):
        ranges, reason = self._ok(chunk_offset=90, chunk_size=25)
        self.assertIsNone(reason)
        self.assertEqual(ranges, [(90, 10), (0, 15)])
        self.assertEqual(sum(n for _s, n in ranges), 25)

    def test_wraparound_extraction_reassembles_in_order(self):
        pt = self._pt()
        alloc = bytes(range(100))
        ranges, _ = self._ok(chunk_offset=90, chunk_size=25)
        payload = pt.extract_payload(memoryview(alloc), ranges)
        self.assertEqual(payload, alloc[90:100] + alloc[0:15])
        self.assertEqual(len(payload), 25)

    def test_malformed_chunk_bounds_fail_closed(self):
        for over, why in (
            ({"chunk_size": 101}, "chunk_size_exceeds_allocation"),
            ({"chunk_offset": 100}, "chunk_offset_outside_allocation"),
            ({"chunk_offset": -1}, "chunk_offset_outside_allocation"),
            ({"chunk_size": 0}, "empty_chunk"),
            ({"maxsize": 0}, "zero_allocation"),
        ):
            with self.subTest(why=why):
                ranges, reason = self._ok(**over)
                self.assertIsNone(ranges)
                self.assertEqual(reason, why)

    def test_unsupported_memory_type_fails_closed(self):
        ranges, reason = self._ok(data_type=3)   # DmaBuf
        self.assertIsNone(ranges)
        self.assertEqual(reason, "unsupported_memory_type:DmaBuf")
        self.assertIsNone(self._ok(data_pointer_present=False)[0])

    def test_a_corrupted_chunk_is_refused(self):
        ranges, reason = self._ok(chunk_flags=1)
        self.assertIsNone(ranges)
        self.assertEqual(reason, "chunk_flagged_corrupted")

    def test_this_identity_is_not_the_slice_one_whole_buffer_hash(self):
        pt = self._pt()
        self.assertTrue(pt.payload_equals_whole_allocation(
            chunk_offset=0, chunk_size=100, maxsize=100))
        for over in ({"chunk_offset": 16}, {"chunk_size": 40}):
            kw = dict(chunk_offset=0, chunk_size=100, maxsize=100)
            kw.update(over)
            self.assertFalse(pt.payload_equals_whole_allocation(**kw))
        # and the hashes genuinely differ in the non-degenerate case
        alloc = bytes(range(100))
        ranges, _ = self._ok(chunk_offset=16, chunk_size=32)
        payload = pt.extract_payload(memoryview(alloc), ranges)
        self.assertNotEqual(pt.transport_payload_sha256(payload),
                            pt.transport_payload_sha256(alloc))


class SourceMetadataIsVerbatim(unittest.TestCase):
    def _hdr(self, *, flags=0, seq=7, pts=1234, dts_offset=-5, offset=0):
        import struct
        from research.digital_body_v0 import pw_transport as pt
        return pt.parse_meta_header(struct.pack("<IIqqQ", flags, offset, pts, dts_offset, seq))

    def test_header_fields_are_kept_exactly(self):
        h = self._hdr()
        self.assertTrue(h["present"])
        self.assertEqual((h["seq"], h["pts"], h["dts_offset"], h["offset"]), (7, 1234, -5, 0))

    def test_flag_names_are_decoded_without_interpretation(self):
        h = self._hdr(flags=(1 << 0) | (1 << 4))
        self.assertEqual(h["flag_names"], ["DISCONT", "GAP"])

    def test_a_corrupted_source_header_never_becomes_a_valid_frame(self):
        from research.digital_body_v0 import pw_transport as pt
        h = self._hdr(flags=1 << 1)
        self.assertEqual(pt.header_refuses_frame(h), "source_header_flagged_corrupted")
        self.assertIsNone(pt.header_refuses_frame(self._hdr()))

    def test_seq_is_never_called_a_display_refresh_count(self):
        h = self._hdr(seq=900)
        self.assertIn("not a display-refresh count", h["seq_semantics"])
        src = (REPO / "research" / "digital_body_v0" / "pw_transport.py").read_text().lower()
        for banned in ("frames_lost", "dropped_frames", "missed_frames"):
            self.assertNotIn(banned, src, banned)

    def test_an_absent_header_is_absent_not_zero(self):
        from research.digital_body_v0 import pw_transport as pt
        for raw in (None, b"", b"\x00" * 8):
            self.assertFalse(pt.parse_meta_header(raw)["present"])


class SamplingPolicyV0(unittest.TestCase):
    """At most one sensory record per scheduled slot; every other source buffer
    is uncounted by policy, never a missed observation."""

    def _pt(self):
        from research.digital_body_v0 import pw_transport as pt
        return pt

    def test_the_first_valid_buffer_in_the_slot_is_accepted(self):
        ok, why = self._pt().slot_accepts(slot_open_mono_ns=100, slot_deadline_mono_ns=200,
                                          already_answered=False, arrival_mono_ns=100)
        self.assertTrue(ok)
        self.assertEqual(why, "accepted_first_valid_in_slot")

    def test_a_second_buffer_in_the_same_slot_is_uncounted_not_missed(self):
        pt = self._pt()
        ok, why = pt.slot_accepts(slot_open_mono_ns=100, slot_deadline_mono_ns=200,
                                  already_answered=True, arrival_mono_ns=150)
        self.assertFalse(ok)
        self.assertEqual(why, pt.UNCOUNTED_BY_POLICY)

    def test_buffers_outside_any_open_slot_are_uncounted(self):
        pt = self._pt()
        for kw in ({"slot_open_mono_ns": None, "slot_deadline_mono_ns": None},
                   {"slot_open_mono_ns": 100, "slot_deadline_mono_ns": 200,
                    "arrival_mono_ns": 50}):
            base = dict(slot_open_mono_ns=100, slot_deadline_mono_ns=200,
                        already_answered=False, arrival_mono_ns=150)
            base.update(kw)
            ok, why = pt.slot_accepts(**base)
            self.assertFalse(ok)
            self.assertEqual(why, pt.UNCOUNTED_BY_POLICY)

    def test_a_buffer_after_the_deadline_is_its_own_reason(self):
        ok, why = self._pt().slot_accepts(slot_open_mono_ns=100, slot_deadline_mono_ns=200,
                                          already_answered=False, arrival_mono_ns=200)
        self.assertFalse(ok)
        self.assertEqual(why, "after_slot_deadline")


class BufferOwnershipAndCallbackDiscipline(unittest.TestCase):
    """PipeWire owns and recycles its pool. Everything the sensor keeps must be
    a copy made before requeue, and the callback must stay small."""

    def _src(self):
        return (REPO / "research" / "digital_body_v0" / "direct_acquisition.py").read_text()

    def _process_body(self):
        import ast as _ast
        for node in _ast.walk(_ast.parse(self._src())):
            if isinstance(node, _ast.FunctionDef) and node.name == "_on_process":
                return node
        self.fail("_on_process not found")

    def test_the_copy_happens_before_the_requeue(self):
        src = self._src()
        body = src[src.index("def _on_process"):]
        body = body[: body.index("\n    def ")]
        self.assertLess(body.index("_copy_payload"), body.index("pw_stream_queue_buffer"),
                        "the payload must be copied before the buffer is recycled")
        self.assertIn("finally:", body, "the buffer must be requeued unconditionally")

    def test_an_owned_copy_survives_reuse_of_the_source_memory(self):
        import ctypes as C
        from research.digital_body_v0 import pw_transport as pt
        arr = (C.c_ubyte * 64)(*range(64))
        ranges, _ = pt.resolve_payload_ranges(
            data_type=2, data_pointer_present=True, maxsize=64,
            chunk_offset=8, chunk_size=16, chunk_flags=0)
        owned = pt.extract_payload(memoryview(arr), ranges)
        before = pt.transport_payload_sha256(owned)
        for i in range(64):        # PipeWire recycles and overwrites the pool
            arr[i] = 0xFF
        self.assertEqual(owned, bytes(range(8, 24)), "the copy must not alias the pool")
        self.assertEqual(pt.transport_payload_sha256(owned), before)
        self.assertNotEqual(bytes(arr[8:24]), owned)

    def test_no_hashing_packing_or_disk_io_inside_the_callback(self):
        import ast as _ast
        node = self._process_body()
        called = set()
        for n in _ast.walk(node):
            if isinstance(n, _ast.Call):
                f = n.func
                called.add(f.attr if isinstance(f, _ast.Attribute) else
                           getattr(f, "id", ""))
        for banned in ("sha256", "transport_payload_sha256", "canonical_pack",
                       "encode_canonical_png", "write_text", "write_bytes",
                       "write_record", "open"):
            self.assertNotIn(banned, called,
                             f"{banned} must not run inside the process callback")

    def test_rt_process_is_not_set_and_map_buffers_is(self):
        import ast as _ast
        attrs = {n.attr for n in _ast.walk(_ast.parse(self._src()))
                 if isinstance(n, _ast.Attribute)}
        self.assertIn("PW_STREAM_FLAG_MAP_BUFFERS", attrs)
        self.assertIn("PW_STREAM_FLAG_AUTOCONNECT", attrs)
        self.assertNotIn("PW_STREAM_FLAG_RT_PROCESS", attrs,
                         "a callback that allocates must not claim real-time")

    def test_at_most_one_sensory_record_per_slot(self):
        from research.digital_body_v0 import pw_transport as pt
        answered = False
        accepted = 0
        for arrival in (100, 110, 120, 130):     # four source buffers, one slot
            ok, why = pt.slot_accepts(slot_open_mono_ns=100, slot_deadline_mono_ns=200,
                                      already_answered=answered, arrival_mono_ns=arrival)
            if ok:
                accepted += 1
                answered = True
            else:
                self.assertEqual(why, pt.UNCOUNTED_BY_POLICY)
        self.assertEqual(accepted, 1, "a slot is answered once")

    def test_unsampled_buffers_are_policy_unobserved_not_missed_samples(self):
        from research.digital_body_v0 import pw_transport as pt
        self.assertEqual(pt.UNCOUNTED_BY_POLICY, "UNCOUNTED_BY_POLICY")
        self.assertNotIn("missed", pt.UNCOUNTED_BY_POLICY.lower())
        # and the vocabulary keeps them apart
        self.assertIn("missed_sample", sn.MISS_CLASSES)
        self.assertNotIn(pt.UNCOUNTED_BY_POLICY, sn.MISS_CLASSES)


class CanonicalFromDirectBackend(unittest.TestCase):
    def _frame(self, payload, *, stride, dtype=2):
        from research.digital_body_v0 import direct_acquisition as da
        return da.SelectedFrame(
            payload=payload, facts={"datas": []}, header={"present": False},
            arrival_mono_ns=1, arrival_wall_ns=2, slot=0, delivery_sequence=1,
            ranges=[(0, len(payload))],
            block={"type": dtype, "maxsize": len(payload),
                   "chunk": {"offset": 0, "size": len(payload), "stride": stride,
                             "flags": 0}})

    def test_a_padded_bgrx_frame_packs_canonically(self):
        from research.digital_body_v0 import direct_acquisition as da
        # 2x2 BGRx with 4 padding bytes per row — the Slice 1A vector
        payload = TRANSPORT
        frame = self._frame(payload, stride=STRIDE)
        packed, digest, reason = da.canonical_from_selected(
            frame, negotiated={"video_format_names_best_effort": ["BGRx"],
                               "size": {"width": W, "height": H}})
        self.assertIsNone(reason)
        self.assertEqual(packed, CANONICAL)
        self.assertEqual(digest, _sha(CANONICAL))

    def test_inconsistent_layout_refuses_rather_than_guesses(self):
        from research.digital_body_v0 import direct_acquisition as da
        neg = {"video_format_names_best_effort": ["BGRx"], "size": {"width": W, "height": H}}
        for frame, why in (
            (self._frame(TRANSPORT[:8], stride=STRIDE), "payload_shorter_than_declared_layout"),
            (self._frame(TRANSPORT, stride=0), "stride_unavailable_from_chunk"),
        ):
            with self.subTest(why=why):
                packed, digest, reason = da.canonical_from_selected(frame, negotiated=neg)
                self.assertIsNone(packed)
                self.assertIsNone(digest)
                self.assertEqual(reason, why)

    def test_an_unsupported_format_or_missing_geometry_refuses(self):
        from research.digital_body_v0 import direct_acquisition as da
        frame = self._frame(TRANSPORT, stride=STRIDE)
        self.assertEqual(da.canonical_from_selected(
            frame, negotiated={"video_format_names_best_effort": ["NV12"],
                               "size": {"width": W, "height": H}})[2],
            "unsupported_pixel_format:NV12")
        self.assertEqual(da.canonical_from_selected(frame, negotiated={})[2],
                         "negotiated_format_incomplete")

    def test_the_sensed_record_names_its_own_transport_contract(self):
        from research.digital_body_v0 import direct_acquisition as da
        from research.digital_body_v0 import pw_transport as pt
        frame = self._frame(TRANSPORT, stride=STRIDE)
        rec = da.sensed_record(
            frame, sensor_id="s", segment_id="g",
            negotiated={"video_format_names_best_effort": ["BGRx"],
                        "size": {"width": W, "height": H}},
            slot_scheduled_mono_ns=1, slot_deadline_mono_ns=2,
            canonical_sha256=_sha(CANONICAL), canonical_reason=None,
            retained_transport=False, retained_canonical=True,
            stored_ref={"canonical": "canonical/000000.png"},
            retention_policy_id="policy.sensor_truth@1")
        self.assertEqual(rec["standing"], "SENSED")
        self.assertEqual(rec["provenance_class"], "research")
        self.assertEqual(rec["acquisition_backend"], "direct_pipewire")
        self.assertEqual(rec["transport_payload_contract"], pt.TRANSPORT_PAYLOAD_CONTRACT)
        self.assertEqual(rec["transport_payload_sha256"], _sha(TRANSPORT))
        self.assertIsNone(rec["transport_buffer_sha256"],
                          "the historical whole-buffer field is not reused with new meaning")
        self.assertNotEqual(rec["standing"], "MAEZ-ACQUIRED")


class VerifierChecksThePromiseTheRecordMade(unittest.TestCase):
    def test_a_payload_record_is_verified_against_the_payload_contract(self):
        import tempfile
        from research.digital_body_v0 import pw_transport as pt
        with tempfile.TemporaryDirectory() as d:
            seg = Path(d) / "seg"
            (seg / "transport").mkdir(parents=True)
            (seg / "transport" / "000000.bin").write_bytes(TRANSPORT)
            rec = _make_record(
                transport_buffer_sha256=None,
                transport_payload_sha256=_sha(TRANSPORT),
                transport_payload_contract=pt.TRANSPORT_PAYLOAD_CONTRACT,
                retained_canonical=False,
                stored_ref={"transport": "transport/000000.bin"})
            (seg / "frames.jsonl").write_text(json.dumps(rec) + "\n", encoding="utf-8")
            report = sn.verify_segment(seg)
            self.assertTrue(report["ok"], report)
            self.assertEqual(report["transport_verified"], 1)

    def test_a_payload_mismatch_names_the_payload_field(self):
        import tempfile
        from research.digital_body_v0 import pw_transport as pt
        with tempfile.TemporaryDirectory() as d:
            seg = Path(d) / "seg"
            (seg / "transport").mkdir(parents=True)
            (seg / "transport" / "000000.bin").write_bytes(TRANSPORT[:-1] + b"\x00")
            rec = _make_record(
                transport_buffer_sha256=None,
                transport_payload_sha256=_sha(TRANSPORT),
                transport_payload_contract=pt.TRANSPORT_PAYLOAD_CONTRACT,
                retained_canonical=False,
                stored_ref={"transport": "transport/000000.bin"})
            (seg / "frames.jsonl").write_text(json.dumps(rec) + "\n", encoding="utf-8")
            report = sn.verify_segment(seg)
            self.assertFalse(report["ok"])
            self.assertIn("transport_payload_sha256", report["failures"][0]["reason"])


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

    def test_an_empty_segment_never_qualifies(self):
        import tempfile
        from research.digital_body_v0 import sensor_truth as st
        with tempfile.TemporaryDirectory() as d:
            seg = Path(d) / "seg-empty"
            seg.mkdir()
            self.assertFalse(sn.verify_segment(seg)["ok"])
            rep = st.report(seg)
            self.assertNotIn("ok", rep, "the undifferentiated ok is gone")
            self.assertFalse(rep["standings"]["sensor_truth_pass"])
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
