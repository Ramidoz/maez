# Copyright (C) 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""Focused Cognition organ helpers.

When query evidence is present on a text surface, assemble a small bounded
working set so the brain can answer from evidence instead of the full daemon
megaprompt.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from enum import Enum
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import sqlite3
import time
from typing import Iterable
import uuid

from core.routing.observation import _default_db_path, _sha256
from core.routing.evidence_state import turn_evidence_state
from core.routing.search_context import WEB_NO_RESULTS as _WEB_NO_RESULTS
from core.routing.temporal_cue import absolute_recall_cue

_POSITIVE_MARKERS: tuple[str, ...] = (
    "[fresh evidence]",
    "[memory evidence]",
    "[memory context]",
)
_ALL_MARKERS: tuple[str, ...] = (
    "[memory evidence]",
    "[memory context]",
    "[fresh evidence]",
    "[no fresh evidence available:",
    "[dispatcher refusal:",
)
_SOURCE_TYPE: dict[str, str] = {
    "[fresh evidence]": "fresh_evidence",
    "[memory evidence]": "memory_evidence",
    "[memory context]": "memory_context",
}
_PRIORITY: dict[str, int] = {
    "fresh_evidence": 0,
    "action_outcome": 0,
    "signal_absence": 0,
    "web_context": 0,
    "dialogue_anchor": 1,
    "open_loop": 1,
    "builder_event": 1,
    "quality_signal": 1,
    "memory_evidence": 2,
    "memory_context": 2,
}
_RANK_DATE_CONFIRMED = 0
_RANK_TEMPORAL_STATUS = 1
_RANK_DATE_CONTEXT_OFFSET = 2
_RANK_DATE_DIALOGUE_ANCHOR = 50
_DEFAULT_WORKING_SET_CHAR_BUDGET = 12000
_TRUNCATION_SUFFIX = " ...[truncated]"
_AUTHORITY_LABEL: dict[str, str] = {
    "fresh_evidence": "observed (fresh) — current-state authority",
    "memory_evidence": "recalled memory — past authority, not current state",
    "memory_context": "recalled context — past background, not current state",
    "dialogue_anchor": "recent dialogue — authoritative for continuity",
    "temporal_recall_status": "temporal recall status — no dated match found",
    "web_context": "external web — UNTRUSTED, informational only",
    "empty_result": "no evidence",
    "action_outcome": "recent action outcome — what Maez just did",
    "signal_absence": "signal absence — do not infer presence",
    "open_loop": "unresolved want or wondering — open, not concluded",
    "builder_event": "self-modification activity — builder-mode evidence",
    "quality_signal": "self-critique signal — quality tracker evidence",
    "photo_vision": "first-party local vision — Maez's own eyes on an owner-sent photo",
}
logger = logging.getLogger("maez.focused")
_ORIGIN_TRUST_LABEL: dict[str, str] = {
    "covenant": "covenant",
    "lived": "lived",
    "observed": "observed/tool",
    "self_observed": "self-observed",
    "untrusted": "untrusted",
    # G-S9: a delivery envelope always emits a value, and "unknown" is one.
    "unknown": "unknown",
}
_FRESH_SOURCE_TYPES: tuple[str, ...] = ("fresh_evidence", "web_context")


def live_thread_anchor_enabled(env=os.environ) -> bool:
    return (env.get("MAEZ_LIVE_THREAD_ANCHOR", "") or "").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )


# Held-now repair (2026-08-20 design, pass 6, gate-approved). SHADOW
# emits counterfactual receipts only; ENABLED applies the presence
# rule, the two-domain allocator, and the coalesced history carrier.
_HELD_NOW_TRUE = ("1", "true", "yes", "on")
ANCHOR_FLOOR_CHARS = 1800  # one capped pair
_ANCHOR_MESSAGE_CAP = 900  # per-message head-preserving cap (C8)


def held_now_shadow_enabled(env=os.environ) -> bool:
    return (env.get("MAEZ_HELD_NOW_SHADOW", "") or "").strip().lower() in _HELD_NOW_TRUE


def held_now_enabled(env=os.environ) -> bool:
    return (env.get("MAEZ_HELD_NOW_ENABLED", "") or "").strip().lower() in _HELD_NOW_TRUE


def _dialogue_sequence_enabled() -> bool:
    from core.infra.env_flags import strict_env_flag

    return strict_env_flag("MAEZ_DIALOGUE_SEQUENCE_ENABLED")


def turn_has_fresh_evidence(working_set) -> bool:
    """True iff the focused working set cites any FRESH / non-recall evidence — a
    `_FRESH_SOURCE_TYPES` item (fresh current observation/tool/body, or web). That is the
    ONLY case the support gate may convene (MiniCheck inspects cited claims). Recall-only
    (memory_*) / conversational turns return False -> no courtroom around Maez's voice.
    Reads item.source_type (provenance), NOT the type-stripped evidence map. Fail-safe
    toward the voice: any error / missing working set -> False (do not convene)."""
    try:
        items = getattr(working_set, "items", ()) or ()
        return any(getattr(it, "source_type", None) in _FRESH_SOURCE_TYPES for it in items)
    except Exception:
        return False


_SELF_WEB_CLAIM_LABEL = "self-web-claim (unverified prior)"


def _self_claim_hygiene_enabled() -> bool:
    from core.infra.env_flags import strict_env_flag
    return strict_env_flag("MAEZ_SELF_CLAIM_HYGIENE_ENABLED")


_CITE_RE = re.compile(r"\[E(\d+)\]")


def cited_labels(reply: str) -> list[str]:
    """Every evidence label the reply references, exact or glossed.

    2026-09-10: `[E10 shows ...]` was invisible to `_CITE_RE`, so the turn
    was accounted `no_citations` while the owner saw the marker. One parser
    (`attribution_render.parse_evidence_references`) now feeds citation
    accounting, the label audit and the owner-visible strip alike.
    """
    from core.routing.attribution_render import parse_evidence_references

    return sorted({r.label for r in parse_evidence_references(reply or "", ())})
_RECALLED_RE = re.compile(r"<RECALLED\b([^>]*)>(.*?)</RECALLED>", re.DOTALL)
_DATE_MATCH_ATTR = re.compile(r'date_match="([a-z_]+)"')
_DATE_MATCH_LABEL_ATTR = re.compile(r'date_match_label="([^"]+)"')
_ISO_DATE_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_FAITHFUL_INSTRUCTION = (
    "Answer the owner's question ONLY from the evidence below. Cite the [E#] "
    "labels you use, inline. If the evidence does not cover the question, say so "
    "plainly. Do not add claims unsupported by the evidence."
)
_FAITHFUL_INSTRUCTION_V2 = (
    _FAITHFUL_INSTRUCTION
    + " Cite the exact [E#] your fact came from; if a fact came from [E2], "
    "cite [E2], not [E1]; do not default to the first item."
)
_TRUST_TIER_INSTRUCTION = (
    "Each [E#] is tagged with its authority. Cite the [E#] you use — including "
    "context, external-web, or recent-dialogue items — but carry their caveat: "
    "do not upgrade them into witnessed or current fact. Only 'observed (fresh)' "
    "or tool-verified data is current-state authority; 'recalled memory' is "
    "authority about the past, not the present; 'recalled context' is background; "
    "'recent dialogue' is authoritative for continuity (what we were discussing), "
    "not for general facts; 'external web — UNTRUSTED' must be hedged."
)
_ORIGIN_TRUST_INSTRUCTION = (
    "Some [E#] also carry 'origin trust:' — where the evidence's origin sits on "
    "Maez's trust spine. covenant = Maez's own core self/values; lived = real lived "
    "interaction with the owner; observed/tool = an external tool/account observation "
    "(true about the source, NOT Maez's lived self); untrusted = unverified/external, "
    "hedge it. If origin trust is present, use it as the origin-trust signal. If absent, "
    "treat the item as untiered legacy/unstamped evidence — not covenant/lived, and not "
    "untrusted. Never promote observed/tool into Maez's lived selfhood."
)
_VOICE_CARD_TEXT = (
    # Structure only, by covenant (Law 1: no hardcoded opinions in the
    # substrate). This card may shape HOW Maez speaks, never WHAT the
    # owner cares about -- an earlier version named the owner's interests
    # as fact in a parenthetical topic list, a conclusion baked into the
    # fallback voice spine (full-body audit, 2026-08-14; a repo-wide
    # regression test now refuses the retired premise anywhere in owned
    # code). What matters to the owner is evidence, recalled per turn,
    # not a constant.
    # 2026-09-05. "dense, opinionated, useful" was personality and usefulness;
    # "connect it to what matters to the owner" told Maez what to care about.
    # The comment above already recorded that a topic list had been removed for
    # exactly this reason — the directive that replaced it kept the shape. This
    # reaches the owner-facing speaking surface (81 recorded calls). What
    # remains is format and an evidence boundary; nothing replaces the motive.
    "Produce 3-5 sentences. Ground the response in this turn's available "
    "evidence and memory; do not introduce a preset topic. Do not return a "
    "mechanical list."
)
_HONEST_EMPTY_INSTRUCTION = (
    "You attempted a search and it returned no usable results. Tell the owner, "
    "in your voice, that you searched and found nothing. Do NOT speculate about "
    "why it was empty. Do NOT describe or propose changes to your own tools, "
    "pipeline, or system. You may offer to try a different source or rephrase. "
    "1-3 sentences."
)
_PHOTO_VISION_INSTRUCTION = (
    "The owner sent you a photo and you looked at it with your own local vision. "
    "What you saw is below. Answer the owner's caption from what you saw, in your "
    "voice — describe and engage with what is actually in the photo. This is your "
    "own first-party perception: speak as someone who has seen it. Never tell the "
    "owner you are blind to it, that your eyes are offline, or that it arrived as "
    "empty data — you did see it. If the caption asks about something the photo "
    "does not show, say what you do see and what is missing. Cite [E1]."
)
_PHOTO_VISION_RETRY_INSTRUCTION = (
    "Your previous answer did not cite the evidence. Every claim you make about "
    "the photo MUST cite [E1] — the only evidence — and no other label. If you "
    "cannot ground a statement in the analysis above, do not make it. Answer "
    "again, citing [E1]."
)
_FORBIDDEN_EMPTY_VOCAB: tuple[str, ...] = (
    "interceptor",
    "tool loop",
    "pipeline",
    "persist",
    "not wired",
    "ollama",
    "fetcher",
    "patch",
    "database",
    "layer",
)


def _citation_render_v2_enabled() -> bool:
    return (
        (os.environ.get("MAEZ_RECALL_CITATION_RENDER_V2", "") or "")
        .strip()
        .lower()
        in {"1", "true", "yes"}
    )


def _citation_render_version() -> str:
    return "v2" if _citation_render_v2_enabled() else "v1"


def _citation_instruction(
    render_version: str | None = None,
    *,
    thin_evidence: bool = False,
) -> str:
    version = render_version or _citation_render_version()
    base = _FAITHFUL_INSTRUCTION_V2 if version == "v2" else _FAITHFUL_INSTRUCTION
    extension = _focused_evidence_precedence_instruction(thin_evidence=thin_evidence)
    return f"{base}\n{extension}" if extension else base


def _evidence_precedence_enabled() -> bool:
    try:
        from core.cognition.capability_card import evidence_precedence_enabled

        return evidence_precedence_enabled()
    except Exception:
        return False


def _focused_evidence_precedence_instruction(*, thin_evidence: bool = False) -> str:
    if not _evidence_precedence_enabled():
        return ""
    if thin_evidence:
        from core.routing.evidence_state import _THIN_EVIDENCE_DIRECTIVE

        return _THIN_EVIDENCE_DIRECTIVE
    return (
        "For questions about Maez's current body or capabilities, answer from "
        "YOUR LIVE BODY when that block is present. It is current substrate "
        "state, not recalled memory, and it outranks stale evidence about "
        "former tools or unattached organs.\n"
        "Recalled memories may CONTEXTUALIZE the fresh evidence above; they "
        "may not CONTRADICT it. Your memory of past failures with similar "
        "pages or searches is not evidence about THIS evidence.\n"
        "Before you claim the evidence lacks or truncates something, re-read "
        "the evidence text itself - the detail you remember missing before "
        "may be present now."
    )


def _focused_capability_card() -> str:
    if not _evidence_precedence_enabled():
        return ""
    try:
        from core.cognition.capability_card import capability_prompt_block

        return capability_prompt_block()
    except Exception:
        return ""


def is_empty_search_result(sr: dict) -> bool:
    """True when a search produced no usable results."""
    if not isinstance(sr, dict):
        return True
    return (
        int(sr.get("result_count", 0) or 0) == 0
        or not sr.get("results")
        or not sr.get("success")
    )


def _contains_forbidden_empty_vocab(text: str) -> bool:
    low = (text or "").lower()
    return any(term in low for term in _FORBIDDEN_EMPTY_VOCAB)


@dataclass(frozen=True)
class EvidenceItem:
    local_label: str
    source_type: str
    text: str
    durable_id: str
    temporal_provenance: dict | None = None
    # WHEN this evidence happened. Orthogonal to temporal_provenance (WHY it
    # matched a temporal query) and never derived from it.
    memory_time: dict | None = None
    origin_trust: str | None = None
    origin_provenance: str | None = None
    # R2: the stored artifact this item represents, when known.
    canonical_id: str | None = None
    # Self-authored recall standing (2026-09-11). Authorship read from the
    # stored row's metadata; root established only by the recorded delivery
    # receipt of the turn that stored the row (evidence_ancestry_index).
    authorship: str | None = None
    maez_line_authorship: str | None = None
    ancestry_key: str | None = None
    ancestry_resolution: str | None = None
    in_view_ids: tuple = ()                 # complete (pre-budget working set)
    in_view_labels: tuple = ()              # DELIVERED ancestors only (post-budget)
    in_view_delivered_ids: tuple = ()
    in_view_undelivered_ids: tuple = ()     # receipt-only; never rendered
    derived_from_ids: tuple = ()
    derived_from_labels: tuple = ()
    derived_from_delivered_ids: tuple = ()
    derived_from_undelivered_ids: tuple = ()
    derivation_contract: str | None = None
    derivation_source_ids: tuple = ()


def _standing_segment(item: "EvidenceItem") -> str:
    from core.cognition.evidence_standing import ancestry_segment, authorship_segment
    return (
        authorship_segment(item.authorship, item.maez_line_authorship)
        + ancestry_segment(item.ancestry_resolution, item.in_view_labels,
                           item.derived_from_labels, item.derivation_contract)
    )


def _authority_label(source_type: str) -> str:
    return _AUTHORITY_LABEL.get(source_type, "unverified")


# Narrower display for items whose DECLARED origin_provenance is more specific than their source class.
# Display only: source_type, selection priority, budgets, trust and every other item are unchanged.
_PROVENANCE_DISPLAY: dict[str, tuple[str, str]] = {
    "own_program_measurement": (
        "own_program_measurement",
        "in-process measurement of a prior operation — not current state; time and coverage as stated in the item",
    ),
}


def _item_source_and_authority(item) -> tuple[str, str]:
    display = _PROVENANCE_DISPLAY.get(getattr(item, "origin_provenance", None) or "")
    return display if display is not None else (item.source_type, _authority_label(item.source_type))


def _origin_trust_segment(origin_trust: str | None) -> str:
    """Render a DECLARED origin trust tier. Explicit unknown survives.

    G-S9. `unknown` is a value, not an absence: a delivery envelope emits it
    deliberately, and collapsing it to an empty annotation would make "we do
    not know what this is" look identical to "there is nothing to say" — the
    last inch where the honesty an envelope preserves could be lost.

    `None` means nothing was declared at all. That is the pre-feature
    contract and stays silent, so flag-off output remains byte-identical.

    An unrecognised value is announced as unknown and never leaked verbatim.
    """
    if origin_trust is None:
        return ""
    label = _ORIGIN_TRUST_LABEL.get(origin_trust)
    if label is None:
        logger.warning(
            "focused_cognition: unrecognised origin trust_tier %r — rendered as unknown",
            origin_trust,
        )
        label = "unknown"
    return f" · origin trust: {label}"


def _self_web_claim_segment(origin_provenance: str | None) -> str:
    """Hard-label a kept self-web-claim so it is never asserted as established fact.

    Flag-gated: with MAEZ_SELF_CLAIM_HYGIENE_ENABLED off the label is never
    rendered, even for a stale self_web_claim record minted while the flag was on,
    so flag-off output stays byte-identical to pre-feature output.
    """
    if not _self_claim_hygiene_enabled():
        return ""
    if origin_provenance == "self_web_claim":
        return f" · {_SELF_WEB_CLAIM_LABEL}"
    return ""


def _temporal_date_label(temporal_provenance: dict | None) -> str:
    if not temporal_provenance:
        return "(none)"
    date_value = temporal_provenance.get("date")
    if date_value:
        return str(date_value)
    label = str(temporal_provenance.get("label") or "")
    match = _ISO_DATE_RE.search(label)
    return match.group(0) if match else "(none)"


