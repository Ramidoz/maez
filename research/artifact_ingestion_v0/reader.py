# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Text aperture over a retained artifact: byte offsets, never a split
character, EOF only at EOF. Every read re-verifies the retained bytes and
performs no acquisition."""
from __future__ import annotations

import codecs

from research.artifact_ingestion_v0 import artifact as ar


def read_text_chunk(record: dict, *, byte_offset: int, byte_limit: int, encoding="utf-8") -> dict:
    data = ar.load_retained(record)
    off, lim = max(0, int(byte_offset)), max(1, int(byte_limit))
    window = data[off:off + lim]
    dec = codecs.getincrementaldecoder(encoding)(errors="strict")
    text = dec.decode(window, final=False)
    # bytes the decoder is still holding are an incomplete sequence: back off
    held = len(dec.getstate()[0])
    consumed = len(window) - held
    if consumed == 0 and window:
        # a single sequence longer than the window: decode strictly to surface the error
        text = window.decode(encoding)
        consumed = len(window)
    next_offset = off + consumed
    end = next_offset >= len(data)
    return {
        "artifact_id": record["artifact_id"],
        "byte_offset": off, "byte_limit": lim, "bytes_consumed": consumed,
        "next_offset": next_offset, "remaining_bytes": len(data) - next_offset,
        "text": text, "encoding": encoding,
        "end_of_document": end,
        "aperture": "end_of_document" if end else "partial:more_remains",
        "fetches_performed": 0,
    }
