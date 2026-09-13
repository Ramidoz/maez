# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""`pw.transport_payload@1` — what the valid bytes of a PipeWire buffer ARE.

ISOLATED RESEARCH ONLY.

A PipeWire buffer has two different extents and conflating them corrupts every
identity built on top:

* the **allocation** — the backing `spa_data` memory, `mapoffset` and `maxsize`;
* the **valid transport payload** — the bytes the current `spa_chunk` points at,
  which may start at a nonzero offset, may be shorter than the allocation, and
  may wrap around the end of a ring allocation.

`chunk.offset == 0` and `chunk.size == maxsize` are never assumed. A buffer
whose chunk does not fit its allocation, whose memory type cannot be mapped, or
whose chunk is flagged corrupted, yields NO payload and a mechanical reason —
the Slice 1A padding lesson, applied one layer lower.

This identity is deliberately NOT the Slice 1 `transport_buffer_sha256`, which
named the whole mapped GStreamer buffer as delivered. They coincide only in the
degenerate case (offset 0, size == maxsize, no wrap). A historical field is not
redefined; `transport_payload_sha256` is its own versioned identity.
"""
from __future__ import annotations

import hashlib
import struct

TRANSPORT_PAYLOAD_CONTRACT = "pw.transport_payload@1"

# spa_data types
SPA_DATA_MemPtr = 1
SPA_DATA_MemFd = 2
SPA_DATA_DmaBuf = 3
SPA_DATA_MemId = 4
_DATA_TYPE_NAMES = {1: "MemPtr", 2: "MemFd", 3: "DmaBuf", 4: "MemId"}

#: Only mappable system memory. DmaBuf is a negotiation this backend does not
#: implement, and it fails closed rather than being handled halfway.
MAPPABLE_DATA_TYPES = (SPA_DATA_MemPtr, SPA_DATA_MemFd)

SPA_CHUNK_FLAG_CORRUPTED = 1 << 0

# spa_meta types
SPA_META_Header = 1
_HEADER_FLAG_NAMES = (
    (1 << 0, "DISCONT"), (1 << 1, "CORRUPTED"), (1 << 2, "MARKER"),
    (1 << 3, "HEADER"), (1 << 4, "GAP"), (1 << 5, "DELTA_UNIT"),
)


def resolve_payload_ranges(
    *,
    data_type: int,
    data_pointer_present: bool,
    maxsize: int,
    chunk_offset: int,
    chunk_size: int,
    chunk_flags: int = 0,
) -> tuple:
    """(ranges, None) or (None, reason).

    `ranges` is a list of `(start, length)` inside the mapped allocation, in
    order. A wrapped chunk yields two ranges; nothing else yields more than one.
    """
    if int(data_type) not in MAPPABLE_DATA_TYPES:
        name = _DATA_TYPE_NAMES.get(int(data_type), str(data_type))
        return None, f"unsupported_memory_type:{name}"
    if not data_pointer_present:
        return None, "no_mapped_data_pointer"
    maxsize, chunk_offset, chunk_size = int(maxsize), int(chunk_offset), int(chunk_size)
    if int(chunk_flags) & SPA_CHUNK_FLAG_CORRUPTED:
        return None, "chunk_flagged_corrupted"
    if maxsize <= 0:
        return None, "zero_allocation"
    if chunk_size <= 0:
        return None, "empty_chunk"
    if chunk_size > maxsize:
        return None, "chunk_size_exceeds_allocation"
    if chunk_offset < 0 or chunk_offset >= maxsize:
        return None, "chunk_offset_outside_allocation"
    end = chunk_offset + chunk_size
    if end <= maxsize:
        return [(chunk_offset, chunk_size)], None
    # ring allocation: the valid range wraps the end of the buffer
    return [(chunk_offset, maxsize - chunk_offset), (0, end - maxsize)], None


def extract_payload(view, ranges) -> bytes:
    """Copy the valid bytes out of the mapped allocation into OWNED memory.

    The returned object is a plain `bytes`, independent of the PipeWire buffer,
    so it stays valid after `pw_stream_queue_buffer` recycles the original.
    """
    out = bytearray()
    for start, length in ranges:
        out += bytes(view[start:start + length])
    return bytes(out)


def transport_payload_sha256(payload: bytes) -> str:
    """Identity of the VALID transport payload under `pw.transport_payload@1`."""
    return hashlib.sha256(payload).hexdigest()


def payload_equals_whole_allocation(*, chunk_offset, chunk_size, maxsize) -> bool:
    """True only in the degenerate case where this contract and a whole-buffer
    hash would coincide. Exists so the difference can be asserted, not assumed."""
    return int(chunk_offset) == 0 and int(chunk_size) == int(maxsize)


def parse_meta_header(raw: bytes) -> dict:
    """`spa_meta_header`, verbatim. Nothing here is interpreted.

    In particular `seq` is the SOURCE's counter. It is not a monitor refresh
    count, and a gap in it is not a number of lost display frames, unless those
    semantics are separately established for this source.
    """
    if raw is None or len(raw) < 32:
        return {"present": False, "reason": "short_or_absent"}
    flags, offset, pts, dts_offset, seq = struct.unpack("<IIqqQ", raw[:32])
    return {
        "present": True,
        "flags": int(flags),
        "flag_names": [n for bit, n in _HEADER_FLAG_NAMES if flags & bit],
        "offset": int(offset),
        "pts": int(pts),
        "dts_offset": int(dts_offset),
        "seq": int(seq),
        "seq_semantics": "source counter; not a display-refresh count",
    }


def header_refuses_frame(header: dict) -> str | None:
    """A source that says the frame is corrupt is believed."""
    if not header or not header.get("present"):
        return None
    if "CORRUPTED" in (header.get("flag_names") or []):
        return "source_header_flagged_corrupted"
    return None


def data_type_name(data_type: int) -> str:
    return _DATA_TYPE_NAMES.get(int(data_type), str(data_type))


# ---------------------------------------------------------------------------
# sampling policy
# ---------------------------------------------------------------------------
SAMPLING_POLICY_ID = "first_valid_buffer_in_slot@1"
UNCOUNTED_BY_POLICY = "UNCOUNTED_BY_POLICY"


def slot_accepts(*, slot_open_mono_ns, slot_deadline_mono_ns, already_answered: bool,
                 arrival_mono_ns) -> tuple:
    """The V0 rule: the FIRST valid buffer delivered on or after the slot opens
    and before its deadline answers that slot. Every other source buffer is
    uncounted by policy — not a dropped sensory observation.
    """
    if already_answered:
        return False, UNCOUNTED_BY_POLICY
    if slot_open_mono_ns is None or slot_deadline_mono_ns is None:
        return False, UNCOUNTED_BY_POLICY
    if arrival_mono_ns < slot_open_mono_ns:
        return False, UNCOUNTED_BY_POLICY
    if arrival_mono_ns >= slot_deadline_mono_ns:
        return False, "after_slot_deadline"
    return True, "accepted_first_valid_in_slot"
