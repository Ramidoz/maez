# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""
core/llm_client.py — Session 11n, staging pivot.

Thin wrapper that dispatches LLM chat calls to either the existing Ollama
backend or a llama-cpp-python OpenAI-compatible server, gated by the
environment variable MAEZ_LLM_BACKEND.

Purpose
=======
Session 11n begins the llama.cpp migration pivot (see the 11n plan). The
wrapper lets us flip a single conversational surface over to llama.cpp's
server mode without touching Ollama-backed paths. When MAEZ_LLM_BACKEND is
unset or set to 'ollama', calls pass through to ollama.chat() unchanged.
When set to 'llamacpp', calls hit the OpenAI-compatible llama-server on
http://127.0.0.1:8080/v1.

Safety contract
===============
- Defaults to Ollama. A missing env var does NOT flip the backend.
- Returns a lightweight response object with the same shape for both
  backends: .message.content (string), .message.thinking (string or None).
  Consumers that only read .message.content work unchanged across backends.
- Never raises on backend-level errors — bubbles them up via a BackendError
  exception the caller can handle the same way it already handles Ollama
  failures.
- No global state. No import-time side effects beyond the module-level
  OpenAI client singleton, which is only created if llama.cpp is requested.

Staging-only
============
- Not imported by daemon/maez_daemon.py (the daemon continues to call
  ollama.chat directly in 11n).
- Only the fast-lane adapter in skills/web_interface.py uses this wrapper
  in 11n. Other conversational surfaces migrate in 11o.
