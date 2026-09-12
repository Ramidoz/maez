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

SCHEMA_VERSION = "screen_nerve.v0"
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
    sequence: int,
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
) -> dict:
    """Build one `screen_nerve.v0` record, refusing anything it cannot honestly say."""
    if provenance_class != PROVENANCE_RESEARCH:
        raise ValueError(
            f"screen nerve records are research-class only; refused {provenance_class!r}"
        )
    status = str(capture_status)
    if status not in _STATUS_FIXED and not status.startswith("error:"):
        raise ValueError(f"capture_status outside the closed vocabulary: {status!r}")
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
        "sensor_id": str(sensor_id),
        "segment_id": str(segment_id),
        "sequence": int(sequence),
        # our own delivery counter: contiguous by construction, and therefore
        # NOT evidence about the source timeline. Source-side discontinuity, if
        # the source reports any, lives in buffer_offset / buffer_flags.
        "sequence_basis": "delivery_index",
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
        "canonical_pack_reason": canonical_pack_reason,
        # --- retention
        "retained_transport": bool(retained_transport),
        "retained_canonical": bool(retained_canonical),
        "retention_policy_id": retention_policy_id,
        "stored_ref": stored_ref,
        "capture_status": status,
    }


# ---------------------------------------------------------------------------
# sequence and interval
# ---------------------------------------------------------------------------
def sequence_gaps(records) -> list:
    """Gaps in the recorded sequence, as spans. Never interpolates."""
    seqs = sorted({int(r["sequence"]) for r in records})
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
    """What the receipts can prove about one segment, and nothing more."""
    rows = [r for r in records if str(r.get("segment_id", segment_id)) == segment_id]
    if not rows:
        return {
            "segment_id": segment_id,
            "frames_recorded": 0,
            "first_sequence": None,
            "last_sequence": None,
            "missing_count": 0,
            "gaps": [],
            "contiguous": True,
        }
    seqs = sorted(int(r["sequence"]) for r in rows)
    gaps = sequence_gaps(rows)
    missing = sum(g["missing_count"] for g in gaps)
    return {
        "segment_id": segment_id,
        "frames_recorded": len(rows),
        "first_sequence": seqs[0],
        "last_sequence": seqs[-1],
        "missing_count": missing,
        "gaps": gaps,
        "contiguous": missing == 0,
    }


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
        seq = rec.get("sequence")
        refs = rec.get("stored_ref") or {}
        if rec.get("retained_transport"):
            ref = segment_dir / str(refs.get("transport", ""))
            if not ref.is_file():
                failures.append({"sequence": seq, "reason": "transport_stored_ref_missing"})
            else:
                got = transport_buffer_sha256(ref.read_bytes())
                if got != rec.get("transport_buffer_sha256"):
                    failures.append(
                        {
                            "sequence": seq,
                            "reason": "transport_buffer_sha256_mismatch",
                            "recorded": rec.get("transport_buffer_sha256"),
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
