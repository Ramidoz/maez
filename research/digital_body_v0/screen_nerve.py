# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Screen Nerve V0 — the record contract, the mechanical packing, the sinks.

ISOLATED RESEARCH ONLY. See the package docstring.

This module is deliberately stdlib-only (numpy is used when present, purely
for speed, never for semantics) so that the SAME contract can be imported by
the system-Python capture helper — which owns `gi`/`Gst` — and by the venv
verifier. One packing, one pair of hashes, one schema, two processes.

What the nerve records, and what it refuses to record:

* **Time.** Every clock the source actually provides is kept in its own
  field. A GStreamer PTS is the source's clock domain; a host dequeue reading
  is the host's. They are never equated. `GST_CLOCK_TIME_NONE` becomes
  `null`, never `0`. A host capture instant exists only as
  `capture_mono_ns_derived` under a named, versioned
  `capture_time_derivation_id` — absent that contract there is no capture
  instant, and the record says so by omission of a value rather than by a
  guess.
* **Bytes.** `transport_buffer_sha256` covers the mapped buffer exactly as
  delivered, stride padding included; it identifies the transport layout.
  `canonical_pixel_sha256` covers `mech.canon_pack@1(rgb8)` — rows
  top-to-bottom, pixels left-to-right, no padding, channels ordered from the
  NEGOTIATED format — and identifies the pixels, not the layout. A retention
  proves only the identity it was retained under.
* **Semantics.** None. There is no place in this schema for a label, a
  description, an object, a window title or an importance.