"""

from __future__ import annotations

import logging
import math
import collections.abc as _abc
import datetime as _dt
import functools
import sys
import time as _time
import hashlib
import weakref

import json
import os
import re
import socket as _socket
import threading
import time
import urllib.request
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Optional
from urllib.parse import urlparse

from core.model_config import BACKEND_LLAMACPP, BACKEND_OLLAMA

# ── backend selection ────────────────────────────────────────────────
# Legacy export. Runtime call paths use _llamacpp_base_url() so endpoint
# changes are resolved per call.
LLAMACPP_BASE_URL = os.environ.get('MAEZ_LLAMACPP_URL', 'http://127.0.0.1:8080/v1')
# Session 11p: bumped from qwen2.5-3b to gemma-4-26b after the source-built
# CUDA llama-server proved gemma-4-26B-A4B runs at ~133 tok/s on RTX 4090
# with continuous batching + prompt cache. This alias must match the --alias
# flag passed to llama-server at launch, or be ignored (llama-server accepts
# any string when only one model is loaded).
from core.model_config import PRIMARY_BASE_URL as _PRIMARY_BASE_URL
from core.model_config import PRIMARY_MODEL as _PRIMARY_MODEL

logger = logging.getLogger(__name__)
PRIMARY_BASE_URL = _PRIMARY_BASE_URL
PRIMARY_MODEL = _PRIMARY_MODEL
# MAEZ_LLAMACPP_MODEL is a legacy override; prefer MAEZ_PRIMARY_MODEL via model_config.
LLAMACPP_MODEL    = os.environ.get('MAEZ_LLAMACPP_MODEL', _PRIMARY_MODEL)

# Gemma-4 / llama.cpp special tokens that should never be forwarded as
# literal user/system content to the OpenAI-compatible chat endpoint.
# If they leak into live prompts, llama-server's jinja chat template can
# misparse them and return 500s like "Failed to parse input at pos ...".
#
# The `<|...|>` middle segment excludes `<` and `>` (not just `|`) so the
# regex can't cross the asymmetric Gemma-native tool-call delimiters
# `<|tool_call>call:NAME{...}<tool_call|>`. Without the `<>` exclusions
# the greedy match would span from the opening `<|` of `<|tool_call>` to
# the closing `|>` of `<tool_call|>` and delete the entire tool-call body
# in between — silently destroying the LoRA's primary trained tool-call
# format. The Jarvis parser has an explicit branch for Gemma-native, and
# the sanitizer must leave it intact for that branch to ever fire.
_SPECIAL_TOKEN_RE = re.compile(
    r"<\|[^|<>]*\|>"
    r"|<start_of_turn>"
    r"|<end_of_turn>"
    r"|<maez_thought>"
    r"|</maez_thought>"
    r"|<bos>"
    r"|<eos>"
)

# Maez's own memory-framing markers. If any recalled content contains these
# (because the LLM once echoed the envelope into its output and the output got
# persisted), the outer <RECALLED>...</RECALLED> wrapper breaks — the model
# sees a stray close tag or a duplicate header and starts reading stale recall
# as live state. Strip them from content before re-wrapping.
_FRAMING_TOKEN_RE = re.compile(
    r"</?RECALLED\b[^>]*>"
    r"|=== (?:END )?PAST OBSERVATIONS[^=]*===",
    re.IGNORECASE,
)


def active_backend() -> str:
    """Return the currently selected backend name, defaulting to 'ollama'.

    Reads MAEZ_LLM_BACKEND at call time (not import time) so a flag flip
    picks up on the next request without requiring a process restart.
    """
    from core.model_config import active_backend as _active_backend

    return _active_backend()


def _props_url_for_base(base_url: str) -> str:
    base = str(base_url or "").rstrip("/")
    if base.endswith("/v1"):
        base = base[:-3].rstrip("/")
    return f"{base}/props"


def _llamacpp_props_url() -> str:
    return _props_url_for_base(_llamacpp_base_url())


def _llamacpp_base_url() -> str:
    from core.model_config import llamacpp_base_url_from_env

    return llamacpp_base_url_from_env()


def _props_model_alias(url: str, *, timeout_s: float) -> str | None:
    with urllib.request.urlopen(url, timeout=timeout_s) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    alias = payload.get("model_alias")
    if alias:
        return str(alias)
    model_path = payload.get("model_path")
    if model_path:
        return str(model_path).rsplit("/", 1)[-1]
    return None


def served_model_alias(*, default: str | None = None, timeout_s: float = 1.0) -> str:
    """Return the actually served model alias for telemetry.

    This is observational only: it does not affect routing. OpenAI-compatible
    llama-server deployments can ignore the requested model label when one
    model is loaded, so telemetry reads `/props` to report the resident alias
    when that endpoint is available.
    """
    fallback = default or LLAMACPP_MODEL
    primary_props_url = _props_url_for_base(PRIMARY_BASE_URL)
    try:
        alias = _props_model_alias(primary_props_url, timeout_s=timeout_s)
        if alias:
            return alias
    except Exception:
        pass

    if active_backend() != BACKEND_LLAMACPP:
        return fallback
    try:
        alias = _props_model_alias(_llamacpp_props_url(), timeout_s=timeout_s)
        if alias:
            return alias
    except Exception:
        return "llamacpp:unknown"
    return "llamacpp:unknown"


class BackendError(Exception):
    """Raised on any underlying backend failure. Callers should handle this
    the same way they already handle ollama exceptions."""


class OwnerReplyTruncated(BackendError):
    """Generation ended at length without an answer or an eligible retry."""


class LlamaCppContextRejected(BackendError):
    """Capacity reported by the local server before a completion began."""

    status = 400

    def __init__(self, prompt_tokens: int, context_tokens: int):
        self.prompt_tokens = prompt_tokens
        self.context_tokens = context_tokens
        super().__init__(
            f"llamacpp non-200: 400 (exceed_context_size_error; "
            f"n_prompt_tokens={prompt_tokens} n_ctx={context_tokens})"
        )


_REJECTION_LIMIT_BYTES = 8192
_REJECTION_READ_SECONDS = 0.25
_LOCAL_REJECTION_WITNESS = object()


def local_rejection_observation(error):
    """Export only facts attested by the admitted raw-socket path."""
    if (type(error) is LlamaCppContextRejected
            and getattr(error, "_local_rejection_witness", None) is _LOCAL_REJECTION_WITNESS):
        return error._local_rejection_facts.copy()
    return None


class _RejectionBody:
    """Bounded HTTP error framing. Never interprets completion/SSE bytes."""

    def __init__(self, buffered: bytearray, receive):
        if len(buffered) > _REJECTION_LIMIT_BYTES:
            raise ValueError
        self._buf = buffered
        self._left = _REJECTION_LIMIT_BYTES - len(buffered)
        self._receive = receive

    def _read(self) -> bool:
        if not self._left:
            raise ValueError
        data = self._receive(self._left)
        self._left -= len(data)
        self._buf.extend(data)
        return bool(data)

    def _line(self) -> bytes:
        while (end := self._buf.find(b"\r\n")) < 0:
            if not self._read():
                raise ValueError
        line = bytes(self._buf[:end])
        del self._buf[:end + 2]
        return line

    def _exact(self, size: int) -> bytes:
        if size > len(self._buf) + self._left:
            raise ValueError
        while len(self._buf) < size:
            if not self._read():
                raise ValueError
        result = bytes(self._buf[:size])
        del self._buf[:size]
        return result

    def json_bytes(self) -> bytes:
        headers = {}
        while line := self._line():
            field = re.fullmatch(rb"([A-Za-z0-9_-]+):([\t -~]*)", line)
            if field is None:
                raise ValueError
            name, value = field.groups()
            name = name.lower()
            if name in (b"content-type", b"content-encoding",
                        b"content-length", b"transfer-encoding"):
                if name in headers:
                    raise ValueError
                headers[name] = value.strip().lower()
        if not re.fullmatch(rb"application/json(?:[ \t]*;[ \t]*charset=utf-8)?",
                            headers.get(b"content-type", b"")):
            raise ValueError
        if headers.get(b"content-encoding", b"identity") != b"identity":
            raise ValueError
        length = headers.get(b"content-length")
        transfer = headers.get(b"transfer-encoding")
        if transfer is not None:
            if transfer != b"chunked" or length is not None:
                raise ValueError
            body = self._chunks()
        elif length is not None:
            if not re.fullmatch(rb"[0-9]{1,5}", length):
                raise ValueError
            body = self._exact(int(length))
        else:
            # The request asks for Connection: close. EOF is required here.
            while self._read():
                pass
            return bytes(self._buf)
        if self._buf:
            raise ValueError
        return body

    def _chunks(self) -> bytes:
        body = bytearray()
        while True:
            line = self._line()
            if not re.fullmatch(rb"[0-9A-Fa-f]{1,4}", line):
                raise ValueError
            size = int(line, 16)
            if not size:
                # No extension or trailer fields are needed for this route.
                if self._line():
                    raise ValueError
                return bytes(body)
            body.extend(self._exact(size))
            if self._exact(2) != b"\r\n":
                raise ValueError


def _unique_json_fields(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError
    return result


def _reject_json_constant(_constant):
    raise ValueError


def _capacity_rejection(buffered: bytearray, receive) -> LlamaCppContextRejected | None:
    try:
        body = _RejectionBody(buffered, receive).json_bytes()
        obj = json.loads(body.decode("utf-8"), object_pairs_hook=_unique_json_fields,
                         parse_constant=_reject_json_constant)
        error = obj.get("error") if isinstance(obj, dict) else None
        if not isinstance(error, dict) or error.get("type") != "exceed_context_size_error":
            return None
        code = error.get("code")
        prompt, capacity = error.get("n_prompt_tokens"), error.get("n_ctx")
        if (type(code) is int and code == 400 and type(prompt) is int
                and type(capacity) is int and 0 < capacity <= prompt <= 2**31 - 1):
            return LlamaCppContextRejected(prompt, capacity)
    except (OSError, ValueError, RecursionError):
        pass  # The status is still the first failure. Never propagate body/parse errors.
    return None


@dataclass
class _LlmMessage:
    content: str
    thinking: Optional[str] = field(default=None, repr=False)


@dataclass
class _LlmResponse:
    """Minimal ollama.ChatResponse-shaped object so consumers can call
    resp.message.content without caring which backend produced it."""
    message: _LlmMessage
    server_prompt_ms: Optional[int] = None
    finish_reason: Optional[str] = None
    backend: Optional[str] = None
    thinking_suppressed: Optional[bool] = None
    # 2026-09-03. What the RESPONDING SERVER says it is, taken from the
    # response itself — not the model name we asked for. Requesting a
    # stale alias returns the served model here, so this is the only
    # honest answer to "which brain produced this". None when the
    # backend does not say; consumers must render that as unknown and
    # must never substitute the configured label.
    model_served: Optional[str] = None
    # 2026-09-02 cognitive ancestry. Identity of the gateway-governed
    # inference pass that produced this response, "" when ancestry is
    # off or the call bypassed the gateway. Lets the producer that
    # PARSES this output into actions attach descendants by artifact
    # flow rather than by timing.
    pass_id: str = ""
    experience_control_removed: bool = False
    experience_step: Any = None
    experience_quiet: bool = False
    prompt_tokens: Optional[int] = None
    completion_tokens: Optional[int] = None


class _ReasoningSplit:
    """Recognize a single leading reasoning block, never edit the visible suffix."""

    _opening = "<think>"
    _closing = "</think>"
    _close_tag = re.compile(_closing, re.IGNORECASE | re.ASCII)

    def __init__(self, *, allow_prefill=False):
        self._prefilled = allow_prefill
        self._state = "start"
        self._pending = ""
        self._hidden: list[str] = []

    @property
    def thinking(self) -> str | None:
        return "".join(self._hidden) or None

    def feed(self, content: str, reasoning=None, *, final=False) -> str:
        if isinstance(reasoning, str) and reasoning:
            self._hidden.append(reasoning)
            # The server already separated native reasoning.
            self._prefilled = False
        if self._state == "visible":
            return content
        text, self._pending = self._pending + content, ""
        if self._state == "start":
            first = text.lstrip()
            head = first[:len(self._opening)].lower()
            if head == self._opening:
                text = first[len(self._opening):]
            elif not final and self._opening.startswith(head):
                self._pending = text
                return ""
            elif self._prefilled is None and first:
                # A bare prefix might belong to an opener in the template.
                # Never pass ambiguous text to the router or occurrence archive.
                raise BackendError("thinking prefill unknown for unframed response")
            elif not self._prefilled:
                self._state = "visible"
                return text
            self._state = "hidden"

        # Hold only a possible split delimiter. No nesting or rescanning
        # after the first close, even if a script literally begins with a tag.
        end = self._close_tag.search(text)
        if end is not None:
            self._hidden.append(text[:end.start()])
            self._state = "visible"
            return text[end.end():]
        if not final:
            start = text.rfind("<")
            if start >= 0 and self._closing.startswith(text[start:].lower()):
                self._pending, text = text[start:], text[:start]
        if text:
            self._hidden.append(text)
        return ""


def visible_content(text: str) -> str:
    """Split raw legacy text with no template prefill evidence."""
    return _ReasoningSplit().feed(text, final=True)


class _StreamActivity:
    """No timer thread. Only model text can renew a generation heartbeat."""

    def __init__(self, notify, idle_s):
        self.notify = notify
        self.idle_s = idle_s
        self.last_token = self.last_notice = _time.monotonic()

    def token(self):
        now = self.last_token = _time.monotonic()
        if self.notify is not None and now - self.last_notice >= 15.0:
            self.last_notice = now
            self.notify()


class _LlamaCppStreamParser:
    """Incremental HTTP/1.1 chunked SSE parser for llama-server streaming."""

    def __init__(self, *, project_rejection: bool = False, allow_prefill: bool = False, activity=None):
        self._activity = activity
        self._buf = bytearray()
        self._project_rejection = project_rejection
        self.context_rejection_pending = False
        self.sse_done = False
        self.terminal_reasons = []
        self.output_limited = False
        self.reasoning = _ReasoningSplit(allow_prefill=allow_prefill)
        self.content_after_finish = False
        self.unbound_choice = False
        self._reply_id: str | None = None
        self._phase = "status"
        self._chunk_left = 0
        self._sse = bytearray()
        self._yielded = False
        self.cancelled = False
        self.server_prompt_ms: int | None = None
        # Ancestry frames. `served_model` is what the SERVER reported in
        # its chunks — never the config label. `raw_chunks` are the
        # visible chunk contents BEFORE `_strip_special_tokens`. Neither
        # native nor inline private reasoning belongs in the archive.
        self.served_model: str = ""
        self.raw_chunks: list[str] = []
        # Token counts exactly as the server reported them. A count it did not report is absent.
        self.reported_counts: dict[str, int | None] = {}

    @property
    def done(self) -> bool:
        return self._phase == "done"

    def feed(self, data: bytes) -> list[str]:
        if data:
            self._buf.extend(data)
        tokens: list[str] = []
        advanced = True
        while advanced and self._phase != "done":
            advanced = False
            if self._phase == "status":
                advanced = self._parse_status()
            elif self._phase == "headers":
                advanced = self._parse_header_line()
            elif self._phase == "size":
                advanced = self._parse_chunk_size()
            elif self._phase == "body":
                advanced = self._parse_chunk_body()
            elif self._phase == "trailer":
                advanced = self._parse_chunk_trailer()
            tokens.extend(self._drain_sse())
        if self.done and not self.cancelled:
            tail = self.reasoning.feed("", final=True)
            if tail:
                self.raw_chunks.append(tail)
                visible = _strip_special_tokens(tail)
                if visible:
                    tokens.append(visible)
                    self._yielded = True
        if (self.done and not self._yielded and not self.cancelled
                and not self.context_rejection_pending and not self.output_limited):
            raise BackendError("llamacpp empty stream")
        return tokens

    def _parse_status(self) -> bool:
        idx = self._buf.find(b"\r\n")
        if idx < 0:
            return False
        line = bytes(self._buf[:idx])
        del self._buf[: idx + 2]
        parts = line.split(b" ", 2)
        code = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0
        if code != 200:
            if self.cancelled:
                self._phase = "done"
                return True
            if (code == 400 and self._project_rejection
                    and re.fullmatch(rb"HTTP/1\.[01] 400(?: [\t -~]*)?", line)):
                self.context_rejection_pending = True
                self._phase = "done"
                return True
            raise BackendError(f"llamacpp non-200: {code}")
        self._phase = "headers"
        return True

    def _parse_header_line(self) -> bool:
        idx = self._buf.find(b"\r\n")
        if idx < 0:
            return False
        if idx == 0:
            del self._buf[:2]
            self._phase = "size"
            return True
        del self._buf[: idx + 2]
        return True

    def _parse_chunk_size(self) -> bool:
        idx = self._buf.find(b"\r\n")
        if idx < 0:
            return False
        size_line = bytes(self._buf[:idx]).split(b";", 1)[0].strip()
        del self._buf[: idx + 2]
        try:
            size = int(size_line, 16)
        except ValueError as exc:
            if self.cancelled:
                self._phase = "done"
                return True
            raise BackendError("llamacpp bad chunk size") from exc
        if size == 0:
            self._phase = "done"
        else:
            self._chunk_left = size
            self._phase = "body"
        return True

    def _parse_chunk_body(self) -> bool:
        if not self._buf:
            return False
        take = min(self._chunk_left, len(self._buf))
        self._sse.extend(self._buf[:take])
        del self._buf[:take]
        self._chunk_left -= take
        if self._chunk_left == 0:
            self._phase = "trailer"
        return True

    def _parse_chunk_trailer(self) -> bool:
        if len(self._buf) < 2:
            return False
        trailer = bytes(self._buf[:2])
        del self._buf[:2]
        if trailer != b"\r\n":
            if self.cancelled:
                self._phase = "done"
                return True
            raise BackendError("llamacpp bad chunk trailer")
        self._phase = "size"
        return True

    def _event_fields(self, pairs):
        # Preserve ordinary decoding, but duplicate fields cannot certify a reply.
        obj = dict(pairs)
        if len(pairs) != len(obj):
            self.unbound_choice = True
        return obj

    def _bind_response_event(self, data, choices) -> bool:
        """Bind choice events and report whether to retain this event's metadata."""
        # Only choices can establish the identity of the reply. Servers
        # that omit IDs throughout still report usage in a final empty chunk.
        reply_id = data.get("id", "")
        valid_id = type(reply_id) is str and ("id" not in data or bool(reply_id.strip()))
        if choices:
            if valid_id and self._reply_id is None:
                self._reply_id = reply_id
            elif not valid_id or self._reply_id != reply_id:
                self.unbound_choice = True
        return not self.sse_done and valid_id and self._reply_id == reply_id

    def _drain_sse(self) -> list[str]:
        tokens: list[str] = []
        while True:
            idx = self._sse.find(b"\n\n")
            if idx < 0:
                break
            event = bytes(self._sse[:idx])
            del self._sse[: idx + 2]
            for line in event.split(b"\n"):
                line = line.strip()
                if not line.startswith(b"data:"):
                    continue
                payload = line[len(b"data:") :].strip()
                if payload == b"[DONE]":
                    self.sse_done = True
                    self._phase = "done"
                    continue
                try:
                    data = json.loads(payload, object_pairs_hook=self._event_fields)
                    choices = data.get("choices") or ()
                    matched = self._bind_response_event(data, choices)
                    if matched and not self.served_model:
                        _m = data.get("model")
                        if isinstance(_m, str) and _m:
                            self.served_model = _m
                    timings = data.get("timings")
                    if matched and isinstance(timings, dict) and timings.get("prompt_ms") is not None:
                        try:
                            self.server_prompt_ms = int(float(timings["prompt_ms"]))
                        except (TypeError, ValueError):
                            pass
                    if matched:
                        for group, names in (("timings", ("prompt_n", "predicted_n")),
                                             ("usage", ("prompt_tokens", "completion_tokens"))):
                            block = data.get(group)
                            if isinstance(block, dict):
                                for name in names:
                                    if type(block.get(name)) is int and block[name] >= 0:
                                        key = group + "." + name
                                        previous = self.reported_counts.setdefault(key, block[name])
                                        if previous != block[name]:
                                            self.reported_counts[key] = None
                    already_finished = bool(self.terminal_reasons)
                    for index, choice in enumerate(choices):
                        # A later stop for choice zero cannot authenticate a
                        # different or ambiguous reply collected earlier.
                        if (len(choices) != 1 or type(choice) is not dict
                                or type(choice.get("index")) is not int or choice["index"] != 0):
                            self.unbound_choice = True
                        marker = choice.get("finish_reason") if type(choice) is dict else None
                        if marker is not None:
                            # Even a server omitting the choice index can signal
                            # truncation. Never weaken _ordinary_terminal's proof.
                            if index == 0 and marker == "length" and not self.sse_done:
                                self.output_limited = True
                            valid = (not self.sse_done and type(choice.get("index")) is int
                                     and choice["index"]==0 and type(marker) is str)
                            if self.terminal_reasons:
                                self.terminal_reasons[:] = ["unknown"]
                            else:
                                self.terminal_reasons.append(marker if valid else "unknown")
                    content, reasoning = _openai_stream_parts(data)
                    if not isinstance(content, str) or not isinstance(reasoning, str):
                        raise BackendError("llamacpp malformed SSE text")
                    visible = self.reasoning.feed(content, reasoning)
                except BackendError:
                    raise
                except Exception as exc:
                    if self.cancelled:
                        return tokens
                    raise BackendError("llamacpp malformed SSE json") from exc
                if content or reasoning:
                    if self._activity and not (already_finished or self.sse_done or self.cancelled):
                        self._activity.token()
                    if already_finished:
                        self.content_after_finish = True
                    if self.sse_done:
                        self.terminal_reasons[:] = ["unknown"]
                if visible:
                    self.raw_chunks.append(visible)
                content = _strip_special_tokens(visible)
                if content:
                    self._yielded = True
                    tokens.append(content)
        return tokens


