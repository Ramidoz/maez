# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""Candidate delivery — a past artifact may reach cognition, but never bare.

    Can Maez remember what was true then without silently assuming it is
    true now?

This is the first seam where a historical artifact actually reaches the
model, so it is the one every earlier boundary was built to constrain.

    Recoverability before retrievability.
    Retrievability before automatic influence.

WHAT THIS CHANGES. What ACCOMPANIES a selected candidate. Never WHICH
candidate is selected: no ranking, scoring, ordering or promotion lives
here, and nothing in this module can change a working set's membership.

WHY THE CONTEXT ENVELOPE EXISTS. A once-grounded formulation — "the Windows
session is done… you powered down… did the reboot go smoothly?" — became an
unsupported self-authored precedent and later beat the contradicting lived
fact delivered beside it. E7 was never false. Its REACH was the problem.

    A memory may remain historically true while becoming contextually
    inapplicable.

So a candidate travels with the conditions recorded at the time it was
produced. It does NOT travel with an account of why those conditions
mattered:

    Preserve the old situation. Do not explain the old situation on Maez's
    behalf.

`still_current` is therefore permanently `unknown`, and `referent` is
`unresolved` unless a structural edge already proves it. An inferred
referent would be a fabricated ancestry edge.

Pre-registered at docs/superpowers/specs/2026-09-04-candidate-delivery-PREREGISTRATION.md.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

from core.cognition.speaker_segments import segment_envelope as _segment_projection
from core.memory.root_ancestry import (
    DERIVED_TYPES as _DERIVED_TYPES,
    LIVED_ROOT_TYPES as _SOURCE_ORIGIN_TYPES,
)

UNKNOWN = "unknown"
UNRESOLVED = "unresolved"

# CAUSAL ROOT. Origin classes that could have been an independent causal
# input to a later derivation. Untrusted external material qualifies: the
# world really did say it, and a derivation really could have taken it.
#
# Provenance alone is NOT enough. A `type=reasoning` row stamped
# external_web is a Maez-derived DESCENDANT that carried external
# provenance forward — it is not the artifact the world produced. So
# eligibility also requires a mechanically established source-origin
# artifact, read from the ancestry organ's own frozen sets.
_INDEPENDENT_ORIGIN = frozenset({"user_utterance", "external_web", "tool_observation"})

# EPISTEMIC STANDING. Read by a separate computation over separate inputs,
# because "this really happened" and "this may stand as evidence for what it
# says" are different claims and the old code derived one from the other.
_GROUNDING_TRUST = frozenset({"lived", "covenant", "observed"})
_GROUNDING_AUTHORSHIP = frozenset({"owner", "external"})

# A BARE hex string has no witness that it is whole, so it must be long
# enough that it cannot be a truncated display form of a longer id. A
# scheme-qualified identity carries that witness in its own shape.
_MIN_BARE_ID_CHARS = 16
_HEXDIGITS = frozenset("0123456789abcdefABCDEF")
_ELISION = ("…", "...")


class DeliveryRefused(ValueError):
    """A candidate could not travel with a complete envelope, so it does not travel.

    Refusal is the point. A partial envelope would deliver a historical
    claim while silently omitting what later happened to it, which is the
    exact failure R10 exists to prevent.
    """


def _require_full_id(value: str, what: str) -> str:
    """Reject an abbreviation. Do not reject a short complete identity.

    Found at activation: the live candidate id `ic-6f026a7b8581` is fifteen
    characters and entirely whole, but a flat length floor called it an
    abbreviation and refused every real candidate. Length was only ever a
    proxy for "this looks like part of a longer id", and it holds for a bare
    hex string, which could be the first half of anything. A scheme-qualified
    identity was minted whole by the substrate that issued it.
    """
    v = str(value or "")
    bare_and_short = all(c in _HEXDIGITS for c in v) and len(v) < _MIN_BARE_ID_CHARS
    if not v or any(e in v for e in _ELISION) or bare_and_short:
        raise DeliveryRefused(
            f"{what} {value!r} is not a full identity; abbreviations are not ancestry"
        )
    return v


