# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Mechanical prompt-budget boundary for owner-reply composition.

WHY (live failure, 2026-08-30 13:27:46, trace 8c3da0ac6686c54dc567da7e)

The owner asked "How's your day going?". The legacy composite reached
llama-server at 45,208 tokens against a 40,960-token slot:

    E srv send_error: task id = 40249, error: request (45208 tokens)
      exceeds the available context size (40960 tokens), try increasing it

HTTP 400. The brain and the server stayed healthy — nothing crashed, the
slot was released cleanly, and the next request 90s later ran at 1,561
tok/s. The prompt was simply composed without anyone checking whether it
fit, and the owner received "I hit a local brain error while answering."

WHAT THIS DOES

Establishes, BEFORE submission:

    prompt_tokens + reserved_output + safety_margin <= context_limit

and nothing else. It does not shrink, trim, summarise or reorder
anything. When the composite does not fit it reports that, and the
caller switches to the bounded path that already exists for exactly this
purpose — `focused_cognition`, whose own contract is "assemble a small
bounded working set so the brain can answer from evidence instead of the
full daemon megaprompt."

That switch is a CAPACITY decision. It reads no intent signal, and in
particular never consults the falsified semantic action classifier.

MEASUREMENT

Token counts come from llama.cpp's own `/tokenize` endpoint, so they use
the model's real tokenizer rather than a chars/4 guess. Per-message chat
template overhead is added on top, and the estimate is deliberately
biased high: undercounting would let an oversized request through, which
is the failure this module exists to prevent. If the endpoint is
unavailable the fallback is conservative for the same reason.

