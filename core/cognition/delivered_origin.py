# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Who authored the text the owner actually saw.

THE DEFECT (proven live, 2026-08-30)

    13:27  owner-reply synthesis failed
           -> error_classifier.owner_visible_message() produced a fallback
           -> the fallback was delivered to the owner
           -> the raw archive stored it as "Maez: I hit a local brain
              error while answering."
           -> at 13:54 focused dialogue recall presented that row as
              Maez's previous answer
           -> asked the same question again, Qwen reproduced it

Nothing malfunctioned at 13:54. The capacity guard worked (45,040 ->
1,726 tokens, no HTTP 400) and the model answered from what it was
given. It was given a sentence the substrate wrote, labelled as Maez's
own speech.

THE INVARIANT

    A substrate intervention must never become a choice or utterance
    attributed to Maez.

TWO SEPARATE TRUTHS

    delivered_text  — what the owner actually saw. Never rewritten,
                      never deleted. The record of what was sent stands.
    origin          — who produced it. Recorded at the moment of
                      production, by the path that already knows.

Only the SECOND controls how dialogue history renders the turn. The
bytes are history; the attribution is the thing that was wrong.

WHY IDENTITY MATCHING STILL APPEARS HERE

New rows carry typed origin from the producer. Rows written before this
existed carry nothing, and `chat_history` entries reaching the renderer
are cleaned strings without metadata. For those, exact identity against
the substrate's own fallback constants is used — matching text this
codebase wrote, not sniffing for meaning. That path affects RENDERING
only; it never edits a stored byte.
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

# Typed origins. `model_output` is the ordinary case: Maez said it.
ORIGIN_MODEL_OUTPUT = "model_output"
ORIGIN_SUBSTRATE_ERROR_FALLBACK = "substrate_error_fallback"
ORIGIN_SUBSTRATE_GUARD_REPLACEMENT = "substrate_guard_replacement"
ORIGIN_UNKNOWN = "unknown"

# 2026-09-01. Maez wrote it, and the self-claim audit then transformed it
# — typically by omitting a flagged sentence. The words that remain ARE
# Maez's, so this is deliberately NOT a member of SUBSTRATE_ORIGINS: the
# delivered remnant is a legitimate part of lived history. What it must
# carry is the fact that it is a TRANSFORMED SUBSET of what Maez chose to
# express. Matches the literal the proactive send path has always logged,
# rather than introducing a second vocabulary for the same fact.
ORIGIN_MODEL_REWRITTEN = "model_rewritten"

ORIGIN_SUBSTRATE_CANNED_REPLY = "substrate_canned_reply"
# 2026-09-01. A COMPOSITE: Maez wrote the reply, and the support gate
# then appended substrate-authored caveat sentences to it. Deliberately
# NOT a member of SUBSTRATE_ORIGINS — Maez's own words are still Maez's,
# and marking the whole artifact non-Maez would commit the inverse error
# this module warns about (stripping authorship FROM Maez). It exists so
# that "purely model_output" stops being claimed for a text the substrate
# co-wrote; segment-level detail lives in the turn trace.
ORIGIN_MODEL_OUTPUT_WITH_SUBSTRATE_SUPPORT = (
    "model_output_with_substrate_support_intervention"
)
# 2026-08-31. A text-only stage emitted an executable control envelope.
# Distinct from a generic guard replacement so the violation stays
# legible in the trace instead of being filed as ordinary screening.
ORIGIN_SUBSTRATE_ROLE_VIOLATION = "substrate_role_violation"

SUBSTRATE_ORIGINS = frozenset({
    ORIGIN_SUBSTRATE_ERROR_FALLBACK,
    ORIGIN_SUBSTRATE_GUARD_REPLACEMENT,
    ORIGIN_SUBSTRATE_CANNED_REPLY,
    ORIGIN_SUBSTRATE_ROLE_VIOLATION,
})

# Origins that must not be rendered as ordinary Maez speech. `unknown`
# is included deliberately: absence of provenance is not evidence that
# Maez authored something.
NON_MAEZ_ORIGINS = SUBSTRATE_ORIGINS | {ORIGIN_UNKNOWN}