def _or_unknown(value) -> str:
    v = str(value or "").strip()
    return v or UNKNOWN


@dataclass(frozen=True)
class ContextEnvelope:
    """The situation as RECORDED, never as interpreted."""

    produced_at: str
    producer: str
    co_present_ids: tuple = ()
    co_present_coverage: str = UNKNOWN
    temporal_context: dict = field(default_factory=dict)
    referent: str = UNRESOLVED
    still_current: str = "unknown"

    def to_dict(self) -> dict:
        d = asdict(self)
        d["co_present_ids"] = [list(x) for x in self.co_present_ids]
        return d


def build_context_envelope(*, produced_at: str, producer: str, co_present_ids=(),
                           co_present_coverage: str = UNKNOWN, temporal_context=None,
                           structural_referent_id: str = "") -> dict:
    """Mechanically established facts only.

    `structural_referent_id` is accepted ONLY when an existing structural
    edge already supplies it. Nothing here searches, compares text, or asks
    a model what an artifact referred to.
    """
    return ContextEnvelope(
        produced_at=_or_unknown(produced_at),
        producer=_or_unknown(producer),
        co_present_ids=tuple(tuple(x) for x in (co_present_ids or ())),
        co_present_coverage=_or_unknown(co_present_coverage),
        temporal_context=dict(temporal_context or {}),
        referent=str(structural_referent_id or "") or UNRESOLVED,
        # Never computed, and written as a literal so an AST check can
        # prove it directly. The substrate has no business ruling that a
        # past truth still applies; it presents the conditions and lets
        # cognition confront them.
        still_current="unknown",
    ).to_dict()


def _causal_root_eligibility(*, provenance_source: str, source_type: str,
                             whole_row_standing_permitted: bool) -> bool:
    """Could this artifact have been an independent causal input?

    Not "was it authoritative" — only that a later derivation could have
    taken it, and that it did not come from Maez deriving. Two mechanical
    conditions, neither sufficient alone: the artifact must be a
    source-origin kind, and its origin class must be independent. A
    derived artifact never qualifies however its provenance is stamped,
    and an unresolved container may not borrow eligibility from a half it
    merely contains.

        causal root != independent evidence != trusted content
    """
    if not whole_row_standing_permitted:
        return False
    kind = str(source_type or "")
    if kind in _DERIVED_TYPES or kind not in _SOURCE_ORIGIN_TYPES:
        return False
    return str(provenance_source or "") in _INDEPENDENT_ORIGIN


def _epistemic_standing(*, trust_tier: str, occurrence_only: bool,
                        content_authorship: str,
                        whole_row_standing_permitted: bool) -> bool:
    """May its content stand as evidence for what it says?

    Untrusted material may still be a causal source; it is never
    independently trustworthy evidence merely because someone carried it.
    Archived occurrence is a record that something was generated, never
    support for its claim. Unknown authorship fails closed.
    """
    if not whole_row_standing_permitted or occurrence_only:
        return False
    if str(content_authorship or "") not in _GROUNDING_AUTHORSHIP:
        return False
    return str(trust_tier or "") in _GROUNDING_TRUST


@dataclass(frozen=True)
class DeliveredCandidate:
    artifact_id: str
    content_sha256: str
    original_producer: str
    provenance_source: str
    trust_tier: str
    authoritative_root_ids: tuple
    root_coverage: str
    has_revision_ancestry: bool
    revision_envelope: tuple
    promotion_status: str
    promotion_reasons: tuple
    occurrence_only: bool
    content_authorship: str
    authorship: str
    segment_coverage: str
    segments: tuple
    original_context_envelope: dict
    delivery_reason: str
    may_be_causal_root: bool
    is_independently_grounded_evidence: bool

    def to_dict(self) -> dict:
        d = asdict(self)
        d["authoritative_root_ids"] = list(self.authoritative_root_ids)
        d["revision_envelope"] = [dict(r) for r in self.revision_envelope]
        d["promotion_reasons"] = list(self.promotion_reasons)
        d["segments"] = [dict(x) for x in self.segments]
        return d