"""
from __future__ import annotations

import hashlib
import json
import os
import struct
import zlib
from pathlib import Path

SCHEMA_VERSION = "screen_nerve.v0.1"
CANON_PACK_ID = "mech.canon_pack@1(rgb8)"
CANON_PNG_CODEC_ID = "png@1(rgb8,zlib6,filter0)"

#: GStreamer's invalid-clock sentinel. A field carrying it is UNKNOWN.
CLOCK_TIME_NONE = (1 << 64) - 1

REPO_ROOT = Path(__file__).resolve().parents[2]
#: Every byte this slice writes lives under here. `local/` is gitignored.
RESEARCH_ROOT = REPO_ROOT / "local" / "digital_body_v0"

#: Canonical stores the research nerve may never write into.
_CANONICAL_DIRS = ("logs", "memory", "data", "config", "core", "daemon", "skills", "docs")

PROVENANCE_ENV = "MAEZ_PROVENANCE_CLASS"
PROVENANCE_RESEARCH = "research"

_STATUS_FIXED = frozenset({"ok", "dropped", "portal_denied", "curtain_drawn"})

#: How a row stride may be established. Each entry names a DIFFERENT
#: mechanism, and a record must name the one it actually used.
#:
#: * `video_meta` — a GStreamer buffer's own `GstVideoMeta` layout.
#: * `video_info_from_caps` — GStreamer's default layout for the negotiated
#:   caps, for a buffer carrying no such meta; trusted only when the declared
#:   size matches the buffer.
#: * `derived.packed_exact@1` — the fallback for hosts without the GstVideo
#:   namespace, and only when the buffer size is exactly the packed size.
#: * `spa_chunk.stride` — the direct PipeWire backend: the stride the source
#:   itself wrote into `spa_chunk` for THIS buffer. It is not a video meta;
#:   the two are kept apart so a future SPA video-meta-derived stride stays a
#:   distinct provenance from the chunk field.
#:
#: There is no fifth entry, and in particular no "width x bytes-per-pixel"
#: assumption.
STRIDE_SOURCES = (
    "video_meta",
    "video_info_from_caps",
    "derived.packed_exact@1",
    "spa_chunk.stride",
)

#: The direct backend's own mechanism name, so callers never spell it.
STRIDE_SOURCE_SPA_CHUNK = "spa_chunk.stride"

#: Why a scheduled sample opportunity produced no usable buffer. These are
#: kept apart because collapsing them would turn "we chose not to look" and
#: "something was lost upstream" into the same record.
MISS_CLASSES = (
    # a real observation opportunity happened while the capture path was still
    # viable, and no usable buffer arrived inside the slot window
    "missed_sample",
    # a terminal stream/pipeline fault was witnessed during this opportunity
    "stream_fault_during_slot",
    # a slot the schedule planned but never opened, because the path was
    # already known dead. NOT a sensory opportunity.
    "not_attempted_after_terminal_fault",
    "consumer_drop",
    "upstream_drop",
    "unknown",
)

#: Bus message types that end the capture path. Everything else is evidence
#: about a path that is still alive.
BUS_TERMINAL_TYPES = ("ERROR", "EOS")

#: Buffers the sampling policy deliberately did not take are not losses, and
#: this nerve cannot count them; both facts are stated rather than implied.
INTENTIONAL_SAMPLING_UNCOUNTED = "UNCOUNTED_BY_POLICY"
UNKNOWN = "UNKNOWN"

CONTINUITY_CLAIM_SCOPE = (
    "continuity of the defined V0 sampled sensory stream (one scheduled sample "
    "slot per cadence tick), not every display refresh and not every source frame"
)

SAMPLING_POLICY_ID = "latest_buffer_at_scheduled_slot@1"


class NotResearchClass(RuntimeError):
    """The process is not running as research; it gets no sink at all."""


class SinkOutsideResearchRoot(RuntimeError):
    """A path outside the research root was offered as a sink."""


# ---------------------------------------------------------------------------
# mechanical packing
# ---------------------------------------------------------------------------
# (red_index, green_index, blue_index, bytes_per_pixel) read from the
# NEGOTIATED format name. Channel order is never assumed.
_CHANNEL_ORDER: dict[str, tuple[int, int, int, int]] = {
    "BGRx": (2, 1, 0, 4),
    "BGRA": (2, 1, 0, 4),
    "RGBx": (0, 1, 2, 4),
    "RGBA": (0, 1, 2, 4),
    "xRGB": (1, 2, 3, 4),
    "ARGB": (1, 2, 3, 4),
    "xBGR": (3, 2, 1, 4),
    "ABGR": (3, 2, 1, 4),
    "RGB": (0, 1, 2, 3),
    "BGR": (2, 1, 0, 3),
}


def supported_pixel_formats() -> tuple:
    return tuple(sorted(_CHANNEL_ORDER))


def bytes_per_pixel(pixel_format: str):
    spec = _CHANNEL_ORDER.get(str(pixel_format))
    return None if spec is None else spec[3]


#: Row stride would normally be read from `GstVideoMeta`. The GstVideo typelib
#: is not installed on this host, so the only stride this nerve may claim is
#: the one a buffer size admits UNIQUELY: an exactly-packed frame. Anything
#: larger could be per-row padding or trailing padding, and the buffer size
#: does not decide between them. Unknown stays unknown; the canonical packing
#: is then refused rather than risk shearing every row after the first.
STRIDE_DERIVATION_PACKED_EXACT = "derived.packed_exact@1"


def stride_from_video_info(*, info_stride, info_size, buffer_size) -> tuple:
    """GStreamer's rule for a buffer with no `GstVideoMeta`: it carries the
    DEFAULT layout for its caps. That rule only binds if the declared size and
    the delivered size actually agree, so the agreement is checked rather than
    assumed."""
    if info_stride is None or info_size is None or buffer_size is None:
        return None, None
    if int(info_size) != int(buffer_size):
        return None, None
    return int(info_stride), "video_info_from_caps"


def derive_stride(*, buffer_size: int, width: int, height: int, pixel_format: str) -> tuple:
    """(stride, derivation_id) when the layout is unambiguous, else (None, None)."""
    bpp = bytes_per_pixel(pixel_format)
    if bpp is None or not width or not height:
        return None, None
    width, height = int(width), int(height)
    if int(buffer_size) == width * height * bpp:
        return width * bpp, STRIDE_DERIVATION_PACKED_EXACT
    return None, None


def canonical_pack(
    buf: bytes,
    *,
    width: int,
    height: int,
    stride: int,
    pixel_format: str,
) -> tuple:
    """`mech.canon_pack@1(rgb8)` — (packed_bytes, None) or (None, reason).

    Rows top-to-bottom, pixels left-to-right, three bytes per pixel, no
    padding. An unsupported format or a buffer shorter than the declared
    layout yields a mechanical reason and NO bytes; the packing never pads,
    never crops, and never guesses a channel order.
    """
    spec = _CHANNEL_ORDER.get(str(pixel_format))
    if spec is None:
        return None, f"unsupported_pixel_format:{pixel_format}"
    r_i, g_i, b_i, bpp = spec
    if int(width) <= 0 or int(height) <= 0 or int(stride) < int(width) * bpp:
        return None, "declared_layout_invalid"
    width, height, stride = int(width), int(height), int(stride)
    needed = (height - 1) * stride + width * bpp
    if len(buf) < needed:
        return None, "buffer_shorter_than_declared_layout"

    try:
        import numpy as _np
    except Exception:  # pragma: no cover - numpy is present in both interpreters
        _np = None

    if _np is not None:
        out = _np.empty((height, width, 3), dtype=_np.uint8)
        for y in range(height):
            row = _np.frombuffer(buf, dtype=_np.uint8, count=width * bpp, offset=y * stride)
            row = row.reshape(width, bpp)
            out[y, :, 0] = row[:, r_i]
            out[y, :, 1] = row[:, g_i]
            out[y, :, 2] = row[:, b_i]
        return out.tobytes(), None

    out_b = bytearray(width * height * 3)
    k = 0
    for y in range(height):
        base = y * stride
        for x in range(width):
            p = base + x * bpp
            out_b[k] = buf[p + r_i]
            out_b[k + 1] = buf[p + g_i]
            out_b[k + 2] = buf[p + b_i]
            k += 3
    return bytes(out_b), None


def transport_buffer_sha256(buf: bytes) -> str:
    """Identity of the mapped buffer EXACTLY as delivered, padding included."""
    return hashlib.sha256(buf).hexdigest()


def canonical_pixel_sha256(
    buf: bytes,
    *,
    width: int,
    height: int,
    stride: int,
    pixel_format: str,
) -> tuple:
    """(sha256_of_canonical_packing, None) or (None, reason)."""
    packed, reason = canonical_pack(
        buf, width=width, height=height, stride=stride, pixel_format=pixel_format
    )
    if packed is None:
        return None, reason
    return hashlib.sha256(packed).hexdigest(), None


# ---------------------------------------------------------------------------
# the record
# ---------------------------------------------------------------------------
def _clock(value) -> tuple:
    """(value_or_None, valid). The invalid sentinel and absence both mean
    UNKNOWN; zero is a real reading and survives."""
    if value is None:
        return None, False
    value = int(value)
    if value == CLOCK_TIME_NONE or value < 0:
        return None, False
    return value, True


def frame_record(
    *,
    sensor_id: str,
    segment_id: str,
    delivery_sequence: int,
    sample_slot_sequence=None,
    slot_scheduled_mono_ns=None,
    slot_deadline_mono_ns=None,
    buffer_pts_ns=None,
    buffer_dts_ns=None,
    buffer_duration_ns=None,
    buffer_offset=None,
    buffer_offset_end=None,
    buffer_flags=None,
    running_time_ns=None,
    base_time_ns=None,
    pipeline_clock_type=None,
    source_clock_meta=None,
    dequeue_mono_ns=None,
    dequeue_wall_ns=None,
    capture_mono_ns_derived=None,
    capture_time_derivation_id=None,
    negotiated_caps=None,
    width=None,
    height=None,
    pixel_format=None,
    stride_bytes=None,
    stride_source=None,
    buffer_size_bytes=None,
    colorimetry=None,
    range_=None,
    transport_buffer_sha256=None,
    canonical_pixel_sha256=None,
    canonical_pack_reason=None,
    retained_transport: bool = False,
    retained_canonical: bool = False,
    retention_policy_id: str = "",
    stored_ref=None,
    capture_status: str = "ok",
    provenance_class: str = PROVENANCE_RESEARCH,
    acquisition_backend: str = "gstreamer_pipewiresrc",
    standing: str | None = None,
    spa_header=None,
    spa_data_blocks=None,
    transport_payload_sha256=None,
    transport_payload_contract=None,
) -> dict:
    """Build one `screen_nerve.v0` record, refusing anything it cannot honestly say."""
    if provenance_class != PROVENANCE_RESEARCH:
        raise ValueError(
            f"screen nerve records are research-class only; refused {provenance_class!r}"
        )
    status = str(capture_status)
    if status not in _STATUS_FIXED and not status.startswith("error:"):
        raise ValueError(f"capture_status outside the closed vocabulary: {status!r}")
    if stride_bytes is not None and stride_source not in STRIDE_SOURCES:
        raise ValueError(
            f"a recorded stride must name how it was established; "
            f"{stride_source!r} is not in {STRIDE_SOURCES}"
        )
    if capture_mono_ns_derived is not None and not capture_time_derivation_id:
        raise ValueError(
            "a derived capture instant requires an explicit versioned "
            "capture_time_derivation_id; absent that, the capture instant is unknown"
        )
    stored_ref = dict(stored_ref or {})
    if retained_transport and not stored_ref.get("transport"):
        raise ValueError("retained_transport is true but no transport stored_ref was given")
    if retained_canonical and not stored_ref.get("canonical"):
        raise ValueError("retained_canonical is true but no canonical stored_ref was given")

    offset, _ = _clock(buffer_offset)
    offset_end, _ = _clock(buffer_offset_end)
    pts, pts_valid = _clock(buffer_pts_ns)
    dts, _ = _clock(buffer_dts_ns)
    duration, _ = _clock(buffer_duration_ns)
    running, _ = _clock(running_time_ns)
    base_time, _ = _clock(base_time_ns)

    return {
        "schema_version": SCHEMA_VERSION,
        "provenance_class": PROVENANCE_RESEARCH,
        "record_kind": "frame",
        "sensor_id": str(sensor_id),
        "segment_id": str(segment_id),
        # THREE distinct counters, never collapsed into one "frame number":
        #  * delivery_sequence   — order of buffers that reached the consumer.
        #    Contiguous by construction; it can never show a missed observation.
        #  * sample_slot_sequence — which scheduled sensor observation
        #    opportunity this buffer answered. A slot with no buffer becomes its
        #    own `missed_sample` record, so absence is recorded, not inferred.
        #  * buffer_offset       — the SOURCE's own counter, kept verbatim and
        #    deliberately uninterpreted (see source_offset_observations).
        "delivery_sequence": int(delivery_sequence),
        "sample_slot_sequence": (
            None if sample_slot_sequence is None else int(sample_slot_sequence)
        ),
        "slot_scheduled_mono_ns": (
            None if slot_scheduled_mono_ns is None else int(slot_scheduled_mono_ns)
        ),
        "slot_deadline_mono_ns": (
            None if slot_deadline_mono_ns is None else int(slot_deadline_mono_ns)
        ),
        # --- time: every available clock, independently, none derived from another
        "buffer_pts_ns": pts,
        "buffer_pts_valid": pts_valid,
        "buffer_dts_ns": dts,
        "buffer_duration_ns": duration,
        "buffer_offset": offset,
        "buffer_offset_end": offset_end,
        "buffer_flags": list(buffer_flags or []),
        "running_time_ns": running,
        "base_time_ns": base_time,
        "pipeline_clock_type": pipeline_clock_type,
        "source_clock_meta": source_clock_meta,
        "dequeue_mono_ns": None if dequeue_mono_ns is None else int(dequeue_mono_ns),
        "dequeue_wall_ns": None if dequeue_wall_ns is None else int(dequeue_wall_ns),
        "capture_mono_ns_derived": (
            None if capture_mono_ns_derived is None else int(capture_mono_ns_derived)
        ),
        "capture_time_derivation_id": capture_time_derivation_id,
        # --- provenance of the signal
        "negotiated_caps": negotiated_caps,
        "width": None if width is None else int(width),
        "height": None if height is None else int(height),
        "pixel_format": pixel_format,
        "stride_bytes": None if stride_bytes is None else int(stride_bytes),
        "stride_source": stride_source,
        "buffer_size_bytes": None if buffer_size_bytes is None else int(buffer_size_bytes),
        "colorimetry": colorimetry,
        "range": range_,
        # --- byte identity: two hashes, two promises
        "transport_buffer_sha256": transport_buffer_sha256,
        "canonical_pixel_sha256": canonical_pixel_sha256,
        "canon_pack_id": CANON_PACK_ID,
        # --- direct-PipeWire backend fields (absent on the GStreamer path) ---
        # `transport_payload_sha256` is its OWN versioned identity under
        # pw.transport_payload@1 — the bytes the current spa_chunk points at.
        # It is deliberately not the same promise as transport_buffer_sha256,
        # which named a whole mapped buffer as delivered.
        "acquisition_backend": acquisition_backend,
        "standing": standing,
        "spa_header": spa_header,
        "spa_data_blocks": spa_data_blocks,
        "transport_payload_sha256": transport_payload_sha256,
        "transport_payload_contract": transport_payload_contract,
        "canonical_pack_reason": canonical_pack_reason,
        # --- retention
        "retained_transport": bool(retained_transport),
        "retained_canonical": bool(retained_canonical),
        "retention_policy_id": retention_policy_id,
        "stored_ref": stored_ref,
        "capture_status": status,
    }


MECH_DERIVATIVE_KIND = "mechanical_derivative"
MECH_DERIVATIVE_STANDING = "MECHANICAL"


def mechanical_derivative_record(
    *,
    segment_id: str,
    source_delivery_sequence: int,
    source_sample_slot_sequence=None,
    transport_payload_sha256: str,
    transport_payload_contract: str,
    width: int,
    height: int,
    pixel_format: str,
    stride_bytes: int,
    stride_source: str,
    canonical_pixel_sha256: str,
    canonical_bytes: int,
    geometry_source: str,
    framerate=None,
    source_stored_ref=None,
    stored_ref=None,
    png_codec_id=None,
    replay_id: str = "",
    verified=None,
    standing: str = MECH_DERIVATIVE_STANDING,
) -> dict:
    """A later MECHANICAL re-reading of bytes that were already SENSED.

    This record derives nothing new about the world. It states that the
    retained transport payload, read under a named geometry contract, packs
    deterministically into RGB8 with the identity given here. It is a SEPARATE
    artifact: it points at the SENSED record it came from and adds nothing to
    it. The original keeps the promises it made at capture time, including the
    promises it could not keep.

    `standing` exists as a parameter only so a caller cannot quietly widen it;
    the only value this producer may mint is MECHANICAL.
    """
    if standing != MECH_DERIVATIVE_STANDING:
        raise ValueError(
            f"this producer mints {MECH_DERIVATIVE_STANDING} only; {standing!r} would be "
            f"a standing it has no evidence for"
        )
    if stride_source not in STRIDE_SOURCES:
        raise ValueError(
            f"a derivative must name how the stride it packed under was established; "
            f"{stride_source!r} is not in {STRIDE_SOURCES}"
        )
    if not transport_payload_sha256 or not transport_payload_contract:
        raise ValueError("a derivative must name the exact payload identity it read")
    if not canonical_pixel_sha256:
        raise ValueError("a derivative with no canonical identity is not a derivative")
    return {
        "schema_version": SCHEMA_VERSION,
        "provenance_class": PROVENANCE_RESEARCH,
        "record_kind": MECH_DERIVATIVE_KIND,
        "standing": MECH_DERIVATIVE_STANDING,
        "standing_note": (
            "mechanical re-expression of already-retained bytes; adds no "
            "observation, no interpretation and no new evidence about the world"
        ),
        # --- what it came from, by identity, never by re-statement
        "derives_from": {
            "segment_id": str(segment_id),
            "delivery_sequence": int(source_delivery_sequence),
            "sample_slot_sequence": (
                None if source_sample_slot_sequence is None
                else int(source_sample_slot_sequence)
            ),
            "standing": "SENSED",
            "transport_payload_sha256": str(transport_payload_sha256),
            "transport_payload_contract": str(transport_payload_contract),
            "stored_ref": source_stored_ref,
        },
        # --- how the geometry was established, mechanically
        "geometry_source": geometry_source,
        "width": int(width),
        "height": int(height),
        "pixel_format": pixel_format,
        "stride_bytes": int(stride_bytes),
        "stride_source": stride_source,
        "framerate": framerate,
        # --- what it produced
        "canon_pack_id": CANON_PACK_ID,
        "canonical_pixel_sha256": str(canonical_pixel_sha256),
        "canonical_bytes": int(canonical_bytes),
        "canon_png_codec_id": png_codec_id,
        "stored_ref": stored_ref,
        "replay_id": replay_id,
        "verified": verified,
    }


def missed_sample_record(
    *,
    sensor_id: str,
    segment_id: str,
    sample_slot_sequence: int,
    slot_scheduled_mono_ns=None,
    slot_deadline_mono_ns=None,
    slot_opened_mono_ns=None,
    slot_closed_mono_ns=None,
    miss_class: str = "missed_sample",
    provenance_class: str = PROVENANCE_RESEARCH,
) -> dict:
    """A scheduled observation opportunity that produced no usable buffer.

    This exists so that a missed sample is a RECORD rather than a hole. A
    reader counting delivered frames would see nothing amiss; a reader of this
    stream sees the opportunity, when it was due, and how long it was held open.
    """
    if provenance_class != PROVENANCE_RESEARCH:
        raise ValueError("screen nerve records are research-class only")
    if miss_class not in MISS_CLASSES:
        raise ValueError(f"miss_class outside the closed vocabulary: {miss_class!r}")
    return {
        "schema_version": SCHEMA_VERSION,
        "provenance_class": PROVENANCE_RESEARCH,
        "record_kind": "missed_sample",
        "sensor_id": str(sensor_id),
        "segment_id": str(segment_id),
        "delivery_sequence": None,
        "sample_slot_sequence": int(sample_slot_sequence),
        "slot_scheduled_mono_ns": (
            None if slot_scheduled_mono_ns is None else int(slot_scheduled_mono_ns)
        ),
        "slot_deadline_mono_ns": (
            None if slot_deadline_mono_ns is None else int(slot_deadline_mono_ns)
        ),
        "slot_opened_mono_ns": (
            None if slot_opened_mono_ns is None else int(slot_opened_mono_ns)
        ),
        "slot_closed_mono_ns": (
            None if slot_closed_mono_ns is None else int(slot_closed_mono_ns)
        ),
        "miss_class": miss_class,
        "capture_status": "dropped",
    }


def bus_message_record(
    *,
    sensor_id: str,
    segment_id: str,
    sample_slot_sequence=None,
    bus_message_type: str,
    message_src=None,
    error_domain=None,
    error_code=None,
    error_message=None,
    debug_string=None,
    state_old=None,
    state_new=None,
    state_pending=None,
    observed_mono_ns=None,
    observed_wall_ns=None,
    provenance_class: str = PROVENANCE_RESEARCH,
) -> dict:
    """One message the pipeline's own bus posted, verbatim.

    Slice 1B. Before this the nerve watched only the sink: a dead pipeline and
    a quiet source produced identical records, because both yield no buffer.
    The bus is the in-process witness that separates them, and it is kept RAW —
    the domain, the code, the message and the debug string exactly as GStreamer
    gave them. Nothing here concludes a cause; it records what was said.
    """
    if provenance_class != PROVENANCE_RESEARCH:
        raise ValueError("screen nerve records are research-class only")
    kind = str(bus_message_type)
    return {
        "schema_version": SCHEMA_VERSION,
        "provenance_class": PROVENANCE_RESEARCH,
        "record_kind": "bus_message",
        "sensor_id": str(sensor_id),
        "segment_id": str(segment_id),
        # which observation opportunity was open when this was observed
        "sample_slot_sequence": (
            None if sample_slot_sequence is None else int(sample_slot_sequence)
        ),
        "bus_message_type": kind,
        "terminal": kind in BUS_TERMINAL_TYPES,
        "message_src": message_src,
        "error_domain": error_domain,
        "error_code": None if error_code is None else int(error_code),
        "error_message": error_message,
        "debug_string": debug_string,
        "state_old": state_old,
        "state_new": state_new,
        "state_pending": state_pending,
        "observed_mono_ns": None if observed_mono_ns is None else int(observed_mono_ns),
        "observed_wall_ns": None if observed_wall_ns is None else int(observed_wall_ns),
    }


def terminal_fault(records):
    """The FIRST terminal bus message, or None. Order of appearance decides;
    nothing is ranked or interpreted."""
    for rec in records:
        if rec.get("record_kind") == "bus_message" and rec.get("terminal"):
            return rec
    return None


# ---------------------------------------------------------------------------
# sequence and interval
# ---------------------------------------------------------------------------
def sequence_gaps(records, *, key: str = "delivery_sequence") -> list:
    """Gaps in ONE named counter, as spans. Never interpolates, and never
    mixes two counters: the caller must say which stream it is asking about."""
    seqs = sorted({int(r[key]) for r in records if r.get(key) is not None})
    gaps = []
    for prev, nxt in zip(seqs, seqs[1:]):
        if nxt - prev > 1:
            gaps.append(
                {
                    "after_sequence": prev,
                    "before_sequence": nxt,
                    "missing_count": nxt - prev - 1,
                }
            )
    return gaps


def reconstruct_interval(records, *, segment_id: str) -> dict:
    """What the receipts can prove about one segment, per counter, separately.

    There is deliberately no single `contiguous` field: one undifferentiated
    answer would hide WHICH stream it described, and the delivery counter is
    contiguous by construction whatever the sensor did.
    """
    rows = [r for r in records if str(r.get("segment_id", segment_id)) == segment_id]
    frames = [r for r in rows if r.get("record_kind", "frame") == "frame"]
    missed = [r for r in rows if r.get("record_kind") == "missed_sample"]
    slots = sorted({
        int(r["sample_slot_sequence"]) for r in rows
        if r.get("sample_slot_sequence") is not None
    })
    delivery_gaps = sequence_gaps(frames, key="delivery_sequence")
    slot_gaps = sequence_gaps(rows, key="sample_slot_sequence")
    deliveries = sorted(
        int(r["delivery_sequence"]) for r in frames if r.get("delivery_sequence") is not None
    )
    return {
        "segment_id": segment_id,
        "frames_recorded": len(frames),
        "first_delivery_sequence": deliveries[0] if deliveries else None,
        "last_delivery_sequence": deliveries[-1] if deliveries else None,
        "delivery_gaps": delivery_gaps,
        "delivery_contiguous": not delivery_gaps,
        "slots_scheduled_seen": len(slots),
        "first_slot_sequence": slots[0] if slots else None,
        "last_slot_sequence": slots[-1] if slots else None,
        "slot_record_gaps": slot_gaps,
        "slots_missed": len(missed),
        "every_slot_produced_a_buffer": not missed and not slot_gaps,
        "note": (
            "delivery_contiguous describes the consumer's own ordering only; "
            "it is not evidence that no observation was missed"
        ),
    }


def sampling_account(records, *, cadence_hz, planned_slots: int) -> dict:
    """Segment-level accounting of the sampling schedule.

    Slice 1B separates four populations that the earlier account merged:
    slots the schedule PLANNED, slots the nerve actually ATTEMPTED, slots that
    COMPLETED normally, and slots that were never opened because the capture
    path was already known dead. The last group is not a set of missed sensory
    opportunities and is never counted as one.

    Everything this nerve cannot mechanically establish is named UNKNOWN rather
    than defaulted to zero. `source_frame_loss` stays UNKNOWN even when a
    terminal fault IS witnessed: knowing the path died says nothing about how
    many frames the source produced while it lived.
    """
    rows = list(records)
    frames = [r for r in rows if r.get("record_kind", "frame") == "frame"]
    misses = [r for r in rows if r.get("record_kind") == "missed_sample"]
    by_class: dict = {}
    for r in misses:
        cls = r.get("miss_class", "unknown")
        by_class[cls] = by_class.get(cls, 0) + 1

    fault = terminal_fault(rows)
    fault_slot = fault.get("sample_slot_sequence") if fault else None

    # A slot was ATTEMPTED if a window was actually opened for it. A record
    # explicitly marked as never attempted is excluded by definition.
    attempted = {
        r.get("sample_slot_sequence")
        for r in frames + misses
        if r.get("sample_slot_sequence") is not None
        and r.get("miss_class") != "not_attempted_after_terminal_fault"
    }
    missed_while_viable = by_class.get("missed_sample", 0)
    completed = len(frames) + missed_while_viable
    unattempted = max(0, int(planned_slots) - len(attempted))

    return {
        "schema_version": "screen_nerve.sampling@2",
        "sampling_policy": SAMPLING_POLICY_ID,
        "cadence_hz": cadence_hz,
        "planned_slots": int(planned_slots),
        "attempted_slots": len(attempted),
        "completed_slots": completed,
        "delivered_buffers": len(frames),
        "missed_while_viable": missed_while_viable,
        "terminal_fault_slot": fault_slot,
        "terminal_fault_type": fault.get("bus_message_type") if fault else None,
        "unattempted_after_fault": unattempted,
        "unattempted_note": (
            (
                "slots the schedule planned whose window was never opened, because "
                "the capture path was already known dead; they were not sensory "
                "opportunities and are not missed observations"
            )
            if fault is not None
            else (
                "slots the schedule planned whose window was never opened because "
                "the run ended first; no terminal fault was witnessed, so nothing "
                "here says the path was dead"
            )
        ),
        # kept from the v1 account: still exactly true, still named plainly
        "slots_with_buffer": len(frames),
        "slots_missed": len(misses),
        "missed_by_class": by_class,
        # buffers the policy chose not to take between slots. Not losses, and
        # not countable from here.
        "intentional_sampling": INTENTIONAL_SAMPLING_UNCOUNTED,
        "consumer_drop": UNKNOWN,
        "upstream_drop": UNKNOWN,
        "source_frame_loss": UNKNOWN,
        "continuity_claim_scope": CONTINUITY_CLAIM_SCOPE,
    }


def segment_standings(records, verification=None) -> dict:
    """Three separate questions the old `ok` collapsed into one.

    * `record_integrity_ok` — are the records coherent, and does every retained
      byte reproduce the identity it was retained under? A truthful log of a
      failed capture passes this.
    * `capture_path_viable` — could the path still produce buffers?
      True / False / "UNKNOWN". A witnessed terminal fault makes it False; no
      buffers AND no bus evidence makes it UNKNOWN, never False.
    * `sensor_truth_pass` — did this segment qualify the retina? It requires
      coherent records, a viable path, and at least one delivered buffer.
    """
    rows = list(records)
    frames = [r for r in rows if r.get("record_kind", "frame") == "frame"]
    delivered = len(frames)
    fault = terminal_fault(rows)
    failures = list((verification or {}).get("failures") or [])

    coherent = True
    for r in rows:
        if r.get("provenance_class") != PROVENANCE_RESEARCH:
            coherent = False
            break
        if not r.get("schema_version") or not r.get("segment_id"):
            coherent = False
            break
    record_integrity_ok = coherent and not failures

    if fault is not None:
        viable = False
    elif delivered > 0:
        viable = True
    else:
        viable = UNKNOWN

    return {
        "schema_version": "screen_nerve.standings@1",
        "record_integrity_ok": bool(record_integrity_ok),
        "capture_path_viable": viable,
        "sensor_truth_pass": bool(record_integrity_ok and viable is True and delivered > 0),
        "delivered_buffers": delivered,
        "terminal_fault_type": fault.get("bus_message_type") if fault else None,
        "terminal_fault_slot": fault.get("sample_slot_sequence") if fault else None,
        "integrity_failures": failures,
        "note": (
            "a coherent record of a failed capture passes record integrity and "
            "still does not qualify the retina"
        ),
    }


def source_offset_observations(records) -> dict:
    """The source's own counter, reported as OBSERVATIONS only.

    A delta of 29 between two sampled buffers is a delta of 29. Whether it
    means twenty-eight frames existed and were not taken, or that the counter
    means something else entirely, is not established by this nerve — so the
    deltas are published and the interpretation is refused.
    """
    offsets = [
        int(r["buffer_offset"]) for r in records
        if r.get("record_kind", "frame") == "frame" and r.get("buffer_offset") is not None
    ]
    deltas = [b - a for a, b in zip(offsets, offsets[1:])]
    return {
        "offsets_available": len(offsets),
        "deltas": deltas,
        "distinct_deltas": sorted(set(deltas)),
        # the semantics of this counter for this source have not been
        # demonstrated, so nothing may be concluded from the deltas
        "semantics": "unknown",
        "inferred_source_loss": UNKNOWN,
    }


# ---------------------------------------------------------------------------
# target addressing
# ---------------------------------------------------------------------------
#: The portal key that carries a PipeWire object serial. EXACT key only: a
#: serial is never derived from the node id, the mapping id, or any near-miss
#: spelling. A guessed target is a target we cannot account for.
PORTAL_SERIAL_KEY = "pipewire-serial"

#: xdg-desktop-portal began advertising the serial contract at ScreenCast
#: interface version 6. Below that, the absence of a serial says nothing about
#: the host beyond "this interface does not offer one".
SCREENCAST_SERIAL_MIN_VERSION = 6

TARGET_METHOD_SERIAL = "target_object_serial"
TARGET_METHOD_NODE_PATH = "legacy_node_path"

_LEGACY_NOTE = (
    "pipewiresrc `path` is marked deprecated by the installed element and "
    "addresses a node id, which PipeWire may reuse; it is used here only "
    "because the serial contract was not available"
)


def portal_serial(stream_props):
    """The serial the portal supplied, as a string, or None.

    Reads one exact key. Anything else — `id`, `mapping_id`, `node_id`, a
    near-miss spelling — is a different identity and is never substituted.
    """
    if not isinstance(stream_props, dict):
        return None
    value = stream_props.get(PORTAL_SERIAL_KEY)
    if value is None or value == "":
        return None
    return str(value)


def choose_target(*, screencast_version, stream_props, node_id, supports_target_object) -> dict:
    """Which addressing the HOST actually supports, and why.

    Three independent conditions must all hold before the serial is used: the
    portal interface advertises the contract, the portal actually supplied a
    serial, and the installed `pipewiresrc` exposes `target-object`. Upstream
    support proves none of them. When any fails, the legacy node path is taken
    EXPLICITLY, with the reason recorded — it never disappears silently.

    The node id is preserved in provenance either way. It and the serial are
    different identities and are never collapsed.
    """
    serial = portal_serial(stream_props)
    version = None if screencast_version is None else int(screencast_version)
    reasons = []
    if version is None or version < SCREENCAST_SERIAL_MIN_VERSION:
        reasons.append(
            f"screencast_version_below_{SCREENCAST_SERIAL_MIN_VERSION}"
            f"(found={version})"
        )
    if serial is None:
        reasons.append("no_pipewire_serial_from_portal")
    if not supports_target_object:
        reasons.append("pipewiresrc_lacks_target_object")

    use_serial = not reasons
    return {
        "schema_version": "screen_nerve.target@1",
        "method": TARGET_METHOD_SERIAL if use_serial else TARGET_METHOD_NODE_PATH,
        "target_object": serial if use_serial else None,
        # both identities are kept, always, and kept apart
        "node_id": None if node_id is None else int(node_id),
        "serial": serial,
        "screencast_version": version,
        "supports_target_object": bool(supports_target_object),
        "serial_key": PORTAL_SERIAL_KEY,
        "reason": ("all_serial_conditions_met" if use_serial else ",".join(reasons)),
        "note": ("" if use_serial else _LEGACY_NOTE),
        # the complete dictionary the portal returned, verbatim
        "stream_props": dict(stream_props or {}),
    }


def target_pipeline_fragment(decision: dict, *, fd) -> str:
    """The pipewiresrc arguments implied by a decision. No decision is made here."""
    if decision.get("method") == TARGET_METHOD_SERIAL:
        return f'fd={int(fd)} target-object="{decision["target_object"]}"'
    return f"fd={int(fd)} path={int(decision['node_id'])}"


# ---------------------------------------------------------------------------
# isolation
# ---------------------------------------------------------------------------
def provenance_class(env=None) -> str:
    source = os.environ if env is None else env
    explicit = str(source.get(PROVENANCE_ENV, "") or "").strip().lower()
    if explicit:
        return explicit
    if source.get("PYTEST_CURRENT_TEST"):
        return "test"
    return "ordinary_life"


def assert_isolated(path) -> Path:
    """A sink must resolve strictly beneath the research root."""
    resolved = Path(path).resolve()
    root = RESEARCH_ROOT.resolve()
    if resolved == root or root not in resolved.parents:
        raise SinkOutsideResearchRoot(
            f"refusing a sink outside the research root: {resolved}"
        )
    for part in _CANONICAL_DIRS:
        if part in resolved.parts[: len(root.parts)]:
            raise SinkOutsideResearchRoot(f"canonical store in path: {resolved}")
    return resolved


def default_sink_dir() -> Path:
    """Where this process may write. Fails closed unless it is research-class."""
    cls = provenance_class()
    if cls != PROVENANCE_RESEARCH:
        raise NotResearchClass(
            f"screen nerve sinks are research-class only; this process is {cls!r}. "
            f"Set {PROVENANCE_ENV}=research."
        )
    return RESEARCH_ROOT / "segments"


def write_record(record: dict, *, sink_path) -> Path:
    """Append one JSONL record, refusing any path outside the research root."""
    path = assert_isolated(sink_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")))
        fh.write("\n")
    return path


def read_records(sink_path) -> list:
    path = Path(sink_path)
    if not path.is_file():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            out.append(json.loads(line))
    return out


# ---------------------------------------------------------------------------
# canonical retention codec (owned, deterministic, versioned)
# ---------------------------------------------------------------------------
def _chunk(tag: bytes, payload: bytes) -> bytes:
    return (
        struct.pack(">I", len(payload))
        + tag
        + payload
        + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)
    )


def encode_canonical_png(rgb8: bytes, *, width: int, height: int) -> bytes:
    """`png@1(rgb8,zlib6,filter0)` — lossless, deterministic, dependency-free.

    Owning the codec keeps the retained bytes reproducible across library
    versions, and keeps the promise explicit: this file carries the canonical
    PIXELS. It carries no transport layout and no stride padding.
    """
    if len(rgb8) != int(width) * int(height) * 3:
        raise ValueError("canonical payload does not match the declared geometry")
    raw = bytearray()
    row_len = int(width) * 3
    for y in range(int(height)):
        raw.append(0)  # filter type 0 (None)
        raw += rgb8[y * row_len : (y + 1) * row_len]
    ihdr = struct.pack(">IIBBBBB", int(width), int(height), 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", zlib.compress(bytes(raw), 6))
        + _chunk(b"IEND", b"")
    )


def _paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def decode_canonical_png(payload: bytes) -> bytes:
    """Decode back to the canonical RGB8 packing. Raises on anything else."""
    if payload[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG")
    pos = 8
    width = height = None
    idat = bytearray()
    while pos < len(payload):
        (length,) = struct.unpack(">I", payload[pos : pos + 4])
        tag = payload[pos + 4 : pos + 8]
        body = payload[pos + 8 : pos + 8 + length]
        pos += 12 + length
        if tag == b"IHDR":
            width, height, depth, colour, comp, filt, interlace = struct.unpack(">IIBBBBB", body)
            if (depth, colour, comp, filt, interlace) != (8, 2, 0, 0, 0):
                raise ValueError("not an 8-bit non-interlaced RGB PNG")
        elif tag == b"IDAT":
            idat += body
        elif tag == b"IEND":
            break
    if width is None:
        raise ValueError("PNG without IHDR")
    raw = zlib.decompress(bytes(idat))
    row_len = width * 3
    out = bytearray(row_len * height)
    prev = bytearray(row_len)
    p = 0
    for y in range(height):
        ftype = raw[p]
        p += 1
        line = bytearray(raw[p : p + row_len])
        p += row_len
        if ftype == 1:
            for i in range(3, row_len):
                line[i] = (line[i] + line[i - 3]) & 0xFF
        elif ftype == 2:
            for i in range(row_len):
                line[i] = (line[i] + prev[i]) & 0xFF
        elif ftype == 3:
            for i in range(row_len):
                left = line[i - 3] if i >= 3 else 0
                line[i] = (line[i] + ((left + prev[i]) >> 1)) & 0xFF
        elif ftype == 4:
            for i in range(row_len):
                left = line[i - 3] if i >= 3 else 0
                upleft = prev[i - 3] if i >= 3 else 0
                line[i] = (line[i] + _paeth(left, prev[i], upleft)) & 0xFF
        elif ftype != 0:
            raise ValueError(f"unknown PNG filter {ftype}")
        out[y * row_len : (y + 1) * row_len] = line
        prev = line
    return bytes(out)


# ---------------------------------------------------------------------------
# the sensor-truth verifier (read-only)
# ---------------------------------------------------------------------------
def verify_segment(segment_dir) -> dict:
    """Prove, from the receipts alone, what the retained bytes can reproduce.

    Each retention is checked against the identity it was retained UNDER:
    transport bytes must reproduce `transport_buffer_sha256`; a canonical PNG,
    decoded and re-hashed, must reproduce `canonical_pixel_sha256`. A frame
    retained canonically proves its pixels and makes no claim about transport
    layout.
    """
    segment_dir = Path(segment_dir)
    records = read_records(segment_dir / "frames.jsonl")
    failures = []
    transport_verified = 0
    canonical_verified = 0

    for rec in records:
        if rec.get("record_kind", "frame") != "frame":
            continue
        seq = rec.get("delivery_sequence")
        refs = rec.get("stored_ref") or {}
        if rec.get("retained_transport"):
            ref = segment_dir / str(refs.get("transport", ""))
            if not ref.is_file():
                failures.append({"sequence": seq, "reason": "transport_stored_ref_missing"})
            else:
                got = transport_buffer_sha256(ref.read_bytes())
                # Two different promises, checked against whichever the record
                # actually made. `transport_payload_sha256` is the direct
                # backend's chunk-delimited payload under pw.transport_payload@1;
                # `transport_buffer_sha256` was the whole mapped GStreamer
                # buffer. A record naming one is never verified against the other.
                if rec.get("transport_payload_sha256"):
                    expected, field = rec["transport_payload_sha256"], "transport_payload_sha256"
                else:
                    expected, field = rec.get("transport_buffer_sha256"), "transport_buffer_sha256"
                if got != expected:
                    failures.append(
                        {
                            "sequence": seq,
                            "reason": f"{field}_mismatch",
                            "recorded": expected,
                            "recomputed": got,
                        }
                    )
                else:
                    transport_verified += 1
        if rec.get("retained_canonical"):
            ref = segment_dir / str(refs.get("canonical", ""))
            if not ref.is_file():
                failures.append({"sequence": seq, "reason": "canonical_stored_ref_missing"})
            else:
                try:
                    recovered = decode_canonical_png(ref.read_bytes())
                except Exception as exc:
                    failures.append(
                        {"sequence": seq, "reason": f"canonical_decode_failed:{type(exc).__name__}"}
                    )
                else:
                    got = hashlib.sha256(recovered).hexdigest()
                    if got != rec.get("canonical_pixel_sha256"):
                        failures.append(
                            {
                                "sequence": seq,
                                "reason": "canonical_pixel_sha256_mismatch",
                                "recorded": rec.get("canonical_pixel_sha256"),
                                "recomputed": got,
                            }
                        )
                    else:
                        canonical_verified += 1

    interval = (
        reconstruct_interval(records, segment_id=str(records[0].get("segment_id")))
        if records
        else {"frames_recorded": 0, "contiguous": True, "gaps": [], "missing_count": 0}
    )
    return {
        "ok": not failures and bool(records),
        "segment_dir": str(segment_dir),
        "frames": len(records),
        "transport_verified": transport_verified,
        "canonical_verified": canonical_verified,
        "interval": interval,
        "failures": failures,
    }
