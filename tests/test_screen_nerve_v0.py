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
        # extended 2026-09-13: the direct PipeWire backend reads the stride the
        # source wrote into spa_chunk for that buffer. It is a fourth, distinct
        # mechanism appended to the frozen order, not a rename of an existing
        # one, so a future SPA video-meta stride stays separable from it.
        self.assertEqual(
            sn.STRIDE_SOURCES,
            ("video_meta", "video_info_from_caps", "derived.packed_exact@1",
             "spa_chunk.stride"),
        )
        self.assertEqual(sn.STRIDE_SOURCE_SPA_CHUNK, "spa_chunk.stride")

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


#: A fixated negotiated format in the shape the direct backend records, in
#: both the bare and the singleton-wrapped form. SPA transmits either; they
#: denote the same settled value and must canonicalize identically.
_NEG = {"video_format_ids": [8], "video_format_names_best_effort": ["BGRx"],
        "size": {"width": W, "height": H}, "framerate": {"num": 0, "denom": 1}}
_NEG_WRAPPED = {
    "format_raw": {"choice": "None", "flags": 0, "values": [{"id": 8}]},
    "video_format_ids": [8], "video_format_names_best_effort": ["BGRx"],
    "size": {"choice": "None", "flags": 0, "values": [{"width": W, "height": H}]},
    "framerate": {"choice": "None", "flags": 0, "values": [{"num": 0, "denom": 1}]},
}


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
        packed, digest, reason = da.canonical_from_selected(frame, negotiated=_NEG)
        self.assertIsNone(reason)
        self.assertEqual(packed, CANONICAL)
        self.assertEqual(digest, _sha(CANONICAL))

    def test_the_bare_and_wrapped_forms_of_the_same_format_pack_identically(self):
        from research.digital_body_v0 import direct_acquisition as da
        frame = self._frame(TRANSPORT, stride=STRIDE)
        bare = da.canonical_from_selected(frame, negotiated=_NEG)
        wrapped = da.canonical_from_selected(frame, negotiated=_NEG_WRAPPED)
        self.assertEqual(bare, wrapped)
        self.assertIsNone(wrapped[2])

    def test_inconsistent_layout_refuses_rather_than_guesses(self):
        from research.digital_body_v0 import direct_acquisition as da
        for frame, why in (
            (self._frame(TRANSPORT[:8], stride=STRIDE), "payload_shorter_than_declared_layout"),
            (self._frame(TRANSPORT, stride=0), "stride:chunk_stride_not_positive:0"),
        ):
            with self.subTest(why=why):
                packed, digest, reason = da.canonical_from_selected(frame, negotiated=_NEG)
                self.assertIsNone(packed)
                self.assertIsNone(digest)
                self.assertEqual(reason, why)

    def test_an_unsupported_format_or_missing_geometry_refuses(self):
        from research.digital_body_v0 import direct_acquisition as da
        frame = self._frame(TRANSPORT, stride=STRIDE)
        # id 2 is I420: a real SPA format this packing does not implement
        self.assertEqual(da.canonical_from_selected(
            frame, negotiated=dict(_NEG, video_format_ids=[2]))[2],
            "format:unsupported_pixel_format:I420")
        self.assertEqual(da.canonical_from_selected(frame, negotiated={})[2],
                         "format:value_absent")
        self.assertTrue(da.canonical_from_selected(
            frame, negotiated=dict(_NEG, size=None))[2].startswith("size:"))

    def test_the_sensed_record_names_its_own_transport_contract(self):
        from research.digital_body_v0 import direct_acquisition as da
        from research.digital_body_v0 import pw_transport as pt
        frame = self._frame(TRANSPORT, stride=STRIDE)
        rec = da.sensed_record(
            frame, sensor_id="s", segment_id="g",
            negotiated=_NEG,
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
        self.assertEqual((rec["width"], rec["height"]), (W, H))
        self.assertEqual(rec["pixel_format"], "BGRx")
        self.assertEqual(rec["stride_source"], "spa_chunk.stride")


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
        # by IMPORT, not by text: the promoted body machinery names the screen-nerve
        # record contract (`screen_nerve.v0.1`, its clock domain) as identifiers it
        # references; it may never import the research nerve or name its root
        import ast as _ast
        hits = []
        for sub in ("core", "daemon", "skills", "memory"):
            for path in (REPO / sub).rglob("*.py"):
                text = path.read_text(encoding="utf-8", errors="replace")
                if "local/digital_body_v0" in text:
                    hits.append(f"{path.relative_to(REPO)}: names the research root")
                for node in _ast.walk(_ast.parse(text)):
                    mods = ([a.name for a in node.names] if isinstance(node, _ast.Import)
                            else [node.module] if isinstance(node, _ast.ImportFrom) and node.module else [])
                    hits += [f"{path.relative_to(REPO)} imports {m}" for m in mods if m.startswith("research")]
        self.assertEqual(hits, [], "canonical code must not import the research nerve")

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


# ---------------------------------------------------------------------------
# Canonicalization closure: the generic SPA fixated-value contract
# ---------------------------------------------------------------------------
FIXTURE = json.loads(
    (REPO / "tests" / "fixtures" / "spa_fixated_format_v5.json").read_text(encoding="utf-8")
)


def _choice(kind, values, flags=0):
    return {"choice": kind, "flags": flags, "values": list(values)}


class SpaFixatedValueContract(unittest.TestCase):
    """One mechanical rule for reading a negotiated SPA value.

    A fixated negotiated format may present a value bare or wrapped in a
    singleton `Choice`. Those are mechanically the same value and unwrapping
    chooses nothing. Every other shape — a range, a step, a flag set, a
    multi-member enumeration — would require SELECTING a value, and selection
    is not canonicalization. Those fail closed with a reason.
    """

    def setUp(self):
        from research.digital_body_v0 import direct_pipewire_probe as dp
        self.dp = dp

    # -- the shape of the contract itself -----------------------------------
    def test_the_fixatable_choice_types_are_closed_and_exclude_ranges(self):
        self.assertEqual(self.dp.FIXATABLE_CHOICE_TYPES, ("None", "Enum"))
        self.assertEqual(self.dp.NON_FIXATABLE_CHOICE_TYPES, ("Range", "Step", "Flags"))
        self.assertEqual(
            set(self.dp.FIXATABLE_CHOICE_TYPES) & set(self.dp.NON_FIXATABLE_CHOICE_TYPES),
            set(),
        )

    def test_every_refusal_reason_comes_from_the_closed_vocabulary(self):
        bad = [
            None,
            _choice("None", []),
            _choice("None", [{"width": 1, "height": 1}, {"width": 2, "height": 2}]),
            _choice("Range", [{"width": 1, "height": 1}] * 3),
            _choice("Step", [{"width": 1, "height": 1}] * 4),
            _choice("Flags", [{"width": 1, "height": 1}]),
            _choice(77, [{"width": 1, "height": 1}]),
        ]
        for value in bad:
            got, why = self.dp.resolve_fixated_value(value)
            self.assertIsNone(got, repr(value))
            self.assertIn(str(why).split(":")[0], self.dp.FIXATION_REASONS, why)

    # -- what resolves ------------------------------------------------------
    def test_a_bare_value_resolves_to_itself(self):
        rect = {"width": 640, "height": 480}
        self.assertEqual(self.dp.resolve_fixated_value(rect), (rect, None))
        self.assertEqual(self.dp.resolve_fixated_value(7), (7, None))

    def test_a_singleton_choice_none_resolves_to_its_one_contained_value(self):
        rect = {"width": 3440, "height": 1440}
        self.assertEqual(self.dp.resolve_fixated_value(_choice("None", [rect])), (rect, None))

    def test_a_single_member_enumeration_resolves_because_nothing_is_selected(self):
        self.assertEqual(self.dp.resolve_fixated_value(_choice("Enum", [{"id": 8}])),
                         ({"id": 8}, None))

    def test_the_same_contract_applies_to_ids_rectangles_and_fractions(self):
        self.assertEqual(self.dp.resolve_id(_choice("None", [{"id": 8}])), (8, None))
        self.assertEqual(self.dp.resolve_rectangle(_choice("None", [{"width": 3, "height": 4}])),
                         ({"width": 3, "height": 4}, None))
        self.assertEqual(self.dp.resolve_fraction(_choice("None", [{"num": 60, "denom": 1}])),
                         ({"num": 60, "denom": 1}, None))

    def test_a_zero_numerator_framerate_is_a_real_reading_not_a_malformed_one(self):
        # a screencast source legitimately negotiates 0/1 — variable rate.
        self.assertEqual(self.dp.resolve_fraction(_choice("None", [{"num": 0, "denom": 1}])),
                         ({"num": 0, "denom": 1}, None))

    # -- what fails closed --------------------------------------------------
    def test_an_empty_choice_yields_no_value(self):
        got, why = self.dp.resolve_fixated_value(_choice("None", []))
        self.assertIsNone(got)
        self.assertTrue(str(why).startswith("empty_choice"), why)

    def test_a_multi_value_choice_none_is_not_mechanically_fixated(self):
        got, why = self.dp.resolve_fixated_value(
            _choice("None", [{"width": 1, "height": 1}, {"width": 2, "height": 2}]))
        self.assertIsNone(got)
        self.assertTrue(str(why).startswith("choice_not_singleton"), why)

    def test_a_range_never_resolves_even_though_it_carries_a_default_first(self):
        # SPA writes [default, min, max]. Returning the default would be
        # CHOOSING a preferred value to make canonicalization succeed.
        rng = _choice("Range", [{"width": 3440, "height": 1440},
                                {"width": 1, "height": 1},
                                {"width": 8192, "height": 4320}])
        got, why = self.dp.resolve_fixated_value(rng)
        self.assertIsNone(got)
        self.assertEqual(why, "not_fixated_choice:Range")

    def test_a_degenerate_range_whose_bounds_coincide_still_does_not_resolve(self):
        rect = {"width": 3440, "height": 1440}
        got, why = self.dp.resolve_fixated_value(_choice("Range", [rect, rect, rect]))
        self.assertIsNone(got, "a range is a range; collapsing it is a selection")
        self.assertEqual(why, "not_fixated_choice:Range")

    def test_a_multi_member_enumeration_does_not_resolve(self):
        got, why = self.dp.resolve_fixated_value(_choice("Enum", [{"id": 7}, {"id": 8}]))
        self.assertIsNone(got)
        self.assertTrue(str(why).startswith("choice_not_singleton"), why)

    def test_step_and_flags_choices_do_not_resolve(self):
        for kind in ("Step", "Flags"):
            got, why = self.dp.resolve_fixated_value(_choice(kind, [{"id": 8}]))
            self.assertIsNone(got, kind)
            self.assertEqual(why, f"not_fixated_choice:{kind}")

    def test_an_unsupported_choice_type_fails_closed_rather_than_being_guessed(self):
        got, why = self.dp.resolve_fixated_value(_choice(77, [{"id": 8}]))
        self.assertIsNone(got)
        self.assertTrue(str(why).startswith("unsupported_choice_type"), why)

    def test_a_malformed_rectangle_yields_no_geometry(self):
        for bad in ({"width": 0, "height": 1440}, {"width": 3440}, {"width": "3440", "height": 1},
                    {"width": -1, "height": 1}):
            got, why = self.dp.resolve_rectangle(_choice("None", [bad]))
            self.assertIsNone(got, repr(bad))
            self.assertIn(str(why).split(":")[0], self.dp.FIXATION_REASONS, why)

    def test_a_malformed_fraction_yields_no_rate(self):
        for bad in ({"num": 60, "denom": 0}, {"denom": 1}, {"num": -1, "denom": 1}):
            got, why = self.dp.resolve_fraction(_choice("None", [bad]))
            self.assertIsNone(got, repr(bad))
            self.assertIn(str(why).split(":")[0], self.dp.FIXATION_REASONS, why)

    def test_a_resolver_refuses_a_value_of_the_wrong_kind_instead_of_coercing_it(self):
        got, why = self.dp.resolve_rectangle(_choice("None", [{"num": 60, "denom": 1}]))
        self.assertIsNone(got)
        self.assertTrue(str(why).startswith("wrong_value_kind"), why)

    def test_an_absent_value_is_absent_not_zero(self):
        self.assertEqual(self.dp.resolve_fixated_value(None), (None, "value_absent"))


class TheRealNegotiatedFormatIsFrozen(unittest.TestCase):
    """The exact format the 2026-09-13 real-pixel run negotiated, pinned.

    This is a mechanical regression fixture. No pixel content is read and no
    semantic property of the image is asserted — only that the declared
    layout resolves to the geometry the transport bytes actually have.
    """

    def setUp(self):
        from research.digital_body_v0 import direct_pipewire_probe as dp
        from research.digital_body_v0 import direct_acquisition as da
        self.dp, self.da = dp, da
        self.neg = FIXTURE["negotiated_format"]
        self.chunk = FIXTURE["chunk"]

    def test_the_fixture_is_the_wrapped_shape_that_defeated_the_first_run(self):
        self.assertEqual(self.neg["size"]["choice"], "None")
        self.assertEqual(self.neg["size"]["values"], [{"width": 3440, "height": 1440}])
        self.assertEqual(self.neg["video_format_names_best_effort"], ["BGRx"])
        self.assertEqual(self.chunk["stride"], 13760)
        self.assertEqual(FIXTURE["payload_bytes"], 19814400)

    def test_the_wrapped_size_resolves_mechanically_to_the_real_geometry(self):
        rect, why = self.dp.resolve_rectangle(self.neg["size"])
        self.assertIsNone(why)
        self.assertEqual(rect, {"width": 3440, "height": 1440})

    def test_the_wrapped_framerate_resolves_too(self):
        rate, why = self.dp.resolve_fraction(self.neg["framerate"])
        self.assertIsNone(why)
        self.assertEqual(rate, {"num": 0, "denom": 1})

    def test_the_declared_layout_accounts_for_every_transport_byte(self):
        w, h, stride = 3440, 1440, 13760
        self.assertEqual(stride, w * 4, "BGRx packed rows: 4 bytes per pixel")
        self.assertEqual((h - 1) * stride + w * 4, FIXTURE["payload_bytes"])
        self.assertEqual(h * stride, FIXTURE["payload_bytes"])
        self.assertEqual(w * h * 3, FIXTURE["expected"]["canonical_rgb8_bytes"])

    def test_the_offer_range_is_correctly_refused_by_the_same_contract(self):
        got, why = self.dp.resolve_rectangle(FIXTURE["offer_summary_size"])
        self.assertIsNone(got, "an EnumFormat range must not be read as a negotiated size")
        self.assertEqual(why, "not_fixated_choice:Range")

    def test_the_frozen_format_canonicalizes_end_to_end_without_inspecting_pixels(self):
        frame = self.da.SelectedFrame(
            payload=bytes(FIXTURE["payload_bytes"]), facts={"datas": []},
            header={"present": False}, arrival_mono_ns=1, arrival_wall_ns=1, slot=0,
            delivery_sequence=1, ranges=[(0, FIXTURE["payload_bytes"])],
            block={"chunk": dict(self.chunk), "type": 2, "maxsize": FIXTURE["payload_bytes"]})
        packed, sha, reason = self.da.canonical_from_selected(frame, negotiated=self.neg)
        self.assertIsNone(reason)
        self.assertEqual(len(packed), FIXTURE["expected"]["canonical_rgb8_bytes"])
        self.assertEqual(sha, hashlib.sha256(packed).hexdigest())

    def test_a_non_fixated_size_refuses_canonicalization_and_names_the_field(self):
        neg = dict(self.neg, size=FIXTURE["offer_summary_size"])
        frame = self.da.SelectedFrame(
            payload=bytes(1024), facts={"datas": []}, header={"present": False},
            arrival_mono_ns=1, arrival_wall_ns=1, slot=0, delivery_sequence=1,
            ranges=[(0, 1024)], block={"chunk": dict(self.chunk), "type": 2, "maxsize": 1024})
        packed, sha, reason = self.da.canonical_from_selected(frame, negotiated=neg)
        self.assertIsNone(packed)
        self.assertIsNone(sha)
        self.assertTrue(str(reason).startswith("size:"), reason)


class StrideProvenanceNamesTheMechanism(unittest.TestCase):
    """A stride read out of `spa_chunk.stride` is not a stride read from a
    video meta. Both are honest; they are different mechanisms and the record
    must say which one it used."""

    def setUp(self):
        from research.digital_body_v0 import direct_acquisition as da
        self.da = da

    def test_the_vocabulary_gained_the_chunk_mechanism_and_kept_video_meta(self):
        self.assertIn("spa_chunk.stride", sn.STRIDE_SOURCES)
        self.assertIn("video_meta", sn.STRIDE_SOURCES)
        self.assertNotEqual("spa_chunk.stride", "video_meta")

    def test_the_direct_backend_reads_the_chunk_and_says_so(self):
        stride, source, why = self.da.stride_from_chunk({"stride": 13760})
        self.assertIsNone(why)
        self.assertEqual(stride, 13760)
        self.assertEqual(source, "spa_chunk.stride")
        self.assertIn(source, sn.STRIDE_SOURCES)

    def test_an_absent_or_nonpositive_chunk_stride_is_unknown_not_derived(self):
        for chunk in ({}, {"stride": 0}, {"stride": -4}, {"stride": None}):
            stride, source, why = self.da.stride_from_chunk(chunk)
            self.assertIsNone(stride, repr(chunk))
            self.assertIsNone(source, repr(chunk))
            self.assertTrue(why)

    def test_a_record_built_from_a_chunk_stride_never_claims_video_meta(self):
        import ast as _ast
        src = (REPO / "research" / "digital_body_v0" / "direct_acquisition.py").read_text()
        literals = {n.value for n in _ast.walk(_ast.parse(src))
                    if isinstance(n, _ast.Constant) and isinstance(n.value, str)}
        self.assertFalse(
            any("video_meta" in lit for lit in literals),
            "the direct backend has no video meta to read a stride from")

    def test_the_stride_source_is_carried_into_the_sensed_record(self):
        rec = sn.frame_record(
            sensor_id="s", segment_id="g", delivery_sequence=0,
            width=3440, height=1440, pixel_format="BGRx",
            stride_bytes=13760, stride_source="spa_chunk.stride")
        self.assertEqual(rec["stride_source"], "spa_chunk.stride")


class MechanicalDerivativesNeverRestandHistory(unittest.TestCase):
    """A later mechanical re-reading of retained bytes is its own artifact.

    It carries `standing: MECHANICAL`, names the SENSED record it derives
    from, and adds nothing to that record. History is append-only.
    """

    def test_a_derivative_record_links_back_and_stands_on_its_own(self):
        rec = sn.mechanical_derivative_record(
            segment_id="direct-x", source_delivery_sequence=0,
            source_sample_slot_sequence=0,
            transport_payload_sha256="a" * 64,
            transport_payload_contract="pw.transport_payload@1",
            width=3440, height=1440, pixel_format="BGRx",
            stride_bytes=13760, stride_source="spa_chunk.stride",
            canonical_pixel_sha256="b" * 64, canonical_bytes=14860800,
            geometry_source="spa.fixated_value@1")
        self.assertEqual(rec["standing"], "MECHANICAL")
        self.assertEqual(rec["record_kind"], "mechanical_derivative")
        self.assertEqual(rec["provenance_class"], sn.PROVENANCE_RESEARCH)
        self.assertEqual(rec["derives_from"]["transport_payload_sha256"], "a" * 64)
        self.assertEqual(rec["derives_from"]["segment_id"], "direct-x")
        self.assertEqual(rec["canon_pack_id"], sn.CANON_PACK_ID)

    def test_a_derivative_refuses_a_stride_whose_mechanism_is_not_named(self):
        with self.assertRaises(ValueError):
            sn.mechanical_derivative_record(
                segment_id="direct-x", source_delivery_sequence=0,
                source_sample_slot_sequence=0,
                transport_payload_sha256="a" * 64,
                transport_payload_contract="pw.transport_payload@1",
                width=1, height=1, pixel_format="BGRx",
                stride_bytes=4, stride_source="because_it_looked_right",
                canonical_pixel_sha256="b" * 64, canonical_bytes=3,
                geometry_source="spa.fixated_value@1")

    def test_a_derivative_refuses_to_claim_a_standing_it_was_not_given(self):
        with self.assertRaises(ValueError):
            sn.mechanical_derivative_record(
                segment_id="direct-x", source_delivery_sequence=0,
                source_sample_slot_sequence=0,
                transport_payload_sha256="a" * 64,
                transport_payload_contract="pw.transport_payload@1",
                width=1, height=1, pixel_format="BGRx",
                stride_bytes=4, stride_source="spa_chunk.stride",
                canonical_pixel_sha256="b" * 64, canonical_bytes=3,
                geometry_source="spa.fixated_value@1", standing="SENSED")




class MechanicalReplayIsReadOnly(unittest.TestCase):
    """Re-reading retained bytes under a corrected contract must produce a NEW
    artifact and leave the old one exactly as it was."""

    def _segment(self, root, *, negotiated, payload=TRANSPORT, stride=STRIDE,
                 stride_source="video_meta", recorded_sha=None):
        from research.digital_body_v0 import pw_transport as pt
        seg = root / "segments" / "seg-under-test"
        (seg / "transport").mkdir(parents=True)
        (seg / "transport" / "000000.bin").write_bytes(payload)
        rec = sn.frame_record(
            sensor_id="pw:node1", segment_id="seg-under-test", delivery_sequence=0,
            sample_slot_sequence=0, dequeue_mono_ns=1, dequeue_wall_ns=2,
            # the historical row: geometry unknown, canonical identity absent,
            # stride mechanism mislabelled. None of it may be edited.
            width=None, height=None, pixel_format="BGRx",
            stride_bytes=stride, stride_source=stride_source,
            buffer_size_bytes=len(payload),
            transport_payload_sha256=recorded_sha or _sha(payload),
            transport_payload_contract=pt.TRANSPORT_PAYLOAD_CONTRACT,
            canonical_pixel_sha256=None,
            canonical_pack_reason="negotiated_format_incomplete",
            retained_transport=True, retained_canonical=False,
            stored_ref={"transport": "transport/000000.bin"},
            retention_policy_id="policy.direct_sensor_truth@1",
            acquisition_backend="direct_pipewire", standing="SENSED",
            spa_data_blocks=[{"type": 2, "maxsize": len(payload),
                              "chunk": {"offset": 0, "size": len(payload),
                                        "stride": stride, "flags": 0}}])
        (seg / "frames.jsonl").write_text(json.dumps(rec) + "\n", encoding="utf-8")
        (seg / "report.json").write_text(
            json.dumps({"segment_id": "seg-under-test", "negotiated": negotiated}),
            encoding="utf-8")
        return seg

    def _replay(self, **kw):
        import tempfile
        from research.digital_body_v0 import canonical_replay as cr
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "digital_body_v0"
            root.mkdir()
            with mock.patch.object(sn, "RESEARCH_ROOT", root):
                seg = self._segment(root, **kw)
                before = (seg / "frames.jsonl").read_bytes()
                report = cr.replay_segment(seg, out_dir=root / "derivatives" / "r1")
                after = (seg / "frames.jsonl").read_bytes()
                derived = sn.read_records(root / "derivatives" / "r1" / "derivatives.jsonl")
                return report, derived, before, after

    def test_a_wrapped_negotiated_format_now_replays_to_a_mechanical_derivative(self):
        report, derived, _, _ = self._replay(negotiated=_NEG_WRAPPED)
        self.assertEqual(report["derivatives_written"], 1)
        self.assertEqual(report["refused"], [])
        for key, count in report["verification_counts"].items():
            self.assertEqual(count, 1, key)
        rec = derived[0]
        self.assertEqual(rec["standing"], "MECHANICAL")
        self.assertEqual(rec["record_kind"], "mechanical_derivative")
        self.assertEqual(rec["canonical_pixel_sha256"], _sha(CANONICAL))
        self.assertEqual(rec["canonical_bytes"], W * H * 3)
        self.assertEqual((rec["width"], rec["height"]), (W, H))
        self.assertEqual(rec["derives_from"]["transport_payload_sha256"], _sha(TRANSPORT))
        self.assertEqual(rec["derives_from"]["standing"], "SENSED")

    def test_the_derivative_names_the_chunk_mechanism_not_the_historical_label(self):
        _, derived, _, _ = self._replay(negotiated=_NEG_WRAPPED)
        self.assertEqual(derived[0]["stride_source"], "spa_chunk.stride")

    def test_the_source_segment_is_byte_identical_afterwards(self):
        report, _, before, after = self._replay(negotiated=_NEG_WRAPPED)
        self.assertTrue(report["source_segment_unchanged"])
        self.assertEqual(before, after)
        self.assertEqual(report["source_fingerprint_before"],
                         report["source_fingerprint_after"])

    def test_no_canonical_identity_is_backfilled_into_the_sensed_row(self):
        _, _, _, after = self._replay(negotiated=_NEG_WRAPPED)
        row = json.loads(after.decode("utf-8").strip())
        self.assertIsNone(row["canonical_pixel_sha256"])
        self.assertEqual(row["canonical_pack_reason"], "negotiated_format_incomplete")
        self.assertEqual(row["standing"], "SENSED")
        self.assertEqual(row["stride_source"], "video_meta",
                         "the historical row keeps the label it was written with")

    def test_a_non_fixated_recorded_format_refuses_every_frame(self):
        rng = {"choice": "Range", "flags": 0,
               "values": [{"width": W, "height": H}] * 3}
        report, derived, _, _ = self._replay(
            negotiated=dict(_NEG_WRAPPED, size=rng))
        self.assertEqual(report["derivatives_written"], 0)
        self.assertEqual(derived, [])
        self.assertTrue(report["refused"][0]["reason"].startswith("geometry:size:"),
                        report["refused"])

    def test_a_payload_that_no_longer_reproduces_its_hash_derives_nothing(self):
        # the receipt promises the original bytes; the file no longer has them
        report, derived, _, _ = self._replay(
            negotiated=_NEG_WRAPPED, payload=bytes(len(TRANSPORT)),
            recorded_sha=_sha(TRANSPORT))
        self.assertEqual(report["derivatives_written"], 0)
        self.assertEqual(derived, [])
        self.assertEqual(report["refused"][0]["reason"],
                         "transport_payload_sha256_mismatch")

    def test_the_replay_writes_nothing_into_the_source_directory(self):
        import ast as _ast
        src = (REPO / "research" / "digital_body_v0" / "canonical_replay.py").read_text()
        tree = _ast.parse(src)
        writers = {"write_bytes", "write_text", "mkdir", "unlink", "rmdir", "touch"}
        called = [n.func.attr for n in _ast.walk(tree)
                  if isinstance(n, _ast.Call) and isinstance(n.func, _ast.Attribute)
                  and n.func.attr in writers]
        self.assertTrue(called, "the replay does write its own outputs")
        for name in ("segment_dir.write_bytes", "segment_dir.write_text"):
            self.assertNotIn(name, src)
        self.assertNotIn("sn.write_record(res[\"record\"], sink_path=segment_dir",  src)


if __name__ == "__main__":
    unittest.main()
