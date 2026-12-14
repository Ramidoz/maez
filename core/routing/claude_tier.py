# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""claude_tier.py — thin client for the Maez subscription proxy.

Any Maez module that wants to reach Claude (or OpenRouter/OpenAI/xAI/
Gemini/Ollama — anything routed by core.subscription_proxy) imports
from here rather than talking to the proxy directly or wrapping
requests itself. One place to tune retries, timeouts, and caller
headers; one place for the fail-closed guarantees.

Blessed jarvis-tier pattern (see
project_jarvis_tier_and_distillation.md): every call here is a
trajectory-log candidate for later distillation. The proxy itself
does the logging; this module just ensures every caller passes a
stable `caller` label so we can slice the log by consumer later.

Fail-safe behavior:
  - If the proxy is down (connection refused), call() raises
    ClaudeTierUnavailable — callers can decide whether to retry,
    fall back to a local model, or skip the task entirely. No
    silent degradation.
  - If the proxy returns 429 (budget cap), raises
    ClaudeTierCapped with the cap info parsed. Callers should
    back off, never retry into a 429 loop.
  - If the proxy returns 502 (adapter failure upstream), raises
    ClaudeTierAdapterError with the adapter's own message. This
    is the "Claude is having a bad day" case; usually transient.

NOT autonomous: this module only provides the call primitive.
Deciding WHEN to call Claude (dream evaluation, self-model synthesis,
etc.) belongs to the feature modules that import from here.
"""
from __future__ import annotations

import http.client
import json
import logging
import os
import re
import secrets
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Optional, Sequence

from core.egress.provenance import ProvenanceSpan, ProvenancedText

logger = logging.getLogger("maez.claude_tier")

PROXY_URL = os.environ.get(
    "MAEZ_SUBSCRIPTION_PROXY_URL", "http://127.0.0.1:11438",
)
CALL_TIMEOUT_S = float(os.environ.get("MAEZ_CLAUDE_TIER_TIMEOUT_S", "180"))

# Default caller label when the importer doesn't set one. Shows up in
# the trajectory log; keep it distinguishable.
DEFAULT_CALLER = "maez-tier-unlabeled"


# ── exceptions ────────────────────────────────────────────────────────

class ClaudeTierError(RuntimeError):
    """Base for TRANSIENT tier-call failures — subclasses indicating
    the tier itself is the problem and the call could reasonably be
    retried or substituted. Specifically:
      - ClaudeTierUnavailable  (proxy unreachable)
      - ClaudeTierCapped       (budget exhausted — back off, don't retry)
      - ClaudeTierAdapterError (upstream adapter blew up)

    ClaudeTierBadRequest is NOT a subclass of this on purpose — a 400
    from the proxy means the caller sent something structurally
    invalid (empty messages, streaming on a non-streaming endpoint,
    etc). That's a programming error; retrying identical input will
    produce an identical 400 and burn budget. Catch it separately, or
    don't catch it and fix the caller.

    self-dev review on cf8eb40 (concern #2) flagged that the prior
    docstring said "treat as unavailable" for ALL subclasses, which
    invited a natural-looking `except ClaudeTierError: retry_or_
    fallback()` pattern that would silently swallow caller bugs."""


class ClaudeTierUnavailable(ClaudeTierError):
    """Proxy is unreachable. Connection refused, DNS failure, timeout
    before any HTTP response."""


class ClaudeTierCapped(ClaudeTierError):
    """Proxy returned 429 — budget cap hit for the chosen adapter.

    `cap_kind` is 'hourly' or 'daily' or 'unknown'; `message` is the
    proxy's detail string for logging."""

    def __init__(self, message: str, *, cap_kind: str = "unknown"):
        super().__init__(message)
        self.cap_kind = cap_kind


class ClaudeTierAdapterError(ClaudeTierError):
    """Adapter upstream of the proxy reported failure (502). Usually
    transient — `claude` subprocess timed out, OpenRouter 500'd,
    Gemini CLI returned error, etc."""


class ClaudeTierBadRequest(ValueError):
    """Proxy rejected the request (400) — malformed payload, empty
    messages, streaming asked for. A bug in the caller, not a
    transient failure. Deliberately inherits from ValueError, not
    ClaudeTierError, so `except ClaudeTierError` does not catch
    programming errors. Retrying identical input will produce an
    identical 400."""


# ── result dataclass ──────────────────────────────────────────────────

@dataclass
class TierReply:
    """What call() returns. Mirrors what the caller actually needs —
    the full OpenAI envelope is in `raw` for advanced uses."""
    reply: str
    model_used: str
    input_tokens: int
    output_tokens: int
    raw: dict


@dataclass(frozen=True)
class CloudMessage:
    """Role-bearing cloud message with optional source-attached provenance."""
    role: str
    content: str | ProvenancedText


# ── budget helpers ────────────────────────────────────────────────────

def budget(timeout_s: float = 3.0) -> dict:
    """GET /budget from the proxy. Returns the full dict
    ({adapter_name: {hourly_used, daily_used, ...}}) or raises
    ClaudeTierUnavailable. Use this before an expensive call if you
    want to back off early."""
    try:
        with urllib.request.urlopen(
            f"{PROXY_URL}/budget", timeout=timeout_s,
        ) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, json.JSONDecodeError, OSError) as e:
        raise ClaudeTierUnavailable(f"proxy /budget unreachable: {e}")


def can_afford(adapter: str, *, needed_calls: int = 1) -> bool:
    """True if `adapter` has at least `needed_calls` budget remaining
    in both its hourly and daily windows. Fails closed — returns
    False on any error reading the proxy."""
    try:
        b = budget()
    except ClaudeTierError:
        return False
    a = b.get(adapter)
    if not a:
        return False
    return (
        a.get("hourly_remaining", 0) >= needed_calls
        and a.get("daily_remaining", 0) >= needed_calls
    )


# ── the primary call primitive ────────────────────────────────────────

def _as_provenanced_text(
    value: str | ProvenancedText,
    *,
    source_ref: str,
) -> ProvenancedText:
    if isinstance(value, ProvenancedText):
        return value
    return ProvenancedText.from_raw_conservative(str(value), source_ref=source_ref)


def _literal(text: str, *, source_ref: str) -> ProvenancedText:
    return ProvenancedText.from_spans([
        ProvenanceSpan(text, "system_bounded_query", source_ref, False)
    ])


def _with_role_prefix(message: CloudMessage, *, index: int) -> ProvenancedText:
    content = _as_provenanced_text(
        message.content,
        source_ref=f"claude_tier:message:{index}:{message.role}:legacy_raw",
    )
    return (
        _literal(
            f"[{message.role}]\n",
            source_ref=f"claude_tier:message:{index}:{message.role}:role_prefix",
        )
        + content
    )


def _join_provenanced(parts: Sequence[ProvenancedText]) -> ProvenancedText:
    joined = ProvenancedText.from_spans(())
    for idx, part in enumerate(part for part in parts if part.text):
        if idx:
            joined = joined + _literal("\n\n", source_ref="claude_tier:part_separator")
        joined = joined + part
    return joined


class FrontierProxyError(ClaudeTierError):
    def __init__(self, receipt=None):
        self.receipt = receipt
        super().__init__("frontier proxy outcome unconfirmed or refused")


class FrontierProxyNotReady(FrontierProxyError):
    """No consultation bytes were submitted."""


class _NoReconnect(http.client.HTTPConnection):
    connected_once = False

    def connect(self):
        if self.connected_once:
            raise OSError("frontier connection cannot be reopened")
        self.connected_once = True
        super().connect()


class FrontierSession:
    def __init__(self, connection, peer, deadline):
        self.connection = connection
        self.peer = peer
        self.deadline = deadline
        self.socket = connection.sock
        self.used = False

    def close(self):
        self.connection.close()

    def send(self, body):
        from core.dispatcher.frontier_investigation import PROXY_EXACT_PATH

        try:
            if self.used or self.socket is None or self.connection.sock is not self.socket:
                raise OSError("frontier connection unavailable")
            self.used = True
            self.socket.settimeout(_remaining(self.deadline))
            self.connection.request("POST", PROXY_EXACT_PATH, body, headers={
                "Content-Type": "application/json", "X-Maez-Caller": "frontier_investigate",
                "X-Maez-Frontier-Instance": self.peer["instance"],
                "X-Maez-Frontier-Scope": self.peer["scope"],
            })
            with self.connection.getresponse() as response:
                status, data = _frontier_json(response, self.deadline, self.socket, 65536)
            if status != 200:
                detail = data.get("detail")
                receipt = detail.get("maez_frontier_receipt") if isinstance(detail, dict) else None
                raise FrontierProxyError(receipt if status in {403, 429} else None)
            return data
        except (ValueError, OSError, http.client.HTTPException):
            raise FrontierProxyError() from None


def _remaining(deadline):
    left = deadline - time.monotonic()
    if left <= 0:
        raise TimeoutError("frontier transport deadline")
    return left


def _frontier_json(response, deadline, stream, cap):
    body = bytearray()
    while len(body) <= cap:
        stream.settimeout(_remaining(deadline))
        part = response.read1(min(8192, cap + 1 - len(body)))
        if not part:
            break
        body.extend(part)
    if len(body) > cap or (response.length is not None and response.length != 0):
        raise ValueError("frontier response truncated or oversized")
    data = json.loads(body)
    if type(data) is not dict:
        raise ValueError("frontier response is not an object")
    return response.status, data


def connect_frontier(route, expected, *, timeout):
    """Qualify the loaded proxy on the sole connection allowed to carry text."""
    from core.dispatcher.frontier_investigation import PROXY_READY_PATH

    if route != PROXY_URL or not re.fullmatch(r"http://127\.0\.0\.1:[0-9]{1,5}", route):
        raise FrontierProxyNotReady()
    deadline = time.monotonic() + timeout
    connection = _NoReconnect("127.0.0.1", int(route.rsplit(":", 1)[1]), timeout=timeout)
    established = False
    try:
        challenge = secrets.token_hex(32)
        connection.request("GET", PROXY_READY_PATH, headers={"X-Maez-Frontier-Challenge": challenge})
        stream = connection.sock
        with connection.getresponse() as response:
            if response.will_close or connection.sock is not stream:
                raise ValueError("frontier readiness requires an open connection")
            status, peer = _frontier_json(response, deadline, stream, 4096)
        instance = peer.get("instance")
        if (status != 200 or type(instance) is not str or not re.fullmatch(r"[0-9a-f]{64}", instance)
                or peer != {**expected, "challenge": challenge, "instance": instance}):
            raise ValueError("frontier readiness identity mismatch")
        established = True
        return FrontierSession(connection, peer, deadline)
    except (AttributeError, ValueError, OSError, http.client.HTTPException):
        raise FrontierProxyNotReady() from None
    finally:
        if not established:
            connection.close()


def _post_chat_payload(
    *,
    body_payload: dict,
    model: str,
    caller: str,
    timeout_s: Optional[float],
    frontier_session: FrontierSession | None = None,
) -> TierReply:
    body = json.dumps(body_payload).encode("utf-8")

    req = urllib.request.Request(
        f"{PROXY_URL}/v1/chat/completions",
        data=body,
        headers={
            "Content-Type": "application/json",
            "X-Maez-Caller": caller,
        },
        method="POST",
    )

    # self-dev review on cf8eb40 (concern #3) flagged `timeout_s or
    # CALL_TIMEOUT_S` as a falsy trap — timeout_s=0.0 would silently
    # fall back to the 180s default instead of being honored as a
    # near-instant probe. Use identity check against None since
    # that's the documented sentinel.
    effective_timeout = timeout_s if timeout_s is not None else CALL_TIMEOUT_S
    exact_frontier = "maez_frontier_approval" in body_payload
    try:
        if exact_frontier:
            if frontier_session is None or caller != "frontier_investigate":
                raise FrontierProxyNotReady()
            data = frontier_session.send(body)
        else:
            if frontier_session is not None or caller == "frontier_investigate":
                raise FrontierProxyNotReady()
            with urllib.request.urlopen(req, timeout=effective_timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        err_body = ""
        try:
            err_body = e.read().decode("utf-8", errors="replace")
            err_json = json.loads(err_body)
            detail = err_json.get("detail", err_body)
        except Exception:
            detail = err_body[:400]
        if e.code == 400:
            raise ClaudeTierBadRequest(f"proxy 400: {detail}")
        if e.code == 429:
            kind = "hourly" if "hourly" in detail.lower() else \
                   "daily" if "daily" in detail.lower() else "unknown"
            raise ClaudeTierCapped(f"proxy 429: {detail}", cap_kind=kind)
        if e.code == 502:
            raise ClaudeTierAdapterError(f"proxy 502: {detail}")
        # Anything else — bubble up with status code
        raise ClaudeTierError(f"proxy HTTP {e.code}: {detail}")
    except (urllib.error.URLError, OSError) as e:
        # Connection refused, DNS, timeout, interface down, etc.
        raise ClaudeTierUnavailable(f"proxy unreachable: {e}")
    except json.JSONDecodeError as e:
        raise ClaudeTierAdapterError(f"proxy returned unparseable JSON: {e}")

    try:
        raw_content = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as e:
        raise ClaudeTierAdapterError(
            f"proxy returned unexpected shape ({e}): {str(data)[:300]}"
        )
    # self-dev review on cf8eb40 (concern #2) flagged that `content or
    # ""` silently returned an empty string when content is JSON null
    # (which happens on tool-call responses from models that emit a
    # tool_calls array instead of text). That violated the stated
    # "no silent degradation" guarantee. Raise explicitly so callers
    # can distinguish "model responded with empty text" from
    # "model responded with a structurally unexpected non-text turn".
    if raw_content is None:
        raise ClaudeTierAdapterError(
            "proxy returned null content — possible tool-call response "
            "on a single-turn endpoint, or model produced no output"
        )
    reply_text = raw_content

    usage = data.get("usage") or {}
    return TierReply(
        reply=reply_text,
        model_used=data.get("model") or model,
        input_tokens=int(usage.get("prompt_tokens") or 0),
        output_tokens=int(usage.get("completion_tokens") or 0),
        raw=data,
    )


def call(
    *,
    prompt: str | ProvenancedText,
    system_prompt: Optional[str | ProvenancedText] = None,
    model: str = "sonnet",
    caller: str = DEFAULT_CALLER,
    timeout_s: Optional[float] = None,
    frontier_approval: dict | None = None,
    frontier_session: FrontierSession | None = None,
) -> TierReply:
    """Send one completion request to the proxy.

    Args:
        prompt        — the user message. Single-turn.
        system_prompt — optional system/instruction message.
        model         — any model name the proxy can route. "sonnet"
                        / "opus" / "haiku" → Claude subscription.
                        "gpt-4o" → OpenAI API. "openai/gpt-4o" →
                        OpenRouter. etc.
        caller        — stable label for the trajectory log.
                        Strongly recommended for accountability;
                        defaults to a sentinel ("maez-tier-unlabeled")
                        that makes unlabeled callers findable in the
                        trajectory DB without refusing the call.
        timeout_s     — override the module-level default.

    Returns:
        TierReply with the assistant text and usage counts.

    Raises:
        ClaudeTierBadRequest   — malformed input (caller bug).
        ClaudeTierCapped       — budget cap reached; back off.
        ClaudeTierAdapterError — upstream adapter failed; may retry.
        ClaudeTierUnavailable  — proxy unreachable; fall back or skip.
    """
    if not prompt:
        raise ClaudeTierBadRequest("empty prompt")

    messages: list[dict] = []
    provenance_parts: dict[str, list[dict]] = {}
    if system_prompt:
        system_text = (
            system_prompt.text
            if isinstance(system_prompt, ProvenancedText)
            else system_prompt
        )
        messages.append({"role": "system", "content": system_text})
        if isinstance(system_prompt, ProvenancedText):
            provenance_parts["system"] = system_prompt.to_wire()
    prompt_text = prompt.text if isinstance(prompt, ProvenancedText) else prompt
    messages.append({"role": "user", "content": prompt_text})
    if isinstance(prompt, ProvenancedText):
        provenance_parts["user"] = prompt.to_wire()

    body_payload = {
        "model": model,
        "messages": messages,
        "stream": False,
    }
    if provenance_parts:
        body_payload["maez_egress_segments"] = {
            "schema_version": "maez-egress-provenance-v1",
            "parts": provenance_parts,
        }
    if frontier_approval is not None:
        body_payload["maez_frontier_approval"] = frontier_approval

    return _post_chat_payload(
        body_payload=body_payload,
        model=model,
        caller=caller,
        timeout_s=timeout_s,
        frontier_session=frontier_session,
    )


def call_messages(
    *,
    system_prompt: str | ProvenancedText | None,
    messages: Sequence[CloudMessage],
    model: str = "sonnet",
    caller: str = DEFAULT_CALLER,
    timeout_s: Optional[float] = None,
) -> TierReply:
    """Send role-bearing message parts while preserving per-part provenance.

    This is additive to call(); existing prompt/system_prompt callers keep
    their legacy behavior. The span bundle is shaped to match the
    subscription proxy's rendered parts exactly.
    """
    if not messages:
        raise ClaudeTierBadRequest("empty messages")

    wire_messages: list[dict] = []
    provenance_parts: dict[str, list[dict]] = {}
    if system_prompt:
        system_pt = _as_provenanced_text(
            system_prompt,
            source_ref="claude_tier:system:legacy_raw",
        )
        wire_messages.append({"role": "system", "content": system_pt.text})
        if system_pt.spans:
            provenance_parts["system"] = system_pt.to_wire()

    assistant_parts: list[ProvenancedText] = []
    role_parts: list[ProvenancedText] = []
    user_parts: list[ProvenancedText] = []

    for index, message in enumerate(messages):
        role = message.role or "user"
        content_pt = _as_provenanced_text(
            message.content,
            source_ref=f"claude_tier:message:{index}:{role}:legacy_raw",
        )
        wire_messages.append({"role": role, "content": content_pt.text})
        if role == "system":
            provenance_parts["system"] = (
                _join_provenanced([
                    ProvenancedText.from_wire(provenance_parts.get("system", [])),
                    content_pt,
                ]).to_wire()
            )
        elif role == "user":
            user_parts.append(content_pt)
        elif role == "assistant":
            assistant_parts.append(_with_role_prefix(message, index=index))
        else:
            role_parts.append(_with_role_prefix(message, index=index))

    assistant = _join_provenanced(assistant_parts)
    role_history = _join_provenanced(role_parts)
    user = _join_provenanced(user_parts)
    if assistant.text:
        provenance_parts["assistant_history"] = assistant.to_wire()
    if role_history.text:
        provenance_parts["role_history"] = role_history.to_wire()
    if user.text:
        provenance_parts["user"] = user.to_wire()

    body_payload = {
        "model": model,
        "messages": wire_messages,
        "stream": False,
    }
    if provenance_parts:
        body_payload["maez_egress_segments"] = {
            "schema_version": "maez-egress-provenance-v1",
            "parts": provenance_parts,
        }

    return _post_chat_payload(
        body_payload=body_payload,
        model=model,
        caller=caller,
        timeout_s=timeout_s,
    )


# ── convenience: is the tier online right now? ────────────────────────

def is_online(timeout_s: float = 2.0) -> bool:
    """Quick liveness probe. True if /health returns 200. Does NOT
    count against any budget."""
    try:
        with urllib.request.urlopen(
            f"{PROXY_URL}/health", timeout=timeout_s,
        ) as resp:
            return resp.status == 200
    except Exception:
        return False
