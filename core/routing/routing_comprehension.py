from __future__ import annotations

import hashlib
import json
import logging
import math
import os
from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Protocol

from ..dispatcher.spec import (
    CompositionHint,
    CompositionSpec,
    ExternalSource,
    ProvenanceFraming,
    SourceAvailability,
    SubstrateSource,
)

log = logging.getLogger(__name__)

truthy_flags = frozenset({"1", "true", "yes", "on"})
turn_char_cap = 900
dialogue_turn_cap = 4
dialogue_char_cap = 600
query_char_cap = 300
reason_char_cap = 80
prompt_char_cap = 6000
source_list_cap = 5
receipt_context_char_cap = 900
receipt_kind_char_cap = 60
receipt_source_char_cap = 50
receipt_diagnostic_char_cap = 80
diagnostic_value_cap = 80
sha256_hex_len = 64
veto_confidence_floor = 0.90


Decision = StrEnum(
    "Decision",
    {
        "EXTERNAL_INFO_" + "REQUESTED": "external_info_requested",
        "PERSONAL_OR_" + "RELATIONAL": "personal_or_relational",
        "THREAD_FOLLOWUP_ANSWERABLE": "thread_followup_answerable",
        "AMBIGUOUS": "ambiguous",
    },
)

external_decision = Decision("external_info_requested")
personal_decision = Decision("personal_or_relational")
followup_decision = Decision("thread_followup_answerable")
ambiguous_decision = Decision("ambiguous")
veto_decisions = frozenset({personal_decision, followup_decision})


@dataclass(frozen=True)
class SearchTrigger:
    source: str
    reason: str


@dataclass(frozen=True)
class PriorToolReceipt:
    kind: str
    query: str | None = None
    sources: tuple[str, ...] = ()
    diagnostic_id: str | None = None


@dataclass(frozen=True)
class JudgeContext:
    current_turn: str
    dialogue_tail: tuple[str, ...] = ()
    trigger: SearchTrigger | None = None
    prior_receipt: PriorToolReceipt | None = None


@dataclass(frozen=True)
class JudgeDiagnostics:
    output_chars: int = 0
    finish_reason: str = ""
    backend: str = "unknown"
    thinking_suppressed: bool = False
    raw_sha256: str = ""


@dataclass(frozen=True)
class JudgeDecision:
    decision: Decision
    confidence: float
    reason_code: str
    diagnostics: JudgeDiagnostics = field(default_factory=JudgeDiagnostics)

    @property
    def vetoes_web_search(self) -> bool:
        return self.decision in veto_decisions and self.confidence >= veto_confidence_floor


class EligibilityJudge(Protocol):
    def decide(self, context: JudgeContext) -> JudgeDecision: ...


def shadow_enabled() -> bool:
    return _flag_on("MAEZ_ROUTING_COMPREHENSION_SHADOW")


def enabled() -> bool:
    return _flag_on("MAEZ_ROUTING_COMPREHENSION_ENABLED")


def any_enabled() -> bool:
    return shadow_enabled() or enabled()


def parse_judge_response(
    raw: str,
    *,
    diagnostics: JudgeDiagnostics | None = None,
) -> JudgeDecision:
    diag = diagnostics or JudgeDiagnostics(
        output_chars=len(str(raw or "")),
        raw_sha256=_sha256_text(raw),
    )
    try:
        text = _strip_json_fence(str(raw or "").strip())
        text = _extract_json_object(text)
        payload = json.loads(text)
        decision = Decision(str(payload.get("decision") or ambiguous_decision.value))
        confidence = _clamp_confidence(float(payload.get("confidence", 0.0)))
        reason_code = _compact_reason(payload.get("reason_code") or "model_decision")
        return JudgeDecision(
            decision=decision,
            confidence=confidence,
            reason_code=reason_code,
            diagnostics=diag,
        )
    except Exception:
        return JudgeDecision(
            decision=ambiguous_decision,
            confidence=0.0,
            reason_code="parse_error",
            diagnostics=diag,
        )