def _openai_stream_parts(data: dict) -> tuple[str, str]:
    choices = data.get("choices") or ()
    if not choices:
        return "", ""
    first = choices[0] or {}
    delta = first.get("delta") or {}
    message = first.get("message") or {}
    return (
        delta.get("content") or message.get("content") or "",
        delta.get("reasoning_content") or message.get("reasoning_content") or "",
    )


def _connect_llamacpp_socket(
    base_url: str,
    body: bytes,
    *,
    timeout_s: float = 90,
    request_deadline=None,
    investigation=None,
    information_wire=None,
):
    parsed = urlparse(base_url)
    from core.routing.cancellable_brain_call import BrainPreempted
    from core.learning import attended_workbench_trial as _aw
    _workbench = _aw.current()
    if _workbench is not None:
        _workbench.check()
        if _workbench.fixture:
            raise _aw.Hold('TEST_ONLY_NO_REAL_SOCKET')
        if (parsed.scheme != 'http' or parsed.hostname != '127.0.0.1'
                or parsed.port != 8080 or parsed.path.rstrip('/') != '/v1'
                or parsed.username or parsed.password or parsed.query or parsed.fragment
                or _workbench.inflight is None):
            raise _aw.Hold('ATTENDED_EXACT_LOOPBACK_TRANSPORT')
        timeout_s = min(timeout_s, _workbench.inflight['deadline'] - _workbench.clock())
        if timeout_s <= 0:
            raise _aw.Hold('ATTENDED_CONNECT_DEADLINE')
    from core.learning.technical_trial import current as _trial_current, TrialRefused
    _trial = _trial_current()
    if _trial is not None:
        _trial.check()
        if parsed.scheme != 'http' or parsed.hostname != '127.0.0.1':
            raise TrialRefused('trial requires numeric loopback socket transport')
        timeout_s = min(timeout_s, _trial.remaining(), 20)
    if parsed.scheme != "http":
        raise BackendError(f"socket transport requires http, got {parsed.scheme!r}")
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 80
    base_path = parsed.path.rstrip("/")
    path = f"{base_path}/chat/completions" if base_path else "/chat/completions"
    if investigation is not None:
        investigation.check_send()
        timeout_s = min(timeout_s, investigation.deadline-_time.monotonic())
        if timeout_s<=0:
            raise BackendError("investigation connect deadline")
    if request_deadline is not None:
        timeout_s = min(timeout_s, request_deadline - _time.monotonic())
        if timeout_s <= 0:
            raise BackendError("request connect deadline")
    try:
        if information_wire is not None:
            information_wire.connect_entered()
        sock = _socket.create_connection((host, port), timeout=timeout_s)
    except OSError as exc:
        raise BackendError(f"llamacpp socket connect failed: {exc!r}") from exc
    request_head = (
        f"POST {path} HTTP/1.1\r\n"
        f"Host: {f'[{host}]' if ':' in host else host}:{port}\r\n"
        "Authorization: Bearer llamacpp\r\n"
        "Content-Type: application/json\r\n"
        f"Content-Length: {len(body)}\r\n"
        "Connection: close\r\n\r\n"
    ).encode("utf-8")
    try:
        if _workbench is not None:
            remaining = _workbench.inflight['deadline'] - _workbench.clock()
            _workbench.check()
            if remaining <= 0:
                raise _aw.Hold('ATTENDED_SEND_DEADLINE')
            sock.settimeout(remaining)
        if _trial is not None:
            _trial.check()
            sock.settimeout(min(20, _trial.remaining()))
        if investigation is not None:
            investigation.check_send()
            remaining = investigation.deadline-_time.monotonic()
            if remaining<=0:
                raise BackendError("investigation send deadline")
            sock.settimeout(remaining)
        if request_deadline is not None:
            remaining = request_deadline - _time.monotonic()
            if remaining <= 0:
                raise BackendError("request send deadline")
            sock.settimeout(min(timeout_s, remaining))
        if information_wire is not None:
            information_wire.write_entered()
        sock.sendall(request_head + body)
        if information_wire is not None:
            information_wire.submitted()
    except (OSError, TrialRefused, _aw.Hold, ValueError, BackendError, BrainPreempted) as exc:
        try:
            sock.close()
        except OSError:
            pass
        if not isinstance(exc, OSError):
            raise
        raise BackendError(f"llamacpp socket send failed: {exc!r}") from exc
    return sock


def _strip_special_tokens(text: str) -> str:
    """Remove template/control tokens that break llama-server parsing."""
    if not text:
        return text
    return _SPECIAL_TOKEN_RE.sub("", text)


def _strip_framing_tokens(text: str) -> str:
    """Remove Maez's own memory-framing envelope markers from content."""
    if not text:
        return text
    return _FRAMING_TOKEN_RE.sub("", text)


