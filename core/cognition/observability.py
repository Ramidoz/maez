# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""
observability.py — thin Langfuse-wrapping abstraction for tracing
Maez's brain_loop and Telegram surface turns.

Design goals:
  1. Zero hard dependency on Langfuse. If the package is missing OR
     the LANGFUSE_PUBLIC_KEY env var isn't set, every call degrades
     to a silent no-op. The daemon ships and runs safely without
     anyone needing a Langfuse account.
  2. Vendor-swappable. All call sites in brain_loop / maez_adapter go
     through this module's API — `observe_turn`, `TurnContext.llm_call`,
     `TurnContext.tool_call`, `TurnContext.event`, `TurnContext.update`.
     Swapping Langfuse for LangSmith / Helicone / a local SQLite tracer
     means rewriting this module only.
  3. Silent on failure. If the Langfuse SDK raises (network blip, bad
     creds, etc.), we catch and continue. An observability failure
     must never break a Telegram turn.

Targets langfuse v4+ SDK (observation-based API, not the v2 trace/span
API). v4 dropped `client.trace()` in favor of `start_observation(...)`
with an `as_type` discriminator ("agent", "generation", "tool", etc.)
and child observations via the returned span's own `start_observation`
method. That shape maps cleanly onto Maez's turn/llm/tool hierarchy
and avoids OpenTelemetry context-var juggling across the executor
thread that brain_loop runs in.

Env vars consumed:
  LANGFUSE_PUBLIC_KEY  — required to activate (default off)
  LANGFUSE_SECRET_KEY  — required to activate
  LANGFUSE_HOST        — optional, defaults to https://cloud.langfuse.com
"""
from __future__ import annotations

import logging
import os
from asyncio import CancelledError
from contextlib import contextmanager
from ipaddress import ip_address
from threading import Lock
from typing import Any, Optional
from urllib.parse import urlsplit

logger = logging.getLogger("maez.observability")

_client_cache: dict[str, Any] = {}
_FAILED = object()


def _env_active() -> bool:
    return bool(
        os.environ.get("LANGFUSE_PUBLIC_KEY")
        and os.environ.get("LANGFUSE_SECRET_KEY")
    )


def _configured_destination(host):
    """Classify the actual constructor argument, not the SDK's network peer."""
    try:
        url = urlsplit(host)
        if url.scheme not in ("http", "https") or not url.hostname or url.username or url.password:
            return "unknown"
        if url.hostname == "localhost":
            return "unknown"
        try:
            if ip_address(url.hostname).is_loopback:
                return "loopback_configured"
        except ValueError:
            pass
        return "nonlocal_configured"
    except (TypeError, ValueError):
        return "unknown"


def _remember_client(client, setup, destination):
    _client_cache.update(client=client, observation=(client, setup, destination))
    return client


def cached_trace_readiness():
    """Report existing constructor evidence without invoking _get_client."""
    snapshot = _client_cache.get("observation")
    if snapshot is None:
        setup = destination = standing = "unknown"
    else:
        _, setup, destination = snapshot
        standing = "cached_initialization"
    return {"destination": destination, "setup": setup, "standing": standing,
            "scoped_guard_available": True, "remote_receipt": "unknown"}


def _get_client():
    if "client" in _client_cache:
        return _client_cache["client"]
    if not _env_active():
        return _remember_client(None, "disabled", "disabled")
    try:
        from langfuse import Langfuse
    except Exception as e:
        logger.debug("langfuse import failed, observability off: %s", e)
        return _remember_client(None, "sdk_unavailable", "unknown")
    host = (os.environ.get("LANGFUSE_HOST") or os.environ.get("LANGFUSE_BASE_URL")
            or "https://cloud.langfuse.com")
    destination = _configured_destination(host)
    try:
        # Accept LANGFUSE_BASE_URL OR LANGFUSE_HOST — Langfuse's docs
        # use both names across different examples, and the regional
        # endpoints (us.cloud.langfuse.com, eu.cloud.langfuse.com)
        # must be passed whole. Default to the global hub only when
        # neither is set.
        client = Langfuse(
            public_key=os.environ["LANGFUSE_PUBLIC_KEY"],
            secret_key=os.environ["LANGFUSE_SECRET_KEY"],
            host=host,
        )
    except Exception as e:
        logger.debug("langfuse client init failed: %s", e)
        return _remember_client(None, "init_error", destination)
    return _remember_client(client, "ready", destination)


class _TraceEvidence:
    """Bounded per-turn SDK evidence. Contains no payload or destination URL."""

    def __init__(self, client):
        cached, setup, destination = _client_cache.get("observation", (_FAILED, "unknown", "unknown"))
        self._fields = {
            "destination": destination if cached is client else "unknown",
            "setup": setup if cached is client else "unknown",
            "root": "not_attempted", "finish": "not_attempted", "flush": "not_attempted",
            "held": 0, "sdk_enter": 0, "sdk_accept": 0,
            "end_enter": 0, "child_end": 0, "sdk_error": 0,
            "close": "open", "remote_receipt": "unknown",
        }
        self._lock = Lock()

    def _increment(self, field):
        if self._fields[field] < 255:
            self._fields[field] += 1
        else:
            self._fields["counts_capped"] = True

    def view(self):
        with self._lock:
            return dict(self._fields)

    def allow_payload(self, book):
        with self._lock:
            if self._fields["close"] != "open":
                return False
            if not book.trace_scoped:
                return True
            try:
                from core.egress.gate import EgressRequest, EgressSegment, decide_egress
                decision = decide_egress(EgressRequest(
                    "automatic_trace_export", self._fields["destination"],
                    [EgressSegment("", "unclassified", "owner_linux_flow", False)],
                    "observability", "scoped-turn",
                ))
                # An SDK configured host has no proved grant/transport binding.
                # A permissive policy result alone would not supply that binding.
                self._fields["hold"] = "egress_block" if decision.decision == "block" else "route_unbound"
            except Exception:
                self._fields["hold"] = "egress_unavailable"
            self._increment("held")
            return False

    def step(self, phase, status):
        with self._lock:
            if phase in ("root", "finish", "flush"):
                self._fields[phase] = status
            if status == "error":
                self._increment("sdk_error")
            if status == "returned" and phase in ("child_start", "update"):
                self._increment("sdk_accept")
            if status == "entered" and phase in ("child_start", "update"):
                self._increment("sdk_enter")
            if status == "entered" and phase == "child_end":
                self._increment("end_enter")
            if status == "returned" and phase == "child_end":
                self._increment("child_end")

    def close(self, outcome):
        with self._lock:
            self._fields["close"] = outcome


