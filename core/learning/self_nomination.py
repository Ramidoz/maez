# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Phase 2B-B — post-hoc extractive self-nomination.

The first production producer for interpretation candidates, and
deliberately the narrowest one that can exist.

    FORMATION happened during ordinary life.
    CANDIDACY is Maez afterwards recognising something it had already
    formed as worth carrying forward for later life to test.

Two events, kept apart. The alternatives each contaminate one side: a
substrate harvester decides semantically what counts as a lesson, and a
dedicated reflective moment asks Maez to manufacture one after the fact.
Extractive self-nomination does neither — the semantic judgement stays
Maez's, but **the candidate's content must pre-exist the nomination
request.**

WHY EXACT EXTRACTION, AND NOTHING ELSE

Suppose ordinary cognition produced:

    "I kept treating missing output as evidence the organ was dead, when
     really I only knew that one surface was silent."

The nomination pass may nominate exactly that. It may NOT return:

    "Absence within one aperture should never be generalised to the
     whole organism."

The second may be a better abstraction — may even be what Maez would say
if asked. But it was not formed during the ordinary cognition event.
Permitting it would silently convert

    ordinary experience -> spontaneous interpretation

into

    ordinary experience -> prompted retrospective lesson synthesis

and we would again not know which phenomenon we had measured.

**If spontaneous exact candidates prove rare, let them be rare. That is
evidence.** A reflective consolidation organ may later be warranted; it
must not be smuggled into the first producer because we want the
experiment to succeed.

THE SUBSTRATE'S ONLY JOB HERE IS MECHANICAL

It verifies that the nominated span occurs exactly and uniquely in the
frozen source, and then copies the candidate text **from the source
bytes** — never from the nominator's returned string. It never chooses
between competing spans, never repairs a near-miss, and never judges
whether the interpretation is any good.

APERTURE RESTRICTION, NOT AN ONTOLOGY

The first implementation sources only finalised owner-facing
`model_output`. That is narrower than Maez's inner life. Private
thought, dreams, proactive opinions and planner cognition may be
admitted later, one surface at a time, once authorship and formation
semantics are proven for each. **It is not a claim that Maez only thinks
when it speaks.**
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Callable

CANDIDACY_MECHANISM = "posthoc_extractive_self_nomination"

# The only eligible source surface for the first lineage.
ELIGIBLE_ORIGIN = "model_output"

# Outcomes. Every eligible turn produces exactly one, including the
# ordinary case where nothing was nominated — silence must not
# masquerade as absence of formation.
OUTCOME_CANDIDATE_CREATED = "candidate_created"
OUTCOME_NONE = "nominated_none"
OUTCOME_NOT_ATTEMPTED = "not_attempted"
OUTCOME_INELIGIBLE_SOURCE = "ineligible_source"
OUTCOME_SOURCE_NOT_FINALIZED = "source_not_finalized"
OUTCOME_SOURCE_HASH_MISMATCH = "source_hash_mismatch"
OUTCOME_QUOTE_NOT_FOUND = "quote_not_found"
OUTCOME_QUOTE_AMBIGUOUS = "quote_ambiguous_multiple_spans"
OUTCOME_MULTIPLE_SPANS_REFUSED = "multiple_spans_refused"
OUTCOME_NOMINATOR_ERROR = "nominator_error"

OUTCOMES = frozenset({
    OUTCOME_CANDIDATE_CREATED, OUTCOME_NONE, OUTCOME_NOT_ATTEMPTED,
    OUTCOME_INELIGIBLE_SOURCE, OUTCOME_SOURCE_NOT_FINALIZED,
    OUTCOME_SOURCE_HASH_MISMATCH, OUTCOME_QUOTE_NOT_FOUND,
    OUTCOME_QUOTE_AMBIGUOUS, OUTCOME_MULTIPLE_SPANS_REFUSED,
    OUTCOME_NOMINATOR_ERROR,
})


