# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""Speaker-segment provenance — who actually authored which bytes.

    A container records that voices co-occurred. It does not make their
    epistemic identities interchangeable.

A `telegram_exchange` row is a coalesced pair: the owner's words and the
reply share one `provenance_source` and one `trust_tier`. Every consumer
that read them granted the whole container the owner's standing — so four
owner words conferred independently-grounded standing on 316 characters
the substrate itself had generated.

WHAT THIS ORGAN DOES. It VERIFIES a boundary a structural source already
recorded. It never discovers one. Three legs must hold together:

    linked owner-event identity   -> exact bytes and hash
    linked reply-event identity   -> exact bytes and hash
    deterministic projection      -> the exact parent hash

The projection is the ordered concatenation of the segment bytes, so a
source that cannot express the parent that way has not proved the
boundary. Any missing leg yields `segment_coverage=unknown`.

    Historical containers discarded the boundary at creation. It is not
    recoverable, so it is not guessed.

Nothing here reads a store, and nothing here is a record: the envelope is
a provenance-linked PROJECTION over claims supplied by the caller. History
is never rewritten.

Pre-registered at docs/superpowers/specs/2026-09-04-speaker-segment-provenance-PREREGISTRATION.md
(Amendment 1, gates G-S1…G-S6, G-S11).
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib

# Source types that are structurally coalescing containers: more than one
# voice may be inside, and the row alone cannot say where one ends.
CONTAINER_SOURCE_TYPES = frozenset({"telegram_exchange"})

AUTHORSHIP_MIXED = "mixed_authorship"
AUTHORSHIP_SINGLE = "single_author"
COVERAGE_STRUCTURAL = "structural"
COVERAGE_UNKNOWN = "unknown"

_NUL = "\x00"


@dataclass(frozen=True)
class SegmentClaim:
    """What a structural source asserts about one voice's bytes.

    A claim is not yet believed. `segment_envelope` checks it.
    """

    segment_id: str
    parent_occurrence_id: str
    position: int
    text: str
    content_sha256: str
    producer: str
    provenance_source: str
    trust_tier: str


def _sha(text: str) -> str:
    return hashlib.sha256(str(text).encode("utf-8")).hexdigest()


def _occurrence_identity(claim: SegmentClaim) -> str:
    """G-S6: parent occurrence, position, and content together.

    Identical bytes in two exchanges are two occurrences, because the
    parent and position differ. The same segment re-projected is stable,
    because nothing else enters.
    """
    return _sha(
        f"{claim.parent_occurrence_id}{_NUL}{int(claim.position)}{_NUL}{claim.content_sha256}"
    )


def _envelope(*, artifact_id, authorship, coverage, segments, reason) -> dict:
    return {
        "artifact_id": str(artifact_id or ""),
        "authorship": authorship,
        "segment_coverage": coverage,
        "segments": list(segments),
        "unresolved_reason": reason,
        # A whole-row verdict is permitted only where exactly one voice is
        # structurally established. An unresolved container never borrows
        # standing from a half it merely contains.
        "whole_row_standing_permitted": (
            coverage == COVERAGE_STRUCTURAL and len(segments) <= 1
        ),
        "is_projection": True,
    }


def _unresolved(artifact_id, reason) -> dict:
    return _envelope(artifact_id=artifact_id, authorship=AUTHORSHIP_MIXED,
                     coverage=COVERAGE_UNKNOWN, segments=(), reason=reason)


def segment_envelope(*, artifact_id: str, source_type: str, declared_segments=(),
                     parent_projection_sha256: str = "") -> dict:
    """Verify a recorded boundary, or report honestly that there is none."""
    claims = tuple(sorted(declared_segments or (), key=lambda c: int(c.position)))
    is_container = str(source_type or "") in CONTAINER_SOURCE_TYPES

    if not claims:
        if is_container:
            return _unresolved(artifact_id, "no structural segment claims supplied")
        # A non-coalescing row is one voice by construction, so the row is
        # its own segment and no projection is needed to say so.
        return _envelope(artifact_id=artifact_id, authorship=AUTHORSHIP_SINGLE,
                         coverage=COVERAGE_STRUCTURAL, segments=(), reason="")

    for claim in claims:
        if _sha(claim.text) != str(claim.content_sha256 or ""):
            return _unresolved(
                artifact_id,
                f"segment {claim.segment_id!r} content_sha256 does not match its bytes",
            )

    if not str(parent_projection_sha256 or ""):
        return _unresolved(artifact_id, "no declared parent projection to verify against")

    projected = _sha("".join(claim.text for claim in claims))
    if projected != str(parent_projection_sha256):
        return _unresolved(
            artifact_id,
            "segment projection does not reproduce the parent container",
        )

    segments = [
        {
            "segment_id": claim.segment_id,
            "occurrence_identity": _occurrence_identity(claim),
            "parent_occurrence_id": claim.parent_occurrence_id,
            "position": int(claim.position),
            "content_sha256": claim.content_sha256,
            "producer": claim.producer,
            "provenance_source": claim.provenance_source,
            "trust_tier": claim.trust_tier,
        }
        for claim in claims
    ]
    return _envelope(
        artifact_id=artifact_id,
        authorship=AUTHORSHIP_SINGLE if len(segments) <= 1 else AUTHORSHIP_MIXED,
        coverage=COVERAGE_STRUCTURAL, segments=segments, reason="",
    )
