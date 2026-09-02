"""Cancellable wrappers for priority-preemptible brain calls.

The gateway uses this small primitive to turn streaming backend responses into
buffered replies while still holding a real cross-thread cancellation handle.
"""

from __future__ import annotations

import threading
from typing import Any, Iterable


class BrainPreempted(Exception):
    """A brain call was deliberately preempted; this is not a backend error."""


class CancellableBrainCall:
    """Wrap a streaming response with idempotent cross-thread cancellation."""

    def __init__(self, *, raw_stream: Iterable[Any], preempt_timeout_s: float = 1.5):
        self._raw_stream = raw_stream
        self._preempt_timeout_s = preempt_timeout_s
        self._cancelled = threading.Event()
        self._closed = threading.Event()
        self._cancel_lock = threading.Lock()
        self._preempt_timeout = False

    @property
    def cancelled(self) -> bool:
        return self._cancelled.is_set()

    @property
    def preempt_timeout(self) -> bool:
        return self._preempt_timeout

    @property
    def server_prompt_ms(self) -> int | None:
        return getattr(self._raw_stream, "server_prompt_ms", None)

    # 2026-09-02 cognitive ancestry: pass-through of facts the backend
    # stream already holds. Read-only; nothing here changes the call.
    @property
    def served_model(self) -> str:
        return str(getattr(self._raw_stream, "served_model", "") or "")

    @property
    def raw_output(self) -> str:
        return str(getattr(self._raw_stream, "raw_output", "") or "")

    @property
    def wire_input_sha256(self) -> str:
        return str(getattr(self._raw_stream, "wire_input_sha256", "") or "")

    @property
    def sanitized_messages(self):
        return getattr(self._raw_stream, "sanitized_messages", None)

    @property
    def input_transformation(self) -> str:
        return str(getattr(self._raw_stream, "input_transformation", "") or "")

    @property
    def resolved_sampling(self) -> dict:
        v = getattr(self._raw_stream, "resolved_sampling", None)
        return dict(v) if isinstance(v, dict) else {}

    @property
    def model_requested(self) -> str:
        return str(getattr(self._raw_stream, "model_requested", "") or "")

    def cancel(self) -> bool:
        """Cancel the stream.

        Returns True when closing the underlying stream exceeded the preempt
        timeout. That is a recorded failure state, not a success.
        """

        with self._cancel_lock:
            if self._closed.is_set():
                return self._preempt_timeout
            self._cancelled.set()
            closer = getattr(self._raw_stream, "close", None)
            if closer is not None:
                closer_thread = threading.Thread(target=closer, daemon=True)
                closer_thread.start()
                closer_thread.join(timeout=self._preempt_timeout_s)
                if closer_thread.is_alive():
                    self._preempt_timeout = True
                    return True
            self._closed.set()
            return False

    def iter_tokens(self):
        try:
            for chunk in self._raw_stream:
                if self._cancelled.is_set():
                    raise BrainPreempted()
                yield _chunk_content(chunk)
        except BrainPreempted:
            raise
        except Exception:
            if self._cancelled.is_set():
                raise BrainPreempted()
            raise
        finally:
            if not self._closed.is_set() and not self._preempt_timeout:
                self._closed.set()
        if self._cancelled.is_set():
            raise BrainPreempted()

    def collect(self) -> str:
        return "".join(self.iter_tokens())


def _chunk_content(chunk: Any) -> str:
    if isinstance(chunk, dict):
        message = chunk.get("message")
        if isinstance(message, dict):
            return str(message.get("content") or "")
        return str(chunk.get("content") or "")
    message = getattr(chunk, "message", None)
    if message is not None:
        return str(getattr(message, "content", "") or "")
    return str(getattr(chunk, "content", "") or "")