def _sdk_step(evidence, phase, operation):
    if evidence is not None:
        evidence.step(phase, "entered")
    try:
        result = operation()
    except Exception as exc:
        if evidence is None:
            logger.debug("langfuse %s failed: %s", phase, exc)
        else:
            evidence.step(phase, "error")
        return _FAILED
    except BaseException:
        if evidence is not None:
            evidence.step(phase, "interrupted")
        raise
    if evidence is not None:
        evidence.step(phase, "returned")
    return result


class _NoopTurn:
    def llm_call(self, **kwargs) -> None:
        return None

    def tool_call(self, **kwargs) -> None:
        return None

    def event(self, name: str, payload: Optional[dict] = None) -> None:
        return None

    def update(self, **kwargs) -> None:
        return None


class _ActiveTurn:
    """Real TurnContext backed by a Langfuse v4 root observation.
    Child observations are created on the root via start_observation
    (which returns concrete LangfuseSpan/LangfuseGeneration/etc.
    objects depending on as_type). We end each child explicitly;
    the root is ended in observe_turn's finally block."""

    def __init__(self, root, book=None, evidence=None) -> None:
        self._root = root
        self._book = book
        self._evidence = evidence

    def _allow(self):
        return self._evidence is None or self._evidence.allow_payload(self._book)

    def _child(self, start):
        if not self._allow():
            return
        span = _sdk_step(self._evidence, "child_start", start)
        if span is not _FAILED:
            _sdk_step(self._evidence, "child_end", lambda: span.end())

    def llm_call(
        self,
        *,
        name: str,
        model: str,
        input: Any,
        output: Any,
        metadata: Optional[dict] = None,
    ) -> None:
        # A later planner/synthesis prompt can include the same tool page.
        if isinstance(input, list) and any(
            isinstance(message, dict) and isinstance(message.get("content"), str)
            and "[source=CONSULT_FRONTIER digest=" in message["content"] for message in input
        ):
            input = "[frontier evidence omitted]"
        self._child(lambda: self._root.start_observation(
            as_type="generation", name=name, model=model, input=input,
            output=output, metadata=metadata or {},
        ))

    def tool_call(
        self,
        *,
        name: str,
        params: Any,
        output: Any,
        ok: bool,
        metadata: Optional[dict] = None,
    ) -> None:
        if name == "consult_frontier":
            params, output = {}, "[frontier evidence omitted]"
        self._child(lambda: self._root.start_observation(
            as_type="tool", name=name, input=params, output=output,
            metadata={"ok": ok, **(metadata or {})},
        ))

    def event(
        self, name: str, payload: Optional[dict] = None
    ) -> None:
        """v4 has no distinct event primitive — record as a short span
        with input=payload. Call sites treat it as fire-and-forget."""
        self._child(lambda: self._root.start_observation(
            as_type="span", name=f"event:{name}", input=payload or {},
        ))

    def update(
        self, *, output: Any = None, metadata: Optional[dict] = None
    ) -> None:
        if self._allow():
            _sdk_step(self._evidence, "update",
                      lambda: self._root.update(output=output, metadata=metadata or {}))


@contextmanager
def observe_turn(
    name: str,
    *,
    input: Any = None,
    metadata: Optional[dict] = None,
    flow_book=None,
):
    """Context manager yielding a TurnContext. Always safe to use —
    no-op when Langfuse is off, real trace when it's on. SDK errors
    are swallowed so observability never breaks the caller."""
    client = _get_client()
    evidence = _TraceEvidence(client) if flow_book is not None else None
    if evidence is not None:
        flow_book.trace = evidence
    root = _FAILED
    outcome = "closed"
    try:
        if client is not None and (evidence is None or evidence.allow_payload(flow_book)):
            root = _sdk_step(evidence, "root", lambda: client.start_observation(
                as_type="agent", name=name, input=input, metadata=metadata or {}))
        yield _NoopTurn() if root is _FAILED else _ActiveTurn(root, flow_book, evidence)
    except CancelledError:
        outcome = "cancelled"
        raise
    except BaseException:
        outcome = "error"
        raise
    finally:
        if evidence is not None:
            evidence.close(outcome)
        # Existing lifecycle for the already opened, pre-scope root. No
        # protected fields were given to the SDK, including on other turns' flush.
        if root is not _FAILED:
            _sdk_step(evidence, "finish", lambda: root.end())
            _sdk_step(evidence, "flush", lambda: client.flush())
