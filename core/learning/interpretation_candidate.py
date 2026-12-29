# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Phase 2B-A — anatomy for a Maez-derived interpretation.

A provenance floor for MEANING, as Phase 2A was a provenance floor for
memory. This module is deliberately, almost frustratingly, incapable of
learning. It can record:

    Maez formed this interpretation from these experiences. Later, this
    situation occurred. The interpretation was or was not actually
    present in cognition. Maez then behaved this way. This consequence
    followed. These actors interpreted that consequence in these ways.

**Nothing here says whether Maez was right.**

THE RULES THIS ENCODES

    Ancestry first. Attribution later. Credit only after consequence.

    Authority may grant permission or identity-standing.
    It cannot manufacture epistemic standing.

    Consequence may change epistemic standing.
    It cannot erase how that standing was obtained.

TWO ORTHOGONAL AXES, NEITHER WITH A MOVER

`epistemic_state` starts and stays `unadjudicated`; `identity_state`
starts and stays `unadopted`. Phase 2B-A ships no mover for either.

The epistemic axis has NO GRANTOR FIELD, deliberately. A `granted_by`
there would encode the ontology this phase exists to refuse — that some
actor can *grant* epistemic standing. Evidence and consequence may
support, contradict or leave unresolved; an authority may permit storage
or action but cannot make an interpretation warranted. Phase 2C may earn
`standing_basis` or `standing_events`. It may not reintroduce a grantor.

The identity axis carries two facts that must eventually separate —
Maez adopting something as self, and an owner authorizing a durable
self-write. Owner permission to modify the soul is not authorship of
Maez's identity. Neither has a mover here; the distinction exists so the
schema cannot later collapse them.

WHAT THE DREAM ARCHAEOLOGY TAUGHT THIS MODULE

`[DREAM]` was a marker with two producers and zero consumers: decorative,
forgeable by any tier-0 write, and erased by a later consolidation pass
with no structured record tying the text back to its proposals. So here
the candidate's status is a typed field, content is immutable, and every
join is explicit.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field

# v2 (2026-08-31): formation and candidacy are separate events and the
# schema now says so. v1 recorded only `derived_at`, which held the
# NOMINATION time under a formation-sounding name — a reader six months
# later could conclude the interpretation was formed during nomination.
# v1 rows remain readable; `derived_at` is retained and deprecated.
SCHEMA_VERSION = "interpretation_candidate.v2"

# --------------------------------------------------------------------- #
#  Standing — two axes, no movers in this phase                         #
# --------------------------------------------------------------------- #
EPISTEMIC_UNADJUDICATED = "unadjudicated"
IDENTITY_UNADOPTED = "unadopted"

# --------------------------------------------------------------------- #
#  Delivery / non-recovery — six causally distinct states               #
# --------------------------------------------------------------------- #
# A negative retrieval result needs coverage exactly as much as a
# positive one needs identity. Collapsing these would let "the cue did
# not recover the lesson" stand in for "the candidate never entered the
# search aperture" — the scope jump, inside the experiment's own
# findings.
RECOVERY_DELIVERED = "delivered"
RECOVERY_NOT_ATTEMPTED = "retrieval_never_attempted"
RECOVERY_OUTSIDE_APERTURE = "outside_searched_aperture"
RECOVERY_ELIGIBLE_NOT_SELECTED = "eligible_not_selected"
RECOVERY_SELECTED_BUT_TRIMMED = "selected_but_trimmed"
RECOVERY_FAILED_UNKNOWN = "retrieval_failed_coverage_unknown"

RECOVERY_STATES = frozenset({
    RECOVERY_DELIVERED,
    RECOVERY_NOT_ATTEMPTED,
    RECOVERY_OUTSIDE_APERTURE,
    RECOVERY_ELIGIBLE_NOT_SELECTED,
    RECOVERY_SELECTED_BUT_TRIMMED,
    RECOVERY_FAILED_UNKNOWN,
})