class _LlamaCppSocketStream:
    """Ollama-shaped iterator backed by a raw socket cancellation handle."""

    def __init__(self, *, sock, deadline=None, project_rejection=False, allow_prefill=False, activity=None):
        self._activity = activity
        self._sock = sock
        self._deadline = deadline
        self._parser = _LlamaCppStreamParser(
            project_rejection=project_rejection, allow_prefill=allow_prefill, activity=activity
        )
        self._closed = False
        self._close_lock = threading.Lock()
        self._body_span_release = None

    def close(self):
        self._close(mark_cancelled=True)

    @property
    def server_prompt_ms(self) -> int | None:
        return self._parser.server_prompt_ms

    @property
    def served_model(self) -> str:
        return self._parser.served_model

    @property
    def raw_output(self) -> str:
        return "".join(self._parser.raw_chunks)

    def response_fields(self, content: str) -> dict:
        counts = self._parser.reported_counts
        return {
            "message": _LlmMessage(content, self._parser.reasoning.thinking),
            "finish_reason": _extract_stream_finish_reason(self),
            # timings.prompt_n excludes cached input and is not the full prompt.
            "prompt_tokens": counts.get("usage.prompt_tokens"),
            "completion_tokens": counts.get("usage.completion_tokens", counts.get("timings.predicted_n")),
        }

    def iter_public(self):
        """Expose terminal metadata even when generation ran out during reasoning."""
        yield from self
        fields = self.response_fields("")
        if fields["message"].thinking or fields["finish_reason"] == "length":
            yield _LlmResponse(**fields)

    def _close(self, *, mark_cancelled: bool) -> None:
        with self._close_lock:
            if self._closed:
                return
            self._closed = True
            if mark_cancelled:
                self._parser.cancelled = True
            try:
                self._sock.shutdown(_socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                self._sock.close()
            except OSError:
                pass
            release = self._body_span_release
            self._body_span_release = None
            if release is not None:
                release()

    def __iter__(self):
        return_observed = False
        try:
            while not self._parser.done:
                try:
                    stop = self._deadline
                    if self._activity is not None:
                        idle = self._activity.last_token + self._activity.idle_s
                        stop = idle if stop is None else min(idle, stop)
                    if stop is not None:
                        remaining = stop - _time.monotonic()
                        if remaining <= 0:
                            raise BackendError("llamacpp token or request deadline")
                        self._sock.settimeout(remaining)
                    data = self._sock.recv(65536)
                    if stop is not None and _time.monotonic() >= stop:
                        raise BackendError("llamacpp token or request deadline")
                except OSError as exc:
                    if self._closed:
                        return
                    raise BackendError("llamacpp socket read failed") from exc
                if not data:
                    if self._closed or self._parser.cancelled:
                        return
                    raise BackendError("llamacpp stream ended before DONE")
                return_observed = True
                for token in self._parser.feed(data):
                    yield _LlmResponse(
                        message=_LlmMessage(content=token, thinking=None)
                    )
                if self._parser.context_rejection_pending:
                    self._raise_rejection()
        finally:
            wire = getattr(self, "information_wire", None)
            if wire is not None:
                wire.finish(return_observed=return_observed, terminal=_ordinary_terminal(self))
            self._close(mark_cancelled=False)

    def _raise_rejection(self):
        try:
            now = _time.monotonic()
            read_timeout = self._sock.gettimeout()
            if read_timeout is None:
                read_timeout = _REJECTION_READ_SECONDS
            stop = now + min(read_timeout, _REJECTION_READ_SECONDS)
            if self._deadline is not None:
                stop = min(stop, self._deadline)

            def receive(size):
                remaining = stop - _time.monotonic()
                if remaining <= 0 or self._parser.cancelled:
                    raise TimeoutError
                self._sock.settimeout(remaining)
                return self._sock.recv(size)

            rejection = _capacity_rejection(self._parser._buf, receive)
            if rejection is not None and _time.monotonic() < stop and not self._parser.cancelled:
                from core.actions.execution_identity import current_turn_root
                from core.routing.brain_gateway import current_producer

                rejection._local_rejection_facts = {
                    "status": 400,
                    "type": "exceed_context_size_error",
                    "prompt_tokens": rejection.prompt_tokens,
                    "context_tokens": rejection.context_tokens,
                    "observed_at": _dt.datetime.now(_dt.timezone.utc).isoformat(),
                    "producer": current_producer(),
                    "turn_root": current_turn_root() or None,
                }
                rejection._local_rejection_witness = _LOCAL_REJECTION_WITNESS
                if hasattr(self, "ambient_feedback"):
                    rejection._rejected_feedback = self.ambient_feedback
                raise rejection
        except OSError:
            pass  # Socket closing or timing out cannot replace a received HTTP status.
        finally:
            self._parser._buf.clear()
        raise BackendError("llamacpp non-200: 400")


def sanitize_prompt_text(text: str) -> str:
    """Public helper for text that may be fed back into live prompts."""
    return _strip_framing_tokens(_strip_special_tokens(text))


def _sanitize_messages_for_llamacpp(messages: list[dict]) -> list[dict]:
    """Return a shallow-copied message list safe for llama-server.

    We only sanitize the local llama.cpp path so Ollama behavior remains
    unchanged. This keeps Maez's higher-level prompts intact while
    stripping the literal control tokens that have been observed to crash
    the request parser.
    """
    cleaned: list[dict] = []
    for msg in messages or []:
        if not isinstance(msg, dict):
            cleaned.append(msg)
            continue
        clone = dict(msg)
        content = clone.get("content")
        if isinstance(content, str):
            clone["content"] = _strip_special_tokens(content)
        cleaned.append(clone)
    return cleaned


# ── ollama path (no-op passthrough) ──────────────────────────────────
def _chat_ollama(
    model: str,
    messages: list[dict],
    stream: bool = False,
    think: Optional[bool] = None,
    options: Optional[dict] = None,
) -> Any:
    """Call ollama.chat directly. Returns ollama's native response object
    (same shape _LlmResponse imitates, so consumers don't need to adapt)."""
    import ollama
    kwargs: dict[str, Any] = {
        'model': model,
        'messages': messages,
        'stream': stream,
    }
    if think is not None:
        kwargs['think'] = think
    if options is not None:
        kwargs['options'] = options
    try:
        return ollama.chat(**kwargs)
    except Exception as e:
        raise BackendError(f'ollama chat failed: {e!r}') from e


def _ollama_options(options: Optional[dict]) -> Optional[dict]:
    if options is None:
        return None
    cleaned = dict(options)
    cleaned.pop('chat_template_kwargs', None)
    if cleaned.get('num_predict') is None:
        cleaned.pop('num_predict', None)
    return cleaned


# ── llamacpp path via OpenAI-compat client ───────────────────────────
_openai_client_singletons: dict[str, Any] = {}


def _normalize_openai_base_url(base_url: str) -> str:
    base = str(base_url or "").rstrip("/")
    if not base:
        base = "http://127.0.0.1:8080"
    if not base.endswith("/v1"):
        base = f"{base}/v1"
    return base


def _get_openai_client_for_base(base_url: str):
    """Lazy singleton for the OpenAI client pointed at llama-server. Only
    constructed when a llamacpp call actually happens, so the ollama path
    never imports or touches openai."""
    normalized = _normalize_openai_base_url(base_url)
    client = _openai_client_singletons.get(normalized)
    if client is None:
        from openai import OpenAI
        # llama-cpp-python's server accepts any api_key; we pass 'llamacpp'
        # as a non-empty placeholder because OpenAI client requires a value.
        client = OpenAI(
            base_url=normalized,
            api_key='llamacpp',
        )
        _openai_client_singletons[normalized] = client
    return client


def _get_openai_client():
    return _get_openai_client_for_base(_llamacpp_base_url())


def _thinking_suppressed(
    *,
    think: Optional[bool],
    options: Optional[dict],
) -> bool:
    try:
        return _chat_template_kwargs(think=think, options=options).get("enable_thinking") is False
    except Exception:
        return think is False


def _generation_limit(options: Optional[dict]) -> int | None:
    """Only an explicit positive num_predict requests a generation ceiling."""
    value = (options or {}).get("num_predict")
    limit = int(value) if value is not None else 0
    return limit if limit > 0 else None


def _reported_usage(usage, field: str) -> int | None:
    count = getattr(usage, field, None)
    return count if type(count) is int and count >= 0 else None


def _chat_openai_compat(
    *,
    base_url: str,
    backend_label: str,
    model: str,
    messages: list[dict],
    stream: bool = False,
    think: Optional[bool] = None,
    options: Optional[dict] = None,
    timeout_s: Optional[float] = None,
) -> _LlmResponse:
    from core.learning.technical_trial import current as _trial_current, TrialRefused
    if _trial_current() is not None:
        raise TrialRefused('direct classifier transport not qualified for trial')
    if stream:
        raise BackendError("direct OpenAI-compatible classifier calls must be non-streaming")

    client = _get_openai_client_for_base(base_url)
    messages = _sanitize_messages_for_llamacpp(messages)

    temperature = float((options or {}).get("temperature", 0.7))
    max_tokens = _generation_limit(options)

    extra_body: dict = {}
    merged = _chat_template_kwargs(think=think, options=options)
    if merged:
        extra_body['chat_template_kwargs'] = merged
    extra_body.update(_optional_sampling_extra(options))

    try:
        completion = client.chat.completions.create(
            model=model,
            messages=messages,
            temperature=temperature,
            **({"max_tokens": max_tokens} if max_tokens is not None else {}),
            extra_body=extra_body if extra_body else None,
            timeout=timeout_s,
        )
    except Exception as e:
        raise BackendError(f'{backend_label} chat failed: {e!r}') from e

    try:
        first = completion.choices[0]
        reasoning = _ReasoningSplit()
        content = reasoning.feed(
            first.message.content or '', getattr(first.message, "reasoning_content", None), final=True
        )
        usage = getattr(completion, "usage", None)
        finish_reason = str(getattr(first, 'finish_reason', '') or '')
        content = _strip_special_tokens(content)
    except Exception as e:
        raise BackendError(f'{backend_label} response parse failed: {e!r}') from e

    return _LlmResponse(
        message=_LlmMessage(content=content, thinking=reasoning.thinking),
        prompt_tokens=_reported_usage(usage, "prompt_tokens"),
        completion_tokens=_reported_usage(usage, "completion_tokens"),
        finish_reason=finish_reason,
        backend=backend_label,
        thinking_suppressed=_thinking_suppressed(think=think, options=options),
        model_served=(str(getattr(completion, "model", "") or "") or None),
    )


def _chat_llamacpp(
    model: str,
    messages: list[dict],
    stream: bool = False,
    think: Optional[bool] = None,
    options: Optional[dict] = None,
    timeout_s: Optional[float] = None,
    stream_progress=None,
    request_deadline=None,
) -> _LlmResponse:
    """Call llama.cpp's OpenAI-compatible server (source-built with CUDA
    since Session 11p) and adapt the response to the ollama shape that
    consumers expect.

    The `think` kwarg is ollama-style (top-level bool). An explicit bool
    is forwarded as `chat_template_kwargs.enable_thinking`.
    """
    if not stream:
        return _chat_openai_compat(
            base_url=_llamacpp_base_url(),
            backend_label=BACKEND_LLAMACPP,
            model=LLAMACPP_MODEL,
            messages=messages,
            stream=False,
            think=think,
            options=options,
            timeout_s=timeout_s,
        )

    # Map ollama options.temperature/num_predict to OpenAI kwargs.
    temperature = float((options or {}).get("temperature", 0.7))
    max_tokens = _generation_limit(options)

    # The llama-server ignores the 'model' field if only one model is
    # loaded, but OpenAI spec requires it. Use the configured default.
    effective_model = LLAMACPP_MODEL

    # Chat-template kwargs are model-specific quirks (enable_thinking,
    # tool-format toggles, etc.). They live in /etc/maez/model.env as
    # MAEZ_PRIMARY_CHAT_KWARGS JSON, so swapping to any model is a
    # config change, not a code change. When think is not None, we
    # merge in an enable_thinking override; otherwise we pass the
    # configured defaults verbatim. Any model that doesn't understand
    # a given kwarg will simply ignore it.
    from core.model_config import PRIMARY_CHAT_KWARGS as _cfg_kwargs
    extra_body: dict = {}
    if _cfg_kwargs or think is not None or (options and options.get('chat_template_kwargs')):
        merged = _chat_template_kwargs(think=think, options=options)
        if merged:
            extra_body['chat_template_kwargs'] = merged
    extra_body.update(_optional_sampling_extra(options))

    try:
        messages = _sanitize_messages_for_llamacpp(messages)
        return _start_llamacpp_stream(
            model=effective_model,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            extra_body=extra_body,
            timeout_s=timeout_s,
            stream_progress=stream_progress,
            request_deadline=request_deadline,
        ).iter_public()
    except Exception as e:
        raise BackendError(f'llamacpp chat failed: {e!r}') from e


def _start_llamacpp_stream(
    *,
    model: str,
    messages: list[dict],
    temperature: float,
    max_tokens: int | None,
    extra_body: dict,
    timeout_s: Optional[float] = None,
    history_ticket=None,
    experience=None,
    ambient_feedback=None,
    wake_frame=None,
    stream_progress=None,
    request_deadline=None,
    token_idle_s=None,
):
    if max_tokens is not None and max_tokens <= 0:
        max_tokens = None
    target_url = _llamacpp_base_url()
    offer = None
    investigation = getattr(experience, "investigation", None)
    followup = investigation is not None and investigation.step is not None
    if followup and model != investigation.model_requested:
        raise BackendError("investigation requested model changed")
    ordinary_ticket = history_ticket is None or getattr(history_ticket, "lease", None) is None
    # Historical observations cannot prove that a source is present NOW.
    # Exclude replay from notebook source checks and remeasure the actual
    # wire if a live observation was inserted. Never transform a lease.
    reframe = (wake_frame is not None and ordinary_ticket and investigation is None
               and (experience is not None or ambient_feedback is not None))
    if reframe:
        original_frame = messages
        messages = [messages[0], messages[-1]]
    delivered_plan = None
    feedback_prefix = None
    feedback_status = "ineligible"
    if (ambient_feedback is not None and ordinary_ticket and investigation is None
            and target_url.rstrip("/") == "http://127.0.0.1:8080/v1"
            and messages and messages[-1].get("role") == "user"):
        # Insert before the ordinary notebook's fit and source checks. Use
        # the same sanitizer as other local content. Never change a lease.
        from core.learning.ordinary_experience import PROMPT_BYTES_CAP, RuntimeScope, _fits_frame

        addition = "\n" + ambient_feedback.measurement + ambient_feedback.result
        safe = _strip_special_tokens(addition)
        prefix = messages[-1]["content"] + safe
        proposed = [*messages[:-1], dict(messages[-1], content=prefix)]
        # Use the ordinary notebook's existing additive budget. Leave the
        # complete allowance available, even for an optional notebook.
        reserve = " " * PROMPT_BYTES_CAP if experience is not None else ""
        # The plain fallback has the same priority as an ordinary action
        # result. The notebook can use whatever remains. It cannot add the
        # extra reference or the clock on this path.
        feedback_status = "capacity"
        if ambient_feedback.plain or _fits_frame(proposed, max_tokens, reserve):
            messages = proposed
            feedback_prefix = prefix
            feedback_status = "substituted"
            if (safe == addition and type(experience) is RuntimeScope
                    and experience.lane == "ambient" and experience.surface == "daemon_cycle"):
                # Each RuntimeScope is for one request. Never enter the
                # measurement, partial results or unsubmitted text as a source.
                experience.sources = experience.sources | {
                    "cycle_native_capability_result": ambient_feedback.result
                }
                from core.infra.env_flags import strict_env_flag

                if not ambient_feedback.plain and strict_env_flag("MAEZ_AMBIENT_RESULT_SOURCE_ENABLED"):
                    experience.ambient_feedback = ambient_feedback
    if experience is not None and ordinary_ticket and target_url.rstrip("/")=="http://127.0.0.1:8080/v1":
        try:
            planned = experience.prepare(messages, max_tokens)
            if planned is not None and sanitize_prompt_text(planned.packet)==planned.packet:
                messages = planned.messages(messages)
                delivered_plan = planned
                if planned.settles:
                    offer = planned
        except (OSError, RuntimeError, ValueError, TypeError, KeyError, StopIteration):
            pass  # Optional history cannot change the normal call on failure.
    if reframe:
        if delivered_plan is None and feedback_prefix is None:
            messages = original_frame
        else:
            fitted = wake_frame.final_frame(messages, delivered_plan)
            if fitted is None:
                # No delivery receipt for an optional addition that did not fit.
                messages, offer, feedback_prefix = original_frame, None, None
                feedback_status = "capacity"
            else:
                messages = fitted
    if followup:
        wanted = getattr(investigation.step, "output_tokens", None)
        if wanted is not None:
            if (type(wanted) is not int or wanted <= 0
                    or (max_tokens is not None and wanted > max_tokens) or "max_tokens" in extra_body):
                raise BackendError("investigation output choice no longer within the requested limit")
            # Preserve the original notebook fit check above. The choice can
            # only lower the cap for this already-admitted following send.
            max_tokens = wanted
    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        **({"max_tokens": max_tokens} if max_tokens is not None else {}),
        "stream": True,
    }
    if extra_body:
        payload.update(extra_body)
    from core.learning.attended_workbench_trial import current as _workbench_current
    from core.learning.technical_trial import current as _trial_current
    from core.learning import information_flow
    book = information_flow.current_book()
    expansion = None
    if (book is not None and book.inspection_offer is not None and history_ticket is None
            and offer is None and not followup
            and payload["messages"] is messages
            and _workbench_current() is None and _trial_current() is None):
        from core.routing import brain_gateway
        if (brain_gateway.current_producer() == "brain_loop.tool_planner"
                and getattr(brain_gateway.GATEWAY, "technical_recorder", None) is None):
            from core.cognition import cognitive_ancestry
            # The optional occurrence archive is outside comparison custody.
            if not cognitive_ancestry.enabled():
                expansion = information_flow.planner_inspection_body(target_url, payload)
    body, inspection_token = expansion if expansion is not None else (json.dumps(payload).encode("utf-8"), None)
    if history_ticket is not None:
        body = history_ticket.before_wire(body, target_url)
    feedback_included = (
        feedback_prefix is not None and json.loads(body).get("messages") == messages
        and messages[-1].get("role") == "user" and messages[-1]["content"].startswith(feedback_prefix)
    )
    if offer is not None and json.loads(body).get("messages") != messages:
        offer = None
    if followup and (offer is None or not getattr(offer,"exploration_feedback",False)
                     or history_ticket is not None):
        raise BackendError("investigation feedback not admitted to wire")
    project_rejection = (target_url.rstrip("/") == "http://127.0.0.1:8080/v1"
                         and history_ticket is None
                         and _workbench_current() is None and _trial_current() is None)
    outcome_binding = None
    if project_rejection and experience is not None:
        from core.actions.execution_identity import current_turn_root
        from core.routing.brain_gateway import current_producer

        outcome_binding = (experience, current_turn_root(), current_producer())
    prefilled = False
    if (not followup and _workbench_current() is None and _trial_current() is None
            and (payload.get("chat_template_kwargs") or {}).get("enable_thinking")):
        from core.routing.generation_boundary import thinking_prefilled

        prefilled = thinking_prefilled(json.loads(body), roles_only=not ordinary_ticket or book is not None)
    packet_tainted = False
    if wake_frame is None and delivered_plan is not None:
        from core.routing.brain_gateway import current_producer
        if current_producer() in ("daemon.cycle_reasoning", "daemon.cycle_reasoning_retry"):
            from core.cognition.waking_thought import _packet_taint

            packet_tainted = _packet_taint(delivered_plan)
    if wake_frame is not None:
        wake_frame.check()
    information_wire = information_flow.prepare_wire(target_url, body, inspection_token=inspection_token)
    idle_s = token_idle_s if token_idle_s is not None else (timeout_s if timeout_s is not None else 90)
    sock = _connect_llamacpp_socket(
        target_url,
        body,
        timeout_s=idle_s,
        **({"request_deadline": request_deadline} if request_deadline is not None else {}),
        **({"investigation":investigation} if followup else {}),
        **({"information_wire": information_wire} if information_wire is not None else {}),
    )
    if history_ticket is not None:
        history_ticket.after_wire()
    # Admission, connect and send remain bounded. Once submitted, the planner
    # can keep its slot while model text arrives, including private reasoning.
    deadline = request_deadline if token_idle_s is None else None
    if followup:
        deadline = investigation.deadline if deadline is None else min(deadline, investigation.deadline)
    stream = _LlamaCppSocketStream(
        sock=sock, deadline=deadline,
        activity=(_StreamActivity(stream_progress, idle_s)
                  if stream_progress is not None or token_idle_s is not None else None),
        # A lease-free observer can accompany an ordinary result.
        # Recognize capacity without opening outcome custody to it.
        project_rejection=project_rejection or feedback_included,
        allow_prefill=prefilled,
    )
    if information_wire is not None:
        stream.information_wire = information_wire
    # Ancestry: the exact bytes the server was handed, and the sampling
    # that was actually sent. Hash only — the body is not retained.
    stream.packet_tainted = packet_tainted
    stream.wire_input_sha256 = hashlib.sha256(body).hexdigest()
    stream.actual_messages = json.loads(body).get('messages')
    measurement = _BODY_DELIVERY.get()
    if measurement is not None:
        # Project once from the just-submitted bytes, before later observers.
        # Only the request-local token and a character count leave this site.
        stream._body_delivery = measurement(stream.actual_messages, len(messages))
    if ambient_feedback is not None:
        stream.feedback_status = feedback_status
    if feedback_included:
        stream.ambient_feedback = ambient_feedback
        stream.feedback_status = "unconfirmed"
        stream.feedback_transformation = (
            "ambient_action(strip_special_tokens)" if safe != addition else "ambient_action"
        )
    if offer is not None:
        stream.ordinary_experience_offer = offer
    if outcome_binding is not None:
        stream.operation_outcome_binding = outcome_binding
        stream.operation_output_choice = getattr(investigation.step, "output_tokens", None) if followup else None
    stream.resolved_sampling = {
        "temperature": temperature,
        **({"max_tokens": max_tokens} if max_tokens is not None else {}),
        **({"top_p": extra_body["top_p"]} if extra_body and "top_p" in extra_body else {}),
        **({"min_p": extra_body["min_p"]} if extra_body and "min_p" in extra_body else {}),
        **({"chat_template_kwargs": extra_body.get("chat_template_kwargs")}
           if extra_body and extra_body.get("chat_template_kwargs") else {}),
    }
    return stream