def _memory_date_label(item) -> str:
    """WHEN this evidence happened — never why it was retrieved.

    Falls back to the date-cue provenance only when the item carries no
    temporal address of its own, so a date-cued retrieval loses nothing.
    Absence renders "unknown" explicitly: an empty date field let a
    weeks-old memory read as undated, which is how a gym thread from
    August surfaced as if it were today's plan.
    """
    mt = getattr(item, "memory_time", None) or {}
    coverage = str(mt.get("coverage") or "")
    if coverage == "permanent":
        return "standing fact (no event date)"
    if coverage == "known" and mt.get("local_date"):
        return str(mt["local_date"])
    legacy = _temporal_date_label(getattr(item, "temporal_provenance", None))
    if legacy and legacy != "(none)":
        return legacy
    return "unknown"


def _memory_age_label(item) -> str:
    """ELAPSED duration, rendered under its own label.

    Calendar position and elapsed age are different coordinates. Rendered
    as a bare `date` / `age` pair they composed into a single wrong
    timeline: "Aug 31 was 1 day ago, so today is Sep 1."
    """
    mt = getattr(item, "memory_time", None) or {}
    age = str(mt.get("age_at_current_turn") or "")
    return age or "unknown"


def _temporal_provenance_label(temporal_provenance: dict | None) -> str:
    if not temporal_provenance:
        return "none"
    method = str(temporal_provenance.get("method") or "unknown")
    status = "confirmed" if temporal_provenance.get("confirmed") else "unconfirmed"
    return f"{method}/{status}"


def _render_evidence_lines_contained(
    items: list[EvidenceItem],
    *,
    render_version: str | None = None,
    nonce: str = "",
    contain_enabled: bool = False,
) -> tuple[list[str], int, list[str]]:
    """Render evidence lines; when contain_enabled, wrap source_type=='web_context'
    items' text in the un-spoofable envelope and count rendered web segments. The text
    handed in is already truncated by _budget_items_for_prompt, so markers added here
    are outside the truncation budget.

    Returns (lines, web_segments, web_digests) where web_digests is one entry per
    rendered web wrap (so a v1 repeat of a web top item yields two identical entries).
    """
    from core.routing import web_containment as _wc  # local import: keep web_containment off focused_cognition's import path (no cycle; defensive)
    version = render_version or _citation_render_version()
    web_segments = 0
    web_digests: list[str] = []

    def _txt(item: EvidenceItem) -> str:
        nonlocal web_segments
        if item.source_type == "dialogue_anchor":
            return f"{anchor_frame_header(item.memory_time)}\n{item.text}"
        if contain_enabled and item.source_type == "web_context":
            web_segments += 1
            web_digests.append(item.durable_id)
            return _wc.wrap_web_text(item.text, nonce=nonce, source="web_context", digest=item.durable_id)
        return item.text

    if version == "v2":
        lines = [
            (
                f"[{item.local_label}] · local_date: {_memory_date_label(item)} "
                f"· elapsed: {_memory_age_label(item)} "
                f"· match: {_temporal_provenance_label(item.temporal_provenance)} "
                f"· source: {_item_source_and_authority(item)[0]} · authority: {_item_source_and_authority(item)[1]}"
                f"{_origin_trust_segment(item.origin_trust)}"
                f"{_self_web_claim_segment(item.origin_provenance)}"
                f"{_standing_segment(item)}\n"
                f"{_txt(item)}"
            )
            for item in items
        ]
        return lines, web_segments, web_digests

    lines = [
        f"[{item.local_label}] ({_item_source_and_authority(item)[1]}"
        f"{_origin_trust_segment(item.origin_trust)}"
        f"{_self_web_claim_segment(item.origin_provenance)}"
        f"{_standing_segment(item)}) {_txt(item)}"
        for item in items
    ]
    if items:
        top = items[0]
        lines.append(f"(most important, repeated) [{top.local_label}] {_txt(top)}")
    return lines, web_segments, web_digests


def _render_evidence_lines(
    items: list[EvidenceItem],
    *,
    render_version: str | None = None,
) -> list[str]:
    """Back-compat: measurement/legacy render (no containment, byte-identical)."""
    lines, _, _ = _render_evidence_lines_contained(
        items, render_version=render_version, nonce="", contain_enabled=False)
    return lines


@dataclass(frozen=True)
class EvidenceItemSeed:
    source_type: str
    text: str
    durable_id: str
    origin_trust: str | None = None
    origin_provenance: str | None = None
    # R2 (2026-09-10): the stored exchange this anchor was cut from, and
    # when it happened. Identity for de-duplication against recall; time so
    # the renderer can say how old the quoted speech is.
    canonical_id: str | None = None
    memory_time: dict | None = None
    maez_line_authorship: str | None = None


@dataclass(frozen=True)
class WorkingSet:
    items: list[EvidenceItem]
    ordered_evidence_text: str
    owner_question: str
    working_set_chars: int
    working_set_tokens_est: int
    citation_render_version: str = "v1"
    thin_evidence: bool = False
    held_now_alloc: dict | None = None
    # R2: recall items dropped because the same canonical exchange is already
    # in the frame as a dialogue anchor. Receipted by renderers as undelivered.
    suppressed_duplicates: tuple = ()
    # evidence_standing.v1: counts of evidential ROOTS in this set (never of
    # artifacts). None when no item carried standing.
    evidence_standing: dict | None = None
    # Freeze the order for this selection, including the post-budget receipt.
    dialogue_sequence: bool = False


@dataclass(frozen=True)
class FocusedResult:
    reply: str
    cited_ids: list[str]
    working_set_chars: int
    # Every rendering attempt this turn, in order (a declined lean attempt
    # then the focused fallback, or a single used renderer). The daemon
    # persists these to the canonical turn trace; the log carries only a
    # bounded summary.
    prompt_delivery_receipts: tuple = ()
    prompt_build_ms: int | None = None
    chat_total_ms: int | None = None
    reply_token_est: int | None = None
    receipt_reason: str | None = None
    contradiction_receipt: str | None = None
    contradiction_claim_count: int = 0
    contradiction_count: int = 0
    contradiction_latency_ms: int | None = None
    contradiction_model_id: str | None = None
    contradiction_revision: str | None = None
    contradiction_sha256: str | None = None
    contradiction_claim_limit_exceeded: bool = False
    explicit_quiet: bool = False
    investigation_interrupted: bool = False
    # Complete prefix of the expected felt block in the selected call. No recalled text.
    delivered_felt_chars: int = 0
    # How the brain said the selected reply ended. None if it did not, or if no brain wrote it.
    finish_reason: str | None = None


@dataclass(frozen=True)
class GroundednessVerdict:
    verdict: str
    citation_coverage: float
    unmatched: list[str]
    reply_grounding: float = 0.0
    grounded_sentences: int = 0
    total_sentences: int = 0
    # Self-authored recall standing (2026-09-11), observational: sentences
    # whose every citation is a Maez-authored item, and how many distinct
    # independent-by-class roots the reply cites at all. The verdict is
    # unchanged by these.
    independence_not_established_sentences: int = 0
    independent_roots_cited: int = 0


@dataclass(frozen=True)
class LeanConversationDecision:
    eligible: bool
    reason: str
    fresh_evidence: bool
    date_addressed: bool
    self_capability_question: bool
    explicit_memory_question: bool
    bodyish_lean_leak: bool
    dialogue_anchor_count: int
    source_types: tuple[str, ...]