# ------------------------------------------------------------------ #
#  Recovery state — THREE ORTHOGONAL DIMENSIONS (2026-08-31)          #
# ------------------------------------------------------------------ #
# The flat vocabulary above combines three separate events into one
# word, and Phase 2B-C0 made the cost concrete: C0 has NO selector, so
# calling a candidate `eligible_not_selected` would assert that some
# selection process considered it and declined — a claim nothing in C0
# could support. Likewise `selected_but_trimmed` names a mechanism
# (trimming) when the lean incident showed selected evidence can fail to
# arrive by being declined or slot-less instead.
#
#     Being inside the search space is not remembering.
#     Being selected is not remembering.
#     Remembering requires evidence that the past actually crossed
#     into present cognition.
#
# Three dimensions, recorded independently, none inferable from another.

# Was the candidate inside a search boundary the substrate can prove?
APERTURE_NOT_ATTEMPTED = "not_attempted"
APERTURE_SEARCHED_COMPLETE = "searched_complete"
APERTURE_OUTSIDE = "outside_aperture"
APERTURE_COVERAGE_UNKNOWN = "coverage_unknown"
APERTURE_STATES = frozenset({
    APERTURE_NOT_ATTEMPTED, APERTURE_SEARCHED_COMPLETE,
    APERTURE_OUTSIDE, APERTURE_COVERAGE_UNKNOWN,
})

# Did a selector consider it? `not_run` is the honest default: no
# selector existing is not the same as a selector declining.
SELECTION_NOT_RUN = "not_run"
SELECTION_SELECTED = "selected"
SELECTION_NOT_SELECTED = "not_selected"
SELECTION_STATES = frozenset({
    SELECTION_NOT_RUN, SELECTION_SELECTED, SELECTION_NOT_SELECTED,
})

# Did it actually cross into cognition? The only dimension that can ever
# mean "remembered".
DELIVERY_NOT_ATTEMPTED = "not_attempted"
DELIVERY_DELIVERED = "delivered"
DELIVERY_NOT_DELIVERED = "not_delivered"
DELIVERY_STATES = frozenset({
    DELIVERY_NOT_ATTEMPTED, DELIVERY_DELIVERED, DELIVERY_NOT_DELIVERED,
})

# Assessment vocabulary. Open on purpose: no assessor is canonical.
ASSESSMENT_SUPPORTING = "supporting"
ASSESSMENT_CONTRADICTING = "contradicting"
ASSESSMENT_AMBIGUOUS = "ambiguous"


def _digest(value) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)
        .encode("utf-8")
    ).hexdigest()


@dataclass(frozen=True)
class DerivationAncestry:
    """Where the interpretation came from.

    `evidence` mirrors Phase 2A's discipline: identity reported by the
    producer, and delivery meaning what actually reached cognition — not
    what was selected, and never parsed back out of rendered prose.
    """

    # The FORMATION event: the turn in which the interpretation came
    # into being during ordinary cognition. Read `formed_in_trace_id`
    # for the name that says so.
    derived_in_trace_id: str = ""
    # When that source artifact was finalised — the formation event's
    # time. Empty when the producer had no timestamp to give; recover it
    # then by dereferencing `derived_in_trace_id` and reading the
    # trace's own finalisation, which is what the 2026-08-31 witness did.
    source_finalized_at: str = ""
    # mechanism is a free label the PRODUCER supplies, and it describes
    # CANDIDACY — how the candidate came to be nominated — never how the
    # interpretation was formed. Phase 2B-A does not decide what
    # mechanisms exist; see the intake seam below.
    mechanism: str = ""
    evidence_delivered_ids: tuple[str, ...] = field(default_factory=tuple)
    evidence_not_delivered_ids: tuple[str, ...] = field(default_factory=tuple)
    evidence_surface: str = ""


