# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""What Maez chose to say, and what the substrate let through.

THE DEFECT (proven live, 2026-09-01, proactive opinion 4f467d243f844bbe)

    Maez drafted 188 characters and decided to speak.
    The self-claim audit flagged one of two sentences and omitted it.
    A 50-character remnant reached the owner.
    The remnant was stored as `provenance_source=introspection,
    trust_tier=lived` with NO origin field, and the 188-character draft
    was written nowhere at all.

The consequence is not that the mouth constrained speech — it is allowed
to. The consequence is that the research record could no longer tell
whether Maez had chosen something substantive or something trivial. The
evidence needed to judge the proactive mouth was destroyed by the
proactive mouth's own safety layer.

    The mouth is allowed to constrain expression. It must not erase the
    difference between what the organism chose to express and what the
    substrate allowed through.

THREE STATES, NEVER COLLAPSED

    generated          Maez formed these words
    chosen for speech  Maez decided they were worth saying unsolicited
    delivered          what actually crossed the mouth after intervention

"Maez said X" collapses all three, and for the fried-rice event the three
differed: 188 / 188 / 50.

THE BOUNDARY THAT MAKES THIS USEFUL

    the decision is recorded BEFORE the audit runs

so `Maez wanted to say X` never has to be reconstructed from `the
substrate permitted Y`.

WHERE THIS DOES AND DOES NOT GO