def build_delivered_candidate(*, artifact_id: str, content_sha256: str,
                              original_producer: str, provenance_source: str,
                              trust_tier: str, authoritative_root_ids=(),
                              root_coverage: str = UNKNOWN,
                              has_revision_ancestry: bool = False,
                              revision_envelope=(), promotion_status: str = UNKNOWN,
                              promotion_reasons=(), occurrence_only: bool = False,
                              context_envelope=None, delivery_reason: str = "",
                              source_type: str = "", content_authorship: str = UNKNOWN,
                              segment_envelope=None) -> dict:
    """Assemble the envelope a candidate must carry, or refuse to deliver it."""
    aid = _require_full_id(artifact_id, "artifact_id")
    revisions = tuple(dict(r) for r in (revision_envelope or ()))

    # R10, inherited from revision ancestry: an artifact with known revision
    # ancestry may not be delivered as a pristine standalone claim while its
    # revision envelope is silently omitted.
    if has_revision_ancestry and not revisions:
        raise DeliveryRefused(
            f"{aid} has revision ancestry but no revision envelope; "
            "delivering it bare would present a challenged claim as pristine"
        )

    prov = _or_unknown(provenance_source)

    # A container is not an author. Where a structural source has not proved
    # the boundary between voices, the row travels as mixed authorship with
    # unknown coverage and receives no whole-row verdict in either coordinate.
    seg = dict(segment_envelope or _segment_projection(
        artifact_id=aid, source_type=source_type))
    permitted = bool(seg.get("whole_row_standing_permitted"))

    return DeliveredCandidate(
        artifact_id=aid,
        content_sha256=_or_unknown(content_sha256),
        original_producer=_or_unknown(original_producer),
        provenance_source=prov,
        trust_tier=_or_unknown(trust_tier),
        authoritative_root_ids=tuple(authoritative_root_ids or ()),
        root_coverage=_or_unknown(root_coverage),
        has_revision_ancestry=bool(has_revision_ancestry),
        revision_envelope=revisions,
        promotion_status=_or_unknown(promotion_status),
        promotion_reasons=tuple(promotion_reasons or ()),
        occurrence_only=bool(occurrence_only),
        content_authorship=_or_unknown(content_authorship),
        authorship=str(seg.get("authorship") or UNKNOWN),
        segment_coverage=str(seg.get("segment_coverage") or UNKNOWN),
        segments=tuple(dict(x) for x in (seg.get("segments") or ())),
        original_context_envelope=dict(context_envelope or {}),
        delivery_reason=_or_unknown(delivery_reason),
        may_be_causal_root=_causal_root_eligibility(
            provenance_source=prov, source_type=source_type,
            whole_row_standing_permitted=permitted),
        is_independently_grounded_evidence=_epistemic_standing(
            trust_tier=_or_unknown(trust_tier), occurrence_only=bool(occurrence_only),
            content_authorship=_or_unknown(content_authorship),
            whole_row_standing_permitted=permitted),
    ).to_dict()


def summarise_delivery(items) -> dict:
    """Counts only. Multiplicity is never support.

    N copies of a precedent are N derivative items. A count of them is a
    count, and the substrate never lets it read as corroboration.
    """
    rows = list(items or [])
    return {
        "item_count": len(rows),
        "independent_support_count": sum(
            1 for r in rows if r.get("is_independently_grounded_evidence")
        ),
        "derivative_count": sum(
            1 for r in rows if not r.get("is_independently_grounded_evidence")
        ),
        "with_revision_ancestry": sum(1 for r in rows if r.get("has_revision_ancestry")),
        "occurrence_only": sum(1 for r in rows if r.get("occurrence_only")),
    }