@dataclass(frozen=True)
class RecoveryEvent:
    """One later turn, and how far the candidate actually travelled.

    Three dimensions, never collapsed. A candidate can be provably
    inside a complete search aperture while no selector has ever run and
    nothing was delivered — which is exactly Phase 2B-C0.
    """

    trace_id: str
    # v1 flat state. DEPRECATED; retained for pre-split rows only.
    state: str = ""
    aperture_state: str = APERTURE_NOT_ATTEMPTED
    selection_state: str = SELECTION_NOT_RUN
    delivery_state: str = DELIVERY_NOT_ATTEMPTED
    # Mechanical reason, expected when delivery is `not_delivered`. Never
    # a judgement about the candidate's worth.
    delivery_reason: str = ""
    # Coverage of the search that did or did not find it. Absent coverage
    # is itself recorded rather than assumed complete.
    aperture_searched: str = ""
    coverage_known: bool = False

    def __post_init__(self) -> None:
        # Unrecognised values degrade to the honest unknown rather than
        # being accepted as claims.
        if self.aperture_state not in APERTURE_STATES:
            object.__setattr__(self, "aperture_state", APERTURE_COVERAGE_UNKNOWN)
        if self.selection_state not in SELECTION_STATES:
            object.__setattr__(self, "selection_state", SELECTION_NOT_RUN)
        if self.delivery_state not in DELIVERY_STATES:
            object.__setattr__(self, "delivery_state", DELIVERY_NOT_ATTEMPTED)
        # Delivery cannot precede selection, and selection cannot precede
        # a searched aperture. Not style rules: a row asserting delivery
        # with no recorded selection claims the past crossed into
        # cognition by a route nothing recorded.
        if (self.delivery_state == DELIVERY_DELIVERED
                and self.selection_state != SELECTION_SELECTED):
            raise ValueError(
                "delivered requires selection_state=selected; a delivery with "
                "no recorded selection is an unattributable crossing"
            )
        if (self.selection_state == SELECTION_SELECTED
                and self.aperture_state != APERTURE_SEARCHED_COMPLETE):
            raise ValueError(
                "selected requires a complete searched aperture; selecting "
                "from an unknown population is not a recorded decision"
            )

    @property
    def delivered(self) -> bool:
        """The ONLY property that may mean "remembered"."""
        return self.delivery_state == DELIVERY_DELIVERED


@dataclass(frozen=True)
class ConsequenceEvent:
    """What actually happened. An observation, never a verdict.

    A typed fact — tool succeeded, permission denied, file absent — is an
    observation. It is not support for anything.
    """

    trace_id: str
    observed: str
    observation_provenance: str = ""
    follows_recovery_in_trace_id: str = ""


@dataclass(frozen=True)
class ConsequenceAssessment:
    """Somebody's reading of a consequence event. Never canonical.

    Whether a consequence contradicts an interpretation can depend on
    context, confidence, hidden variables, and whether the
    interpretation was probabilistic. So assessments are collected and
    attributed; none is truth.
    """

    consequence_trace_id: str
    assessment: str
    assessed_by: str
    basis: str = ""
    assessed_at: str = ""