def _optional_sampling_extra(options: Optional[dict]) -> dict[str, float]:
    """Forward optional continuous sampling knobs (`top_p`, `min_p`) ONLY when supplied."""
    if not options:
        return {}
    out: dict[str, float] = {}
    top_p = options.get("top_p")
    if top_p is not None and not isinstance(top_p, bool):
        try:
            v = float(top_p)
            if 0.0 < v <= 1.0:
                out["top_p"] = v
        except (TypeError, ValueError):
            pass
    min_p = options.get("min_p")
    if min_p is not None and not isinstance(min_p, bool):
        try:
            v = float(min_p)
            if 0.0 <= v <= 1.0:
                out["min_p"] = v
        except (TypeError, ValueError):
            pass
    return out


def _extract_stream_finish_reason(raw_stream: Any) -> Optional[str]:
    """Extract terminal finish_reason ('stop', 'length', etc.) from llama-server stream."""
    if type(raw_stream) is _LlamaCppSocketStream:
        if raw_stream._parser.output_limited:
            return "length"
        reasons = getattr(getattr(raw_stream, "_parser", None), "terminal_reasons", None)
        if isinstance(reasons, list) and reasons:
            val = str(reasons[-1] or "").strip()
            return val or None
    return None


def _ordinary_terminal(stream):
    parser = stream._parser
    return (parser.sse_done and parser.terminal_reasons == ["stop"]
            and not parser.cancelled and not parser.content_after_finish and not parser.unbound_choice)


# One producer whose every input and output is the owner's private words, asked
# about in passing. Its answers never become occurrences or ancestry, not even
# as a hash: a digest of "3" is "3".
_UNRECORDED_PRODUCER = "correction_hearing.antecedent"


_BODY_DELIVERY = ContextVar("body_delivery", default=None)


@contextmanager
def body_delivery(index, *, role, prefix, block):
    """Bind one measurement site to this call. No prompt bytes on the receipt."""
    if not block or os.environ.get("MAEZ_BODY_INTERVAL_COVERAGE") != "1":
        yield None
        return
    ticket = object()

    def measure(actual, prepared_count):
        try:
            from core.routing.focused_cognition import delivered_block_chars

            # Resolve a tail-relative site in the prepared layout, after a
            # wake's history refit. A later wire edit must not move that site.
            site = prepared_count + index if index < 0 else index
            if (prefix is not None and isinstance(actual, list)
                    and 0 <= site < min(prepared_count, len(actual)) and isinstance(actual[site], dict)):
                # Only the preceding text can be normalized. The measurement
                # itself must still be exact, including the end of each line.
                return ticket, delivered_block_chars(
                    actual[site], role=role, prefix=_strip_special_tokens(prefix), block=block,
                )
        except Exception:
            pass  # An unavailable observation cannot change the reply.
        return ticket, 0

    def confirmed(response):
        proof = getattr(response, "_body_delivery", None)
        if type(response) is _LlmResponse and type(proof) is tuple and len(proof) == 2 and proof[0] is ticket:
            return proof[1]
        return 0

    token = _BODY_DELIVERY.set(measure)
    try:
        yield confirmed
    finally:
        _BODY_DELIVERY.reset(token)


