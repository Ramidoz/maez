# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""Speaker-atomic turn storage — stop destroying the boundary at creation.

    Do not activate a provenance-sensitive reader while still
    manufacturing ambiguous records.

`core.cognition.speaker_segments` taught the READER to refuse a boundary
no structural source proved. It is permanently correct and permanently
uninformative for history, because the ordinary turn path stored one
concatenated string and no per-voice hash. This is the WRITER.

WHAT IS RECORDED. Who produced which exact bytes. Nothing here judges
whether what was said is true, supported, important or current:

    A lived occurrence means the utterance happened. It never means the
    assertion was correct.

AUTHORSHIP IS MECHANICAL. It is read from the value `delivered_origin`
already computed for that delivery, never assumed. Only a delivery the
model actually authored establishes Maez authorship; a substrate fallback
that reached the owner under Maez's name keeps its own authorship,
because it was not Maez's.

EXTERNAL MATERIAL IS BASIS, NOT AUTHORSHIP. Where fetched material
contributed to a reply, Maez remains the author and that material travels
as the segment's basis. Conflating the two is what produced the defect
this milestone repairs.

FORWARD ONLY. No historical row is read, migrated, re-stamped or
rewritten, and these projections are written to their own append-only
sink so they can never become duplicate recall candidates.

Pre-registered at docs/superpowers/specs/2026-09-04-speaker-atomic-turn-storage-PREREGISTRATION.md
(gates T-G1…T-G13).
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from core.cognition.delivered_origin import (
    ORIGIN_MODEL_OUTPUT,
    ORIGIN_MODEL_REWRITTEN,
)

SCHEMA_VERSION = "speaker_atomic_turn.v1"

# T-G10. Only a delivery the model actually authored may establish Maez
# authorship. Every other origin value keeps its own.
MAEZ_AUTHORING_ORIGINS = frozenset({ORIGIN_MODEL_OUTPUT, ORIGIN_MODEL_REWRITTEN})

AUTHOR_OWNER = "owner"
AUTHOR_MAEZ = "maez"
AUTHOR_SUBSTRATE = "substrate"

OWNER_PROVENANCE = "user_utterance"
_UNKNOWN_BASIS = {"basis_ids": [], "basis_coverage": "unknown"}
_NUL = "\x00"

_LIVE_SINK = None


def set_live_sink(path=None) -> None:
    """Armed by the daemon at startup. Importing this module grants nothing.

    Evidence authority comes from runtime composition, not importability,
    so a test process that merely imports the daemon cannot write here.
    """
    global _LIVE_SINK
    _LIVE_SINK = Path(path) if path else None


def live_sink():
    return _LIVE_SINK


def _sha(text: str) -> str:
    return hashlib.sha256(str(text).encode("utf-8")).hexdigest()


def author_of_delivery(delivered_text_origin: str) -> str:
    """Who produced the delivered bytes. Not whether they were any good."""
    if str(delivered_text_origin or "") in MAEZ_AUTHORING_ORIGINS:
        return AUTHOR_MAEZ
    return AUTHOR_SUBSTRATE


def _occurrence_identity(turn_id: str, position: int, content_sha256: str) -> str:
    """T-G2. The same bytes in two turns are two occurrences."""
    return _sha(f"{turn_id}{_NUL}{int(position)}{_NUL}{content_sha256}")


def _segment(*, turn_id, position, text, author, provenance_source, external_basis) -> dict:
    digest = _sha(text)
    return {
        "occurrence_identity": _occurrence_identity(turn_id, position, digest),
        "turn_id": turn_id,
        "position": int(position),
        "content": text,
        "content_sha256": digest,
        "content_chars": len(text),
        "author": author,
        "provenance_source": provenance_source,
        "external_basis": dict(external_basis or _UNKNOWN_BASIS),
    }


def build_turn_segments(*, turn_id: str, parent_container_id: str,
                        owner_segment_text: str, reply_segment_text: str,
                        reply_delivered_origin: str, recorded_at: str,
                        external_basis=None) -> dict:
    """Two voices, preserved apart, with the proof that they compose the parent.

    Both texts are supplied by the producer that made them. Nothing here
    looks inside either one to decide where a boundary falls.
    """
    segments = [
        _segment(turn_id=turn_id, position=0, text=owner_segment_text,
                 author=AUTHOR_OWNER, provenance_source=OWNER_PROVENANCE,
                 external_basis=None),
        _segment(turn_id=turn_id, position=1, text=reply_segment_text,
                 author=author_of_delivery(reply_delivered_origin),
                 # The actual origin is preserved, whatever it was.
                 provenance_source=str(reply_delivered_origin or ""),
                 external_basis=external_basis),
    ]
    return {
        "schema_version": SCHEMA_VERSION,
        "turn_id": turn_id,
        "parent_container_id": parent_container_id,
        # Leg 3: the ordered concatenation of the segment bytes, so a reader
        # can prove these segments really are that container.
        "parent_projection_sha256": _sha(
            "".join(s["content"] for s in segments)
        ),
        "recorded_at": recorded_at,
        "segments": segments,
    }


def record_turn_segments(record: dict, *, sink_path=None) -> dict:
    """Append-only. The line never carries the state of its own writing."""
    target = sink_path if sink_path is not None else _LIVE_SINK
    if target is None:
        return {"persisted": False, "line_sha256": "", "sink": ""}
    line = json.dumps(record, ensure_ascii=False, sort_keys=True)
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")
    return {"persisted": True, "line_sha256": _sha(line), "sink": str(target)}
