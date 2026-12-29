"""One optional, metered external opinion. No model selection for Maez's own voice.

Decision 34: this action uses its own owner-provisioned allowance. It never
opens or resolves a D1 card, and never consults a second provider implicitly.
"""
from __future__ import annotations

from collections import OrderedDict
import hashlib
import http.client
import json
import os
import re
import sqlite3
import threading
from urllib.parse import unquote_plus
import uuid

from core.actions.execution_identity import provenance_class
from core.egress import gate
from core.infra.bounded_text import PLANNER_EVIDENCE_BUDGET, page_window
from core.infra.secrets import find_secret_pattern_hits
from core.memory import identity
from core.search.query import _fold_search_text, _normalize_search_text, public_search_allowed
from core.self_dev.frontier_allowance import FrontierAllowance

_MODELS = {"codex": "codex", "claude": "sonnet"}
_PARAMS = ("question", "subject_kind", "provider", "context")
_PRIVATE = re.compile(
    r"identity\.ya?ml|\.local\.(?:env|md|ya?ml)|\.env\b|\.ssh/|\.codex/|\.claude/|"
    r"\b(?:memory|logs)/|-----BEGIN [^-]*PRIVATE KEY|"
    r"\b\d{3}-\d{2}-\d{4}\b|\b(?:my name is|my (?:friend|mother|father) is)\s+\w+",
    re.I,
)
_ROUTE = "route_unavailable"
_CONTENT = "content_failure"
_REFUSED = "authority_refused"


def _mentions_owner(text):
    # Identity configuration and the typed person index are independent.
    names = (identity.display_name(), identity.user_profile_id(), identity.git_handle(),
             identity.telegram_user_id())
    words = " " + _normalize_search_text(text).replace("_", " ") + " "
    for name in names:
        if not name:
            continue
        normalized = _normalize_search_text(name).replace("_", " ")
        if normalized and f" {normalized} " in words:
            return True
    return False


def public_excerpt_allowed(text: str) -> bool:
    """Apply the public search boundary even for code and encoded excerpts."""
    try:
        if not public_search_allowed(text, "public_topic", excerpt=True):
            return False
        for _ in range(5):
            folded = _fold_search_text(text).replace("\\", "/")
            if find_secret_pattern_hits(folded) or _PRIVATE.search(folded) or _mentions_owner(folded):
                return False
            decoded = unquote_plus(folded, errors="strict")
            if decoded == folded:
                return True
            text = decoded
    except Exception:
        # Malformed registry, decoding errors and unavailable screeners are
        # refusals. Never put parsing exceptions containing excerpts in logs.
        return False
    return False


class _Failure(Exception):
    def __init__(self, category, reason, *, pre_send=False):
        self.category = category
        self.reason = reason
        self.pre_send = pre_send


def _request(provider: str, prompt: str, request_id: str) -> tuple[str, str]:
    """Fixed loopback, no environment proxy, redirect, reconnect or fallback."""
    body = json.dumps(dict(model=_MODELS[provider], stream=False,
                           messages=[dict(role="user", content=prompt)])).encode()
    connection = http.client.HTTPConnection("127.0.0.1", 11438, timeout=310)
    connection.auto_open = False
    try:
        try:
            connection.connect()
        except ConnectionRefusedError:
            raise _Failure(_ROUTE, "connection_refused", pre_send=True) from None
        connection.request("POST", "/v1/frontier/consult", body, headers={
            "X-Maez-Consult-Id": request_id,
            "Content-Type": "application/json", "X-Maez-Caller": "frontier_consult",
        })
        response = connection.getresponse()
        raw = response.read(65537)
        try:
            data = json.loads(raw) if len(raw) <= 65536 else None
        except (ValueError, RecursionError):
            data = None
        if response.status != 200:
            detail = data.get("detail") if isinstance(data, dict) else None
            if response.status == 403:
                raise _Failure(_REFUSED, "proxy_refused")
            if response.status == 429:
                raise _Failure(_ROUTE, "quota_exhausted" if detail == "quota_exhausted" else "rate_limited")
            if response.status == 502 and detail == "content_failure":
                raise _Failure(_CONTENT, "empty_or_malformed_reply")
            if detail in ("timeout", "auth_error", "rate_limited", "quota_exhausted"):
                raise _Failure(_ROUTE, detail)
            raise _Failure(_ROUTE, "adapter_error" if response.status == 502 else "proxy_error")
        try:
            message = data["choices"][0]["message"]
            if message["role"] != "assistant":
                raise ValueError
            return message["content"], data["model"]
        except (TypeError, KeyError, IndexError, ValueError):
            raise _Failure(_CONTENT, "malformed_reply") from None
    finally:
        connection.close()


def _visible(text):
    return any(c.isprintable() and not c.isspace() for c in text)


def _check(params, provider):
    if params.keys() - set(_PARAMS):
        return "unknown_parameters"
    if provider not in _MODELS:
        return "invalid_provider"
    if params.get("subject_kind") not in ("public_topic", "code_self_dev"):
        return "invalid_subject_kind"
    question, context = params.get("question"), params.get("context", "")
    if type(question) is not str or len(question) > 2000 or not _visible(question):
        return "invalid_question"
    if type(context) is not str or len(context) > 6000:
        return "invalid_context"
    if os.getenv("MAEZ_FRONTIER_CONSULT_ENABLED") != "1":
        return "disabled"
    if not public_excerpt_allowed(question) or (context and not public_excerpt_allowed(context)):
        return "privacy_blocked"
    return None