def _settle_ordinary_experience(call, reply):
    stream = getattr(call, "_raw_stream", None)
    offer = getattr(stream, "ordinary_experience_offer", None)
    if offer is None:
        return reply, False
    terminal = "stop" if _ordinary_terminal(stream) else "unconfirmed"
    return offer.finish(reply, terminal, stream.wire_input_sha256), True


def _settlement_observation(call, *, started_wall, ended_wall, collected, reply):
    """Literal client receipt of one finished local call. Nothing is derived or judged here."""
    stream = getattr(call, "_raw_stream", None)
    parser = getattr(stream, "_parser", None)
    if type(parser) is not _LlamaCppStreamParser or not _ordinary_terminal(stream):
        return None
    counts, reasons = parser.reported_counts, parser.terminal_reasons
    sampling = getattr(stream, "resolved_sampling", None) or {}
    return {
        "request_sha256": getattr(stream, "wire_input_sha256", None),
        "observed_window_start": started_wall,
        "observed_window_end": ended_wall,
        "submitted_output_tokens": sampling.get("max_tokens"),
        "wanted_output_tokens": getattr(stream, "operation_output_choice", None),
        "reported_prompt_tokens": counts.get("timings.prompt_n"),
        "reported_generated_tokens": counts.get("timings.predicted_n"),
        "reported_usage_prompt_tokens": counts.get("usage.prompt_tokens"),
        "reported_usage_completion_tokens": counts.get("usage.completion_tokens"),
        "collected_reply_bytes": len(collected.encode("utf-8")),
        "visible_reply_bytes": len(reply.encode("utf-8")),
        "finish": reasons[0] if len(reasons) == 1 else None,
        "stream_done": parser.sse_done,
        "client_cancelled": parser.cancelled,
        "model_requested": getattr(stream, "model_requested", None) or None,
        "model_reported": parser.served_model or None,
    }


def start_cancellable_chat(
    model: str,
    messages: list[dict],
    think: Optional[bool] = None,
    options: Optional[dict] = None,
    history_ticket=None,
    experience=None,
    ambient_feedback=None,
    wake_frame=None,
    stream_progress=None,
    request_deadline=None,
    token_idle_s=None,
):
    """Start a cancellable streaming call for gateway-owned buffered chat."""
    from core.routing.cancellable_brain_call import CancellableBrainCall

    backend = active_backend()
    from core.learning import information_flow
    if backend != BACKEND_LLAMACPP:
        information_flow.unproved_route("ordinary_other_backend")
    from core.learning import attended_workbench_trial as _aw
    from core.learning.technical_trial import current as _trial_current, TrialRefused
    _workbench = _aw.current()
    investigation = getattr(experience,"investigation",None)
    followup = investigation is not None and investigation.step is not None
    if followup and (backend != BACKEND_LLAMACPP or _workbench is not None
                     or _trial_current() is not None or history_ticket is not None):
        raise BackendError("investigation lost local transport")
    _workbench_ticket = None
    if _workbench is not None:
        if backend != BACKEND_LLAMACPP or LLAMACPP_MODEL != _aw.MODEL:
            raise _aw.Hold('ATTENDED_NATIVE_BACKEND_REQUIRED')
        _workbench_ticket = _workbench.begin_model(model, think, options)
    if _trial_current() is not None:
        if backend != BACKEND_LLAMACPP or history_ticket is not None:
            raise TrialRefused('trial requires cancellable loopback transport without history ticket')
    if history_ticket is not None and backend != BACKEND_LLAMACPP:
        messages = history_ticket.ordinary_only()
        history_ticket = None
    if backend == BACKEND_LLAMACPP:
        _gateway_messages = messages
        messages = _sanitize_messages_for_llamacpp(messages)
        if history_ticket is not None:
            messages = history_ticket.prepare_messages(messages, _sanitize_messages_for_llamacpp)
        _input_transformation = (
            "sanitize_messages_for_llamacpp(strip_special_tokens)+openai_chat_payload"
            if messages != _gateway_messages else "openai_chat_payload"
        )
        temperature = float((options or {}).get("temperature", 0.7))
        max_tokens = _generation_limit(options)
        from core.model_config import PRIMARY_CHAT_KWARGS as _cfg_kwargs

        extra_body: dict = {}
        if _cfg_kwargs or think is not None or (options and options.get('chat_template_kwargs')):
            merged = _chat_template_kwargs(think=think, options=options)
            if merged:
                extra_body['chat_template_kwargs'] = merged
        extra_body.update(_optional_sampling_extra(options))
        if isinstance((options or {}).get("grammar"), str) and options["grammar"]:
            extra_body["grammar"] = options["grammar"]
        stream = _start_llamacpp_stream(
            model=LLAMACPP_MODEL,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            extra_body=extra_body,
            history_ticket=history_ticket,
            **({"wake_frame":wake_frame} if wake_frame is not None else {}),
            **({"ambient_feedback": ambient_feedback} if ambient_feedback is not None
               and _workbench is None and _trial_current() is None else {}),
            **({"experience":experience} if experience is not None and _workbench is None
               and _trial_current() is None else {}),
            stream_progress=stream_progress,
            request_deadline=request_deadline,
            **({"token_idle_s": token_idle_s} if token_idle_s is not None else {}),
            timeout_s=max(0.001, _workbench_ticket['deadline'] - _workbench.clock())
                if _workbench_ticket is not None else None,
        )
        stream.sanitized_messages = stream.actual_messages
        if getattr(stream, "feedback_transformation", None):
            _input_transformation += "+" + stream.feedback_transformation
        stream.input_transformation = _input_transformation
        stream.model_requested = LLAMACPP_MODEL
        call = CancellableBrainCall(raw_stream=stream)
        return _workbench.wrap_call(call, _workbench_ticket) if _workbench is not None else call

    return CancellableBrainCall(
        raw_stream=_chat_ollama(
            model=model,
            messages=messages,
            stream=True,
            think=think,
            options=_ollama_options(options),
        )
    )


def _chat_primary_openai(
    model: str,
    messages: list[dict],
    stream: bool = False,
    think: Optional[bool] = None,
    options: Optional[dict] = None,
) -> _LlmResponse:
    if stream:
        raise BackendError("primary direct classifier calls must be non-streaming")
    return _chat_openai_compat(
        base_url=PRIMARY_BASE_URL,
        backend_label="primary_openai",
        model=model or PRIMARY_MODEL,
        messages=messages,
        stream=False,
        think=think,
        options=options,
    )


def _make_body_span_releaser(span):
    released = [False]

    def release():
        if released[0]:
            return
        released[0] = True
        try:
            span.__exit__(None, None, None)
        except Exception:
            pass

    return release


class _TrackedStreamIterator:
    """Hold the continuous body's model slot until a streamed iterator ends or closes."""

    __slots__ = ("_it", "_release", "__weakref__")

    def __init__(self, iterator, release):
        self._it = iterator
        self._release = release
        weakref.finalize(self, release)

    def __iter__(self):
        return self

    def __next__(self):
        try:
            return next(self._it)
        except BaseException:
            self._release()
            raise

    def close(self):
        self._release()
        it = self._it
        self._it = iter(())
        closer = getattr(it, "close", None)
        if closer is not None:
            closer()

    def __getattr__(self, name):
        return getattr(self._it, name)


def _body_active(call):
    """Mark the continuous body's model slot busy while ``call`` (or its stream) runs.

    The organ module is looked up, never imported: a process that has not started
    the organ pays one dictionary read and nothing else. Any instrumentation error
    is swallowed so the model call itself is never affected.
    """

    @functools.wraps(call)
    def marked(*args, **kwargs):
        span = None
        organ = sys.modules.get("core.plastic.placenta_live_body")
        if organ is not None:
            try:
                candidate = organ.activity_span(organ.SLOT_MODEL)
                candidate.__enter__()
                span = candidate
            except Exception:
                span = None
        if span is None:
            return call(*args, **kwargs)
        release = _make_body_span_releaser(span)
        handed_off = False
        try:
            result = call(*args, **kwargs)
            if isinstance(result, _LlamaCppSocketStream):
                result._body_span_release = release
                weakref.finalize(result, release)
                handed_off = True
                return result
            if isinstance(result, _abc.Iterator):
                handed_off = True
                return _TrackedStreamIterator(result, release)
            return result
        finally:
            if not handed_off:
                release()

    return marked


@_body_active
def chat_direct(
    model: str,
    messages: list[dict],
    think: Optional[bool] = None,
    options: Optional[dict] = None,
    purpose: Any = None,
) -> Any:
    """Direct non-gateway chat for tiny deterministic classifier calls.

    This intentionally uses the configured primary OpenAI-compatible
    endpoint, not the legacy backend selector. The routing-comprehension
    judge needs the same chat-template kwargs behavior proven on
    MAEZ_PRIMARY_BASE_URL.
    """
    from core.learning.attended_workbench_trial import current as _workbench_current, Hold
    from core.learning import information_flow
    information_flow.unproved_route("direct_model_client")
    if _workbench_current() is not None:
        raise Hold('DIRECT_MODEL_PATH_OUTSIDE_ATTENDED_GATE')
    del purpose
    return _chat_primary_openai(
        model=model,
        messages=messages,
        stream=False,
        think=think,
        options=options,
    )


# ── public API ───────────────────────────────────────────────────────
def _buffered_gateway_submit(gateway, purpose, factory, *, deadline=None):
    """Absent recorder is the exact original call, with no optional IO/import."""
    from core.learning.attended_workbench_trial import current as _workbench_current
    if _workbench_current() is not None:
        return gateway.submit(purpose=purpose, run_streaming_fn=factory)
    recorder = getattr(gateway, 'technical_recorder', None)
    if recorder is None:
        return gateway.submit(purpose=purpose, run_streaming_fn=factory,
                              **({"deadline": deadline} if deadline is not None else {}))
    from core.learning import information_flow
    book = information_flow.current_book()
    if book is not None:
        if book.inspection_offer is not None:
            book.inspection_recorder_route = True
        if book.prior_read is not None or book.inspection_wire is not None:
            information_flow.unproved_route("alternate_gateway_recorder")
    return recorder.submit(gateway, factory, purpose=purpose)