def render_judge_prompt(context: JudgeContext) -> str:
    trigger = context.trigger or SearchTrigger(source="WEB_SEARCH", reason="unknown")
    tail = tuple(context.dialogue_tail or ())[-dialogue_turn_cap:]
    tail_lines = "\n".join(
        f"- {_clip(str(item), dialogue_char_cap)}"
        for item in tail
        if str(item).strip()
    )
    prompt = (
        "You are a routing comprehension judge. Decide if the owner truly asks "
        "Maez to seek new outside information.\n\n"
        "Return ONLY JSON with keys: decision, confidence, reason_code.\n"
        "Allowed values:\n"
        "- external_info_requested: owner asks for new outside information.\n"
        "- personal_or_relational: owner shares or relates without asking lookup.\n"
        "- thread_followup_answerable: owner asks about nearby thread or tool use.\n"
        "- ambiguous: uncertain, allow lookup.\n\n"
        "High precision: when uncertain choose ambiguous. Judge the whole turn "
        "plus nearby thread, not isolated words.\n\n"
        f"PROPOSED_TOOL: {trigger.source}\n"
        f"PROPOSED_TRIGGER: {_clip(trigger.reason, 180)}\n\n"
        f"PRIOR_TOOL_CONTEXT: {_tool_context_line(context.prior_receipt)}\n\n"
        f"RECENT_DIALOGUE:\n{tail_lines or 'none'}\n\n"
        f"CURRENT_OWNER_TURN:\n{_clip(context.current_turn, turn_char_cap)}"
    )
    return prompt[:prompt_char_cap]


class LlmEligibilityJudge:
    def decide(self, context: JudgeContext) -> JudgeDecision:
        try:
            from ..llm_client import chat_direct
            from ..model_config import PRIMARY_MODEL

            response = chat_direct(
                model=PRIMARY_MODEL,
                messages=[
                    {"role": "system", "content": "Return strict JSON only."},
                    {"role": "user", "content": render_judge_prompt(context)},
                ],
                think=False,
                options={
                    "temperature": 0.0,
                    "num_predict": 320,
                    "chat_template_kwargs": {"enable_thinking": False},
                },
                purpose="routing_comprehension",
            )
            message = getattr(response, "message", None)
            raw = getattr(message, "content", "") or ""
            return parse_judge_response(
                raw,
                diagnostics=_diagnostics_from_response(raw, response),
            )
        except Exception as exc:
            log.debug("routing comprehension judge unavailable: %s", exc)
            return JudgeDecision(
                decision=ambiguous_decision,
                confidence=0.0,
                reason_code="judge_unavailable",
                diagnostics=JudgeDiagnostics(
                    finish_reason="backend_error",
                    backend="unavailable",
                    thinking_suppressed=False,
                ),
            )


def default_judge() -> EligibilityJudge:
    return LlmEligibilityJudge()


def apply_web_search_veto(
    spec: CompositionSpec,
    decision: JudgeDecision,
    *,
    fallback_substrates: Sequence[SubstrateSource] = (),
    fallback_availability: dict | None = None,
) -> CompositionSpec:
    if not decision.vetoes_web_search:
        return spec
    return without_web_search(
        spec,
        fallback_substrates=fallback_substrates,
        fallback_availability=fallback_availability,
    )


def without_web_search(
    spec: CompositionSpec,
    *,
    fallback_substrates: Sequence[SubstrateSource] = (),
    fallback_availability: dict | None = None,
) -> CompositionSpec:
    """Keep local recall and independent sources when deferring search to the planner."""
    if ExternalSource.WEB_SEARCH not in list(spec.external_sources or []):
        return spec

    substrate_sources = list(spec.substrate_sources or [])
    external_sources = [
        source
        for source in list(spec.external_sources or [])
        if source != ExternalSource.WEB_SEARCH
    ]
    if external_sources:
        return _copy_spec(
            spec,
            substrate_sources=substrate_sources,
            external_sources=external_sources,
            hint=spec.composition_hint,
            framing=spec.provenance_framing,
        )
    merged_availability = dict(spec.source_availability or {})
    if not substrate_sources and fallback_substrates:
        avail_lookup = (
            fallback_availability
            if fallback_availability is not None
            else merged_availability
        )
        for source in fallback_substrates:
            status = avail_lookup.get(source)
            if status in {
                SourceAvailability.EXECUTABLE_PRESENT,
                SourceAvailability.EXECUTABLE_UNKNOWN,
            }:
                substrate_sources.append(source)
                merged_availability[source] = status
    return _copy_spec(
        spec,
        substrate_sources=substrate_sources,
        external_sources=[],
        hint=CompositionHint.SUBSTRATE_ONLY,
        framing=ProvenanceFraming.SUBSTRATE_ONLY_NO_FRESH_VALIDATION,
        source_availability=merged_availability,
    )


def shadow_receipt(
    *,
    surface: str,
    chat_id: str | None,
    decision: JudgeDecision,
    trigger: SearchTrigger,
    enabled: bool,
    veto_applied: bool,
) -> str:
    del chat_id
    diag = decision.diagnostics
    return (
        "routing_comprehension "
        f"surface={surface} "
        f"decision={decision.decision.value} "
        f"confidence={decision.confidence:.3f} "
        f"reason={decision.reason_code} "
        f"trigger={_compact_reason(trigger.reason)} "
        f"enabled={bool(enabled)} "
        f"veto_applied={bool(veto_applied)} "
        f"output_chars={max(0, int(diag.output_chars))} "
        f"finish_reason={_compact_diagnostic(diag.finish_reason)} "
        f"backend={_compact_diagnostic(diag.backend)} "
        f"thinking_suppressed={bool(diag.thinking_suppressed)} "
        f"raw_sha256={_clip(diag.raw_sha256, sha256_hex_len)}"
    )