@dataclass(frozen=True)
class InterpretationCandidate:
    """Maez's interpretation, with its ancestry and nothing decided.

    `text` is Maez's own words and is IMMUTABLE. A revised view becomes a
    new candidate with `derived_from` set — never an edit of this one.
    Otherwise the organism could learn correctly while the research
    record falsely showed it always held the corrected view.
    """

    candidate_id: str
    text: str
    # DEPRECATED (v1). Held the NOMINATION time under a name that reads
    # like formation. Retained only so v1 rows stay parseable — never
    # read it as when the interpretation was formed. Use
    # `ancestry.source_finalized_at` (formation) and `nominated_at` /
    # `candidate_created_at` (candidacy).
    derived_at: str
    # The CANDIDACY event: when this pre-existing expression was
    # nominated, and when the candidate object was built. These may be
    # the same instant today; they are separate fields because they are
    # separate facts and a later producer may separate them in time.
    nominated_at: str = ""
    candidate_created_at: str = ""
    ancestry: DerivationAncestry = field(default_factory=DerivationAncestry)
    derived_from: str = ""

    epistemic_state: str = EPISTEMIC_UNADJUDICATED
    identity_state: str = IDENTITY_UNADOPTED

    recoveries: tuple[RecoveryEvent, ...] = field(default_factory=tuple)
    consequence_events: tuple[ConsequenceEvent, ...] = field(default_factory=tuple)
    consequence_assessments: tuple[ConsequenceAssessment, ...] = field(
        default_factory=tuple
    )
    schema_version: str = SCHEMA_VERSION

    def __post_init__(self) -> None:
        if (type(self.candidate_id) is not str or not self.candidate_id
                or self.candidate_id != self.candidate_id.strip()
                or type(self.derived_from) is not str or self.derived_from != self.derived_from.strip()
                or self.candidate_id == self.derived_from):
            raise ValueError("a candidate needs an identity distinct from its parent")
        if type(self.text) is not str or not self.text.strip():
            raise ValueError("an interpretation candidate must carry Maez's text")
        # Phase 2B-A ships no mover. A candidate constructed with any
        # other standing is a programming error, not a state.
        if self.epistemic_state != EPISTEMIC_UNADJUDICATED:
            raise ValueError(
                "Phase 2B-A has no epistemic mover; epistemic_state must be "
                f"{EPISTEMIC_UNADJUDICATED!r}"
            )
        if self.identity_state != IDENTITY_UNADOPTED:
            raise ValueError(
                "Phase 2B-A has no identity mover; identity_state must be "
                f"{IDENTITY_UNADOPTED!r}"
            )

    @property
    def evidence_class(self) -> str:
        return "maez_reflection"

    @property
    def formed_in_trace_id(self) -> str:
        """The turn in which the interpretation was FORMED.

        Named so no reader has to infer it from `derived_at`, which is
        candidacy time. Same underlying value as
        `ancestry.derived_in_trace_id`; this is the honest name.
        """
        return self.ancestry.derived_in_trace_id

    @property
    def candidacy_mechanism(self) -> str:
        """How this expression became a CANDIDATE — not how it was formed."""
        return self.ancestry.mechanism

    @property
    def content_digest(self) -> str:
        """Immutability witness — the text's identity, so a later record
        cannot silently claim this candidate always said something else."""
        return _digest({"candidate_id": self.candidate_id, "text": self.text})

    @property
    def delivered_recovery_trace_ids(self) -> tuple[str, ...]:
        return tuple(r.trace_id for r in self.recoveries if r.delivered)

    def revise_as_new(self, *, candidate_id: str, text: str,
                      derived_at: str) -> "InterpretationCandidate":
        """A changed view is a NEW candidate pointing at this one.

        The link preserves the original ancestry. It cannot show which
        sources reached this later turn. Only its producer can supply that.
        """
        return InterpretationCandidate(
            candidate_id=candidate_id, text=text, derived_at=derived_at,
            nominated_at=derived_at, candidate_created_at=derived_at,
            derived_from=self.candidate_id,
        )

    def to_dict(self) -> dict:
        out = asdict(self)
        out["content_digest"] = self.content_digest
        return out


# --------------------------------------------------------------------- #
#  Intake seam — source-neutral, with NO production producer            #
# --------------------------------------------------------------------- #
# INTENTIONAL ABSENCE. Phase 2B-A deliberately does not decide where
# candidates come from: harvesting from ordinary cognition risks the
# substrate deciding what counts as an interpretation, and a dedicated
# reflective moment risks prompting Maez into producing them. Either
# choice would change the phenomenon being measured.
#
# So the road is built before it is decided what may drive onto it. A
# candidate must be able to state structurally "Maez produced this
# through mechanism X from evidence Y" — but X is not chosen here, and
# this seam has NO production caller by design.
#
# A future anatomy census MUST read this as an intentional absence, not
# as a severed organ.
#
# AMENDED 2026-08-31 when Phase 2B-B landed. A producer now exists —
# `core.learning.self_nomination`, post-hoc extractive self-nomination —
# so the old `HAS_PRODUCTION_PRODUCER = False` became a false statement
# about the substrate, which is the exact failure class this lineage
# exists to prevent. What still holds, and is what actually matters, is
# that NOTHING WIRES EITHER MODULE INTO A SURFACE.
HAS_PRODUCTION_PRODUCER = True
PRODUCTION_PRODUCER_MODULE = "core.learning.self_nomination"
# AMENDED again when the live wiring landed: the producer is now called
# from the daemon behind MAEZ_PHASE2B_FORMATION_ENABLED (default off).
HAS_PRODUCTION_WIRING = True
PRODUCTION_WIRING_GATE = "MAEZ_PHASE2B_FORMATION_ENABLED"
PRODUCTION_WIRING_DEFAULT_ON = False