@_body_active
def chat(
    model: str,
    messages: list[dict],
    stream: bool = False,
    think: Optional[bool] = None,
    options: Optional[dict] = None,
    purpose: Any = None,
    history_ticket=None,
    experience=None,
    ambient_feedback=None,
    wake_frame=None,
    stream_progress=None,
    timeout_s: float | None = None,
    idle_only: bool = False,
) -> Any:
    """Unified chat entry point. Dispatches to the backend chosen by the
    MAEZ_LLM_BACKEND env var at call time.

    Return value is ollama-shaped regardless of backend:
        resp.message.content     -> str
        resp.message.thinking    -> Optional[str]

    Raises BackendError on backend-level failures. Consumers that currently
    wrap ollama.chat(...) in a try/except can wrap llm_client.chat(...) the
    same way and the exception surface is equivalent.

    `idle_only` gives background work a brief chance to finish, with no fallback.
    """
    deadline = None
    if timeout_s is not None:
        if not math.isfinite(timeout_s) or timeout_s <= 0:
            raise BackendError("invalid request timeout")
        deadline = _time.monotonic() + timeout_s
    investigation = getattr(experience,"investigation",None)
    followup = investigation is not None and investigation.step is not None
    from core.learning import attended_workbench_trial as _aw
    from core.learning.technical_trial import current as _trial_current, TrialRefused
    _workbench = _aw.current()
    if idle_only:
        from ipaddress import ip_address
        from core.routing.model_config import openai_v1_base_url, primary_base_url_from_env

        if (stream or history_ticket is not None or experience is not None
                or _workbench is not None or _trial_current() is not None):
            raise BackendError("idle-only requests require an ordinary buffered call")
        url = _llamacpp_base_url()
        host = urlparse(url).hostname
        primary = url == openai_v1_base_url(primary_base_url_from_env())
        try:
            address = ip_address(host)
            local = address.is_loopback or (primary and address.is_private)
        except ValueError:
            local = host == "localhost" or (primary and host == _socket.gethostname().lower())
        if active_backend() != BACKEND_LLAMACPP or not local:
            raise BackendError("idle-only requests need the local brain")
    if followup and (_workbench is not None or stream or history_ticket is not None):
        raise BackendError("investigation lost ordinary buffered authority")
    if _workbench is not None:
        if stream or history_ticket is not None:
            raise _aw.Hold('ISOLATED_TRIAL_BUFFERED_NO_ORDINARY_HISTORY_TICKET')
        if not _aw.in_native_chat():
            return _workbench.native_chat(lambda: chat(model=model, messages=messages,
                stream=stream, think=think, options=options, purpose=purpose,
                history_ticket=history_ticket))
    if stream and _trial_current() is not None:
        raise TrialRefused('trial requires buffered gateway calls')
    if history_ticket is not None and stream:
        messages = history_ticket.ordinary_only()
        history_ticket = None
    from core.learning import information_flow
    if stream:
        information_flow.unproved_route("ordinary_streaming")
        backend = active_backend()
        if backend == BACKEND_LLAMACPP:
            return _chat_llamacpp(
                model=model,
                messages=messages,
                stream=True,
                think=think,
                options=options,
                **({"stream_progress":stream_progress} if stream_progress is not None else {}),
                **({"request_deadline":deadline} if deadline is not None else {}),
            )
        return _chat_ollama(
            model=model,
            messages=messages,
            stream=True,
            think=think,
            options=_ollama_options(options),
        )

    from core.routing import brain_gateway

    call_box: dict[str, Any] = {}

    def _start_gateway_call():
        call = start_cancellable_chat(
            model=model,
            messages=messages,
            think=think,
            options=options,
            history_ticket=history_ticket,
            **({"wake_frame":wake_frame} if wake_frame is not None else {}),
            **({"stream_progress":stream_progress} if stream_progress is not None else {}),
            **({"request_deadline":deadline} if deadline is not None else {}),
            **({"token_idle_s": timeout_s} if renew_on_tokens else {}),
            **({"ambient_feedback": ambient_feedback} if ambient_feedback is not None
               and _producer_id in ("daemon.cycle_reasoning", "daemon.cycle_reasoning_retry") else {}),
            **({"experience":experience} if experience is not None else {}),
        )
        call_box["call"] = call
        return call

    _purpose = purpose if purpose is not None else brain_gateway.current_purpose()
    # Stage identity, declared by the producer. Empty stays empty: an
    # unattributed pass is visible, never guessed from a fingerprint.
    _producer_id = ""
    try:
        _producer_id = str(brain_gateway.current_producer() or "")
    except Exception:
        _producer_id = ""
    renew_on_tokens = (
        timeout_s is not None and _producer_id == "brain_loop.tool_planner"
        and _workbench is None and _trial_current() is None and not idle_only
    )
    _t_wall0 = _dt.datetime.now(_dt.timezone.utc).isoformat()
    _t_mono0 = _time.monotonic()
    allowed = (_workbench is None and _trial_current() is None and history_ticket is None
               and _purpose is brain_gateway.BrainPurpose.OWNER_RECALL
               and active_backend()==BACKEND_LLAMACPP
               and _llamacpp_base_url().rstrip("/")=="http://127.0.0.1:8080/v1"
               and getattr(brain_gateway.GATEWAY,"technical_recorder",None) is None) if investigation else False
    if followup and not allowed:
        raise BackendError("investigation route changed")
    factory = _start_gateway_call
    if information_flow.current_book() is not None:
        factory = brain_gateway.copy_current_context_callable(factory)
    if allowed:
        reply = brain_gateway.GATEWAY.submit(purpose=_purpose, run_streaming_fn=factory,
                                              investigation=investigation)
    elif idle_only:
        if getattr(brain_gateway.GATEWAY, "technical_recorder", None) is not None:
            raise brain_gateway.BrainBusy()
        reply = brain_gateway.GATEWAY.submit(purpose=_purpose, run_streaming_fn=factory,
                                             idle_only=True, deadline=deadline)
    else:
        reply = _buffered_gateway_submit(
            brain_gateway.GATEWAY, _purpose, factory, deadline=deadline,
        )
    _t_mono1 = _time.monotonic()
    _t_wall1 = _dt.datetime.now(_dt.timezone.utc).isoformat()
    _call = call_box.get("call")
    if _workbench is not None:
        _workbench.returned_model(_call)
    server_prompt_ms = getattr(_call, "server_prompt_ms", None)
    _before_experience = reply
    raw_stream = getattr(_call,"_raw_stream",None)
    if wake_frame is not None and type(raw_stream) is _LlamaCppSocketStream:
        parser = raw_stream._parser
        confirmed = (parser.sse_done and not parser.cancelled and not parser.content_after_finish
                     and not parser.unbound_choice
                     and parser.terminal_reasons in (["stop"], ["length"]))
        # An uncertain length signal still suppresses execution and supplies
        # repair feedback. Only a confirmed terminal can teach the policy.
        if not confirmed and _extract_stream_finish_reason(raw_stream) != "length":
            raise BackendError("incomplete background generation")
    offer = getattr(raw_stream,"ordinary_experience_offer",None)
    # Record the actual occurrence even when optional output cannot settle.
    continuation_error = None
    if allowed and not followup:
        investigation.model_requested = getattr(_call,"model_requested",None)
        investigation.model_reported = getattr(_call,"served_model",None)
    if followup:
        try:
            investigation.check()
            if offer is None or not _ordinary_terminal(raw_stream):
                raise BackendError("investigation response not terminal")
            served = getattr(_call,"served_model",None)
            if investigation.model_reported and served and investigation.model_reported != served:
                raise BackendError("investigation reported model changed")
        except (ValueError, BackendError) as error:
            continuation_error = error
    if continuation_error is None:
        reply, _experience_offer = _settle_ordinary_experience(_call, reply)
    else:
        from core.learning.ordinary_experience import separate
        reply, _experience_offer = separate(reply)[0], offer is not None
    _experience_control_removed = _experience_offer and reply != _before_experience
    binding = getattr(raw_stream, "operation_outcome_binding", None)
    if (binding is not None and binding[0] is experience and continuation_error is None
            and _workbench is None and _trial_current() is None and history_ticket is None):
        # The existing terminal join. The ordinary scope decides custody; a refusal changes nothing.
        try:
            from core.learning.ordinary_experience import record_operation_outcome
            from core.actions.execution_identity import current_turn_root

            if binding[1:] == (current_turn_root(), brain_gateway.current_producer()):
                receipt_id = record_operation_outcome(experience, _settlement_observation(
                    _call, started_wall=_t_wall0, ended_wall=_t_wall1,
                    collected=_before_experience, reply=reply))
                if (receipt_id is not None and getattr(experience, "operation_outcome_custody", None)
                        == (binding[1], "recorded")):
                    # Import after the existing append. An older reader still gets the same v1 receipt.
                    from core.learning.ordinary_experience import _remember_reply_window
                    _remember_reply_window(receipt_id, _t_mono0, _t_mono1)
        except (OSError, RuntimeError, ValueError, TypeError, KeyError, ImportError, AttributeError):
            pass  # Optional custody cannot change or delay an ordinary reply.

    # 2026-09-02 cognitive ancestry, instrumentation only. Everything
    # below READS what this call already produced; nothing here alters
    # messages, the reply, or scheduling. Off by default.
    _pass_id = ""
    _rec = None
    quiet_archived = False
    flow_book = information_flow.current_book()
    unrecorded = (_producer_id == _UNRECORDED_PRODUCER
                  and _purpose is brain_gateway.BrainPurpose.NEUTRAL)
    if (_workbench is None and (flow_book is None or flow_book.inspection_wire is None)
            and not unrecorded):
        try:
            from core.cognition import cognitive_ancestry as _anc
    
            if _anc.enabled():
                _rec = _anc.record_pass(
                    purpose=str(getattr(_purpose, "value", _purpose) or ""),
                    producer_id=_producer_id,
                    priority=int(brain_gateway.priority_of(_purpose)),
                    backend=str(active_backend() or ""),
                    model_requested=str(getattr(_call, "model_requested", model) or model or ""),
                    model_served=str(getattr(_call, "served_model", "") or ""),
                    messages=messages,
                    # G5 M10, 2026-09-05. The fallback to `messages` is REMOVED.
                    # It inferred original==wire from the ABSENCE of the
                    # transmitted frame, so a missing sanitized copy silently
                    # verified declared components against the pre-transform
                    # object. None now means "authoritative frame unavailable",
                    # and the recorder answers `unknown` instead of guessing.
                    sanitized_messages=getattr(_call, "sanitized_messages", None),
                    wire_input_sha256=str(getattr(_call, "wire_input_sha256", "") or ""),
                    input_transformation=str(getattr(_call, "input_transformation", "") or ""),
                    body_packet_sha256="",
                    sampling={
                        **dict(getattr(_call, "resolved_sampling", {}) or {}),
                        "think": think,
                        "options": dict(options or {}),
                    },
                    started_at_wall=_t_wall0, ended_at_wall=_t_wall1,
                    started_at_mono=_t_mono0, ended_at_mono=_t_mono1,
                    server_prompt_ms=server_prompt_ms,
                    raw_output=str(getattr(_call, "raw_output", reply) or reply),
                    postprocessed_output=reply,
                    **({"output_transform":"strip_special_tokens_and_experience_control"}
                       if _experience_control_removed else {}),
                )
                _pass_id = _rec.pass_id if _rec is not None else ""
                # Occurrence preservation. These exact bytes are already in
                # hand here and were previously discarded after hashing. They
                # are archived because they HAPPENED — not because they are
                # true, important, or destined to become memory.
                if _pass_id:
                    try:
                        from core.cognition.occurrence_archive import (
                            archive_occurrence,
                            live_sink,
                        )
    
                        from core.infra.env_flags import strict_env_flag

                        check_quiet = (
                            _producer_id in ("daemon.cycle_reasoning", "daemon.cycle_reasoning_retry")
                            and strict_env_flag("MAEZ_AMBIENT_QUIET_READ_ENABLED")
                            and type(raw_stream) is _LlamaCppSocketStream
                            and _ordinary_terminal(raw_stream)
                            and not raw_stream._parser.content_after_finish
                            and _trial_current() is None
                            and getattr(history_ticket, "lease", None) is None
                            and raw_stream.raw_output == _before_experience == reply
                        )
                        archived = archive_occurrence(
                            content=str(getattr(_call, "raw_output", reply) or reply),
                            pass_id=_pass_id,
                            producer_id=str(_rec.producer_id or ""),
                            seen_at=str(_rec.started_at_wall or ""),
                            sink_path=live_sink(),
                            **({"require_append": True} if check_quiet else {}),
                        )
                        quiet_archived = (
                            check_quiet and archived is not None
                            and archived["seen_pass_id"] == _pass_id
                            and archived["content"] == reply
                        )
                    except Exception:
                        logger.debug("occurrence archive skipped", exc_info=True)
        except Exception:  # ancestry must never break a call
            logger.debug("cognitive ancestry skipped", exc_info=True)
    if continuation_error is not None:
        raise continuation_error
    fields = {"message": _LlmMessage(content=reply)}
    if type(raw_stream) is _LlamaCppSocketStream:
        fields = raw_stream.response_fields(reply)
        if idle_only and not _ordinary_terminal(raw_stream):
            fields["finish_reason"] = "incomplete"
    response = _LlmResponse(
        **fields,
        server_prompt_ms=server_prompt_ms,
        experience_step=getattr(offer,"exploration_step",None) if allowed else None,
        experience_quiet=followup and getattr(offer,"confirmed_quiet",False),
        pass_id=_pass_id,
        experience_control_removed=_experience_control_removed,
        # The served identity, taken from the immutable inference-pass
        # record this call just created and joined by that exact pass_id.
        # Never from config, the unit file, or an alias: dream #148
        # recorded model_served=(unknown) beside brain_identity=qwen36-27b
        # while its own pass correctly held qwen38-27b, because the field
        # was added only to a return this path never takes.
        model_served=(getattr(_rec, "model_served", None) or None)
        if _rec is not None else None,
    )
    if wake_frame is not None and type(raw_stream) is _LlamaCppSocketStream:
        response._terminal_confirmed = confirmed
    if (type(raw_stream) is _LlamaCppSocketStream
            and getattr(raw_stream, "_body_delivery", None) is not None
            and type(raw_stream._parser) is _LlamaCppStreamParser
            and _ordinary_terminal(raw_stream) and not raw_stream._parser.content_after_finish
            and not _call.cancelled and response.finish_reason == "stop"):
        response._body_delivery = raw_stream._body_delivery
    if getattr(raw_stream, "packet_tainted", False) is True:
        response._packet_tainted = True
    if quiet_archived:
        # Only a complete, unchanged response can supply an explicit quiet
        # pair. In particular, removing a notebook control cannot create one.
        response._complete_cycle_output = True
    if (ambient_feedback is not None and type(raw_stream) is _LlamaCppSocketStream
            and getattr(raw_stream, "ambient_feedback", None) is ambient_feedback
            and _ordinary_terminal(raw_stream)):
        response._delivered_feedback = ambient_feedback
    elif ambient_feedback is not None:
        response._feedback_status = getattr(raw_stream, "feedback_status", "ineligible")
    return response