def receipt_context_text(receipt: PriorToolReceipt | None) -> str:
    if receipt is None:
        return (
            "=== PRIOR TOOL CONTEXT ===\n"
            "No retained web receipt is available for this chat. "
            "Say that plainly; do not invent a search."
        )
    kind = _clip(receipt.kind, receipt_kind_char_cap) or "unknown"
    query = _clip(receipt.query or "", query_char_cap) or "unknown query"
    diagnostic_id = (
        _clip(receipt.diagnostic_id or "", receipt_diagnostic_char_cap) or "unknown"
    )
    sources = "\n".join(
        f"- {_clip(str(url), receipt_source_char_cap)}"
        for url in receipt.sources[:source_list_cap]
        if str(url).strip()
    )
    if not sources:
        sources = "- none retained"
    text = (
        "=== PRIOR TOOL CONTEXT ===\n"
        f"Prior tool: {kind}\n"
        f"Prior query: {query}\n"
        f"Diagnostic id: {diagnostic_id}\n"
        f"Sources retained:\n{sources}\n"
        "Use this retained proof if the owner asks what was checked. "
        "Do not search again."
    )
    return _clip(text, receipt_context_char_cap)


def _tool_context_line(receipt: PriorToolReceipt | None) -> str:
    if receipt is None:
        return "none"
    return (
        f"kind={_clip(receipt.kind, 60)}; "
        f"query={_clip(receipt.query or '', query_char_cap)}; "
        f"sources={len(receipt.sources)}; "
        f"diagnostic_id={_clip(receipt.diagnostic_id or '', 80)}"
    )


def _copy_spec(
    spec: CompositionSpec,
    *,
    substrate_sources: list,
    external_sources: list,
    hint: CompositionHint,
    framing: ProvenanceFraming,
    source_availability: dict | None = None,
) -> CompositionSpec:
    return CompositionSpec(
        substrate_sources=substrate_sources,
        external_sources=external_sources,
        composition_hint=hint,
        provenance_framing=framing,
        inventory_witness=spec.inventory_witness,
        source_availability=(
            dict(source_availability)
            if source_availability is not None
            else dict(spec.source_availability or {})
        ),
        availability_limitations=list(spec.availability_limitations or []),
        freshness_window=spec.freshness_window,
        trust_scope_union=spec.trust_scope_union,
    )


def _flag_on(name: str) -> bool:
    return (os.environ.get(name) or "").strip().lower() in truthy_flags


def _strip_json_fence(text: str) -> str:
    if not text.startswith("```"):
        return text
    lines = text.splitlines()
    if lines and lines[0].startswith("```"):
        lines = lines[1:]
    if lines and lines[-1].startswith("```"):
        lines = lines[:-1]
    return "\n".join(lines).strip()


def _extract_json_object(text: str) -> str:
    if not text:
        return text
    start = text.find("{")
    if start < 0:
        return text

    depth = 0
    in_string = False
    escaped = False
    for index in range(start, len(text)):
        char = text[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue

        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return text[start : index + 1].strip()

    return text[start:].strip()


def _clamp_confidence(value: float) -> float:
    if not math.isfinite(value):
        return 0.0
    return max(0.0, min(1.0, value))


def _clip(value: str, cap: int) -> str:
    text = str(value or "").strip()
    if cap <= 0:
        return ""
    if len(text) <= cap:
        return text
    if cap <= 3:
        return "." * cap
    return text[: cap - 3].rstrip() + "..."


def _compact_reason(value: str) -> str:
    allowed = {"_", "-", "."}
    compact = "".join(
        char if char.isalnum() or char in allowed else "_"
        for char in str(value or "")
    )
    return (compact.strip("_") or "unspecified")[:reason_char_cap]


def _compact_diagnostic(value: str) -> str:
    return _compact_reason(value)[:diagnostic_value_cap]


def _sha256_text(text: str) -> str:
    return hashlib.sha256(str(text or "").encode("utf-8")).hexdigest()


def _diagnostics_from_response(raw: str, response) -> JudgeDiagnostics:
    return JudgeDiagnostics(
        output_chars=len(str(raw or "")),
        finish_reason=_compact_diagnostic(
            str(getattr(response, "finish_reason", "") or "")
        ),
        backend=_compact_diagnostic(str(getattr(response, "backend", "") or "unknown")),
        thinking_suppressed=bool(getattr(response, "thinking_suppressed", False)),
        raw_sha256=_sha256_text(raw),
    )