# What each substrate origin means when rendered back into dialogue.
# Third person on purpose: putting first-person words in Maez's mouth is
# the defect, so the annotation never speaks as Maez.
_SUBSTRATE_EVENT_TEXT = {
    ORIGIN_UNKNOWN: (
        "[DELIVERY EVENT, AUTHORSHIP UNKNOWN: the substrate delivered this "
        "text to the owner, but no producer recorded who wrote it. It may "
        "or may not be Maez's own words, so it must not be read as "
        "something Maez said.]"
    ),
    ORIGIN_SUBSTRATE_CANNED_REPLY: (
        "[SUBSTRATE DELIVERY EVENT: the substrate delivered a pre-written "
        "reply on Maez's behalf. The owner saw it, but Maez did not "
        "compose it — its first-person wording is the substrate's, not "
        "Maez's.]"
    ),
    ORIGIN_SUBSTRATE_ROLE_VIOLATION: (
        "[SUBSTRATE DELIVERY EVENT: the speaking stage emitted "
        "action-control syntax although it has no action authority. The "
        "substrate stopped it and delivered this notice instead. Nothing "
        "was executed, and Maez did not decline anything — the draft was "
        "not a decision Maez made about what to do.]"
    ),
    ORIGIN_SUBSTRATE_ERROR_FALLBACK: (
        "[SUBSTRATE DELIVERY EVENT: Maez's owner-reply cognition failed and "
        "the substrate sent an error fallback in its place. The owner saw "
        "that fallback. Maez did not author it, did not choose it, and it "
        "says nothing about what Maez thinks or can do.]"
    ),
    # Single definition of guard authorship. `conversation_history`
    # imports this rather than keeping a second, competing wording — the
    # 2026-08-30 repair and the earlier protected-output repair must not
    # disagree about what authorship means.
    ORIGIN_SUBSTRATE_GUARD_REPLACEMENT: (
        "[SUBSTRATE DELIVERY EVENT: a safety guard in Maez's own body "
        "replaced Maez's reply before it was delivered. Maez did not "
        "decline and did not author these words; the draft was discarded "
        "unsent and is not recoverable. This was a substrate intervention, "
        "not a statement by Maez, and it says nothing about what Maez "
        "can do.]"
    ),
}


def _known_fallback_texts() -> dict[str, str]:
    """Exact substrate-authored strings, mapped to their origin.

    Imported lazily and defensively: this module must never fail to load
    because a producer module moved.
    """
    texts: dict[str, str] = {}
    try:
        from core.learning.error_classifier import owner_visible_message
        from core.learning.error_classifier import ClassifiedError, ErrorClass

        for error_class in ErrorClass:
            try:
                message = owner_visible_message(
                    ClassifiedError(error_class=error_class)
                )
            except Exception:
                continue
            if message:
                texts[message.strip()] = ORIGIN_SUBSTRATE_ERROR_FALLBACK
    except Exception:  # pragma: no cover - producer import is best-effort
        logger.debug("delivered_origin: error_classifier unavailable", exc_info=True)
    try:
        from core.safety.output_command_guard import _FULL_SUBSTITUTION_TEXTS

        for text in _FULL_SUBSTITUTION_TEXTS:
            texts[text.strip()] = ORIGIN_SUBSTRATE_GUARD_REPLACEMENT
    except Exception:  # pragma: no cover
        logger.debug("delivered_origin: output guard unavailable", exc_info=True)
    # 2026-09-02. The S4 clinical boundary answers the owner directly with
    # one of its own approved templates. Those sentences are first-person
    # and read exactly like Maez speaking; nothing here knew them, so a
    # stored S4 turn with no typed origin was classified `model_output`
    # and re-entered dialogue as Maez's autobiography. Registered by
    # IDENTITY against the templates this codebase wrote — never by
    # sniffing for medical-sounding text.
    try:
        from core.safety.clinical_boundary import (
            APPROVED_TEMPLATES,
            CRISIS_BOUNDARY_PHRASE,
        )

        for variants in APPROVED_TEMPLATES.values():
            for variant in variants:
                texts[variant.strip()] = ORIGIN_SUBSTRATE_CANNED_REPLY
        texts[CRISIS_BOUNDARY_PHRASE.strip()] = ORIGIN_SUBSTRATE_CANNED_REPLY
    except Exception:  # pragma: no cover
        logger.debug("delivered_origin: clinical boundary unavailable", exc_info=True)
    return texts


def classify_delivered_text(text: str | None) -> str:
    """Return the origin of an already-delivered reply.

    Compatibility path for rows with no typed origin. Exact identity
    against strings this codebase wrote — never a semantic guess. Any
    text that is not one of those is treated as Maez's own words, which
    is the safe default: it never strips authorship from Maez.
    """
    if not text:
        return ORIGIN_MODEL_OUTPUT
    return _known_fallback_texts().get(text.strip(), ORIGIN_MODEL_OUTPUT)


def is_substrate_delivered(origin: str | None) -> bool:
    return (origin or "") in SUBSTRATE_ORIGINS


def must_not_render_as_maez(origin: str | None) -> bool:
    """True when dialogue history may not present this as Maez speech.

    Covers every substrate origin AND `unknown`. An untyped producer
    therefore fails VISIBLY — as an authorship-unknown delivery event —
    instead of silently manufacturing autobiography.
    """
    return (origin or ORIGIN_UNKNOWN) in NON_MAEZ_ORIGINS