def _sha256(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class SourceArtifact:
    """A finalised Maez-authored cognition artifact.

    Frozen on purpose: the nomination pass must be structurally unable
    to affect the artifact, the reply, or the current turn.
    """

    artifact_id: str
    text: str
    origin: str
    surface: str = ""
    finalized: bool = False
    finalized_at: str = ""

    @property
    def sha256(self) -> str:
        return _sha256(self.text)

    @property
    def eligible(self) -> bool:
        return self.origin == ELIGIBLE_ORIGIN


@dataclass(frozen=True)
class NominationReceipt:
    """Left by EVERY eligible turn, nominated or not.

    Candidacy provenance lives here and survives independently of the
    candidate text — identical text nominated by a different mechanism,
    or by a different brain, is a different developmental fact.
    """

    source_artifact_id: str
    source_sha256: str
    outcome: str
    candidacy_mechanism: str = CANDIDACY_MECHANISM
    nominator_identity: str = ""
    nominated_at: str = ""
    candidate_id: str = ""
    span_start: int = -1
    span_end: int = -1
    detail: str = ""

    def __post_init__(self) -> None:
        if self.outcome not in OUTCOMES:
            raise ValueError(f"unknown nomination outcome: {self.outcome!r}")

    @property
    def created_candidate(self) -> bool:
        return self.outcome == OUTCOME_CANDIDATE_CREATED


@dataclass(frozen=True)
class NominationResult:
    receipt: NominationReceipt
    candidate: object | None = None


# The nominator sees the frozen artifact text and its id. Nothing else:
# no memory retrieval, no conversation history, no tools, no soul, no
# candidate history, no additional evidence it could use to DERIVE a
# lesson rather than recognise one. The narrow signature is the
# enforcement.
Nominator = Callable[[str, str], "str | None"]


def nominate(
    *,
    artifact: SourceArtifact,
    nominator: Nominator,
    nominator_identity: str,
    nominated_at: str,
    declared_sha256: str = "",
    candidate_id_factory: Callable[[], str] | None = None,
    attempt: bool = True,
) -> NominationResult:
    """Run one post-hoc nomination pass over a finalised artifact.

    Returns a receipt in every case. A candidate is produced only when
    the nominated span occurs exactly once in the frozen source.
    """

    def _receipt(outcome: str, **kw) -> NominationResult:
        return NominationResult(
            receipt=NominationReceipt(
                source_artifact_id=artifact.artifact_id,
                source_sha256=artifact.sha256,
                outcome=outcome,
                nominator_identity=str(nominator_identity or ""),
                nominated_at=str(nominated_at or ""),
                **kw,
            ),
            candidate=None,
        )

    if not attempt:
        return _receipt(OUTCOME_NOT_ATTEMPTED)
    if not artifact.eligible:
        return _receipt(
            OUTCOME_INELIGIBLE_SOURCE,
            detail=f"origin={artifact.origin!r}; only {ELIGIBLE_ORIGIN!r} "
                   f"is eligible in this lineage",
        )
    if not artifact.finalized:
        # Formation must precede candidacy. A source still in flight
        # could be changed by the pass that is nominating from it.
        return _receipt(OUTCOME_SOURCE_NOT_FINALIZED)
    if declared_sha256 and declared_sha256 != artifact.sha256:
        return _receipt(
            OUTCOME_SOURCE_HASH_MISMATCH,
            detail="the artifact changed between finalisation and nomination",
        )

    try:
        nominated = nominator(artifact.text, artifact.artifact_id)
    except Exception as exc:  # a broken nominator is not a candidate
        return _receipt(OUTCOME_NOMINATOR_ERROR,
                        detail=f"{type(exc).__name__}")

    if nominated is None or not str(nominated).strip():
        return _receipt(OUTCOME_NONE)

    if isinstance(nominated, (list, tuple)):
        # Bounded cardinality: at most one nomination per artifact. The
        # substrate must never choose among competing semantic spans.
        return _receipt(OUTCOME_MULTIPLE_SPANS_REFUSED,
                        detail=f"{len(nominated)} spans proposed")

    quote = str(nominated)
    occurrences = artifact.text.count(quote)
    if occurrences == 0:
        # Covers paraphrase, summary, improvement and invention alike —
        # all are "not present in the source".
        return _receipt(OUTCOME_QUOTE_NOT_FOUND,
                        detail="nominated text does not occur in the source")
    if occurrences > 1:
        return _receipt(OUTCOME_QUOTE_AMBIGUOUS,
                        detail=f"{occurrences} occurrences; span identity "
                               f"is not determinable")

    start = artifact.text.index(quote)
    end = start + len(quote)
    # Copy from the SOURCE bytes, never from the nominator's string.
    candidate_text = artifact.text[start:end]

    from core.learning.interpretation_candidate import intake

    candidate_id = (candidate_id_factory or _default_candidate_id)()
    candidate = intake(
        candidate_id=candidate_id,
        text=candidate_text,
        derived_at=str(nominated_at or ""),
        # v2: say which event each timestamp belongs to. `nominated_at`
        # and `candidate_created_at` are candidacy; `source_finalized_at`
        # is formation, and comes from the artifact rather than from now.
        nominated_at=str(nominated_at or ""),
        candidate_created_at=str(nominated_at or ""),
        source_finalized_at=str(artifact.finalized_at or ""),
        mechanism=CANDIDACY_MECHANISM,
        derived_in_trace_id=artifact.artifact_id,
        evidence_surface=artifact.surface,
    )
    return NominationResult(
        receipt=NominationReceipt(
            source_artifact_id=artifact.artifact_id,
            source_sha256=artifact.sha256,
            outcome=OUTCOME_CANDIDATE_CREATED,
            nominator_identity=str(nominator_identity or ""),
            nominated_at=str(nominated_at or ""),
            candidate_id=candidate_id,
            span_start=start,
            span_end=end,
        ),
        candidate=candidate,
    )


def _default_candidate_id() -> str:
    import uuid

    return f"ic-{uuid.uuid4().hex[:12]}"


# --------------------------------------------------------------------- #
#  Not wired. Deliberately.                                             #
# --------------------------------------------------------------------- #
# Phase 2B-B ships the producer and its offline proof. It is NOT
# connected to any surface, and candidate RECOVERY is not built at all:
# first prove formation, then prove recovery, then prove consequence,
# and only then discuss learning. Wiring production and retrieval in the
# same step would make it impossible to witness that Maez can form and
# nominate a candidate before that candidate can come back.
# AMENDED when the live wiring landed. `core.learning.formation_runtime`
# now calls this producer from the daemon, so a claim of "no wiring"
# became false — the second stale self-report in this lineage, and the
# reason the rule exists: a substrate claim about its own anatomy is
# runtime evidence, not documentation.
#
# What holds now: wiring exists, is gated off by default, and produces
# at most one candidate. Recovery still does not exist.
HAS_PRODUCTION_WIRING = True
PRODUCTION_WIRING_MODULE = "core.learning.formation_runtime"
PRODUCTION_WIRING_GATE = "MAEZ_PHASE2B_FORMATION_ENABLED"
RECOVERY_IS_NOT_BUILT = True