The server context limit is READ ONLY. Owner prompts, including body
observations, must fit the existing slot. Nothing here changes n_ctx or MTP.
"""
from __future__ import annotations

import json
import logging
import os
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Sequence

logger = logging.getLogger(__name__)

# Reserved room for the model's own answer. The owner-reply synthesis
# call asks for num_predict=4096; the budget must leave that much free or
# the request can be accepted and then truncated mid-answer.
DEFAULT_RESERVED_OUTPUT_TOKENS = 4096
# Headroom for chat-template scaffolding, BOS/EOS and tokenizer drift
# between our count and the server's.
DEFAULT_SAFETY_MARGIN_TOKENS = 512
# Per-message chat-template overhead (role markers, separators), plus a
# fixed prelude. Calibrated against the running server on 2026-08-30 by
# comparing this counter with the `n_prompt_tokens` llama.cpp reports in
# its own rejection payload:
#
#   2 messages -> raw tokenize undercounted by 36
#   6 messages -> raw tokenize undercounted by 29
#
# The gap is roughly CONSTANT, not per-message, so it is carried mostly
# by a fixed prelude. Both constants are set above the measured cost so
# the count is genuinely >= the server's; undercounting would let an
# oversized request through, which is the failure this module prevents.
_PER_MESSAGE_OVERHEAD_TOKENS = 8
_TEMPLATE_PRELUDE_TOKENS = 64
# Conservative chars-per-token when the tokenizer cannot be reached.
# Deliberately below the usual ~4 so the fallback OVER-counts.
_FALLBACK_CHARS_PER_TOKEN = 3.0
# Used only when both /props and the env are unavailable.
_CONSERVATIVE_CONTEXT_FALLBACK = 8192

_PROPS_CACHE: dict[str, Any] = {"limit": None, "ts": 0.0}
_PROPS_TTL_S = 300.0

MEASURED_TOKENIZER = "llamacpp_tokenize"
MEASURED_ESTIMATE = "conservative_estimate"


@dataclass(frozen=True)
class ContextObservation:
    limit: int
    origin: str
    observed_at_utc: str | None
    cache_age_at_lookup_s: float | None = None


@dataclass(frozen=True)
class BudgetVerdict:
    """The result of one capacity check. Purely descriptive."""

    prompt_tokens: int
    context_limit: int
    reserved_output_tokens: int
    safety_margin: int
    measured_by: str
    context_observation: ContextObservation | None = None
    evaluated_at_utc: str | None = None

    @property
    def available(self) -> int:
        return self.context_limit - self.reserved_output_tokens - self.safety_margin

    @property
    def exceeded(self) -> bool:
        return self.prompt_tokens > self.available

    @property
    def overflow_tokens(self) -> int:
        return max(0, self.prompt_tokens - self.available)

    def receipt(self) -> dict:
        return {
            "prompt_tokens": self.prompt_tokens,
            "context_limit": self.context_limit,
            "reserved_output_tokens": self.reserved_output_tokens,
            "safety_margin": self.safety_margin,
            "available": self.available,
            "exceeded": self.exceeded,
            "overflow_tokens": self.overflow_tokens,
            "measured_by": self.measured_by,
        }


def _base_url() -> str:
    return os.environ.get(
        "MAEZ_PRIMARY_BASE_URL", "http://127.0.0.1:8080"
    ).rstrip("/")


def _post_json(path: str, payload: dict, timeout: float) -> Any:
    request = urllib.request.Request(
        f"{_base_url()}{path}",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def _context_observation(*, timeout: float = 2.0) -> ContextObservation:
    """Describe the same cached, reported or fallback limit used by the guard."""
    import time as _time

    now = _time.monotonic()
    cache = _PROPS_CACHE.copy()
    cached = cache.get("limit")
    age = now - float(cache.get("ts") or 0)
    if cached and age < _PROPS_TTL_S:
        return ContextObservation(int(cached), cache.get("origin", "cached_origin_unknown"),
                                  cache.get("observed_at_utc"), age)
    limit = None
    origin = "server_reported_props"
    observed = datetime.now(timezone.utc).isoformat()
    try:
        with urllib.request.urlopen(
            f"{_base_url()}/props", timeout=timeout
        ) as response:
            props = json.loads(response.read().decode("utf-8"))
        settings = props.get("default_generation_settings") or {}
        limit = settings.get("n_ctx") or props.get("n_ctx")
    except (urllib.error.URLError, OSError, ValueError, TypeError):
        logger.debug("prompt_budget: /props unavailable", exc_info=True)
    if limit and (type(limit) is not int or limit <= 0):
        origin = "server_value_normalized_by_admission"
    if not limit:
        env_limit = os.environ.get("MAEZ_CONTEXT_LIMIT_TOKENS")
        if env_limit and env_limit.isdigit():
            limit = int(env_limit)
            origin = "configured_client_fallback"
    if not limit:
        logger.warning(
            "prompt_budget: context limit unknown; using conservative %d",
            _CONSERVATIVE_CONTEXT_FALLBACK,
        )
        return ContextObservation(_CONSERVATIVE_CONTEXT_FALLBACK, "conservative_client_fallback", observed)
    normalized = int(limit)
    _PROPS_CACHE.update(limit=normalized, ts=now, origin=origin, observed_at_utc=observed)
    return ContextObservation(normalized, origin, observed)


def context_limit(*, timeout: float = 2.0) -> int:
    """Return the existing read-only context admission limit."""
    return _context_observation(timeout=timeout).limit


def _messages_text(messages: Sequence[Any]) -> tuple[str, int]:
    parts: list[str] = []
    count = 0
    for message in messages or ():
        if not isinstance(message, dict):
            continue
        content = message.get("content")
        content = getattr(content, "text", content)
        parts.append(str(content or ""))
        count += 1
    return "\n".join(parts), count


def planner_estimate(messages, previous_usage=None) -> BudgetVerdict:
    """Local estimate only. Never send an extra copy of an owner frame for counting.

    Apply the existing fallback to UTF-8 bytes. When available, anchor growth
    to the last served prompt's usage (including template and notebook costs).
    """
    from core.routing.generation_boundary import cached_context_window, context_window

    limit = cached_context_window()
    if not limit:
        configured = os.environ.get("MAEZ_CONTEXT_LIMIT_TOKENS", "")
        limit = int(configured) if configured.isdecimal() and len(configured) < 10 else 0
    # A cold/expired cache says nothing about the loaded model. The local
    # /props GET carries no prompt and refreshes the shared capacity cache.
    limit = limit or context_window() or _CONSERVATIVE_CONTEXT_FALLBACK
    size = sum(len(m["content"].encode()) for m in messages)
    overhead = len(messages) * _PER_MESSAGE_OVERHEAD_TOKENS + _TEMPLATE_PRELUDE_TOKENS
    tokens = overhead + int(size / _FALLBACK_CHARS_PER_TOKEN)
    if previous_usage:
        previous_bytes, reported_tokens = previous_usage
        tokens = max(tokens, reported_tokens + int(max(0, size - previous_bytes) / _FALLBACK_CHARS_PER_TOKEN))
    return BudgetVerdict(tokens, limit, min(limit // 4, DEFAULT_RESERVED_OUTPUT_TOKENS),
                         DEFAULT_SAFETY_MARGIN_TOKENS, MEASURED_ESTIMATE)


def count_prompt_tokens(
    messages: Sequence[Any], *, timeout: float = 5.0
) -> tuple[int, str]:
    """Return (tokens, how_measured) for a chat messages array.

    Uses the model's own tokenizer when reachable. Both paths add
    per-message template overhead, and both bias high on purpose.
    """
    text, message_count = _messages_text(messages)
    overhead = (
        message_count * _PER_MESSAGE_OVERHEAD_TOKENS + _TEMPLATE_PRELUDE_TOKENS
    )
    if not text:
        return overhead, MEASURED_ESTIMATE
    try:
        result = _post_json("/tokenize", {"content": text}, timeout)
        tokens = result.get("tokens")
        if isinstance(tokens, list):
            return len(tokens) + overhead, MEASURED_TOKENIZER
    except (urllib.error.URLError, OSError, ValueError, TypeError):
        logger.debug("prompt_budget: /tokenize unavailable", exc_info=True)
    return int(len(text) / _FALLBACK_CHARS_PER_TOKEN) + overhead, MEASURED_ESTIMATE


def evaluate(
    messages: Sequence[Any],
    *,
    reserved_output_tokens: int = DEFAULT_RESERVED_OUTPUT_TOKENS,
    safety_margin: int = DEFAULT_SAFETY_MARGIN_TOKENS,
    limit: int | None = None,
    timeout: float = 5.0,
    capture_context: bool = False,
) -> BudgetVerdict:
    """Measure a composed prompt against the running context window."""
    observation = None
    if capture_context:
        observation = (ContextObservation(int(limit), "caller_supplied_limit", None)
                       if limit else _context_observation())
    if observation is not None:
        resolved_limit = observation.limit
    else:
        resolved_limit = int(limit) if limit else context_limit()
    tokens, measured_by = count_prompt_tokens(messages, timeout=timeout)
    return BudgetVerdict(
        prompt_tokens=tokens,
        context_limit=resolved_limit,
        reserved_output_tokens=int(reserved_output_tokens),
        safety_margin=int(safety_margin),
        measured_by=measured_by,
        context_observation=observation,
        evaluated_at_utc=datetime.now(timezone.utc).isoformat() if capture_context else None,
    )


MEASUREMENT_FAILED = "measurement_failed"


def evaluate_fail_safe(
    messages: Sequence[Any],
    **kwargs: Any,
) -> tuple[BudgetVerdict | None, bool, str]:
    """Return (verdict, must_bound, reason).

    THE INVARIANT: unknown capacity is never "fits".

    If the measurement itself cannot be completed — `/props` and
    `/tokenize` both unreachable, an import failure, anything — this
    returns `must_bound=True` so the caller routes to the bounded path.
    Skipping the guard and submitting the legacy composite anyway is the
    one outcome that is not allowed, because that is precisely the
    unchecked submit that produced the HTTP 400.

    The individual measurement fallbacks are already conservative in the
    same direction: an unknown context limit resolves to a small one, and
    an unreachable tokenizer over-counts. Both make `exceeded` MORE
    likely, never less.
    """
    try:
        verdict = evaluate(messages, **kwargs)
    except Exception:
        logger.warning(
            "prompt_budget: capacity measurement failed — forcing the "
            "bounded path. Unknown capacity must never be read as 'fits'.",
            exc_info=True,
        )
        return None, True, MEASUREMENT_FAILED
    return verdict, bool(verdict.exceeded), "measured"


class PromptTooLargeError(RuntimeError):
    """The bounded path itself does not fit.

    Raised instead of silently chopping arbitrary content. If even the
    focused working set exceeds the window, that is a real condition the
    owner should hear about, not something to paper over.
    """

    def __init__(self, verdict: BudgetVerdict, *, path: str):
        self.verdict = verdict
        self.path = path
        super().__init__(
            f"{path} prompt is {verdict.prompt_tokens} tokens; only "
            f"{verdict.available} are available "
            f"(context {verdict.context_limit}, reserved "
            f"{verdict.reserved_output_tokens}, margin "
            f"{verdict.safety_margin})"
        )


def log_composition(
    *,
    surface: str,
    initial_path: str,
    initial: BudgetVerdict,
    final_path: str,
    final: BudgetVerdict | None,
) -> None:
    """Local trace of every owner-reply composition.

    A handled overflow stays visible even when the owner receives a
    perfectly normal answer. No new store.
    """
    payload = {
        "surface": surface,
        "initial_path": initial_path,
        "initial_prompt_tokens": initial.prompt_tokens,
        "context_limit": initial.context_limit,
        "reserved_output_tokens": initial.reserved_output_tokens,
        "safety_margin": initial.safety_margin,
        "budget_exceeded": initial.exceeded,
        "overflow_tokens": initial.overflow_tokens,
        "measured_by": initial.measured_by,
        "final_path": final_path,
        "final_prompt_tokens": (
            final.prompt_tokens if final is not None else initial.prompt_tokens
        ),
    }
    logger.info("owner_reply_budget %s", json.dumps(payload, sort_keys=True))