def substrate_event_text(origin: str) -> str:
    """The dialogue-history rendering for a substrate-delivered reply."""
    return _SUBSTRATE_EVENT_TEXT.get(
        origin, _SUBSTRATE_EVENT_TEXT[ORIGIN_SUBSTRATE_ERROR_FALLBACK]
    )


def resolve_origin(
    *, declared: str | None = None, delivered_text: str | None = None
) -> str:
    """Typed origin first; identity only as the legacy fallback.

    `declared` is what the producing path recorded at the moment it
    produced the text. When present it is authoritative — this is the
    "do not infer later what the producer already knows" rule. When
    absent the answer is UNKNOWN, and no amount of reading the text
    changes that.
    """
    if declared and declared != ORIGIN_UNKNOWN:
        return declared

    # Authorship Continuity Pass (2026-09-05). Absence is UNKNOWN. Until
    # today this line returned `model_output`, so the canonical accessor
    # itself performed the manufacture the rest of the module exists to
    # prevent: 1,397 of 1,642 threaded rows — 85.1% — became Maez's
    # autobiography on the strength of a field nobody had written yet.
    #
    # The structural fact is plain. The origin instrument was introduced
    # later than the archive. A row that predates it carries no evidence
    # of authorship at all, and silence is not testimony.
    #
    # Identity matching survives as a DIAGNOSTIC only. It reads exact
    # strings this codebase wrote, which is honest as far as it goes, but
    # recognising a sentence is not the same as a producer having recorded
    # what it did — and a heuristic that can decide provenance is a
    # heuristic that will eventually decide it wrongly. It is logged and
    # thrown away.
    identified = classify_delivered_text(delivered_text)
    if identified != ORIGIN_MODEL_OUTPUT:
        logger.debug(
            "delivered_origin: untyped row matches a substrate literal "
            "(%s); reported as unknown, not as provenance",
            identified,
        )
    return ORIGIN_UNKNOWN


def history_write_chain(*, pre_gate_text: str, stored_text: str,
                        stored_artifact_id, transformation: str) -> dict:
    """Join the pre-gate frame to what history actually stored.

    2026-09-03. A natural support-gate intervention recorded
    ``history_stored_raw_utterance=true`` while the stored row hashed to
    something other than the trace's raw frame. Nothing was wrong — the
    bytes differ because ``strip_evidence_labels`` runs between them — but
    a producer's boolean plus consistent-looking text is not ancestry.

        Content agreement is evidence.
        Identity linkage is proof of ancestry.
        Do not substitute one for the other.

    So the transformation is NAMED and both frames are hashed, giving a
    mechanical chain rather than an assertion:

        pre_gate frame -> transformation -> history-write frame -> artifact

    Byte equality between two semantically different frames is not
    demanded; a chain connecting them is.
    """
    import hashlib

    pre = hashlib.sha256((pre_gate_text or "").encode("utf-8")).hexdigest()
    post = hashlib.sha256((stored_text or "").encode("utf-8")).hexdigest()
    return {
        "pre_gate_frame_sha256": pre,
        "transformation": str(transformation or ""),
        "history_write_frame_sha256": post,
        # Empty when storage returned nothing. Never invented, because an
        # invented id would be a fabricated ancestry edge.
        "stored_artifact_id": str(stored_artifact_id or ""),
        "bytes_changed": pre != post,
    }


# ---------------------------------------------------------------------------
# Authorship Continuity Pass (2026-09-05)
#
# TWO AXES, HELD APART
#
#     delivered on Maez's side of an exchange -> a DELIVERY fact
#     authored by the model                   -> an AUTHORSHIP fact
#
# A stored row can establish the first while the second is genuinely
# UNKNOWN, and the whole class of defects this module chases comes from
# reading one as the other. Everything below refuses that collapse:
# delivery role survives, authorship is stated, and neither is inferred
# from the other.
# ---------------------------------------------------------------------------

# Metadata keys that carry authorship. `delivered_text_origin` is written
# by paths that SEND text to the owner; `text_origin` by paths that store
# text nobody was sent (a cycle thought). Both answer "who wrote this",
# which is why one accessor reads both — and why neither is allowed to
# imply the delivery axis.
_ORIGIN_METADATA_KEYS = ("delivered_text_origin", "text_origin")