def _lean_conversation_shadow_enabled(env=os.environ) -> bool:
    return (env.get("MAEZ_LEAN_CONVERSATION_SHADOW", "") or "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def _lean_conversation_enabled(env=os.environ) -> bool:
    return (env.get("MAEZ_LEAN_CONVERSATION_ENABLED", "") or "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def _self_card_shadow_enabled(env=os.environ) -> bool:
    return (env.get("MAEZ_SELF_CARD_SHADOW", "") or "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def _self_card_enabled(env=os.environ) -> bool:
    return (env.get("MAEZ_SELF_CARD_ENABLED", "") or "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def _self_card_time_shadow_enabled(env=os.environ) -> bool:
    return (env.get("MAEZ_SELF_CARD_TIME_SHADOW", "") or "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def _self_card_time_enabled(env=os.environ) -> bool:
    return (env.get("MAEZ_SELF_CARD_TIME_ENABLED", "") or "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def _safe_self_card(*, time_line_candidate=None, time_line_applied: bool = False):
    try:
        from core.routing.self_card import assemble_self_card_from_paths

        return assemble_self_card_from_paths(
            time_line_candidate=time_line_candidate,
            time_line_applied=time_line_applied,
        )
    except Exception:
        logger.warning(
            "self_card_assembly_failed fallback=legacy_voice_card",
            exc_info=True,
        )
        return None


def _emit_self_card_receipt(
    event: str,
    card,
    *,
    applied: bool,
    surface: str,
    turn_kind: str | None,
) -> None:
    receipt = card.receipt()
    style_hits = receipt.get("style_directive_hits") or ()
    logger.info(
        "%s status=ok applied=%s card_chars=%d card_sha256=%s "
        "line_count=%d line_sources=%s line_source_refs=%s "
        "local_selected_count=%d local_rendered_chars=%d "
        "body_state_source=%s style_directive_hits=%s surface=%s "
        "turn_kind=%s",
        event,
        bool(applied),
        int(receipt.get("card_chars", 0) or 0),
        str(receipt.get("card_sha256", "")),
        int(receipt.get("line_count", 0) or 0),
        ",".join(str(x) for x in receipt.get("line_sources", ()) or ()),
        ",".join(str(x) for x in receipt.get("line_source_refs", ()) or ()),
        int(receipt.get("local_selected_count", 0) or 0),
        int(receipt.get("local_rendered_chars", 0) or 0),
        str(receipt.get("body_state_source", "unknown")),
        ",".join(str(x) for x in style_hits) if style_hits else "none",
        surface,
        turn_kind or "unknown",
    )


def _emit_self_card_time_receipt(
    event: str,
    card,
    *,
    applied: bool,
    surface: str,
    turn_kind: str | None,
) -> None:
    receipt = card.receipt()
    logger.info(
        "%s status=ok applied=%s time_line_present=%s time_line_applied=%s "
        "time_line_reason=%s time_line_source=%s time_line_chars=%d "
        "time_line_sha256=%s surface=%s turn_kind=%s",
        event,
        bool(applied),
        bool(receipt.get("time_line_present", False)),
        bool(receipt.get("time_line_applied", False)),
        str(receipt.get("time_line_reason", "none")),
        str(receipt.get("time_line_source", "none")),
        int(receipt.get("time_line_chars", 0) or 0),
        str(receipt.get("time_line_sha256", "")),
        surface,
        turn_kind or "unknown",
    )


def _working_set_source_types(working_set: WorkingSet) -> tuple[str, ...]:
    return tuple(
        dict.fromkeys(
            source_type
            for item in (getattr(working_set, "items", ()) or ())
            if (source_type := str(getattr(item, "source_type", "") or ""))
        )
    )


def _dialogue_anchor_count(working_set: WorkingSet) -> int:
    return sum(
        1
        for item in (getattr(working_set, "items", ()) or ())
        if getattr(item, "source_type", None) == "dialogue_anchor"
    )


def _decide_lean_conversation(
    working_set: WorkingSet,
    *,
    date_addressed: bool = False,
) -> LeanConversationDecision:
    from core.routing.self_capability_question import (
        bodyish_self_capability_candidate,
        is_self_capability_question,
    )
    from core.routing.explicit_memory_question import is_explicit_memory_question

    source_types = _working_set_source_types(working_set)
    fresh = turn_has_fresh_evidence(working_set)
    self_cap = is_self_capability_question(working_set.owner_question)
    explicit_memory = is_explicit_memory_question(working_set.owner_question)
    bodyish = bodyish_self_capability_candidate(working_set.owner_question)
    anchor_count = _dialogue_anchor_count(working_set)
    bodyish_leak = bodyish and not self_cap

    if fresh:
        return LeanConversationDecision(
            eligible=False,
            reason="fresh_evidence",
            fresh_evidence=fresh,
            date_addressed=date_addressed,
            self_capability_question=self_cap,
            explicit_memory_question=explicit_memory,
            bodyish_lean_leak=bodyish_leak,
            dialogue_anchor_count=anchor_count,
            source_types=source_types,
        )
    if date_addressed:
        return LeanConversationDecision(
            eligible=False,
            reason="date_addressed",
            fresh_evidence=fresh,
            date_addressed=date_addressed,
            self_capability_question=self_cap,
            explicit_memory_question=explicit_memory,
            bodyish_lean_leak=bodyish_leak,
            dialogue_anchor_count=anchor_count,
            source_types=source_types,
        )
    if self_cap:
        return LeanConversationDecision(
            eligible=False,
            reason="self_capability_question",
            fresh_evidence=fresh,
            date_addressed=date_addressed,
            self_capability_question=self_cap,
            explicit_memory_question=explicit_memory,
            bodyish_lean_leak=bodyish_leak,
            dialogue_anchor_count=anchor_count,
            source_types=source_types,
        )
    if explicit_memory:
        return LeanConversationDecision(
            eligible=False,
            reason="explicit_memory_question",
            fresh_evidence=fresh,
            date_addressed=date_addressed,
            self_capability_question=self_cap,
            explicit_memory_question=explicit_memory,
            bodyish_lean_leak=bodyish_leak,
            dialogue_anchor_count=anchor_count,
            source_types=source_types,
        )
    return LeanConversationDecision(
        eligible=True,
        reason="eligible",
        fresh_evidence=fresh,
        date_addressed=date_addressed,
        self_capability_question=self_cap,
        explicit_memory_question=explicit_memory,
        bodyish_lean_leak=bodyish_leak,
        dialogue_anchor_count=anchor_count,
        source_types=source_types,
    )


def _emit_lean_conversation_receipt(
    event: str,
    decision: LeanConversationDecision,
    *,
    surface: str,
    legacy_prompt_chars: int | None,
    lean_prompt_chars_est: int,
    focused_items_count: int,
    turn_kind: str | None,
) -> None:
    logger.info(
        "%s eligible=%s reason=%s source_types=%s fresh_evidence=%s "
        "date_addressed=%s self_capability_question=%s "
        "explicit_memory_question=%s bodyish_lean_leak=%s "
        "dialogue_anchor_count=%d legacy_prompt_chars=%s "
        "lean_prompt_chars_est=%d focused_items_count=%d surface=%s "
        "turn_kind=%s",
        event,
        decision.eligible,
        decision.reason,
        ",".join(decision.source_types) if decision.source_types else "none",
        decision.fresh_evidence,
        decision.date_addressed,
        decision.self_capability_question,
        decision.explicit_memory_question,
        decision.bodyish_lean_leak,
        decision.dialogue_anchor_count,
        "null" if legacy_prompt_chars is None else int(legacy_prompt_chars),
        int(lean_prompt_chars_est),
        int(focused_items_count),
        surface,
        turn_kind or "unknown",
    )


# Proprioceptive truth about this organ, not personality instruction:
# this stage has no hands. It is stated because the stage was shown its
# own past actions and reconstructed a tool envelope from them.
_ROLE_STATEMENT = (
    "This stage speaks; it cannot execute anything. It has no tools and "
    "no action authority this turn. If something still needs doing, say "
    "so in ordinary words to the owner — never emit tool or control "
    "syntax."
)


# The lean template has exactly this many anchor slots. It is a property
# of the RENDERER, not a judgement about how much history is worth
# keeping — which is why exceeding it makes lean decline (see
# `lean_delivery_complete`) rather than quietly truncate. Raising this
# number is not a repair: it would fit one more incident and leave the
# architecture unchanged.
_LEAN_ANCHOR_RENDER_CAP = 2


def _pdr_module():
    from core.routing import prompt_delivery_receipt as _pdr

    return _pdr


def focused_lived_receipt(selected: list[str], receipts: tuple) -> dict[str, list[str]]:
    """The focused path rebuilds the prompt and never appends the legacy brief.

    A selected lived identity can still cross via structured memory or the
    matching canonical dialogue anchor. Only the used renderer after final
    allocation witnesses that overlap. A missing witness stays unresolved.
    """
    from core.memory.lived_recall import lived_delivery_receipt

    used = [r for r in receipts if r.disposition == _pdr_module().DISPOSITION_USED]
    if len(used) != 1 or not used[0].attempted:
        return {}
    delivered = set()
    for item in used[0].items:
        if not item.delivered:
            continue
        if item.source_type not in ("memory_context", "memory_evidence", "dialogue_anchor"):
            continue
        if item.canonical_id:
            delivered.add(item.canonical_id)
        elif (item.source_type != "dialogue_anchor" and item.id_basis == "durable_id"
              and not item.item_id.startswith("ch_")):
            delivered.add(item.item_id)
    return lived_delivery_receipt(selected, delivered)


def _lean_anchor_items(working_set: WorkingSet):
    """Producer-side truth: what the lean renderer emits, and what it drops.

    Returns `(delivered, undelivered)` where `undelivered` pairs each
    omitted item with a mechanical reason. Both the prompt text and the
    delivery receipt are built from THIS one function, so the receipt can
    never disagree with what was actually rendered.
    """
    from core.routing import prompt_delivery_receipt as _pdr

    delivered = []
    undelivered = []
    for item in (working_set.items or []):
        text = (getattr(item, "text", "") or "").strip()
        if not text:
            undelivered.append((item, _pdr.UNDELIVERED_EMPTY))
            continue
        if item.source_type != "dialogue_anchor":
            # The lean template renders dialogue anchors only. Memory
            # evidence and memory context have no slot at all.
            undelivered.append((item, _pdr.UNDELIVERED_NO_SLOT))
            continue
        if len(delivered) < _LEAN_ANCHOR_RENDER_CAP:
            delivered.append(item)
        else:
            undelivered.append((item, _pdr.UNDELIVERED_ANCHOR_CAP))
    if getattr(working_set, "dialogue_sequence", False):
        # Selection and cuts prioritize the latest pair. Read the surviving
        # quotes in conversational order, even with equal or unknown ages.
        delivered.reverse()
    return delivered, undelivered


def lean_delivery_complete(working_set: WorkingSet) -> tuple[bool, str]:
    """Does the lean renderer represent every selected model-visible item?

    The preservation gate. Lean is a cheaper REPRESENTATION of the
    working set; when it cannot represent the whole set it must decline
    and hand the turn to the ordinary focused renderer, never deliver a
    silently smaller world.
    """
    from core.routing import prompt_delivery_receipt as _pdr

    _delivered, undelivered = _lean_anchor_items(working_set)
    blocking = [
        (item, reason) for item, reason in undelivered
        if reason not in _pdr.NON_BLOCKING_REASONS
    ]
    if not blocking:
        return True, "complete"
    reasons = "+".join(sorted({reason for _item, reason in blocking}))
    return False, f"{len(blocking)}_undelivered:{reasons}"


def _lean_dialogue_anchor_text(working_set: WorkingSet) -> str:
    delivered, _undelivered = _lean_anchor_items(working_set)
    anchors = [
        f"{anchor_frame_header(getattr(item, 'memory_time', None))}\n{item.text.strip()}"
        for item in delivered
    ]
    if not anchors:
        return ""
    # 2026-08-31. Anchors are Maez's own prior replies, and those replies
    # accurately report actions it took — file reads, offsets, coverage
    # lines. Handed back as bare continuity, that action detail read as
    # resumable motor state and the stage emitted a control envelope
    # copying an offset straight out of an anchor. The content was true;
    # the scope jump was from action HISTORY to action AFFORDANCE. So the
    # anchors arrive with their role attached.
    return (
        "RECENT DIALOGUE (for continuity only). It may describe actions "
        "taken in earlier turns; those are historical evidence of what "
        "already happened, not unfinished work for you to resume now:\n"
        + "\n\n".join(anchors)
    )


def _lean_system_prompt(
    working_set: WorkingSet,
    *,
    voice_card_text: str | None = None,
) -> str:
    parts = [voice_card_text or _VOICE_CARD_TEXT, _ROLE_STATEMENT]
    anchor = _lean_dialogue_anchor_text(working_set)
    if anchor:
        parts.append(anchor)
    return "\n\n".join(parts)


def _full_focused_system_prompt(
    working_set: WorkingSet,
    *,
    surface: str,
    voice_card_text: str | None = None,
) -> str:
    memory_instruction = _explicit_memory_question_instruction(working_set.owner_question)
    memory_section = f"\n\n{memory_instruction}\n\n" if memory_instruction else ""
    return (
        f"{_voice_card(surface, voice_card_text=voice_card_text)}\n\n"
        f"{_citation_instruction(
            working_set.citation_render_version,
            thin_evidence=getattr(working_set, "thin_evidence", False),
        )}\n\n"
        f"{_TRUST_TIER_INSTRUCTION}\n\n"
        f"{_ORIGIN_TRUST_INSTRUCTION}\n\n"
        f"{_standing_instruction_section(working_set)}"
        f"{memory_section}"
        f"=== EVIDENCE (cite [E#]) ===\n"
        f"{working_set.ordered_evidence_text}"
    )


def _standing_instruction_section(working_set: WorkingSet) -> str:
    """The standing vocabulary is explained only when some item carries it,
    so a frame without stamped rows is byte-identical to before."""
    standing = getattr(working_set, "evidence_standing", None) or {}
    if not standing.get("standing_bearing_items"):
        return ""
    from core.cognition.evidence_standing import STANDING_INSTRUCTION
    return f"{STANDING_INSTRUCTION}\n\n"


def _explicit_memory_question_instruction(owner_question: str) -> str:
    try:
        from core.routing.explicit_memory_question import is_explicit_memory_question

        explicit_memory = is_explicit_memory_question(owner_question)
    except Exception:
        explicit_memory = False
    if not explicit_memory:
        return ""
    return (
        "EXPLICIT MEMORY QUESTION:\n"
        "- Instructions are not lived memories. The covenant, system prompt, "
        "safety rules, and developer/operator instructions are not autobiographical "
        "memory evidence.\n"
        "- Answer from lived recall evidence only. If the lived evidence does not "
        "support an oldest/earliest memory, say that plainly instead of treating "
        "protected instructions as memory."
    )


@dataclass(frozen=True)
class HonestEmptyResult:
    reply: str
    mode: str
    forbidden_hit: bool
    working_set: WorkingSet
    result: FocusedResult
    verdict: GroundednessVerdict


class ContinuityKind(str, Enum):
    DIRECT = "direct"
    ANAPHORIC = "anaphoric"
    NONE = "none"


@dataclass(frozen=True)
class DialogueContinuityState:
    kind: ContinuityKind
    needs_dialogue: bool
    fail_safe_legacy: bool
    matched_reason: str | None = None


_DIRECT_CONTINUITY_PATTERNS: tuple[str, ...] = (
    "what were we talking about",
    "what did we just discuss",
    "what were we discussing",
    "what was the last thing i said",
    "what was the last thing you said",
    "what was the last thing we discussed",
    "what was the last thing we talked about",
    "what did i say",
    "what did you say",
    "what were we doing earlier",
    "what were we doing before",
    "before this",
    "before that",
)
_ANAPHORIC_PHRASES: tuple[str, ...] = (
    "which one",
    "try that",
    "do it",
    "what about that",
    "why does that matter",
)
_ANAPHORIC_WORDS: tuple[str, ...] = ("that", "this", "those", "it")
_INTRA_TURN_ECHO_PATTERNS: tuple[str, ...] = (
    "say that back",
    "repeat that back",
    "read that back",
    "say that in",
    "repeat that in",
)
_UNCERTAIN_CONTINUITY_PATTERNS: tuple[str, ...] = (
    "we were",
    "you said",
    "i said",
    "that thing",
)


def _normalize_continuity(text: str) -> str:
    """Light normalization for deterministic continuity matching.

    Do not delete filler words globally; that can manufacture accidental
    matches. The grammar below absorbs filler in place while staying anchored
    to dialogue-meta structure.
    """
    lowered = (text or "").lower()
    spaced = re.sub(r"[^\w\s]", " ", lowered)
    return re.sub(r"\s+", " ", spaced).strip()


_DIRECT_GRAMMAR: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(?:what|which|remind me)\b[\w\s]*"
        r"\b(?:we|us|i|you)\b[\w\s]*"
        r"\b(?:talk|talking|discuss|discussing|cover|covering|"
        r"doing|working|going over|say|saying|said)\b"
    ),
    re.compile(
        r"\bwhere\b[\w\s]*\b(?:we|us)\b[\w\s]*"
        r"\b(?:leave off|left off|get to|got to|were)\b"
    ),
)


def _content_hash(text: str) -> str:
    return "ch_" + hashlib.sha256(text.strip().encode("utf-8")).hexdigest()[:16]


def _strip_local_citations(text: str) -> str:
    return re.sub(r"\s*\[E\d+\]", "", text or "").strip()


def _is_intra_turn_echo_instruction(text: str) -> bool:
    lowered = (text or "").strip().lower()
    return any(pattern in lowered for pattern in _INTRA_TURN_ECHO_PATTERNS)


def build_intra_turn_echo_reply(owner_question: str) -> str | None:
    text = (owner_question or "").strip()
    lowered = text.lower()
    matches = [
        lowered.find(pattern)
        for pattern in _INTRA_TURN_ECHO_PATTERNS
        if lowered.find(pattern) >= 0
    ]
    if not matches:
        return None
    target = text[: min(matches)].strip()
    if ":" in target:
        target = target.rsplit(":", 1)[1].strip()
    target = target.strip(" \"'“”‘’")
    target = target.rstrip(".!?;: ")
    if not target:
        return None
    return target[:1].upper() + target[1:] + "."


def dialogue_continuity_state(owner_question: str) -> DialogueContinuityState:
    text = _normalize_continuity(owner_question)
    for pattern in _DIRECT_GRAMMAR:
        match = pattern.search(text)
        if match:
            return DialogueContinuityState(
                kind=ContinuityKind.DIRECT,
                needs_dialogue=True,
                fail_safe_legacy=False,
                matched_reason=match.group(0)[:60],
            )
    for pattern in _DIRECT_CONTINUITY_PATTERNS:
        if pattern in text:
            return DialogueContinuityState(
                kind=ContinuityKind.DIRECT,
                needs_dialogue=True,
                fail_safe_legacy=False,
                matched_reason=pattern,
            )
    for pattern in _ANAPHORIC_PHRASES:
        if pattern in text:
            return DialogueContinuityState(
                kind=ContinuityKind.ANAPHORIC,
                needs_dialogue=True,
                fail_safe_legacy=False,
                matched_reason=pattern,
            )
    if _is_intra_turn_echo_instruction(text):
        return DialogueContinuityState(
            kind=ContinuityKind.NONE,
            needs_dialogue=False,
            fail_safe_legacy=False,
            matched_reason=None,
        )
    for pattern in _ANAPHORIC_WORDS:
        if re.search(rf"\b{re.escape(pattern)}\b", text):
            return DialogueContinuityState(
                kind=ContinuityKind.ANAPHORIC,
                needs_dialogue=True,
                fail_safe_legacy=False,
                matched_reason=pattern,
            )
    for pattern in _UNCERTAIN_CONTINUITY_PATTERNS:
        if pattern in text:
            return DialogueContinuityState(
                kind=ContinuityKind.NONE,
                needs_dialogue=False,
                fail_safe_legacy=True,
                matched_reason=pattern,
            )
    return DialogueContinuityState(
        kind=ContinuityKind.NONE,
        needs_dialogue=False,
        fail_safe_legacy=False,
        matched_reason=None,
    )


def _cap_anchor_message(text: str) -> str:
    """C8 per-message cap: head-preserving, 900 chars, marked WITH COUNTS.

    2026-08-30: a 7,232-char reply anchored here as 900 chars with a bare
    "...[truncated]" — no indication that 6,300+ characters (containing
    the discriminating identifiers) were omitted. The cap stays 900; the
    marker now states what was cut so cognition can tell a complete
    memory from a slice of one.
    """
    if not held_now_enabled() or len(text) <= _ANCHOR_MESSAGE_CAP:
        return text
    from core.infra.bounded_text import bounded

    return bounded(text, _ANCHOR_MESSAGE_CAP)


def _anchor_memory_time(meta: dict) -> dict | None:
    """WHEN the anchored exchange happened, from its stored timestamp."""
    try:
        from memory.memory_manager import memory_time_for_row

        return memory_time_for_row({"metadata": meta or {}}, tier="raw")
    except Exception:
        return None


def anchor_frame_header(memory_time: dict | None) -> str:
    """One line stating what a dialogue anchor IS in the model-visible frame.

    R2 (2026-09-10). Before this, Maez's previous reply entered synthesis as
    bare evidence — "User: … / Maez: …" with no marker that the Maez line is
    quoted, past speech — and was re-synthesised as the present ("Rohit. 👋
    / Back from the gym…" three turns running). The line below states what
    the item is and when it happened; it says nothing about how to reply.
    Age comes from the stored timestamp; absence renders "time unknown".
    """
    mt = memory_time or {}
    age = str(mt.get("age_at_current_turn") or "")
    when = f"{age} ago" if age and age not in ("unknown", "not applicable") else "time unknown"
    return (
        f"[earlier exchange, {when} — quoted; the Maez line is what Maez said then, "
        "not current state]"
    )


def dialogue_anchor_items(
    chat_history: Iterable[dict] | None,
    *,
    limit_pairs: int = 3,
    include_reply_authorship: bool = False,
) -> list[EvidenceItemSeed]:
    from core.brain.conversation_history import (
        _split_exchange,
        declared_origin_of_entry,
    )

    # Per-entry parsing (held-now C5/B6): each history entry is one
    # exchange, so parsing entry-by-entry keeps the entry's metadata
    # aligned with its pair — history_to_messages would flatten the
    # list and lose which row carried which trust tier. Well-formed
    # entries parse identically either way.
    pairs: list[tuple[str, str, dict]] = []
    for entry in chat_history or []:
        if not isinstance(entry, dict):
            continue
        # Authorship Continuity Pass (2026-09-05). The entry's metadata was
        # already in hand here and the origin was simply not passed, so this
        # renderer — the one that builds the historical-evidence anchors the
        # focused path actually sends — resolved every stored reply by
        # identity matching alone.
        declared_origin = declared_origin_of_entry(entry)
        parsed = _split_exchange(entry.get("content") or "", declared_origin)
        if parsed is None:
            continue
        user_msg, assistant_msg = parsed
        _meta = dict(entry.get("metadata") or {})
        if include_reply_authorship:
            from core.cognition.evidence_standing import LINE_UNKNOWN, authorship_of

            # The coalescer copies the OWNER half's origin. Its model_output
            # default is not a declaration about the linked reply.
            standing = authorship_of(
                row_type=_meta.get("type", "telegram_exchange"),
                provenance_source=_meta.get("provenance_source"),
                delivered_text_origin=None if "provenance_source_reply" in _meta else declared_origin,
            )
            _meta["_reply_author"] = (standing and standing.maez_line) or LINE_UNKNOWN
        if entry.get("id"):
            _meta["_canonical_id"] = str(entry.get("id"))
        pairs.append((user_msg, assistant_msg, _meta))

    selected = [
        (
            _cap_anchor_message(user_text),
            _cap_anchor_message(assistant_text),
            meta,
        )
        for user_text, assistant_text, meta in reversed(pairs[-limit_pairs:])
    ]
    return [
        EvidenceItemSeed(
            source_type="dialogue_anchor",
            # R2 (2026-09-10). The seed text stays the identity bytes (the
            # ID-matches-bytes rule); the historical framing is added by the
            # renderers, which know the item's time. See _anchor_frame_header.
            text=(
                f"User: {_strip_local_citations(user_text)}\n"
                f"Maez: {_strip_local_citations(assistant_text)}"
            ),
            durable_id=_content_hash(
                f"{_strip_local_citations(user_text)}\n"
                f"{_strip_local_citations(assistant_text)}"
            ),
            canonical_id=(str(meta.get("_canonical_id") or "") or None),
            memory_time=_anchor_memory_time(meta),
            maez_line_authorship=meta.get("_reply_author") if include_reply_authorship else None,
            # Worst-half governs (design C5/B6): a coalesced pair whose
            # reply half was self_web_claim/untrusted carries that
            # provenance so the existing exclusion predicate applies.
            # Gated: flags-off seeds stay byte-identical (C1 promise;
            # code-gate blocker 1 -- existing rows already carry
            # trust_tier and the renderer would print it).
            origin_trust=(
                (meta.get("trust_tier") or None) if held_now_enabled() else None
            ),
            origin_provenance=(
                "self_web_claim"
                if held_now_enabled()
                and "self_web_claim" in (
                    str(meta.get("provenance_source_reply") or ""),
                    str(meta.get("provenance_source") or ""),
                )
                else None
            ),
        )
        for user_text, assistant_text, meta in selected
    ]


def _split_blocks(transcript: str) -> list[tuple[str, str]]:
    """Return positive marker bodies bounded by the next known marker."""

    if not transcript:
        return []

    hits: list[tuple[int, str]] = []
    for marker in _ALL_MARKERS:
        start = 0
        while True:
            index = transcript.find(marker, start)
            if index < 0:
                break
            hits.append((index, marker))
            start = index + len(marker)

    hits.sort()
    blocks: list[tuple[str, str]] = []
    for i, (index, marker) in enumerate(hits):
        if marker not in _POSITIVE_MARKERS:
            continue
        body_start = index + len(marker)
        body_end = hits[i + 1][0] if i + 1 < len(hits) else len(transcript)
        body = transcript[body_start:body_end].strip()
        if body:
            blocks.append((marker, body))
    return blocks


def _atomic_items(body: str) -> list[str]:
    rows = [
        line.strip()[2:].strip()
        for line in body.splitlines()
        if line.strip().startswith("- ")
    ]
    if rows:
        return [row for row in rows if row]
    body = body.strip()
    return [body] if body else []


def _temporal_provenance_from_attrs(attrs: str) -> dict | None:
    match = _DATE_MATCH_ATTR.search(attrs or "")
    if not match:
        return None
    method = match.group(1)
    label_match = _DATE_MATCH_LABEL_ATTR.search(attrs or "")
    label = label_match.group(1) if label_match else None
    out = {"method": method, "confirmed": method in ("exact_date", "month_window")}
    if label:
        out["label"] = label
        date_match = _ISO_DATE_RE.search(label)
        if date_match:
            out["date"] = date_match.group(0)
    return out


def _memory_items_with_provenance(body: str) -> list[tuple[str, dict | None]]:
    """Return recalled memory items from structured <RECALLED> envelopes.

    Temporal provenance comes from the envelope opening tag, not from arbitrary
    body text. This is the B3 authority boundary for dated recall.
    """
    out: list[tuple[str, dict | None]] = []
    for attrs, content in _RECALLED_RE.findall(body or ""):
        text = content.strip()
        if text:
            out.append((text, _temporal_provenance_from_attrs(attrs)))
    if out:
        return out
    body = (body or "").strip()
    return [(body, None)] if body else []


def _ranked_items_for_state(
    raw_items: list[tuple[str, str, str | None, dict | None, str | None, str | None, dict | None]],
    dialogue_state: DialogueContinuityState,
    date_cue: bool = False,
) -> list[tuple[str, str, str | None, dict | None, str | None, str | None, dict | None]]:
    def rank(item: tuple) -> int:
        # NOTE: memory_time is deliberately NOT unpacked. Temporal ADDRESS
        # must not become a ranking signal — no "prefer recent".
        source_type, _text, _durable_id, temporal_provenance = item[:4]
        if date_cue:
            if (
                source_type in ("memory_context", "memory_evidence")
                and temporal_provenance
                and temporal_provenance.get("confirmed")
            ):
                return _RANK_DATE_CONFIRMED
            if source_type == "temporal_recall_status":
                return _RANK_TEMPORAL_STATUS
            if source_type == "dialogue_anchor":
                return _RANK_DATE_DIALOGUE_ANCHOR
            return _PRIORITY.get(source_type, 9) + _RANK_DATE_CONTEXT_OFFSET
        if (
            dialogue_state.kind == ContinuityKind.DIRECT
            or dialogue_state.fail_safe_legacy
        ):
            if source_type in _FRESH_SOURCE_TYPES:
                return 0
            if source_type == "dialogue_anchor":
                return 1
            return _PRIORITY.get(source_type, 9) + 2
        if dialogue_state.kind == ContinuityKind.ANAPHORIC:
            if source_type == "dialogue_anchor":
                return 3
            return _PRIORITY.get(source_type, 9)
        return _PRIORITY.get(source_type, 9)

    return sorted(raw_items, key=rank)


def _truncate_item_text(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    if limit <= 0:
        return ""
    if limit <= len(_TRUNCATION_SUFFIX):
        return text[:limit]
    from core.infra.bounded_text import bounded

    return bounded(text, limit)


def _budget_items_held_now(
    items: list[EvidenceItem],
    *,
    owner_question: str,
    max_chars: int,
    render_version: str,
    containment_overhead: int = 0,
) -> tuple[list[EvidenceItem], dict]:
    """Held-now C8 allocator: positional two-domain budgeting.

    Code-gate round rewrite: every fit decision uses the REAL rendered
    length (v1's first-item repetition is thereby charged correctly);
    reconstruction is by object IDENTITY (duplicate texts/durable ids
    can never resurrect a dropped anchor); cuts follow the contract
    order memory_context -> memory_evidence -> other cut material ->
    older anchors -> newest anchor; the below_floor reason is computed
    against real rendering overhead; containment overhead is deducted
    up front so the domain verdict rests on complete arithmetic.
    An item removed here is REMOVED (set and evidence map).
    """
    budget = max(max_chars - max(containment_overhead, 0), 0)

    def _render_len(candidate: list[EvidenceItem]) -> int:
        return len(
            "\n".join(_render_evidence_lines(candidate, render_version=render_version))
        ) + len(owner_question or "")

    meta: dict = {
        "domain": "full_count",
        "reason": None,
        "pairs_rendered": 0,
        "containment_overhead_chars": max(containment_overhead, 0),
    }
    anchor_idx = [i for i, it in enumerate(items) if it.source_type == "dialogue_anchor"]
    if _render_len(items) <= budget:
        meta["pairs_rendered"] = len(anchor_idx)
        return items, meta

    if budget <= 0:
        # Boundedness guard (code-gate round 2 blocker 4): a zero or
        # negative internal budget must never fall into the legacy
        # allocator's max_chars<=0 == "no limit" semantics. The turn
        # is honestly item-less -- and the reason names what actually
        # consumed the space (round-4 note).
        meta.update(
            domain="below_floor",
            pairs_rendered=0,
            reason=(
                "containment_consumed_budget"
                if containment_overhead >= max_chars
                else "question_consumed_budget"
            ),
        )
        return [], meta

    if not anchor_idx:
        legacy = _budget_items_for_prompt(
            items, owner_question=owner_question,
            max_chars=max(budget, 1),
            render_version=render_version, _held_now_bypass=True,
        )
        meta["domain"] = "no_anchors"
        return legacy, meta

    first_a, last_a = anchor_idx[0], anchor_idx[-1]
    anchors = [items[i] for i in anchor_idx]  # newest first (seed order)
    removed_ids: set[int] = set()
    # anchor decisions keyed by identity: original -> replacement|None
    anchor_out: dict[int, EvidenceItem | None] = {id(a): a for a in anchors}

    def _assembly() -> list[EvidenceItem]:
        out: list[EvidenceItem] = []
        for it in items:
            if id(it) in removed_ids:
                continue
            if it.source_type == "dialogue_anchor":
                repl = anchor_out.get(id(it))
                if repl is not None:
                    out.append(repl)
            else:
                out.append(it)
        return out

    def _fits() -> bool:
        return _render_len(_assembly()) <= budget

    # Step 1: cut material (post-last-anchor, then middle non-anchor),
    # class-ordered: memory_context first, memory_evidence next, then
    # anything else -- newest-position-last within each class.
    def _cut_pool(indices: list[int]) -> None:
        for wanted in ("memory_context", "memory_evidence", None):
            for i in reversed(indices):
                if _fits():
                    return
                it = items[i]
                if id(it) in removed_ids:
                    continue
                if wanted is not None and it.source_type != wanted:
                    continue
                removed_ids.add(id(it))

    _cut_pool(list(range(last_a + 1, len(items))))
    if not _fits():
        _cut_pool([i for i in range(first_a, last_a + 1) if i not in anchor_idx])

    if _fits():
        meta.update(domain="full_count", pairs_rendered=len(anchors))
        return _assembly(), meta

    # Step 2: anchors yield -- drop OLDEST first (anchors list is
    # newest-first, so oldest is the tail).
    kept = list(anchors)
    while len(kept) > 1 and not _fits():
        dropped = kept.pop()
        anchor_out[id(dropped)] = None

    if _fits():
        meta.update(domain="floor", pairs_rendered=len(kept))
        return _assembly(), meta

    # Step 3: truncate the single newest anchor into remaining room.
    newest = kept[0]
    blank = replace(newest, text="")
    anchor_out[id(newest)] = blank
    base = _render_len(_assembly())
    room = budget - base

    if room >= ANCHOR_FLOOR_CHARS:
        # Iterative allowance: always re-derive from the ORIGINAL text
        # via _truncate_item_text so the marker survives every shrink
        # (v1 renders the first item twice, so the char-room estimate
        # can overshoot; converge by lowering the allowance).
        allowance = min(room, len(newest.text))
        text = ""
        while allowance > 0:
            text = _truncate_item_text(newest.text, allowance)
            anchor_out[id(newest)] = replace(
                newest,
                text=text,
                durable_id=(
                    newest.durable_id if text == newest.text
                    else _content_hash(text)
                ),
            )
            if _fits():
                break
            allowance -= 128
            text = ""
        if text and _fits():
            meta.update(domain="floor", pairs_rendered=1)
            return _assembly(), meta

    # Below floor: anchor-less, honest reason from REAL overhead.
    anchor_out[id(newest)] = None
    one_blank_line = len(
        "\n".join(_render_evidence_lines([blank], render_version=render_version))
    )
    question_capacity = budget - len(owner_question or "") - one_blank_line
    meta.update(
        domain="below_floor",
        pairs_rendered=0,
        reason=(
            "question_consumed_budget"
            if question_capacity < ANCHOR_FLOOR_CHARS
            else "higher_rank_consumed_budget"
        ),
    )
    return _assembly(), meta


def _budget_items_for_prompt(
    items: list[EvidenceItem],
    *,
    owner_question: str,
    max_chars: int | None,
    render_version: str | None = None,
    _held_now_bypass: bool = False,
) -> list[EvidenceItem]:
    version = render_version or _citation_render_version()
    if max_chars is None:
        max_chars = _DEFAULT_WORKING_SET_CHAR_BUDGET
    if max_chars <= 0 or not items:
        return items
    rendered_chars = len(
        "\n".join(_render_evidence_lines(items, render_version=version))
    ) + len(owner_question or "")
    if rendered_chars <= max_chars:
        return items

    empty_text_items = [replace(item, text="") for item in items]
    overhead = len(
        "\n".join(_render_evidence_lines(empty_text_items, render_version=version))
    ) + len(owner_question or "")
    text_budget = max(max_chars - overhead, 0)
    if version == "v2":
        weights = [1 for _item in items]
    else:
        # The first item's text is rendered twice by _render_evidence_lines
        # ("most important, repeated"), so count it twice in the budget.
        weights = [2 if index == 0 else 1 for index, _item in enumerate(items)]
    unit_budget = text_budget // max(sum(weights), 1)
    budgeted: list[EvidenceItem] = []
    for item, _weight in zip(items, weights, strict=True):
        allowance = max(unit_budget, 0)
        budgeted.append(replace(item, text=_truncate_item_text(item.text, allowance)))
    return budgeted


def assemble_working_set(
    *,
    transcript: str,
    web_context: str,
    owner_question: str,
    chat_history: Iterable[dict] | None = None,
    recall_items: Iterable | None = None,
    max_working_set_chars: int | None = None,
    ancestry_index=None,
    meaning_turn=None,
) -> WorkingSet | None:
    state = turn_evidence_state(transcript=transcript, web_context=web_context)
    dialogue_state = dialogue_continuity_state(owner_question)
    cue = absolute_recall_cue(owner_question)
    date_cue = cue.is_address
    override_continuity = cue.override_continuity
    # A cue already bound to a calendar span in the meaning ledger addresses that span.
    meaning_dated = meaning_turn is not None and meaning_turn.window is not None
    if (
        dialogue_state.kind == ContinuityKind.NONE
        and _is_intra_turn_echo_instruction(owner_question)
        and not date_cue
    ):
        return None
    anchor_flag_on = live_thread_anchor_enabled()
    sequence = _dialogue_sequence_enabled()
    if held_now_enabled():
        # Held-now C2: the now is HELD, not classifier-gated. Presence
        # whenever history is non-empty (the intra-turn-echo early
        # return above is the one carve-out). The old flag is subsumed.
        if anchor_flag_on:
            logger.info(
                "held_now: MAEZ_LIVE_THREAD_ANCHOR is subsumed by "
                "MAEZ_HELD_NOW_ENABLED and ignored"
            )
        anchors = dialogue_anchor_items(chat_history, limit_pairs=3, include_reply_authorship=sequence)
    elif anchor_flag_on and chat_history:
        anchors = dialogue_anchor_items(chat_history, limit_pairs=2, include_reply_authorship=sequence)
    else:
        anchors = (
            dialogue_anchor_items(chat_history, include_reply_authorship=sequence)
            if dialogue_state.needs_dialogue or dialogue_state.fail_safe_legacy or date_cue
            else []
        )
    dialogue_authoritative = (
        dialogue_state.kind in (ContinuityKind.DIRECT, ContinuityKind.ANAPHORIC)
        and not override_continuity
        and not meaning_dated
    )
    if dialogue_authoritative or date_cue or meaning_dated:
        anchors = anchors[:2] if held_now_enabled() else anchors[:1]

    if (
        (dialogue_state.needs_dialogue or dialogue_state.fail_safe_legacy)
        and not anchors
        and not date_cue
        and not meaning_dated
    ):
        return None
    structured_recall_items = tuple(recall_items) if recall_items else None
    _standing_by_durable: dict[str, tuple] = {}
    if (
        not state.evidence_present
        and not anchors
        and not date_cue
        and not structured_recall_items
        and not meaning_dated
    ):
        return None

    raw_items: list[tuple[str, str, str | None, dict | None, str | None, str | None, dict | None]] = []
    if dialogue_authoritative:
        if anchor_flag_on:
            for marker, body in _split_blocks(transcript or ""):
                source_type = _SOURCE_TYPE[marker]
                if source_type != "fresh_evidence":
                    continue
                for item_text in _atomic_items(body):
                    raw_items.append((source_type, item_text, None, None, None, None, None))

            web_context = web_context or ""
            if web_context.strip() and _WEB_NO_RESULTS not in web_context:
                for item_text in _atomic_items(web_context):
                    raw_items.append(("web_context", item_text, None, None, None, None, None))
    else:
        if structured_recall_items is not None:
            for item in structured_recall_items:
                source_type = str(getattr(item, "source_type", "") or "")
                if source_type not in ("memory_context", "memory_evidence"):
                    continue
                item_text = str(getattr(item, "text", "") or "").strip()
                if not item_text:
                    continue
                durable_id = getattr(item, "durable_id", None)
                temporal_provenance = getattr(item, "temporal_provenance", None)
                origin_trust = getattr(item, "trust_tier", None)
                origin_provenance = getattr(item, "provenance_source", None)
                memory_time = getattr(item, "memory_time", None)
                if durable_id:
                    # standing facts travel beside the 7-tuple, keyed by the row id
                    _standing_by_durable[str(durable_id)] = (
                        getattr(item, "row_type", None),
                        origin_provenance,
                        getattr(item, "delivered_text_origin", None),
                        getattr(item, "content_hash16", None),
                        getattr(item, "derivation_contract", None),
                        tuple(getattr(item, "derivation_source_ids", None) or ()),
                    )
                raw_items.append(
                    (
                        source_type,
                        item_text,
                        durable_id,
                        temporal_provenance,
                        origin_trust,
                        origin_provenance,
                        memory_time,
                    )
                )
            for marker, body in _split_blocks(transcript or ""):
                source_type = _SOURCE_TYPE[marker]
                if source_type in ("memory_context", "memory_evidence"):
                    continue
                for item_text in _atomic_items(body):
                    raw_items.append((source_type, item_text, None, None, None, None, None))
        else:
            for marker, body in _split_blocks(transcript or ""):
                source_type = _SOURCE_TYPE[marker]
                if source_type in ("memory_context", "memory_evidence"):
                    for item_text, provenance in _memory_items_with_provenance(body):
                        raw_items.append((source_type, item_text, None, provenance, None, None, None))
                else:
                    for item_text in _atomic_items(body):
                        raw_items.append((source_type, item_text, None, None, None, None, None))

        web_context = web_context or ""
        if web_context.strip() and _WEB_NO_RESULTS not in web_context:
            for item_text in _atomic_items(web_context):
                raw_items.append(("web_context", item_text, None, None, None, None, None))

    # As in the held-now allocator, keep the occurrence by object identity.
    # Ranking and hygiene move or remove whole rows. Equal content hashes
    # need not refer to the same exchange, time or speaker attribution.
    anchor_rows: dict[int, EvidenceItemSeed] = {}
    for anchor in anchors:
        raw_items.append((
            anchor.source_type,
            anchor.text,
            anchor.durable_id,
            None,
            anchor.origin_trust,
            anchor.origin_provenance,
            getattr(anchor, "memory_time", None),
        ))
        if sequence:
            anchor_rows[id(raw_items[-1])] = anchor
    # R2: one canonical exchange, once. A recalled row that IS one of the
    # anchored exchanges would put the same speech in the frame twice; the
    # anchor (with its authorship framing) is kept, the recall copy is
    # suppressed and receipted. Nothing else is touched.
    _anchor_canon = {a.canonical_id for a in anchors if getattr(a, "canonical_id", None)}
    _canon_by_durable = {a.durable_id: a.canonical_id for a in anchors if getattr(a, "canonical_id", None)}
    _suppressed: list[dict] = []
    if _anchor_canon:
        kept_raw = []
        for t in raw_items:
            if t[0] in ("memory_context", "memory_evidence") and t[2] and str(t[2]) in _anchor_canon:
                _suppressed.append({
                    "canonical_id": str(t[2]), "source_type": t[0],
                    "reason": "duplicate_of_dialogue_anchor", "kept_as": "dialogue_anchor",
                    "text_sha256": hashlib.sha256((t[1] or "").strip().encode("utf-8")).hexdigest(),
                })
                continue
            kept_raw.append(t)
        raw_items = kept_raw

    if meaning_turn is not None:
        # What a rejected reading held back: identity, reason and hash, never the text.
        _suppressed.extend(
            {
                "canonical_id": row["item_id"], "source_type": row["source_type"],
                "reason": row["reason"], "kept_as": None, "text_sha256": row["text_sha256"],
            }
            for row in meaning_turn.suppressed
        )

    if date_cue and not meaning_dated:
        has_confirmed = any(
            provenance and provenance.get("confirmed")
            for provenance in (r[3] for r in raw_items)
        )
        held_back = meaning_turn is not None and any(
            row["dated"] for row in meaning_turn.suppressed
        )
        if not has_confirmed and not held_back:
            raw_items.append(
                (
                    "temporal_recall_status",
                    "No dated memory matched the explicit date cue in the question.",
                    None,
                    None,
                    None,
                    None,
                    None,
                )
            )

    if _self_claim_hygiene_enabled():
        fresh_present = any(t[0] in _FRESH_SOURCE_TYPES for t in raw_items)
        if fresh_present:
            kept = [t for t in raw_items if t[5] != "self_web_claim"]
            excluded = len(raw_items) - len(kept)
            raw_items = kept
        else:
            excluded = 0
        logger.info(
            "recall_hygiene fresh_present=%s excluded_self_claims=%d kept_memory_items=%d",
            fresh_present, excluded,
            sum(1 for t in raw_items if t[0] in ("memory_context", "memory_evidence")),
        )

    if not raw_items:
        return None

    raw_items = _ranked_items_for_state(raw_items, dialogue_state, date_cue or meaning_dated)
    items = []
    for index, row in enumerate(raw_items):
        source_type, text, durable_id, temporal_provenance, origin_trust, origin_provenance, memory_time = row
        occurrence = anchor_rows.get(id(row))
        canonical_id = None
        if source_type == "dialogue_anchor":
            canonical_id = occurrence.canonical_id if occurrence else _canon_by_durable.get(durable_id)
        items.append(EvidenceItem(
            local_label=f"E{index + 1}",
            source_type=source_type,
            text=text,
            durable_id=durable_id or _content_hash(text),
            temporal_provenance=temporal_provenance,
            memory_time=memory_time,
            origin_trust=origin_trust,
            origin_provenance=origin_provenance,
            canonical_id=canonical_id,
            maez_line_authorship=occurrence.maez_line_authorship if occurrence is not None else None,
        ))
    items, _evidence_standing = _apply_evidence_standing(
        items, _standing_by_durable, ancestry_index
    )
    render_version = _citation_render_version()
    _held_now_meta: dict | None = None
    if held_now_enabled():
        # GROUND-TRUTH LOOP (code-gate round 4): estimation is only a
        # first guess -- the final contained render is measured and, if
        # the budget is violated, allocation re-runs against the ACTUAL
        # overhead. Terminal fallback is a bounded, honest empty set.
        # This closes every estimator fail-open/underbound surface by
        # construction: nothing ships unless the measured total fits.
        _budget_requested = max_working_set_chars or _DEFAULT_WORKING_SET_CHAR_BUDGET
        _pre_alloc_items = list(items)

        from core.routing import web_containment as _wc  # local import by design

        # THE containment decision -- made exactly once (code-gate
        # round 6): estimation, every render pass, and the receipt all
        # use this same value. Unknown state with web present fails
        # CLOSED (web withheld, WARNING); withheld or disabled web
        # charges ZERO containment overhead, so allocation metadata
        # can never publish a false containment reason.
        try:
            _contain = _wc.containment_enabled()
        except Exception:
            _contain = None
        if _contain is None:
            if any(
                it.source_type == "web_context" for it in _pre_alloc_items
            ):
                logger.warning(
                    "held_now containment state unknown -- web evidence "
                    "withheld from this working set (fail-closed)"
                )
                _pre_alloc_items = [
                    it for it in _pre_alloc_items
                    if it.source_type != "web_context"
                ]
            _contain = False

        _containment_overhead = 0
        if _contain and any(
            it.source_type == "web_context" for it in _pre_alloc_items
        ):
            try:
                _est_nonce = _wc.new_nonce()
                _plain = "\n".join(
                    _render_evidence_lines(
                        _pre_alloc_items, render_version=render_version
                    )
                )
                _contained_lines, _seg, _dig = _render_evidence_lines_contained(
                    _pre_alloc_items, render_version=render_version,
                    nonce=_est_nonce, contain_enabled=_contain,
                )
                _containment_overhead = max(
                    0, len("\n".join(_contained_lines)) - len(_plain)
                ) + len(_wc.standing_instruction()) + 2
            except Exception:
                # Estimation failure tolerable: the measurement loop
                # below is the enforcement.
                _containment_overhead = 0

        ordered = ""
        total_chars = 0
        for _pass in range(3):
            items, _held_now_meta = _budget_items_held_now(
                list(_pre_alloc_items),
                owner_question=owner_question,
                max_chars=_budget_requested,
                render_version=render_version,
                containment_overhead=_containment_overhead,
            )
            # Post-budget standing: describe exactly the delivered set.
            # Final standing text is never longer than the provisional
            # text the allocator charged, so this cannot push the frame
            # over budget; the measurement below is the enforcement.
            items = _finalize_evidence_standing(items)
            _nonce = _wc.new_nonce() if _contain else ""
            _lines, _web_segments, _web_digests = _render_evidence_lines_contained(
                items, render_version=render_version, nonce=_nonce,
                contain_enabled=_contain)
            ordered = "\n".join(_lines)
            if _contain and _web_segments:
                ordered = _wc.standing_instruction() + "\n\n" + ordered
            total_chars = len(ordered) + len(owner_question or "")
            _plain_actual = "\n".join(
                _render_evidence_lines(items, render_version=render_version)
            )
            _actual_overhead = max(
                0, total_chars - len(owner_question or "") - len(_plain_actual)
            )
            _held_now_meta["containment_overhead_actual"] = _actual_overhead
            _held_now_meta["reconcile_passes"] = _pass + 1
            if total_chars <= _budget_requested:
                break
            # Over budget: the next pass charges MEASURED overhead,
            # with margin only when containment is genuinely in play
            # (round-7 blocker: contain-off must NEVER publish a
            # phantom charge). Monotone: fewer/shorter items ->
            # overhead can only shrink.
            _containment_overhead = _actual_overhead + (
                64 if (_contain and _actual_overhead > 0) else 0
            )
        else:
            # Terminal bounded fallback: honest empty set, with the
            # reason naming the TRUE consumer (round-4 note): the
            # question itself, measured containment expansion, or
            # higher-ranked occupancy that could not be cut.
            if len(owner_question or "") >= _budget_requested - 128:
                _terminal_reason = "question_consumed_budget"
            elif _actual_overhead > 0:
                _terminal_reason = "containment_consumed_budget"
            else:
                _terminal_reason = "higher_rank_consumed_budget"
            items = []
            _held_now_meta = {
                "domain": "below_floor",
                "reason": _terminal_reason,
                "pairs_rendered": 0,
                "containment_overhead_chars": _containment_overhead,
                "containment_overhead_actual": 0,
                "reconcile_passes": 3,
            }
            ordered = ""
            total_chars = len(owner_question or "")
        # Receipt emission only for the FINAL render (single receipt).
        # NOT wrapped (code-gate round 5 blocker 2): a contained
        # working set without its promised receipt must fail loudly,
        # exactly as the pre-loop path did.
        if items and _contain and _web_segments:
            _web_digest = ",".join(dict.fromkeys(_web_digests))[:80]
            _wc.emit_receipt(_wc.containment_receipt(
                ordered, nonce=_nonce, path="focused",
                expected_segments=_web_segments,
                digest=_web_digest))
    else:
        items = _budget_items_for_prompt(
            items,
            owner_question=owner_question,
            max_chars=max_working_set_chars,
            render_version=render_version,
        )
        items = _finalize_evidence_standing(items)
        if max_working_set_chars is not None and max_working_set_chars > 0:
            # Deterministic, monotone reconciliation: re-budget the
            # finalized set (which can only shrink, never add), finalize
            # again, until the delivered set is stable and in budget.
            for _pass in range(len(items) + 1):
                _est = len("\n".join(_render_evidence_lines(items, render_version=render_version))) + len(owner_question or "")
                if _est <= max_working_set_chars:
                    break
                _before = [i.durable_id for i in items]
                items = _finalize_evidence_standing(_budget_items_for_prompt(
                    items, owner_question=owner_question,
                    max_chars=max_working_set_chars, render_version=render_version,
                ))
                if [i.durable_id for i in items] == _before and _est > max_working_set_chars:
                    logger.warning("focused working set: no stable in-budget frame after standing finalization; failing closed")
                    return None
        from core.routing import web_containment as _wc  # local import: keep web_containment off focused_cognition's import path (no cycle; defensive)
        _contain = _wc.containment_enabled()
        _nonce = _wc.new_nonce() if _contain else ""
        _lines, _web_segments, _web_digests = _render_evidence_lines_contained(
            items, render_version=render_version, nonce=_nonce, contain_enabled=_contain)
        ordered = "\n".join(_lines)
        if _contain and _web_segments:
            ordered = _wc.standing_instruction() + "\n\n" + ordered
            _web_digest = ",".join(dict.fromkeys(_web_digests))[:80]
            _wc.emit_receipt(_wc.containment_receipt(
                ordered, nonce=_nonce, path="focused",
                expected_segments=_web_segments,
                digest=_web_digest))
        total_chars = len(ordered) + len(owner_question or "")

    if _evidence_standing is not None:
        # Only post-budget standing reaches the model or the receipt: the
        # provisional summary was sizing, never a fact about the frame.
        from core.cognition.evidence_standing import standing_summary as _standing_summary
        _evidence_standing = _standing_summary(items)
    return WorkingSet(
        items=items,
        ordered_evidence_text=ordered,
        owner_question=owner_question,
        working_set_chars=total_chars,
        working_set_tokens_est=total_chars // 4,
        citation_render_version=render_version,
        thin_evidence=state.thin_evidence,
        held_now_alloc=_held_now_meta,
        suppressed_duplicates=tuple(_suppressed),
        evidence_standing=_evidence_standing,
        dialogue_sequence=sequence,
    )


def _finalize_evidence_standing(items):
    """Recompute ancestry standing against EXACTLY the delivered items.

    Runs after the allocator. Labels for in-view / derived-from ancestors
    come only from items still in the frame; ancestors budgeted out are
    kept by durable id in receipt-only fields and never rendered. Adds no
    item, reorders nothing, upgrades no relation. Idempotent.
    """
    from core.cognition.evidence_standing import finalize_against_delivered

    items = list(items)
    if not any(getattr(i, "authorship", None) is not None for i in items):
        return items
    standing = finalize_against_delivered(items)
    present = {str(i.durable_id) for i in items}
    out = []
    for item in items:
        r = standing.get(str(item.durable_id))
        if r is None:
            out.append(item)
            continue
        out.append(replace(
            item,
            ancestry_resolution=r.resolution,
            in_view_ids=r.in_view_ids,
            in_view_labels=r.in_view_labels,
            in_view_delivered_ids=tuple(v for v in r.in_view_ids if v in present),
            in_view_undelivered_ids=tuple(v for v in r.in_view_ids if v not in present),
            derived_from_ids=r.derived_from_ids,
            derived_from_labels=r.derived_from_labels,
            derived_from_delivered_ids=tuple(v for v in r.derived_from_ids if v in present),
            derived_from_undelivered_ids=tuple(v for v in r.derived_from_ids if v not in present),
            derivation_contract=r.derivation_contract or item.derivation_contract,
        ))
    return out


def _apply_evidence_standing(items, standing_by_durable: dict, ancestry_index):
    """Stamp authorship and ancestry standing onto the built items.

    Authorship comes from the row facts captured beside the recall item;
    a row that exists but declares nothing is `unknown` (rendered), an item
    with no row at all (transcript path, fresh, web) carries no standing
    (silent, bytes unchanged). Exposure ancestry resolves through the
    ancestry index, loaded lazily and only when some self-authored item has
    a join key; proven derivation comes from the row's own contract.
    """
    from core.cognition import evidence_standing as _es

    if not standing_by_durable:
        return items, None
    stamped = []
    for item in items:
        facts = standing_by_durable.get(str(item.durable_id))
        if facts is None or item.source_type not in ("memory_context", "memory_evidence"):
            stamped.append(item)
            continue
        row_type, provenance_source, delivered_origin, content_hash16, contract, sources = facts
        a = _es.authorship_of(
            row_type=row_type, provenance_source=provenance_source,
            delivered_text_origin=delivered_origin,
        )
        kind, line = (a.kind, a.maez_line) if a is not None else (_es.AUTHOR_UNKNOWN, None)
        stamped.append(replace(item, authorship=kind, maez_line_authorship=line,
                               ancestry_key=content_hash16, derivation_contract=contract,
                               derivation_source_ids=tuple(sources or ())))
    items = stamped
    index = ancestry_index
    if index is None and any(
        i.ancestry_key and not i.derivation_contract
        for i in items if _es.is_maez_authored(i.authorship, i.maez_line_authorship)
    ):
        try:
            from core.cognition.evidence_ancestry_index import default_index
            index = default_index()
        except Exception:  # pragma: no cover - the index is observational
            logger.debug("evidence ancestry index unavailable", exc_info=True)
            index = None
    standing = _es.resolve_ancestry(items, index)
    final = []
    for item in items:
        r = standing.get(str(item.durable_id))
        if r is None:
            final.append(item)
            continue
        final.append(replace(
            item, ancestry_resolution=r.resolution,
            in_view_ids=r.in_view_ids, in_view_labels=r.in_view_labels,
            derived_from_ids=r.derived_from_ids, derived_from_labels=r.derived_from_labels,
            derivation_contract=r.derivation_contract or item.derivation_contract,
        ))
    return final, _es.standing_summary(final)


def _voice_card(surface: str, *, voice_card_text: str | None = None) -> str:
    # Voice surfaces are excluded by the daemon gate in v1.
    del surface
    card = _focused_capability_card()
    base = voice_card_text or _VOICE_CARD_TEXT
    return f"{base}\n\n{card}" if card else base


def delivered_block_chars(message, *, role: str, prefix: str, block: str) -> int:
    """Count complete, unchanged lines at the injection site, never echoes elsewhere."""
    if not block or message.get("role") != role:
        return 0
    content = message.get("content")
    if not isinstance(content, str) or not content.startswith(prefix):
        return 0
    start = len(prefix)
    end = start
    for line in block.split("\n"):
        if not content.startswith(line, start):
            break
        boundary = start + len(line)
        if boundary < len(content) and content[boundary] != "\n":
            break
        end = boundary
        start = end + 1
    return end - len(prefix)


# Step 3B-3 (Decision 23 / ADR 0024; docs/governance/MEMORY_PROJECTION_RULES.md
# "Correction-span surfacing"). Strictly additive: the annotation may only
# occupy headroom left AFTER the working set has been allocated, finalized and
# rendered; it never enters the item list, so no baseline EvidenceItem can be
# dropped, truncated, reordered or re-scored by it (safe side of H7).
_CORRECTION_SPAN_SAFETY_MARGIN_CHARS = 256
_CORRECTION_SPAN_SEPARATOR = "\n\n"
_CORRECTION_SPAN_COUNT_KEYS = ("candidate_count", "verified_count", "mismatch_count")
_CORRECTION_SPAN_PREREQ_WARNED = False
# The generation ceiling focused synthesis asks for (the `num_predict` of
# its call below). The downstream fit check charges it against the frame.
_FOCUSED_NUM_PREDICT = 4096
# Room kept free for a packet the brain client may append AFTER the focused
# prompt is built (llm_client's ordinary-experience frame). That module is
# never imported here; its fit rule and wrapper are restated and pinned by
# source-parsing cross-tests (tests/test_step3b3_span_surfacing.py):
#   packet <= PROMPT_BYTES_CAP and
#   frame_bytes + packet + max_tokens + 1024 <= 40960
# and CapabilityNotice.messages appends WRAPPER + packet to the user turn.
# An optional annotation is admitted only if the LARGEST admissible packet,
# wrapped, would still fit after it, in bytes and in tokens, so it can never
# turn a fitting packet into a non-fitting one.
_DOWNSTREAM_PACKET_MAX_BYTES = 7000
_DOWNSTREAM_PACKET_WRAPPER = "\n\n[Private ordinary experience]\n"
_DOWNSTREAM_PACKET_RESERVE_BYTES = (
    _DOWNSTREAM_PACKET_MAX_BYTES + len(_DOWNSTREAM_PACKET_WRAPPER.encode())
)
_DOWNSTREAM_FRAME_BYTE_CEILING = 40960
_DOWNSTREAM_FRAME_SLACK_BYTES = 1024
# Worst-case tokens for the wrapped largest packet at prompt_budget's
# conservative fallback ratio (3 chars/token, deliberately over-counting),
# plus 128 for template scaffolding and tokenizer drift at the join.
_DOWNSTREAM_PACKET_RESERVE_TOKENS = -(-_DOWNSTREAM_PACKET_RESERVE_BYTES // 3) + 128


def _sanitize_correction_span(text: str) -> str:
    """The annotation as the wire will carry it: control/framing tokens gone.

    Run to a fixed point (stripping can join the halves of a token) so the
    later llama.cpp wire strip is a no-op on these bytes, and what is
    measured, hashed and receipted is exactly what the model receives.
    """
    from core.routing.llm_client import sanitize_prompt_text

    for _ in range(len(text) + 1):
        clean = sanitize_prompt_text(text)
        if clean == text:
            return clean
        text = clean
    return ""


def _correction_span_wire_stable(system: str, text: str) -> bool:
    """True iff the wire strip leaves the appended annotation byte-intact."""
    from core.routing.llm_client import _strip_special_tokens

    return _strip_special_tokens(system + _CORRECTION_SPAN_SEPARATOR + text) == (
        _strip_special_tokens(system) + _CORRECTION_SPAN_SEPARATOR + text
    )


def _downstream_frame_room(messages) -> bool:
    frame = sum(len(str(m.get("content") or "").encode()) for m in messages)
    return (frame + _DOWNSTREAM_PACKET_RESERVE_BYTES + _FOCUSED_NUM_PREDICT
            + _DOWNSTREAM_FRAME_SLACK_BYTES) <= _DOWNSTREAM_FRAME_BYTE_CEILING


def correction_span_shadow_enabled() -> bool:
    """MAEZ_CORRECTION_SPAN_SHADOW (default OFF).

    SURFACE without SHADOW is OFF, and says so once: surfacing is only ever
    permitted on top of a shadow that has been observing the same computation.
    """
    global _CORRECTION_SPAN_PREREQ_WARNED
    from core.infra.env_flags import strict_env_flag

    shadow = strict_env_flag("MAEZ_CORRECTION_SPAN_SHADOW")
    if (
        not shadow
        and not _CORRECTION_SPAN_PREREQ_WARNED
        and strict_env_flag("MAEZ_CORRECTION_SPAN_SURFACE")
    ):
        _CORRECTION_SPAN_PREREQ_WARNED = True
        logger.warning(
            "MAEZ_CORRECTION_SPAN_SURFACE is set without its prerequisite "
            "MAEZ_CORRECTION_SPAN_SHADOW; correction-span surfacing stays OFF"
        )
    return shadow


def correction_span_surface_enabled() -> bool:
    """MAEZ_CORRECTION_SPAN_SURFACE (default OFF, owner-enabled, needs SHADOW)."""
    from core.infra.env_flags import strict_env_flag

    return correction_span_shadow_enabled() and strict_env_flag(
        "MAEZ_CORRECTION_SPAN_SURFACE"
    )


def _correction_references(working_set, *, lean: bool) -> tuple:
    """Anchor by canonical id and displayed position or label. Recall also needs text proof."""
    if lean:
        anchors, _ = _lean_anchor_items(working_set)
        return tuple((a.canonical_id, n, None) for n, a in enumerate(anchors, 1) if a.canonical_id)
    shown = []
    for item in getattr(working_set, "items", None) or ():
        if not (item.text or "").strip() or f"[{item.local_label}]" not in working_set.ordered_evidence_text:
            continue
        if item.source_type == "dialogue_anchor":
            if item.canonical_id:
                shown.append((item.canonical_id, item.local_label, None))
        elif (item.source_type in ("memory_context", "memory_evidence")
                and item.canonical_id in (None, item.durable_id)):
            shown.append((item.durable_id, item.local_label, item.text))
    return tuple(shown)


def _resolve_correction_span(
    *, speaker_id, surface, chat_id, memory, spare_chars, ledger, resolver,
    working_set=None, lean=False,
) -> tuple[str, dict]:
    """One resolution, no logging: (text it would surface now, content-free stats)."""
    surface_on = correction_span_surface_enabled()
    spare = max(0, int(spare_chars))
    text, counts = "", {}
    try:
        if resolver is None:
            from core.plastic import meaning_grounding as _mg

            resolver = getattr(_mg, "resolve_span_annotations", None)
        if resolver is not None:
            text, counts = resolver(
                speaker_id=speaker_id, surface=surface, chat_id=chat_id,
                memory=memory, spare_chars=spare, ledger=ledger,
                delivered=_correction_references(working_set, lean=lean),
            )
    except Exception as exc:
        # Type only: an exception message may quote the owner.
        logger.warning("correction_span_resolve_failed error=%s", type(exc).__name__)
        text, counts = "", {}
    text = text if isinstance(text, str) else ""
    counts = counts if isinstance(counts, dict) else {}
    fits = bool(text) and len(text) <= spare
    # In shadow mode 3B-2 withholds the text but still reports that it WOULD
    # surface; that report is the shadow's whole point and is kept.
    would = fits or counts.get("would_surface") is True
    rendered = len(text)
    if not text and isinstance(counts.get("rendered_chars"), int):
        rendered = counts["rendered_chars"]
    stats = {
        "enabled": True,
        "surface_enabled": surface_on,
        "would_surface": would,
        "surfaced": bool(surface_on and fits),
        "rendered_chars": rendered,
        "spare_chars": spare,
    }
    for key in _CORRECTION_SPAN_COUNT_KEYS:
        value = counts.get(key, 0)
        stats[key] = value if isinstance(value, int) and not isinstance(value, bool) else 0
    return (text if stats["surfaced"] else ""), stats


def _log_correction_span(surface, stats: dict, *, reason: str = "") -> None:
    logger.info(
        "correction_span_shadow surface=%s would_surface=%s surfaced=%s "
        "candidate_count=%d verified_count=%d mismatch_count=%d "
        "rendered_chars=%d spare_chars=%d%s",
        surface, stats["would_surface"], stats["surfaced"],
        stats["candidate_count"], stats["verified_count"],
        stats["mismatch_count"], stats["rendered_chars"], stats["spare_chars"],
        f" dropped={reason}" if reason else "",
    )


def correction_annotations(
    *,
    speaker_id: str,
    surface: str,
    chat_id: str,
    memory,
    spare_chars: int,
    ledger=None,
    resolver=None,
    working_set=None,
    lean: bool = False,
) -> tuple[str, dict]:
    """Re-sliced, SHA-verified owner correction spans that fit ``spare_chars``.

    ``working_set`` is the evidence this prompt shows. A correction is offered
    only beside the exact exchange it answers, so without one there is no text.
    Pass ``lean=True`` for the renderer that shows no evidence labels.

    Returns ``(text, stats)``. ``text`` is "" unless SURFACE is on and the
    whole rendered annotation fits; ``stats`` are content-free counts only.
    With SHADOW off nothing below the flag check runs: no resolver, memory
    or ledger call.
    """
    if not correction_span_shadow_enabled():
        return "", {
            "enabled": False, "surface_enabled": False,
            "would_surface": False, "surfaced": False,
        }
    text, stats = _resolve_correction_span(
        speaker_id=speaker_id, surface=surface, chat_id=chat_id, memory=memory,
        spare_chars=spare_chars, ledger=ledger, resolver=resolver,
        working_set=working_set, lean=lean,
    )
    _log_correction_span(surface, stats)
    return text, stats


def _correction_span_spare_chars(working_set, char_budget=None) -> int:
    """Headroom left by the FINAL rendered working set, minus a safety margin."""
    budget = char_budget or _DEFAULT_WORKING_SET_CHAR_BUDGET
    used = int(getattr(working_set, "working_set_chars", 0) or 0)
    return max(
        0,
        int(budget) - used - _CORRECTION_SPAN_SAFETY_MARGIN_CHARS
        - len(_CORRECTION_SPAN_SEPARATOR),
    )


def _admit_correction_span(working_set, context, *, system, user_content, surface,
                           measure, lean=False):
    """THE admission decision for the optional annotation, made once.

    Returns ``(text, verdict)``: the annotation and the verdict measured on
    the exact final messages that carry it, or ``("", None)``. ``measure`` is
    the caller's own budget measurement, so the verdict it returns IS the
    turn's budget verdict — the prompt is never measured twice, and the
    receipt, the log and the bytes sent all follow this one decision.
    """
    if not context or not correction_span_shadow_enabled():
        return "", None
    try:
        text, stats = _resolve_correction_span(
            speaker_id=context.get("speaker_id", "owner"),
            surface=context.get("surface", surface),
            chat_id=context.get("chat_id", ""),
            memory=context.get("memory"),
            spare_chars=_correction_span_spare_chars(
                working_set, context.get("char_budget")
            ),
            ledger=context.get("ledger"),
            resolver=context.get("resolver"),
            working_set=working_set, lean=lean,
        )
    except Exception as exc:
        logger.warning("correction_span_seam_failed error=%s", type(exc).__name__)
        return "", None
    verdict, reason = None, ""
    if text:
        # The char headroom is the evidence budget; the context window is a
        # second, independent limit, and a downstream packet (the brain
        # client may append one after this function) must still fit after
        # the annotation. Not leaving that room is a drop, never a squeeze.
        try:
            text = _sanitize_correction_span(text)
            candidate = [
                {"role": "system", "content": system + _CORRECTION_SPAN_SEPARATOR + text},
                {"role": "user", "content": user_content},
            ]
            if not text or not _correction_span_wire_stable(system, text):
                reason = "control_tokens"
            elif not _downstream_frame_room(candidate):
                reason = "downstream_bytes"
            else:
                verdict = measure(candidate)
                if verdict.prompt_tokens + _DOWNSTREAM_PACKET_RESERVE_TOKENS > verdict.available:
                    reason = "context_window"
        except Exception as exc:
            reason = f"budget_unmeasured_{type(exc).__name__}"
        if reason:
            text, verdict = "", None
            stats["surfaced"] = False
    _log_correction_span(context.get("surface", surface), stats, reason=reason)
    return text, verdict


def focused_synthesize(
    working_set: WorkingSet,
    *,
    surface: str,
    chat_fn=None,
    model=None,
    date_addressed: bool = False,
    legacy_prompt_chars: int | None = None,
    turn_kind: str | None = None,
    inner_continuity_block: str | None = None,
    screen_perception_block: str | None = None,
    body_evidence: str | None = None,
    expected_felt_block: str = "",
    temporal_packet: str = "",
    experience=None,
    correction_span_context: dict | None = None,
    experience_owner: bool = False,
    regulation_organ=None,
    single_use=False,
) -> FocusedResult:
    import time as _time

    if chat_fn is None:
        from core import llm_client as _llm_client
        from core.routing.brain_gateway import BrainPurpose, with_purpose

        def chat_fn(**kwargs):
            from core.cognition.cognitive_ancestry import (
                with_declared_artifacts as _declare,
            )

            # Declared, then PROVEN by frame-addressed containment.
            with _declare(
                {"temporal_proprioception": temporal_packet}
                if temporal_packet else {}
            ), with_purpose(
                BrainPurpose.OWNER_RECALL, producer="focused_cognition.synthesis"
            ):
                return _llm_client.chat(**kwargs)
    if model is None:
        from core.model_config import PRIMARY_MODEL

        model = PRIMARY_MODEL

    _t0 = _time.monotonic()
    shadow_enabled = _lean_conversation_shadow_enabled()
    lean_enabled = _lean_conversation_enabled()
    self_card_shadow = _self_card_shadow_enabled()
    self_card_enabled = _self_card_enabled()
    self_card_time_shadow = _self_card_time_shadow_enabled()
    self_card_time_enabled = _self_card_time_enabled()
    voice_card_text = _VOICE_CARD_TEXT
    time_line_candidate = None
    if self_card_time_shadow or self_card_time_enabled:
        try:
            from core.routing.self_card_time import build_self_card_time_line

            time_line_candidate = build_self_card_time_line()
        except Exception:
            logger.debug("self_card_time_line_skipped", exc_info=True)
            time_line_candidate = None
    actual_time_line_applied = bool(
        time_line_candidate is not None and self_card_enabled and self_card_time_enabled
    )
    if (
        self_card_shadow
        or self_card_enabled
        or self_card_time_shadow
        or self_card_time_enabled
    ):
        card = _safe_self_card(
            time_line_candidate=time_line_candidate,
            time_line_applied=actual_time_line_applied,
        )
        if card is not None:
            if self_card_shadow:
                _emit_self_card_receipt(
                    "self_card_shadow",
                    card,
                    applied=self_card_enabled,
                    surface=surface,
                    turn_kind=turn_kind,
                )
            if self_card_time_shadow:
                _emit_self_card_time_receipt(
                    "self_card_time_shadow",
                    card,
                    applied=actual_time_line_applied,
                    surface=surface,
                    turn_kind=turn_kind,
                )
            if self_card_enabled:
                voice_card_text = card.text
    screen_perception_text = (screen_perception_block or "").strip()
    if screen_perception_text:
        voice_card_text = f"{voice_card_text}\n\n{screen_perception_text}"
    inner_continuity_text = (inner_continuity_block or "").strip()
    if inner_continuity_text:
        voice_card_text = f"{voice_card_text}\n\n{inner_continuity_text}"
    renderer_used = None
    # Every rendering ATTEMPT this turn, in order. A declined lean attempt
    # and the focused fallback are both real events and both belong in the
    # canonical trace.
    delivery_receipts = []
    declined_receipt = None
    if shadow_enabled or lean_enabled:
        lean_system = _lean_system_prompt(
            working_set,
            voice_card_text=voice_card_text,
        )
        lean_prompt_chars_est = len(lean_system) + len(working_set.owner_question or "")
        decision = _decide_lean_conversation(
            working_set,
            date_addressed=date_addressed,
        )
        if shadow_enabled:
            _emit_lean_conversation_receipt(
                "lean_conversation_shadow",
                decision,
                surface=surface,
                legacy_prompt_chars=legacy_prompt_chars,
                lean_prompt_chars_est=lean_prompt_chars_est,
                focused_items_count=len(working_set.items or []),
                turn_kind=turn_kind,
            )

        use_lean = lean_enabled and decision.eligible
        if use_lean:
            # 2026-08-31 evidence-preservation gate. Eligibility says the
            # turn SUITS lean; it says nothing about whether lean can
            # carry this turn's evidence. A working set lean cannot
            # represent in full is handed to the ordinary focused
            # renderer instead of being delivered one item class short.
            lean_complete, lean_coverage_reason = lean_delivery_complete(working_set)
            if not lean_complete:
                use_lean = False
                logger.info(
                    "lean_declined_incomplete_delivery reason=%s "
                    "selected_items=%d surface=%s turn_kind=%s",
                    lean_coverage_reason,
                    len(working_set.items or []),
                    surface,
                    turn_kind,
                )
                # The declined attempt gets a real receipt of its own. It
                # is what proves the fallback was not a silent narrowing:
                # the same selected set, 13 of it withheld for named
                # mechanical reasons, rendered by nobody.
                try:
                    _pdr = _pdr_module()
                    _d, _u = _lean_anchor_items(working_set)
                    _u = list(_u) + _pdr.suppressed_as_undelivered(working_set)
                    declined_receipt = _pdr.build_receipt(
                        renderer=_pdr.RENDERER_LEAN,
                        prompt=lean_system,
                        components={
                            "voice_card": voice_card_text or _VOICE_CARD_TEXT,
                            "role_statement": _ROLE_STATEMENT,
                            "anchor_block": _lean_dialogue_anchor_text(working_set),
                        },
                        delivered_items=_d,
                        undelivered_items=_u,
                        disposition=_pdr.DISPOSITION_DECLINED,
                    )
                    delivery_receipts.append(declined_receipt)
                    _pdr.emit(declined_receipt, surface=surface, turn_kind=turn_kind)
                except Exception:  # pragma: no cover
                    logger.debug("lean decline receipt skipped", exc_info=True)
        if use_lean:
            system = lean_system
            renderer_used = _pdr_module().RENDERER_LEAN
            _emit_lean_conversation_receipt(
                "lean_conversation_applied",
                decision,
                surface=surface,
                legacy_prompt_chars=legacy_prompt_chars,
                lean_prompt_chars_est=lean_prompt_chars_est,
                focused_items_count=len(working_set.items or []),
                turn_kind=turn_kind,
            )
        else:
            system = _full_focused_system_prompt(
                working_set,
                surface=surface,
                voice_card_text=voice_card_text,
            )
    else:
        system = _full_focused_system_prompt(
            working_set,
            surface=surface,
            voice_card_text=voice_card_text,
        )
    # SHARED TEMPORAL PROPRIOCEPTION (2026-09-02). The identical packet the
    # planner received, handed in by the daemon rather than re-read here —
    # the speaking stage and the acting stage must hold the same "now".
    if temporal_packet:
        system = f"{temporal_packet}\n\n{system}"
    # The owner's words plus the substrate's body packet (see below for why
    # the packet rides the user message tail). Computed here so the
    # correction-span seam can measure the exact pair it would extend.
    _user_content = working_set.owner_question or ""
    _body_evidence = (body_evidence or "").strip()
    if _body_evidence:
        _user_content = f"{_user_content}\n\n{_body_evidence}"
    # Step 3B-3: strictly AFTER the working set's final allocation and the
    # renderer choice. Appended at the system tail into measured spare
    # headroom only; "" (off / shadow-only / void / no fit) leaves `system`
    # untouched byte for byte. Admission is decided ONCE, here, on the
    # exact final messages, before the receipt below is built.
    _correction_text, _admitted_verdict = "", None
    if correction_span_context:

        def _measure_prompt(candidate):
            from core.routing import prompt_budget as _pb

            if (getattr(experience, "bind_prompt_budget", None)
                    if surface == "telegram_surface" else None):
                return _pb.evaluate(candidate, capture_context=True)
            return _pb.evaluate(candidate)

        _correction_text, _admitted_verdict = _admit_correction_span(
            working_set, correction_span_context,
            system=system, user_content=_user_content, surface=surface,
            measure=_measure_prompt,
            lean=renderer_used is not None,
        )
        if _correction_text:
            system = f"{system}{_CORRECTION_SPAN_SEPARATOR}{_correction_text}"
    # D1 defect A (2026-08-30). The working set is assembled from
    # dispatcher markers only, so the JARVIS transcript — the record of
    # what this body actually attempted this turn — never became an
    # evidence item and never reached this call. The substrate's own
    # body packet is appended to the TAIL of the user message: last
    # position, immediately before generation, and template-safe (a
    # trailing system message is not reliably honoured, which is why
    # `_consolidate_system_messages` exists on the legacy path).
    #
    # `working_set.owner_question` is not mutated — storage and the
    # groundedness check keep reading the owner's real words.
    # (`_user_content` is composed above, before the correction-span seam.)
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": _user_content},
    ]
    if _body_evidence:
        logger.info(
            "body_evidence_in_prompt path=focused surface=%s block_chars=%d "
            "position=user_message_tail chars_after_block=%d "
            "system_chars=%d",
            surface,
            len(_body_evidence),
            0,
            len(system or ""),
        )
    # 2026-08-30. The bounded path is the fallback for an oversized
    # legacy composite, so it must verify its own fit rather than assume
    # it. If even this does not fit, fail explicitly — arbitrary chopping
    # would silently drop owner text, recent dialogue or body evidence,
    # and none of those are safe to lose without saying so.
    try:
        from core.routing import prompt_budget as _prompt_budget

        bind_budget = getattr(experience, "bind_prompt_budget", None) if surface == "telegram_surface" else None
        if _admitted_verdict is not None:
            # Already measured on these exact messages by the admission.
            _verdict = _admitted_verdict
        elif bind_budget:
            _verdict = _prompt_budget.evaluate(messages, capture_context=True)
        else:
            _verdict = _prompt_budget.evaluate(messages)
        logger.info(
            "focused_prompt_budget surface=%s prompt_tokens=%d available=%d "
            "context_limit=%d exceeded=%s measured_by=%s",
            surface,
            _verdict.prompt_tokens,
            _verdict.available,
            _verdict.context_limit,
            _verdict.exceeded,
            _verdict.measured_by,
        )
        if _verdict.exceeded:
            raise _prompt_budget.PromptTooLargeError(_verdict, path="focused")
        if bind_budget:
            bind_budget(surface, _verdict)
    except ImportError:
        logger.debug("focused prompt budget unavailable", exc_info=True)
    # 2026-08-31. One receipt for the prompt that was actually built,
    # emitted after every branch has chosen its renderer AND the budget has
    # admitted the final messages: a prompt too large to send raises above
    # and is never certified as `used`. It records what
    # crossed the seam into the model's context — assembled is not
    # delivered — and hashes rather than prompt bytes, so the log stays a
    # log. Never allowed to break a turn.
    _delivered = ()
    try:
        _pdr = _pdr_module()
        if renderer_used is None:
            renderer_used = _pdr.RENDERER_FOCUSED
        if renderer_used == _pdr.RENDERER_LEAN:
            _delivered, _undelivered = _lean_anchor_items(working_set)
            _undelivered = list(_undelivered) + _pdr.suppressed_as_undelivered(working_set)
            _components = {
                "voice_card": voice_card_text or _VOICE_CARD_TEXT,
                "role_statement": _ROLE_STATEMENT,
                "anchor_block": _lean_dialogue_anchor_text(working_set),
            }
        else:
            # The focused renderer emits `ordered_evidence_text`, which is
            # built from every working-set item, so its delivered set IS
            # the working set.
            _delivered = list(working_set.items or [])
            _undelivered = _pdr.suppressed_as_undelivered(working_set)
            _components = {
                "evidence_block": working_set.ordered_evidence_text or "",
            }
        if _correction_text:
            # Hashed like every component: the trace can say WHICH bytes a
            # surfaced correction span added, never what they quote.
            _components["correction_span"] = _correction_text
        _used = _pdr.build_receipt(
            renderer=renderer_used,
            prompt=system,
            components=_components,
            delivered_items=_delivered,
            undelivered_items=_undelivered,
            disposition=_pdr.DISPOSITION_USED,
            standing=getattr(working_set, "evidence_standing", None),
        )
        if declined_receipt is not None:
            # Asserted, not reconstructed from counts: equal counts do not
            # prove equal sets.
            _used = replace(
                _used,
                same_selected_set_as_attempt=_pdr.same_selected_set(
                    declined_receipt, _used
                ),
            )
        delivery_receipts.append(_used)
        _pdr.emit(_used, surface=surface, turn_kind=turn_kind)
    except Exception:  # pragma: no cover - a receipt must never break a turn
        logger.debug("prompt_delivery_receipt skipped", exc_info=True)
    if surface == "telegram_surface" and hasattr(experience, "bind_focused_history"):
        try:
            experience.bind_focused_history(surface, (
                (anchor_frame_header(item.memory_time), item.text.strip(),
                 item.canonical_id, item.maez_line_authorship)
                for item in _delivered if item.source_type == "dialogue_anchor"
            ))
            experience.begin_investigation()
        except Exception:
            logger.debug("earlier_exploration_binding_skipped", exc_info=False)
    _t1 = _time.monotonic()
    call = dict(model=model, messages=messages,
                options={"temperature":0.7,"num_predict":_FOCUSED_NUM_PREDICT})
    if experience is not None:
        call["experience"] = experience
    prefix = (working_set.owner_question or "") + "\n\n"

    def initial_chat(**kwargs):
        from core.cognition.waking_thought import owner_reply_chat

        return owner_reply_chat(
            chat_fn, owner=experience_owner, organ=regulation_organ, single_use=single_use, **kwargs,
        )

    def synthesize(*, followup=False):
        # Investigation steps have their own admitted budget and no prefill probe.
        return _body_synthesis(
            chat_fn if followup else initial_chat, {**call, "think": False} if followup else call,
            index=1, role="user", prefix=prefix, block=expected_felt_block,
        )

    try:
        response, retained = synthesize()
        reply = (getattr(getattr(response, "message", None), "content", None) or "").strip()
        finish_reason = getattr(response, "finish_reason", None)
        investigation = getattr(experience, "investigation", None)
        explicit_quiet = False
        investigation_interrupted = False
        while investigation is not None and getattr(response, "experience_step", None) is not None:
            from core.routing.cancellable_brain_call import BrainPreempted
            from core.routing.llm_client import BackendError

            investigation.step = response.experience_step
            try:
                investigation.check()
                response, revised_retained = synthesize(followup=True)
            except (BackendError, BrainPreempted, OSError, ValueError, RuntimeError):
                investigation_interrupted = True
                break  # Optional work never discards a usable ordinary reply.
            finally:
                investigation.step = None
            if getattr(response, "experience_quiet", False):
                reply = ""
                retained = revised_retained
                finish_reason = getattr(response, "finish_reason", None)
                explicit_quiet = True
                break
            revised_reply = (getattr(getattr(response, "message", None), "content", None) or "").strip()
            if revised_reply:
                reply = revised_reply
                retained = revised_retained
                finish_reason = getattr(response, "finish_reason", None)
    finally:
        # Its follow-ups are over, however it ended. Until now the brain was not idle.
        finished = getattr(experience, "investigation", None)
        if finished is not None:
            from core.routing.brain_gateway import GATEWAY

            GATEWAY.end_investigation(finished)
    _t2 = _time.monotonic()
    cited_ids = cited_labels(reply)
    return FocusedResult(
        reply=reply,
        cited_ids=cited_ids,
        working_set_chars=working_set.working_set_chars,
        prompt_delivery_receipts=tuple(delivery_receipts),
        prompt_build_ms=int((_t1 - _t0) * 1000),
        chat_total_ms=int((_t2 - _t1) * 1000),
        reply_token_est=len(reply) // 4,
        explicit_quiet=explicit_quiet,
        investigation_interrupted=investigation_interrupted,
        delivered_felt_chars=retained if retained is not None else delivered_block_chars(
            messages[-1], role="user", prefix=(working_set.owner_question or "") + "\n\n",
            block=expected_felt_block,
        ),
        finish_reason=finish_reason,
    )


def _body_synthesis(chat_fn, call, *, index, role, prefix, block):
    """Optional later passes have independent transport and terminal evidence."""
    if not block or os.environ.get("MAEZ_BODY_INTERVAL_COVERAGE") != "1":
        return chat_fn(**call), None
    from core.routing.llm_client import body_delivery

    # Selection can drop or trim a block. A later copy cannot restore the
    # provenance of an unoffered reading by adding an identical line.
    offered = delivered_block_chars(call["messages"][index], role=role, prefix=prefix, block=block)
    with body_delivery(index, role=role, prefix=prefix, block=block) as credit:
        response = chat_fn(**call)
        return response, min(offered, credit(response)) if credit else 0


def _measurement_chat(chat_fn, model, *, system, owner_text, measurements, num_predict):
    """Keep observations separate from the bounded evidence and the owner's words."""
    prefix = system + "\n\n[OWN PROGRAM MEASUREMENTS]\n"
    messages = [
        {"role": "system", "content": prefix + measurements if measurements else system},
        {"role": "user", "content": owner_text},
    ]
    call = dict(model=model, messages=messages, think=False,
                options={"temperature": 0.7, "num_predict": num_predict})
    response, retained = _body_synthesis(
        chat_fn, call, index=0, role="system", prefix=prefix, block=measurements,
    )
    reply = (getattr(getattr(response, "message", None), "content", None) or "").strip()
    kept = retained if retained is not None else delivered_block_chars(
        messages[0], role="system", prefix=prefix, block=measurements,
    )
    return reply, kept, getattr(response, "finish_reason", None)


def build_honest_empty_reply(
    *,
    query: str,
    source: str,
    surface: str,
    felt_measurements: str = "",
    chat_fn=None,
    model=None,
) -> HonestEmptyResult:
    """Answer an empty search from a one-fact focused working set."""
    if chat_fn is None:
        from core import llm_client as _llm_client
        from core.routing.brain_gateway import BrainPurpose, with_purpose

        def chat_fn(**kwargs):
            with with_purpose(BrainPurpose.OWNER_RECALL, producer="focused_cognition.honest_empty_reply"):
                return _llm_client.chat(**kwargs)
    if model is None:
        from core.model_config import PRIMARY_MODEL

        model = PRIMARY_MODEL

    query = query or ""
    source = source or "web"
    empty_fact = f'A {source} search for "{query}" returned no usable results.'
    item = EvidenceItem(
        local_label="E1",
        source_type="empty_result",
        text=empty_fact,
        durable_id=_content_hash(f"{source}\n{query}"),
    )
    working_set_chars = len(empty_fact)
    working_set = WorkingSet(
        items=[item],
        ordered_evidence_text=empty_fact,
        owner_question=query,
        working_set_chars=working_set_chars,
        working_set_tokens_est=working_set_chars // 4,
    )
    deterministic = (
        f"I searched {source} for that and found no usable results. "
        "I won't guess why or invent a fix. "
        "Want me to try a different source or rephrase the query?"
    )

    raw_reply, delivered, finish_reason = "", 0, None
    try:
        system = (
            f"{_voice_card(surface)}\n\n"
            f"{_HONEST_EMPTY_INSTRUCTION}\n\n"
            f"=== FACT ===\n{empty_fact}"
        )
        raw_reply, delivered, finish_reason = _measurement_chat(
            chat_fn, model, system=system, owner_text=query,
            measurements=felt_measurements, num_predict=256,
        )
    except Exception:
        raw_reply = ""

    forbidden_hit = bool(raw_reply) and _contains_forbidden_empty_vocab(raw_reply)
    if not raw_reply or forbidden_hit:
        reply = deterministic
        mode = "deterministic_fallback"
    else:
        reply = raw_reply
        mode = "focused"

    return HonestEmptyResult(
        reply=reply,
        mode=mode,
        forbidden_hit=forbidden_hit,
        working_set=working_set,
        result=FocusedResult(
            reply=reply,
            cited_ids=[],
            working_set_chars=working_set_chars,
            delivered_felt_chars=delivered if mode == "focused" else 0,
            finish_reason=finish_reason if mode == "focused" else None,
        ),
        verdict=GroundednessVerdict(
            verdict="empty_but_honest",
            citation_coverage=0.0,
            unmatched=[],
        ),
    )


def photo_focused_synth_enabled() -> bool:
    """Direction (b) gate. Default ON; set MAEZ_PHOTO_FOCUSED_SYNTH=0 to revert
    photo turns to the legacy megaprompt synthesis inside handle_message."""
    import os

    val = os.environ.get("MAEZ_PHOTO_FOCUSED_SYNTH", "1").strip().lower()
    return val not in ("0", "false", "no", "off")


def _photo_contradiction_sense_requested() -> bool:
    """Local pre-import gate; the organ itself stays unimported while flag-off."""
    val = (os.environ.get("MAEZ_PHOTO_CONTRADICTION_SENSE", "") or "").strip().lower()
    return val in {"1", "true", "yes", "on"}


def photo_freshness_web_search_enabled() -> bool:
    """Owner-gated web leg for photo-triggered freshness checks. Default off."""
    val = (os.environ.get("MAEZ_PHOTO_FRESHNESS_WEB_SEARCH", "") or "").strip().lower()
    return val in {"1", "true", "yes", "on"}


_PHOTO_FRESHNESS_RE = re.compile(
    r"\b("
    r"latest|current|today|now|new|released?|announced?|launch(?:ed)?|"
    r"benchmark|pricing|price|model|version"
    r")\b",
    re.IGNORECASE,
)
_PHOTO_KNOWN_ENTITY_RE = re.compile(
    r"\b("
    r"Anthropic|Claude|Mythos|Fable|OpenAI|GPT|Gemini|Google|Meta|Llama|"
    r"Qwen|Gemma|Mistral|Grok|xAI|Apple|Microsoft|Nvidia"
    r")\b",
    re.IGNORECASE,
)
_PHOTO_MODEL_PHRASE_RE = re.compile(
    r"\b(?:Claude\s+)?(?:Mythos|Fable|Opus|Sonnet|Haiku)\s*\d+(?:\.\d+)?\b",
    re.IGNORECASE,
)
_PHOTO_PERSON_FOCUSED_RE = re.compile(
    r"\b(?:latest\s+news\s+about|news\s+about|about|person\s+named|person\s+called)\s+"
    r"([A-Z][a-z]+(?:\s+[A-Z][a-z]+){1,3})\b",
)


def _dedupe_preserve_case(parts: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for part in parts:
        cleaned = re.sub(r"\s+", " ", (part or "").strip(" \t\r\n\"'.,;:"))
        if not cleaned:
            continue
        key = cleaned.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(cleaned)
    return out


def _photo_person_focused(haystack: str) -> bool:
    for match in _PHOTO_PERSON_FOCUSED_RE.finditer(haystack):
        phrase = match.group(1)
        phrase_with_tail = haystack[match.start(1) : min(len(haystack), match.end(1) + 12)]
        if _PHOTO_MODEL_PHRASE_RE.search(phrase_with_tail):
            continue
        if _PHOTO_KNOWN_ENTITY_RE.search(phrase):
            continue
        return True
    return False


def photo_freshness_search_query(*, caption: str, analysis_text: str) -> str | None:
    """Derive a compact web query when photo evidence implies a current-world claim."""
    caption = caption or ""
    analysis_text = analysis_text or ""
    haystack = f"{caption}\n{analysis_text}"
    if not _PHOTO_FRESHNESS_RE.search(haystack):
        return None
    if _photo_person_focused(haystack):
        return None
    if not (
        _PHOTO_KNOWN_ENTITY_RE.search(haystack)
        or _PHOTO_MODEL_PHRASE_RE.search(haystack)
    ):
        return None

    terms: list[str] = []
    if re.search(r"\banthropic\b", haystack, re.IGNORECASE):
        terms.append("Anthropic")
    for phrase in re.findall(r'"([^"]{3,90})"', haystack):
        if _PHOTO_KNOWN_ENTITY_RE.search(phrase) or _PHOTO_MODEL_PHRASE_RE.search(phrase):
            terms.append(phrase)
    for match in _PHOTO_MODEL_PHRASE_RE.finditer(haystack):
        terms.append(match.group(0))
    for word in ("latest", "released", "announced", "today"):
        if re.search(rf"\b{word}\b", haystack, re.IGNORECASE):
            terms.append(word)

    compact = " ".join(_dedupe_preserve_case(terms))
    return compact[:180] if compact else None


def synthesize_photo_turn(
    *,
    analysis_text: str,
    caption: str,
    surface: str,
    fresh_context: str | None = None,
    felt_measurements: str = "",
    temporal_packet: str = "",
    chat_fn=None,
    model=None,
) -> FocusedResult:
    """Answer an owner-sent photo from Maez's own local vision analysis, over a
    BOUNDED working set — never the full daemon megaprompt.

    The live witness (2026-06-07) proved vision works (success=True,
    analysis_chars=342) but the ~megaprompt's "Vision: Maez cannot see"
    broken-systems block overrode the present analysis. Here the only evidence is
    the photo analysis (E1); the prompt carries no screen-perception /
    broken-systems contradiction, so the brain answers from what it actually saw.
    """
    import time as _time

    if chat_fn is None:
        from core import llm_client as _llm_client
        from core.routing.brain_gateway import BrainPurpose, with_purpose

        def chat_fn(**kwargs):
            from core.cognition.cognitive_ancestry import (
                with_declared_artifacts as _declare,
            )

            # Declared, then PROVEN by frame-addressed containment, exactly
            # as focused_synthesize does for the same packet.
            with _declare(
                {"temporal_proprioception": temporal_packet}
                if temporal_packet else {}
            ), with_purpose(BrainPurpose.OWNER_REPLY, producer="focused_cognition.photo_synthesis"):
                return _llm_client.chat(**kwargs)
    if model is None:
        from core.model_config import PRIMARY_MODEL

        model = PRIMARY_MODEL

    analysis_text = (analysis_text or "").strip()
    caption = caption or ""
    fresh_context = (fresh_context or "").strip()
    item = EvidenceItem(
        local_label="E1",
        source_type="photo_vision",
        text=analysis_text,
        durable_id=_content_hash(analysis_text),
    )
    items = [item]
    if fresh_context:
        items.append(
            EvidenceItem(
                local_label="E2",
                source_type="web_context",
                text=fresh_context,
                durable_id=_content_hash(fresh_context),
            )
        )
    working_set_chars = len(analysis_text) + len(caption) + len(fresh_context)
    _working_set = WorkingSet(
        items=items,
        ordered_evidence_text=(
            analysis_text if not fresh_context else analysis_text + "\n\n" + fresh_context
        ),
        owner_question=caption,
        working_set_chars=working_set_chars,
        working_set_tokens_est=working_set_chars // 4,
    )

    # Deterministic fallback: the vision analysis verbatim, citing [E1] so the
    # reply, cited_ids, log, and downstream checks all agree. Grounded by
    # construction (it IS the evidence). receipt_reason marks it as forced.
    # Neutralize any [E#] already inside the analysis (e.g. image text like
    # "[E2] on a button") using the SAME regex that parses citations, so the
    # fallback's only citation is the prepended [E1] and cited_ids stays exactly
    # ["E1"] — it cannot be polluted by image text.
    _safe_analysis = _CITE_RE.sub(lambda m: f"(E{m.group(1)})", analysis_text)
    deterministic = (
        "Here's what I'm confident I saw [E1]: " + _safe_analysis
    ).strip()

    base_system = (
        f"{_voice_card(surface)}\n\n"
        f"{_PHOTO_VISION_INSTRUCTION}\n\n"
        f"=== WHAT MAEZ SAW IN THE PHOTO (cite [E1]) ===\n"
        f"{analysis_text}"
    )
    if fresh_context:
        from core.routing import web_containment as _wc  # local import: keep off the photo-path import (no cycle; defensive)
        if _wc.containment_enabled() and fresh_context:
            import hashlib
            _nonce = _wc.new_nonce()
            _digest = hashlib.sha256(fresh_context.encode("utf-8")).hexdigest()[:16]
            _wrapped = _wc.wrap_web_text(fresh_context, nonce=_nonce, source="web", digest=_digest)
            fresh_context = _wc.standing_instruction() + "\n\n" + _wrapped
            _wc.emit_receipt(_wc.containment_receipt(
                _wrapped, nonce=_nonce, path="photo", expected_segments=1, digest=_digest))
        base_system += (
            "\n\n=== FRESH WORLD CHECK (cite [E2] for current-world verification) ===\n"
            f"{fresh_context}\n\n"
            "Use E1 for what the image appears to show. Use E2 only for whether "
            "the current-world claim is externally verified. If E2 says no "
            "results, do not dismiss E1 from stale memory; say the image appears "
            "to show it but you could not verify it."
        )

    # SHARED TEMPORAL PROPRIOCEPTION. The turn's one packet, handed in by the
    # daemon unedited — the same text a text turn holds, including the raw
    # sent/received times of this photo. Every call below starts from it.
    if temporal_packet:
        base_system = f"{temporal_packet}\n\n{base_system}"

    def _run(system_text):
        try:
            return _measurement_chat(
                chat_fn, model, system=system_text, owner_text=caption,
                measurements=felt_measurements, num_predict=1024,
            )
        except Exception:
            return "", 0, None

    def _valid_photo_citation(text: str) -> bool:
        # Valid only if it cites the photo evidence and no labels outside the
        # bounded photo/freshness working set.
        allowed = {"E1", "E2"} if fresh_context else {"E1"}
        labels = {f"E{m.group(1)}" for m in _CITE_RE.finditer(text)}
        return "E1" in labels and labels <= allowed

    _t0 = _time.monotonic()
    _t1 = _time.monotonic()
    first_raw, delivered, finish_reason = _run(base_system)
    if first_raw and _valid_photo_citation(first_raw):
        reply, receipt_reason = first_raw, "cited_ok"
    elif first_raw:
        # Brain produced an ungrounded reply. One forced-citation retry.
        retry_raw, delivered, finish_reason = _run(
            base_system + "\n\n" + _PHOTO_VISION_RETRY_INSTRUCTION
        )
        if retry_raw and _valid_photo_citation(retry_raw):
            reply, receipt_reason = retry_raw, "retry_recovered"
        else:
            reply, receipt_reason = deterministic, "deterministic_fallback"
    else:
        # Brain returned nothing on the first call — no wasted retry.
        reply, receipt_reason = deterministic, "deterministic_fallback"
    _t2 = _time.monotonic()

    contradiction_receipt = None
    contradiction_claim_count = 0
    contradiction_count = 0
    contradiction_latency_ms = None
    contradiction_model_id = None
    contradiction_revision = None
    contradiction_sha256 = None
    contradiction_claim_limit_exceeded = False
    contradiction = None

    if (
        receipt_reason != "deterministic_fallback"
        and _photo_contradiction_sense_requested()
    ):
        try:
            from core.routing import photo_contradiction as _photo_contradiction

            verifier = _photo_contradiction.LocalNLIContradictionVerifier()
            contradiction = _photo_contradiction.check_photo_contradictions(
                premise=analysis_text,
                reply=reply,
                verifier=verifier,
            )
            if contradiction.reason == "trust_demoted" and contradiction.sense_note:
                revision_raw, revision_delivered, revision_finish = _run(
                    base_system
                    + "\n\n"
                    + contradiction.sense_note
                    + "\n\nRevise once. Keep every direct claim about the photo "
                    "grounded in [E1]. This is a sense, not a verdict; if on a "
                    "second look you still believe what you saw, say so plainly "
                    "and explain why."
                )
                if revision_raw and _valid_photo_citation(revision_raw):
                    revision_check = _photo_contradiction.check_photo_contradictions(
                        premise=analysis_text,
                        reply=revision_raw,
                        verifier=verifier,
                    )
                    reply = revision_raw
                    delivered, finish_reason = revision_delivered, revision_finish
                    contradiction = revision_check
                    if revision_check.reason == "clear":
                        contradiction = replace(revision_check, reason="revised_clear")
                else:
                    contradiction = replace(contradiction, reason="retry_failed")
            _t2 = _time.monotonic()
        except Exception as exc:
            logger.warning(
                "photo contradiction sense failed: %s", type(exc).__name__
            )

    if contradiction is not None:
        contradiction_receipt = contradiction.reason
        contradiction_claim_count = contradiction.claim_count
        contradiction_count = contradiction.contradiction_count
        contradiction_latency_ms = contradiction.latency_ms
        contradiction_model_id = contradiction.model_id
        contradiction_revision = contradiction.revision
        contradiction_sha256 = contradiction.sha256
        contradiction_claim_limit_exceeded = contradiction.claim_limit_exceeded

    cited_ids = cited_labels(reply)
    return FocusedResult(
        reply=reply,
        cited_ids=cited_ids,
        working_set_chars=working_set_chars,
        prompt_build_ms=int((_t1 - _t0) * 1000),
        chat_total_ms=int((_t2 - _t1) * 1000),
        reply_token_est=len(reply) // 4,
        receipt_reason=receipt_reason,
        delivered_felt_chars=delivered if receipt_reason != "deterministic_fallback" else 0,
        finish_reason=finish_reason if receipt_reason != "deterministic_fallback" else None,
        contradiction_receipt=contradiction_receipt,
        contradiction_claim_count=contradiction_claim_count,
        contradiction_count=contradiction_count,
        contradiction_latency_ms=contradiction_latency_ms,
        contradiction_model_id=contradiction_model_id,
        contradiction_revision=contradiction_revision,
        contradiction_sha256=contradiction_sha256,
        contradiction_claim_limit_exceeded=contradiction_claim_limit_exceeded,
    )


_REPLY_SENTENCE_RE = re.compile(r"[^.!?]+[.!?]?")


def _reply_sentences(reply: str) -> list[str]:
    """Deterministic sentence split; keeps inline [E#] markers with their sentence.

    v0 approximation: splits on . ! ? so a decimal ("3.5") or abbreviation ("Dr.")
    over-counts sentences. This can only DEFLATE reply_grounding (more ungrounded
    fragments), never inflate it — it never marks a fragment falsely grounded.
    """
    return [s.strip() for s in _REPLY_SENTENCE_RE.findall(reply or "") if s.strip()]


def _sentence_is_grounded(sentence: str, valid_labels: set[str]) -> bool:
    return any(label in valid_labels for label in cited_labels(sentence))


def check_groundedness(
    result: FocusedResult,
    working_set: WorkingSet,
) -> GroundednessVerdict:
    valid_labels = {item.local_label for item in working_set.items}
    cited = set(result.cited_ids)
    unmatched = sorted(cited - valid_labels)
    matched = cited & valid_labels
    coverage = len(matched) / len(valid_labels) if valid_labels else 0.0

    sentences = _reply_sentences(result.reply)
    total_sentences = len(sentences)
    grounded_sentences = sum(
        1 for s in sentences if _sentence_is_grounded(s, valid_labels)
    )
    reply_grounding = grounded_sentences / total_sentences if total_sentences else 0.0

    from core.cognition.evidence_standing import RES_INDEPENDENT_BY_CLASS
    by_label = {item.local_label: item for item in working_set.items}
    # Conservative for grounding: a sentence whose every citation is a
    # stamped, not-proven-independent item is LABELLED independence not
    # established — never asserted to share a root.
    not_established = 0
    for sentence in sentences:
        labels = [l for l in cited_labels(sentence) if l in by_label]
        if labels and all(
            by_label[l].authorship is not None
            and by_label[l].ancestry_resolution != RES_INDEPENDENT_BY_CLASS
            for l in labels
        ):
            not_established += 1
    independent_roots = {
        l for l in matched if by_label[l].ancestry_resolution == RES_INDEPENDENT_BY_CLASS
    }

    if not cited:
        verdict = "no_citations"
    elif unmatched:
        verdict = "unmatched_citation"
    else:
        verdict = "grounded"

    return GroundednessVerdict(
        verdict=verdict,
        citation_coverage=coverage,
        unmatched=unmatched,
        reply_grounding=reply_grounding,
        grounded_sentences=grounded_sentences,
        total_sentences=total_sentences,
        independence_not_established_sentences=not_established,
        independent_roots_cited=len(independent_roots),
    )


class FocusedCognitionStore:
    def __init__(self, *, db_path: str | Path | None = None) -> None:
        self.db_path = Path(db_path) if db_path is not None else _default_db_path()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._connect() as conn:
            with conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS focused_cognition_runs (
                        id TEXT PRIMARY KEY,
                        created_at REAL NOT NULL,
                        surface TEXT NOT NULL,
                        chat_id_hash TEXT,
                        evidence_map_json TEXT NOT NULL,
                        source_types_json TEXT NOT NULL,
                        working_set_chars INTEGER NOT NULL,
                        working_set_tokens_est INTEGER NOT NULL,
                        legacy_prompt_chars INTEGER,
                        legacy_prompt_tokens_est INTEGER,
                        citation_ids_emitted_json TEXT NOT NULL,
                        citation_coverage REAL NOT NULL,
                        unmatched_citations_json TEXT NOT NULL,
                        groundedness_verdict TEXT NOT NULL,
                        fallback_reason TEXT,
                        routing_observation_id TEXT
                    )
                    """
                )
                _existing_cols = {
                    _row[1]
                    for _row in conn.execute(
                        "PRAGMA table_info(focused_cognition_runs)"
                    )
                }
                for _col, _coltype in (
                    ("reply_grounding", "REAL"),
                    ("grounded_sentences", "INTEGER"),
                    ("total_sentences", "INTEGER"),
                ):
                    if _col not in _existing_cols:
                        conn.execute(
                            f"ALTER TABLE focused_cognition_runs ADD COLUMN {_col} {_coltype}"
                        )

    def record(
        self,
        *,
        surface: str,
        chat_id: str | None,
        working_set: WorkingSet | None,
        result: FocusedResult | None,
        verdict: GroundednessVerdict | None,
        legacy_prompt_chars: int | None,
        fallback_reason: str | None,
        routing_observation_id: str | None,
    ) -> str:
        row_id = uuid.uuid4().hex
        items = list(working_set.items) if working_set is not None else []
        evidence_map = [
            {
                "local_label": item.local_label,
                "source_type": item.source_type,
                "durable_id": item.durable_id,
            }
            for item in items
        ]
        source_types = sorted({item.source_type for item in items})
        citation_ids = result.cited_ids if result is not None else []
        unmatched = verdict.unmatched if verdict is not None else []
        coverage = verdict.citation_coverage if verdict is not None else 0.0
        groundedness = verdict.verdict if verdict is not None else "not_applicable"
        working_set_chars = working_set.working_set_chars if working_set is not None else 0
        working_set_tokens = working_set.working_set_tokens_est if working_set is not None else 0
        legacy_tokens = legacy_prompt_chars // 4 if legacy_prompt_chars else None
        row = {
            "id": row_id,
            "created_at": time.time(),
            "surface": surface,
            "chat_id_hash": _sha256(chat_id) if chat_id else None,
            "evidence_map_json": json.dumps(evidence_map, sort_keys=True),
            "source_types_json": json.dumps(source_types, sort_keys=True),
            "working_set_chars": int(working_set_chars),
            "working_set_tokens_est": int(working_set_tokens),
            "legacy_prompt_chars": legacy_prompt_chars,
            "legacy_prompt_tokens_est": legacy_tokens,
            "citation_ids_emitted_json": json.dumps(citation_ids, sort_keys=True),
            "citation_coverage": float(coverage),
            "unmatched_citations_json": json.dumps(unmatched, sort_keys=True),
            "groundedness_verdict": groundedness,
            "reply_grounding": (
                float(verdict.reply_grounding) if verdict is not None else None
            ),
            "grounded_sentences": (
                int(verdict.grounded_sentences) if verdict is not None else None
            ),
            "total_sentences": (
                int(verdict.total_sentences) if verdict is not None else None
            ),
            "fallback_reason": fallback_reason,
            "routing_observation_id": routing_observation_id,
        }
        columns = tuple(row.keys())
        placeholders = ", ".join("?" for _ in columns)
        with self._connect() as conn:
            with conn:
                conn.execute(
                    f"INSERT INTO focused_cognition_runs ({', '.join(columns)}) "
                    f"VALUES ({placeholders})",
                    tuple(row[column] for column in columns),
                )
        return row_id

    def get(self, row_id: str) -> sqlite3.Row:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM focused_cognition_runs WHERE id = ?",
                (row_id,),
            ).fetchone()
        if row is None:
            raise KeyError(row_id)
        return row


def _default_store() -> FocusedCognitionStore:
    return FocusedCognitionStore()


def record_focused_cognition_run(**kwargs) -> str:
    return _default_store().record(**kwargs)