def usage_label(receipt):
    """Display local UTC charges separately from the provider's own rate window."""
    if "today_calls" not in receipt:
        return ""
    return (f"today_calls={receipt['today_calls']} month_calls={receipt['month_calls']} "
            f"daily_cap={receipt['daily_cap'] or 'unlimited'} monthly_cap={receipt['monthly_cap'] or 'unlimited'}")


# Only validated answers from the 64 KiB transport enter this process-local
# cache. The ledger and receipts never own a copy of the answer.
_pages: OrderedDict[tuple[int, str, str], tuple[dict, str]] = OrderedDict()
_page_lock = threading.Lock()


def _window(receipt, text, offset):
    from core.routing.web_containment import render_tool_text

    prefix = f"[frontier_usage {usage_label(receipt)}]\n"
    identity = (f"provider={receipt['provider']} model={receipt['model']} "
                f"receipt_id={receipt['receipt_id']}")
    action = "consult_frontier"
    overhead = len(render_tool_text(action, "", path="frontier_advisor", emit=False))
    cap = PLANNER_EVIDENCE_BUDGET - len(prefix) - overhead
    body, coverage = page_window(text[offset:], offset=offset, total=len(text),
                                 metadata=f" untrusted {identity}", cap=cap)
    framed = render_tool_text(action, body, path="frontier_advisor")
    return dict(receipt, **coverage, reply=prefix + framed)


def consult(**params):
    """Return only closed metadata and a bounded answer or content-free failure."""
    request_id = uuid.uuid4().hex
    provider = params.get("provider", "codex")
    if provider not in ("codex", "claude"):
        provider = "unknown"

    usage = {}

    def record_usage(budget):
        if "daily_used" in budget:
            usage.update(today_calls=budget["daily_used"], month_calls=budget["monthly_used"],
                         daily_cap=budget["daily_limit"], monthly_cap=budget["monthly_limit"])

    def outcome(status, reason="", *, model="", reply=""):
        return dict(receipt_id=request_id, provider=provider, model=model, status=status,
                    reason=reason, reply=reply, provenance_source="frontier_consult", trust_tier="untrusted", **usage)

    if "receipt_id" in params or "offset" in params:
        provider = "unknown"
        if params.keys() != {"receipt_id", "offset"}:
            return outcome(_REFUSED, "invalid_continuation_parameters")
        rid, offset = params["receipt_id"], params["offset"]
        if type(rid) is not str or not re.fullmatch("[a-f0-9]{32}", rid):
            return outcome(_REFUSED, "invalid_receipt_id")
        if type(offset) is not int or offset < 0:
            return outcome(_REFUSED, "invalid_offset")
        key = (os.getpid(), provenance_class(), rid)
        with _page_lock:
            if key not in _pages:
                return outcome(_CONTENT, "continuation_unavailable")
            receipt, text = _pages[key]
            if offset >= len(text):
                return outcome(_CONTENT, "offset_past_end")
            _pages.move_to_end(key)
        return _window(receipt, text, offset)

    reason = _check(params, provider)
    if reason:
        return outcome(_REFUSED, reason)
    prompt = params["question"].strip()
    if params.get("context"):
        prompt += "\n\nPublic excerpt:\n" + params["context"].strip()
    try:
        prompt.encode("utf-8")
        decision = gate.decide_egress(gate.EgressRequest(
            call_class="cloud_model_inference", destination=provider,
            caller="frontier_consult", request_id=request_id,
            segments=[gate.EgressSegment(prompt, "model_output", "consult_frontier", True)],
        ))
        if (decision.decision not in ("allow", "redact") or decision.sanitized_text() != prompt
                or not public_excerpt_allowed(prompt)):
            return outcome(_REFUSED, "privacy_blocked")
    except Exception:
        return outcome(_REFUSED, "privacy_blocked")

    ledger = FrontierAllowance()
    try:
        budget = ledger.reserve(provider, request_id=request_id,
                                payload_sha256=hashlib.sha256(prompt.encode()).hexdigest())
        record_usage(budget)
        if budget["reason"]:
            return outcome(_REFUSED, budget["reason"])
        if not ledger.settle(request_id, send=True):
            usage.clear()
            record_usage(ledger.status(provider))
            return outcome(_REFUSED, "revoked_or_expired")
    except (OSError, sqlite3.Error):
        return outcome(_REFUSED, "ledger_unavailable")
    try:
        reply, model = _request(provider, prompt, request_id)
    except _Failure as failure:
        if failure.pre_send:
            try:
                ledger.release_failed_connect(request_id)
                usage.clear()
                record_usage(ledger.status(provider))
            except (OSError, sqlite3.Error):
                return outcome(_ROUTE, "connection_refused_refund_failed")
        return outcome(failure.category, failure.reason)
    except TimeoutError:
        return outcome(_ROUTE, "timeout")
    except (OSError, http.client.HTTPException):
        return outcome(_ROUTE, "proxy_unreachable")
    if (type(reply) is not str or type(model) is not str
            or not re.fullmatch(r"[a-zA-Z0-9._-]{1,128}", model)
            or re.search(r"[\ud800-\udfff]", reply)):
        return outcome(_CONTENT, "malformed_reply")
    if not _visible(reply):
        return outcome(_CONTENT, "empty_reply")
    from core.dispatcher.fresh_containment import strip_markers

    text = strip_markers(reply)
    receipt = outcome("results", model=model)
    window = _window(receipt, text, 0)
    # A later token fit can shorten even a complete first window.
    with _page_lock:
        _pages[(os.getpid(), provenance_class(), request_id)] = (receipt, text)
        if len(_pages) > 16:
            _pages.popitem(last=False)
    return window