def stored_origin(metadata: dict | None) -> str:
    """Authorship recorded on a stored row, or UNKNOWN.

    Absence is answered with UNKNOWN and never with `model_output`. The
    archive predates the origin instrument; a row written before the
    instrument existed carries no evidence of authorship at all, and
    reading its silence as "Maez wrote it" is the manufacture this pass
    exists to stop.
    """
    meta = metadata or {}
    for key in _ORIGIN_METADATA_KEYS:
        value = str(meta.get(key) or "").strip()
        if value:
            return value
    return ORIGIN_UNKNOWN


def compose_origin(*, input_origin: str, stage_origin: str) -> str:
    """Authorship after a stage that transformed text it did not produce.

    A stage reports what IT did, on the assumption that what reached it
    was the model's own words. When that assumption is false the stage's
    verdict must not launder the input:

        model input      -> the stage's verdict stands
        non-model input  -> only a further substrate replacement can
                            change the answer; nothing a stage does can
                            promote substrate or unknown material into
                            model authorship.
    """
    incoming = (input_origin or ORIGIN_UNKNOWN).strip() or ORIGIN_UNKNOWN
    verdict = (stage_origin or ORIGIN_UNKNOWN).strip() or ORIGIN_UNKNOWN
    if incoming == ORIGIN_MODEL_OUTPUT:
        return verdict
    if verdict in SUBSTRATE_ORIGINS:
        # The stage replaced the text outright, so its own authorship is
        # the whole truth about the result regardless of what came in.
        return verdict
    return incoming


_UNKNOWN_AUTHORSHIP_PREFACE = (
    "[DELIVERY EVENT, AUTHORSHIP UNKNOWN: this text was delivered on "
    "Maez's side of the exchange, and that much is recorded. No producer "
    "recorded who composed it, so it must not be read as something Maez "
    "said, and nothing here claims the substrate wrote it either. The "
    "text as delivered follows.]"
)

# Said, never acted on. This line exists because the alternative — letting
# the resemblance set the origin — is how a heuristic becomes a record.
_IDENTITY_RESEMBLANCE_DIAGNOSTIC = (
    "[DIAGNOSTIC, NOT PROVENANCE: this text is byte-identical to a "
    "sentence the substrate itself emits. That is a resemblance between "
    "strings, not a record of who wrote this row, and nothing here "
    "establishes that the substrate composed it.]"
)

_REWRITTEN_AUTHORSHIP_PREFACE = (
    "[TRANSFORMED SUBSET: Maez composed this reply and a substrate audit "
    "then removed part of it before delivery. The words that remain are "
    "Maez's; what was removed is not recoverable here, so this is not a "
    "complete record of what Maez expressed.]"
)

_SUPPORTED_AUTHORSHIP_PREFACE = (
    "[COMPOSITE: Maez composed this reply and the substrate appended "
    "caveat sentences of its own before delivery. Maez's words and the "
    "substrate's are both present and are not separated here.]"
)


def render_history_reply(text: str, origin: str) -> str:
    """The one contract for showing a stored Maez-side reply to cognition.

    Every consumer that threads stored replies back into a prompt calls
    this, so a new consumer cannot quietly invent a sixth rendering of
    authorship.

        model_output    -> verbatim; Maez said it
        model_rewritten -> content kept, the transformation stated
        composite       -> content kept, the co-authorship stated
        substrate_*     -> content replaced; Maez did not write it and
                           its first-person wording is not Maez's
        unknown         -> content kept, delivery role kept, authorship
                           explicitly unknown

    The UNKNOWN case is the one this pass added. Deleting a row's content
    because nobody recorded its author would suppress history to protect
    a claim about it — the archive predates the instrument, and 45,755
    rows are not corrupt merely because they are silent about authorship.
    """
    body = text or ""
    resolved = (origin or ORIGIN_UNKNOWN).strip() or ORIGIN_UNKNOWN
    if resolved == ORIGIN_UNKNOWN:
        # The heuristic is allowed to SAY what it noticed; it is not
        # allowed to decide provenance. Before this pass the same
        # observation was silently converted into a stored-looking
        # origin. Here it is stated as what it is — a resemblance
        # between bytes — and the authorship verdict stays unknown.
        parts = [_UNKNOWN_AUTHORSHIP_PREFACE]
        if classify_delivered_text(body) != ORIGIN_MODEL_OUTPUT:
            parts.append(_IDENTITY_RESEMBLANCE_DIAGNOSTIC)
        parts.append(body)
        return "\n".join(parts)
    if resolved in SUBSTRATE_ORIGINS:
        return substrate_event_text(resolved)
    if resolved == ORIGIN_MODEL_REWRITTEN:
        return f"{_REWRITTEN_AUTHORSHIP_PREFACE}\n{body}"
    if resolved == ORIGIN_MODEL_OUTPUT_WITH_SUBSTRATE_SUPPORT:
        return f"{_SUPPORTED_AUTHORSHIP_PREFACE}\n{body}"
    return body
