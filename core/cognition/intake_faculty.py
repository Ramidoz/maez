"""Intake Understanding Faculty v0 — schema and instrument interfaces.

The faculty is an instrument: it proposes a read of owner-turn meaning. It
never grants permission and never executes an action.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
import json
import socket
import time
from typing import Any, Literal
import urllib.error
import urllib.request

from core.infra.env_flags import strict_env_flag
from core.model_config import JUDGE_BASE_URL

# 2026-06-11 hearing fix: the dedicated judge (llama-b9124) ignores
# chat_template_kwargs, so Qwen3.5 burns the whole budget in
# reasoning_content and returns content="". Witnessed live: 160 tok →
# empty @10.7s; 512 tok → still thinking @30.7s. The working recipe is a
# raw /completion call with the think block PRE-CLOSED (probe: valid JSON
# @8.05s). 224 tokens gives the ~90-token read headroom against rationale
# truncation (the 160-token probe cut mid-string).
_MAX_TOKENS = 224

TURN_KINDS = frozenset({
    "commitment_response",
    "boundary",
    "continuity_reference",
    "recall_request",
    "search_request",
    "topic_shift",
    "ordinary",
    "ambiguous",
})
STANCES = frozenset({"yes", "no", "ambiguous", "n_a"})
BOUNDARY_SIGNALS = frozenset({"none", "soft", "hard"})
NEEDS = frozenset({"search", "recall", "none"})
REFERENT_KINDS = frozenset({"pending_offer", "earlier_topic", "none"})
STATUSES = frozenset({"ok", "judge_busy", "timeout", "parse_error", "backend_error"})


def _bucket(confidence: Any) -> str:
    try:
        value = float(confidence)
    except (TypeError, ValueError, OverflowError):
        return "unknown"
    if value >= 0.75:
        return "high"
    if value >= 0.45:
        return "medium"
    if value >= 0.0:
        return "low"
    return "unknown"


def correction_enabled() -> bool:
    return strict_env_flag("MAEZ_CORRECTION_SPAN_SHADOW")


@dataclass(frozen=True)
class CorrectionProposal:
    """Half-open character offsets in the unchanged ingress message."""

    raw_turn_id: str
    surface: str
    chat_id: str
    span_start: int
    span_end: int
    prior_exchange_id: str | None = None
    relation: Literal["reject", "qualify", "replace"] = "qualify"


@dataclass(frozen=True)
class IntakeRead:
    turn_kind: str
    stance: str
    boundary_signal: str
    needs: str
    referent_kind: str
    confidence: float | None
    rationale: str = ""
    status: str = "ok"
    correction: CorrectionProposal | None = None

    @property
    def confidence_bucket(self) -> str:
        return _bucket(self.confidence)

    @classmethod
    def ambiguous(cls, *, status: str = "parse_error") -> "IntakeRead":
        safe_status = status if status in STATUSES else "parse_error"
        return cls(
            turn_kind="ambiguous",
            stance="ambiguous",
            boundary_signal="none",
            needs="none",
            referent_kind="none",
            confidence=None,
            rationale="",
            status=safe_status,
        )

    @classmethod
    def from_model(cls, data: Any) -> "IntakeRead":
        if not isinstance(data, dict):
            return cls.ambiguous(status="parse_error")

        turn_kind = data.get("turn_kind")
        stance = data.get("stance")
        boundary_signal = data.get("boundary_signal")
        needs = data.get("needs")
        referent_kind = data.get("referent_kind")
        if (
            turn_kind not in TURN_KINDS
            or stance not in STANCES
            or boundary_signal not in BOUNDARY_SIGNALS
            or needs not in NEEDS
            or referent_kind not in REFERENT_KINDS
        ):
            return cls.ambiguous(status="parse_error")
        try:
            confidence = float(data.get("confidence"))
        except (TypeError, ValueError, OverflowError):
            confidence = None
        if confidence is not None:
            confidence = max(0.0, min(1.0, confidence))
        rationale = str(data.get("rationale") or "")[:240]
        return cls(
            turn_kind=turn_kind,
            stance=stance,
            boundary_signal=boundary_signal,
            needs=needs,
            referent_kind=referent_kind,
            confidence=confidence,
            rationale=rationale,
            status="ok",
        )

    def to_telemetry(self, *, debug: bool = False) -> dict[str, Any]:
        rec = {
            "turn_kind": self.turn_kind,
            "stance": self.stance,
            "boundary_signal": self.boundary_signal,
            "needs": self.needs,
            "referent_kind": self.referent_kind,
            "confidence_bucket": self.confidence_bucket,
            "status": self.status,
        }
        if debug and not correction_enabled() and self.correction is None and self.rationale:
            rec["rationale"] = self.rationale
        return rec


class FakeIntakeBackend:
    """Tests only. Scripted reads; never touches the real judge service."""

    def __init__(self, scripted=None, *, default: IntakeRead | None = None, busy=False, raises=None, sleep_s=0.0):
        self._scripted = dict(scripted or {})
        self._default = default or IntakeRead(
            turn_kind="ordinary",
            stance="n_a",
            boundary_signal="none",
            needs="none",
            referent_kind="none",
            confidence=0.8,
            rationale="ordinary turn",
        )
        self._busy = busy
        self._raises = raises
        self._sleep_s = sleep_s
        self.calls: list[tuple[str, dict]] = []

    def read(self, message: str, context: dict, timeout_s: float) -> tuple[IntakeRead, float]:
        started = time.monotonic()
        self.calls.append((message, context))
        if self._raises is not None:
            raise self._raises
        if self._sleep_s:
            time.sleep(self._sleep_s)
        if self._busy:
            return IntakeRead.ambiguous(status="judge_busy"), time.monotonic() - started
        return self._scripted.get(message, self._default), time.monotonic() - started


def _json_candidates(text: str):
    """Yield progressively repaired JSON candidates from model output.

    Survives prose wrapping (text around the object) and trailing
    truncation (n_predict cutting mid-string in the rationale — witnessed
    on the 160-token probe). Repairs only ever CLOSE the object; they
    cannot invent fields, and a failed repair falls through to the honest
    parse_error read.
    """
    s = text or ""
    start = s.find("{")
    if start < 0:
        return
    end = s.rfind("}")
    if end > start:
        yield s[start : end + 1]
    tail = s[start:].rstrip()
    for suffix in ('"}', "}", '"}}'):
        yield tail + suffix


def _unique_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate JSON member")
    return obj


def _reject_constant(_value):
    raise ValueError("non-JSON numeric constant")


def _proposal(data, message: str, context: dict) -> CorrectionProposal | None:
    if not isinstance(data, dict):
        return None
    kind = data.get("kind")
    quote = data.get("quote")
    if kind not in ("reject", "qualify", "replace"):
        return None
    if not isinstance(quote, str) or not quote.strip():
        return None
    event = context.get("event_identity")
    surface = context.get("surface")
    chat = context.get("chat_id")
    if not all(isinstance(s, str) and s.strip() for s in (event, surface, chat)):
        return None
    pos = message.find(quote)
    if pos == -1 or message.rfind(quote) != pos:
        return None
    end = pos + len(quote)
    idx = data.get("prior_exchange_index")
    exchanges = context.get("exchanges", ())
    prior = None
    if idx is not None:
        if type(idx) is not int or not 0 <= idx < len(exchanges):
            return None
        prior = exchanges[idx].exchange_id
    return CorrectionProposal(event, surface, chat, pos, end, prior, kind)


def parse_json_read(text: str, *, message: str = "", context: dict | None = None) -> IntakeRead:
    # Only a whole, unambiguous JSON document can supply a correction. The
    # legacy repair path below can still recover an ordinary classification.
    if correction_enabled() and context is not None:
        try:
            data = json.loads(
                text, object_pairs_hook=_unique_object, parse_constant=_reject_constant
            )
        except ValueError:
            pass
        else:
            read = IntakeRead.from_model(data)
            if read.status == "ok":
                return replace(read, correction=_proposal(data.get("correction"), message, context))
            return read
    for candidate in _json_candidates(text):
        try:
            data = json.loads(candidate)
        except Exception:
            continue
        read = IntakeRead.from_model(data)
        if read.status == "ok":
            return read
    return IntakeRead.ambiguous(status="parse_error")


def _render(safe: dict) -> str:
    return json.dumps(safe, ensure_ascii=False, sort_keys=True)


def budget_context(context: dict) -> tuple[dict, tuple]:
    """Keep a chronological suffix of complete turns. Indices are local to that suffix."""
    turns = context.get("turns") or []
    safe = {
        "turns": [],
        "pending_offer": context.get("pending_offer"),
        "surface": context.get("surface"),
    }
    if len(_render(safe)) > 6000:
        safe["pending_offer"] = None
    indexed = correction_enabled()
    for start in range(len(turns) - 1, -1, -1):
        candidate = turns[start:]
        if indexed:
            candidate = [
                {"index": i, "content": t} if isinstance(t, str) else dict(t, index=i)
                for i, t in enumerate(candidate)
            ]
        if len(_render(dict(safe, turns=candidate))) > 6000:
            if safe["turns"]:
                break
            # A large offer must not evict even the newest exchange.
            safe["pending_offer"] = None
            if len(_render(dict(safe, turns=candidate))) > 6000:
                break
        safe["turns"] = candidate
    exchanges = context.get("exchanges", ())
    if len(exchanges) != len(turns):
        return safe, ()
    start = len(turns) - len(safe["turns"])
    return safe, exchanges[start:]


def _context_for_prompt(context: dict) -> str:
    safe, _ = budget_context(context)
    return _render(safe)


def build_prompt(message: str, context: dict) -> str:
    return _format_prompt(message, _context_for_prompt(context or {}))


def _format_prompt(message: str, context_json: str) -> str:
    correction = (
        ' Optional key correction is an object with kind "null" (no correction), '
        '"uncertain" (abstain), "reject", "qualify", or "replace". For a correction '
        "include quote, a unique verbatim substring of OWNER_MESSAGE. Optionally include "
        "prior_exchange_index, the integer index of the corrected turn in CONTEXT_JSON.turns "
        "(0 to k-1 for k turns). Never supply an ID."
        if correction_enabled()
        else ""
    )
    return (
        "You are Maez's intake-understanding faculty. You do not answer the owner. "
        "You never execute actions. You emit a proposal/read of what the owner turn means. "
        "The deterministic substrate decides permissions later. Output only JSON with keys: "
        "turn_kind, stance, boundary_signal, needs, referent_kind, confidence, rationale. "
        "Allowed turn_kind values: commitment_response, boundary, continuity_reference, "
        "recall_request, search_request, topic_shift, ordinary, ambiguous. "
        "Use commitment_response ONLY when responding to a non-null pending_offer or an "
        "explicit unanswered offer in recent turns; otherwise classify ordinary conversation "
        "as ordinary (or the best other turn_kind). Do not create "
        "a refusal category: a no to an offer is commitment_response with stance=no; Maez's "
        "capacity to refuse is a separate sacred axis. Allowed stance: yes, no, ambiguous, n_a. "
        "Allowed boundary_signal: none, soft, hard. Allowed needs: search, recall, none. "
        "Allowed referent_kind: pending_offer, earlier_topic, none. "
        f"Keep rationale under 15 words.{correction}\n\n"
        f"OWNER_MESSAGE:\n{message or ''}\n\n"
        f"CONTEXT_JSON:\n{context_json}\n"
    )


_SYSTEM_LINE = "You are a strict JSON classifier. Output only valid JSON."


def render_chatml(system: str, user: str) -> str:
    """ChatML with the assistant think block PRE-CLOSED.

    Qwen-template quirk adapter: the dedicated judge server build ignores
    chat_template_kwargs/enable_thinking, so we render the template by hand
    and hand the model an already-closed <think> block — it cannot spend the
    budget thinking. Model-specific by design; quirks live in this adapter,
    the IntakeRead contract stays model-agnostic.
    """
    return (
        f"<|im_start|>system\n{system}<|im_end|>\n"
        f"<|im_start|>user\n{user}<|im_end|>\n"
        f"<|im_start|>assistant\n<think>\n\n</think>\n\n"
    )


def _call_judge(prompt: str, *, timeout_s: float = 8.0) -> str:
    payload = {
        "prompt": render_chatml(_SYSTEM_LINE, prompt),
        "n_predict": _MAX_TOKENS,
        "temperature": 0.0,
        "stop": ["<|im_end|>"],
    }
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        f"{JUDGE_BASE_URL.rstrip('/')}/completion",
        data=body,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        data = json.loads(resp.read())
    return data.get("content") or ""


class HttpIntakeBackend:
    """Local 4B judge-backed intake faculty.

    Transport and parse failures become an ambiguous read. The shadow worker
    decides when to call this; the live path must never call it directly.
    """

    def read(self, message: str, context: dict, timeout_s: float) -> tuple[IntakeRead, float]:
        started = time.monotonic()
        try:
            safe, visible = budget_context(context or {})
            raw = _call_judge(_format_prompt(message, _render(safe)), timeout_s=timeout_s)
            read = parse_json_read(
                raw, message=message, context=dict(context or {}, exchanges=visible)
            )
        except (TimeoutError, socket.timeout):
            read = IntakeRead.ambiguous(status="timeout")
        except urllib.error.URLError as exc:
            if isinstance(getattr(exc, "reason", None), (TimeoutError, socket.timeout)):
                read = IntakeRead.ambiguous(status="timeout")
            else:
                read = IntakeRead.ambiguous(status="backend_error")
        except Exception:
            read = IntakeRead.ambiguous(status="backend_error")
        return read, time.monotonic() - started