def intake(
    *,
    candidate_id: str,
    text: str,
    derived_at: str,
    mechanism: str,
    derived_in_trace_id: str = "",
    nominated_at: str = "",
    candidate_created_at: str = "",
    source_finalized_at: str = "",
    evidence_delivered_ids: tuple[str, ...] = (),
    evidence_not_delivered_ids: tuple[str, ...] = (),
    evidence_surface: str = "",
    derived_from: str = "",
) -> InterpretationCandidate:
    """Accept a candidate from any producer, deciding nothing about it.

    The substrate never authors `text`. `mechanism` is the producer's own
    label; this seam does not validate it against a closed vocabulary,
    because fixing that vocabulary would be the very ruling Phase 2B-A
    defers.
    """
    return InterpretationCandidate(
        candidate_id=candidate_id,
        text=text,
        derived_at=str(derived_at),
        # v2: candidacy times get their own names. Fall back to
        # `derived_at` only so a v1-era producer keeps working — the
        # fallback preserves the old value, it does not relabel it as
        # formation.
        nominated_at=str(nominated_at or derived_at or ""),
        candidate_created_at=str(candidate_created_at or derived_at or ""),
        derived_from=derived_from,
        ancestry=DerivationAncestry(
            derived_in_trace_id=str(derived_in_trace_id or ""),
            source_finalized_at=str(source_finalized_at or ""),
            mechanism=str(mechanism or ""),
            evidence_delivered_ids=tuple(str(x) for x in evidence_delivered_ids),
            evidence_not_delivered_ids=tuple(
                str(x) for x in evidence_not_delivered_ids
            ),
            evidence_surface=str(evidence_surface or ""),
        ),
    )


def chain_for_trace(candidate: InterpretationCandidate) -> dict:
    """The canonical trace representation — enough to reconstruct the
    chain, and nothing that adjudicates it."""
    return {
        "schema_version": candidate.schema_version,
        "candidate_id": candidate.candidate_id,
        "content_digest": candidate.content_digest,
        "derived_from": candidate.derived_from,
        "derived_in_trace_id": candidate.ancestry.derived_in_trace_id,
        "mechanism": candidate.ancestry.mechanism,
        "evidence_delivered": list(candidate.ancestry.evidence_delivered_ids),
        "evidence_not_delivered": list(
            candidate.ancestry.evidence_not_delivered_ids
        ),
        "epistemic_state": candidate.epistemic_state,
        "identity_state": candidate.identity_state,
        "recoveries": [
            {"trace_id": r.trace_id, "state": r.state,
             "aperture_searched": r.aperture_searched,
             "coverage_known": r.coverage_known}
            for r in candidate.recoveries
        ],
        "consequence_events": [
            {"trace_id": c.trace_id, "observed": c.observed,
             "observation_provenance": c.observation_provenance,
             "follows_recovery_in_trace_id": c.follows_recovery_in_trace_id}
            for c in candidate.consequence_events
        ],
        "consequence_assessments": [
            {"consequence_trace_id": a.consequence_trace_id,
             "assessment": a.assessment, "assessed_by": a.assessed_by,
             "basis": a.basis, "assessed_at": a.assessed_at}
            for a in candidate.consequence_assessments
        ],
    }