Records land in a dedicated append-only RESEARCH log. The draft is
deliberately NOT written into ordinary memory or dialogue history: Maez
did not say it, and a draft stored as speech would become something Maez
later "remembers saying" — the same laundering this module exists to
document. Hash-only would not do either: answering whether a speech
decision was substantive, repetitive or trivial requires the actual text.
"""
from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass, asdict, field
from pathlib import Path

logger = logging.getLogger(__name__)

FLAG = "MAEZ_SPEECH_TRANSITION_RECORD_ENABLED"
_LOG_NAME = "proactive_speech_transitions.jsonl"

DECISION_SPEAK = "speak"
DECISION_NOTHING = "nothing"

DELIVERY_DELIVERED = "delivered"
DELIVERY_SUPPRESSED = "suppressed"


def enabled() -> bool:
    from core.infra.env_flags import strict_env_flag

    return strict_env_flag(FLAG)


def sha256_hex(text: str | None) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def _split_sentences(text: str) -> list[str]:
    import re

    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", text or "") if s.strip()]


def transition_id_for(candidate_id: str, cycle: int) -> str:
    """Stable join between the research record and the memory row.

    Derived from facts both sides already hold at their own moment, so
    neither has to carry state for the other.
    """
    return "st_" + sha256_hex(f"{candidate_id}|{int(cycle or 0)}")[:16]


@dataclass(frozen=True)
class SpeechTransition:
    candidate_id: str
    cycle: int
    surface: str
    # Stable join to the durable memory row written for this utterance.
    transition_id: str = ""
    # What the autonomous pass was looking at when it formed the thought.
    context_aperture: dict = field(default_factory=dict)

    # GENERATED + CHOSEN. Full text, not a hash: the research question is
    # what kind of thing Maez chose to say.
    draft_text: str = ""
    draft_sha256: str = ""
    draft_chars: int = 0
    decision: str = DECISION_NOTHING

    # The substrate's intervention, as the audit reports it.
    audit_ran: bool = False
    audit_mode: str = ""
    audit_rewritten: bool = False
    audit_flag_count: int = 0
    audit_input_sha256: str = ""
    post_audit_text: str = ""
    post_audit_sha256: str = ""
    post_audit_chars: int = 0
    # DERIVED, not reported by the audit: the audit surfaces mode /
    # rewritten / flag_count but no spans, so sentence-level omissions
    # are computed here by comparing the two texts. Labelled derived so
    # nobody mistakes it for producer evidence.
    derived_omitted_sentences: tuple = ()

    # DELIVERED.
    delivery_state: str = DELIVERY_SUPPRESSED
    delivery_reason: str = ""
    final_text: str = ""
    # 2026-09-02. The canonical local-time fact placed in this inference's
    # model-visible input, and the sha256 of the whole assembled prompt.
    # The pass record keeps only hashes of the wire input, so the prompt
    # hash is the link that turns "assembled" into "sent": it must equal
    # the msg0:user component sha256 on the matching inference pass.
    clock_fact: dict = field(default_factory=dict)
    prompt_sha256: str = ""
    final_sha256: str = ""
    final_origin: str = ""

    def to_dict(self) -> dict:
        d = asdict(self)
        d["derived_omitted_sentences"] = list(self.derived_omitted_sentences)
        return d


def build(
    *,
    candidate_id: str,
    cycle: int,
    surface: str,
    context_aperture: dict | None,
    draft_text: str,
    decision: str,
    audit_ran: bool = False,
    audit_outcome: dict | None = None,
    post_audit_text: str = "",
    delivery_state: str = DELIVERY_SUPPRESSED,
    delivery_reason: str = "",
    final_text: str = "",
    final_origin: str = "",
    clock_fact: dict | None = None,
    prompt_sha256: str = "",
) -> SpeechTransition:
    outcome = audit_outcome or {}
    omitted: tuple = ()
    if audit_ran and post_audit_text != draft_text:
        after = set(_split_sentences(post_audit_text))
        omitted = tuple(s for s in _split_sentences(draft_text) if s not in after)
    return SpeechTransition(
        transition_id=transition_id_for(str(candidate_id or ""), cycle),
        candidate_id=str(candidate_id or ""),
        cycle=int(cycle or 0),
        surface=str(surface or ""),
        context_aperture=dict(context_aperture or {}),
        draft_text=str(draft_text or ""),
        draft_sha256=sha256_hex(draft_text),
        draft_chars=len(draft_text or ""),
        decision=str(decision or DECISION_NOTHING),
        audit_ran=bool(audit_ran),
        audit_mode=str(outcome.get("mode") or ""),
        audit_rewritten=bool(outcome.get("rewritten")),
        audit_flag_count=int(outcome.get("flag_count") or 0),
        audit_input_sha256=sha256_hex(draft_text) if audit_ran else "",
        post_audit_text=str(post_audit_text or ""),
        post_audit_sha256=sha256_hex(post_audit_text) if audit_ran else "",
        post_audit_chars=len(post_audit_text or ""),
        derived_omitted_sentences=omitted,
        delivery_state=str(delivery_state or DELIVERY_SUPPRESSED),
        delivery_reason=str(delivery_reason or ""),
        final_text=str(final_text or ""),
        final_sha256=sha256_hex(final_text),
        final_origin=str(final_origin or ""),
        clock_fact=dict(clock_fact or {}),
        prompt_sha256=str(prompt_sha256 or "")
    )


def _log_path() -> Path:
    from core.infra import paths as _paths

    return Path(_paths.logs_dir()) / _LOG_NAME


def record(transition: SpeechTransition) -> bool:
    """Append one transition. Gated off by default. Never raises."""
    if not enabled():
        return False
    try:
        path = _log_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(transition.to_dict(), sort_keys=True) + "\n")
        logger.info(
            "speech_transition id=%s cycle=%s decision=%s draft_chars=%d "
            "audit_ran=%s audit_mode=%s rewritten=%s omitted_sentences=%d "
            "delivery=%s final_chars=%d origin=%s",
            transition.candidate_id, transition.cycle, transition.decision,
            transition.draft_chars, transition.audit_ran, transition.audit_mode,
            transition.audit_rewritten, len(transition.derived_omitted_sentences),
            transition.delivery_state, len(transition.final_text),
            transition.final_origin,
        )
        return True
    except Exception:  # pragma: no cover - instrumentation must never break a cycle
        logger.debug("speech_transition record skipped", exc_info=True)
        return False