def _chat_template_kwargs(
    *,
    think: Optional[bool],
    options: Optional[dict],
) -> dict:
    from core.model_config import PRIMARY_CHAT_KWARGS as _cfg_kwargs

    merged = dict(_cfg_kwargs)
    if options:
        explicit = options.get('chat_template_kwargs')
        if isinstance(explicit, dict):
            merged.update(explicit)
    if think is False:
        merged['enable_thinking'] = False
    elif think is True:
        merged['enable_thinking'] = True
    return merged


# ── prompt-completion entry point (for /api/generate callers) ──────
def generate(
    prompt: str,
    model: Optional[str] = None,
    temperature: float = 0.7,
    max_tokens: int | None = None,
    timeout_s: float = 120.0,
    think: Optional[bool] = False,
) -> str:
    """Single-prompt completion. Returns the completion text directly.

    Session 11r: added for callers that used Ollama's /api/generate
    endpoint directly with requests.post (e.g., skills/evolution_engine.py's
    proposal generation paths). Those callers historically did:

        resp = requests.post('http://localhost:11434/api/generate',
                             json={'model': M, 'prompt': P, 'stream': False})
        text = resp.json().get('response', '').strip()

    Replace with:

        from core import llm_client
        text = llm_client.generate(prompt=P).strip()

    Internally wraps as a single-user-message chat call. Think mode
    defaults to OFF because generate() is typically used for focused
    prompt-completion work (code gen, classification, summarization)
    where a scratchpad isn't needed.

    Raises BackendError on failure.

    2026-04-23 Commit 6: default model parameter now falls back to
    `core.model_config.PRIMARY_MODEL` when None is passed, instead
    of a hardcoded 'gemma4:26b'. Callers that want a specific model
    still pass model= explicitly.
    """
    from core.learning.attended_workbench_trial import current as _workbench_current, Hold
    from core.learning import information_flow
    information_flow.unproved_route("generate_client")
    if _workbench_current() is not None:
        raise Hold('GENERATE_PATH_OUTSIDE_ATTENDED_GATE')
    if model is None:
        model = _PRIMARY_MODEL
    backend = active_backend()

    if backend == BACKEND_OLLAMA:
        # Use ollama.generate() directly — it's the native shape for
        # this path and preserves exactly what the old raw requests.post
        # callers expected.
        try:
            import ollama
            client = ollama.Client(timeout=timeout_s)
            resp = client.generate(
                model=model,
                prompt=prompt,
                options=_ollama_options({'temperature': temperature, 'num_predict': max_tokens}),
                stream=False,
            )
            # ollama.generate returns an object with .response OR a dict
            # with 'response' key depending on client version. Try both.
            text = getattr(resp, 'response', None)
            if text is None and isinstance(resp, dict):
                text = resp.get('response', '')
            return text or ''
        except Exception as e:
            raise BackendError(f'ollama generate failed: {e!r}') from e

    # llamacpp path: wrap as a single-user-message chat call
    try:
        chat_resp = _chat_llamacpp(
            model=model,
            messages=[{'role': 'user', 'content': prompt}],
            stream=False,
            think=think,
            options={'temperature': temperature, 'num_predict': max_tokens},
            timeout_s=timeout_s,
        )
        return (chat_resp.message.content or '') if hasattr(chat_resp, 'message') else ''
    except BackendError:
        raise
    except Exception as e:
        raise BackendError(f'llamacpp generate failed: {e!r}') from e


# ── self-test ────────────────────────────────────────────────────────
if __name__ == '__main__':
    # Minimal end-to-end check. Run directly:
    #   python -m core.llm_client
    # Verifies both backends by flipping the env var in-process.
    msgs = [{'role': 'user', 'content': 'Say hi in one short sentence.'}]

    print('backend=ollama path (control)')
    os.environ['MAEZ_LLM_BACKEND'] = 'ollama'
    t0 = time.perf_counter()
    try:
        r = chat(model='gemma4:26b', messages=msgs, think=False,
                 options={'temperature': 0.3, 'num_predict': 32})
        dt = time.perf_counter() - t0
        content = r.message.content if hasattr(r, 'message') else str(r)
        print(f'  {dt:.2f}s  reply: {content[:120]!r}')
    except BackendError as e:
        print(f'  FAILED: {e}')

    print('backend=llamacpp path (test)')
    os.environ['MAEZ_LLM_BACKEND'] = 'llamacpp'
    t0 = time.perf_counter()
    try:
        r = chat(model='ignored', messages=msgs,
                 options={'temperature': 0.3, 'num_predict': 32})
        dt = time.perf_counter() - t0
        content = r.message.content if hasattr(r, 'message') else str(r)
        print(f'  {dt:.2f}s  reply: {content[:120]!r}')
    except BackendError as e:
        print(f'  FAILED: {e}')

    print('sanitizer unit checks')
    raw = 'hello <|channel|> world <end_of_turn> <bos>'
    cleaned = _strip_special_tokens(raw)
    assert '<|channel|>' not in cleaned and '<end_of_turn>' not in cleaned and '<bos>' not in cleaned
    sanitized = _sanitize_messages_for_llamacpp([
        {'role': 'system', 'content': 'safe'},
        {'role': 'user', 'content': raw},
    ])
    assert sanitized[1]['content'] == cleaned
    assert sanitized[0]['content'] == 'safe'

    # Regression: Gemma-native tool-call delimiters must survive the
    # sanitizer intact. The regex must NOT greedy-match across the
    # asymmetric `<|tool_call>...<tool_call|>` envelope and delete the
    # JSON body. Previous regex `<\|[^|]*\|>` had this bug and silently
    # destroyed the LoRA's primary trained tool-call format.
    toolcall = '<|tool_call>call:maez.run_shell{"cmd":"ls"}<tool_call|>'
    assert _strip_special_tokens(toolcall) == toolcall, (
        f'Gemma-native tool call was destroyed by sanitizer: {_strip_special_tokens(toolcall)!r}'
    )
    assert _strip_special_tokens('<|tool_call>') == '<|tool_call>'
    assert _strip_special_tokens('<tool_call|>') == '<tool_call|>'
    # And the chat-template tokens still get stripped
    assert _strip_special_tokens('<|im_start|>') == ''
    assert _strip_special_tokens('<|im_end|>') == ''
    assert _strip_special_tokens('<|end_of_text|>') == ''

    # Framing-token stripping: Maez's recall envelope must never survive
    # inside stored content, or a future recall wraps a tag-within-a-tag.
    assert _strip_framing_tokens('<RECALLED tier="raw" age="2h">x</RECALLED>') == 'x'
    assert _strip_framing_tokens('</RECALLED>leak') == 'leak'
    assert _strip_framing_tokens(
        '=== PAST OBSERVATIONS — NOT CURRENT STATE ===\nbody'
    ).strip() == 'body'
    assert _strip_framing_tokens('=== END PAST OBSERVATIONS ===\nbody').strip() == 'body'
    # Does not eat unrelated angle-bracket content
    assert _strip_framing_tokens('<div>keep</div>') == '<div>keep</div>'
    # sanitize_prompt_text composes both strippers
    assert sanitize_prompt_text(
        '<RECALLED tier="x">hi <|im_end|></RECALLED>'
    ).strip() == 'hi'
    print('  sanitizer OK')
