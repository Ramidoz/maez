"""Priority gateway for access to Maez's primary brain backend."""

from __future__ import annotations

import contextlib
import contextvars
import functools
import logging
import threading
import time
from collections import deque
from enum import Enum
from typing import Callable, Iterable

from core.routing.cancellable_brain_call import (
    BrainPreempted,
    CancellableBrainCall,
)

logger = logging.getLogger("brain_gateway")


class BrainPurpose(str, Enum):
    OWNER_REPLY = "owner_reply"
    OWNER_RECALL = "owner_recall"
    VOICE_REPLY = "voice_reply"
    DAEMON_CYCLE_GENERATION = "daemon_cycle_generation"
    DAEMON_CYCLE_AUDIT_JUDGE = "daemon_cycle_audit_judge"
    DAEMON_CYCLE_REWRITE = "daemon_cycle_rewrite"
    DAEMON_CYCLE_RETRY = "daemon_cycle_retry"
    DIGESTION = "digestion"
    NEUTRAL = "neutral"


_FOREGROUND_PURPOSES = frozenset(
    {
        BrainPurpose.OWNER_REPLY,
        BrainPurpose.OWNER_RECALL,
        BrainPurpose.VOICE_REPLY,
    }
)
_BACKGROUND_PURPOSES = frozenset(
    {
        BrainPurpose.DAEMON_CYCLE_GENERATION,
        BrainPurpose.DAEMON_CYCLE_AUDIT_JUDGE,
        BrainPurpose.DAEMON_CYCLE_REWRITE,
        BrainPurpose.DAEMON_CYCLE_RETRY,
        BrainPurpose.DIGESTION,
    }
)
_CURRENT_PURPOSE: contextvars.ContextVar[BrainPurpose] = contextvars.ContextVar(
    "maez_brain_purpose",
    default=BrainPurpose.NEUTRAL,
)
# Stage identity, parallel to purpose and independent of it. Empty means the
# producer declared nothing — recorded visibly as unattributed rather than
# guessed from a fingerprint.
_CURRENT_PRODUCER: contextvars.ContextVar[str] = contextvars.ContextVar(
    "maez_brain_producer",
    default="",
)


def _coerce_purpose(purpose) -> BrainPurpose:
    if isinstance(purpose, BrainPurpose):
        return purpose
    try:
        return BrainPurpose(str(purpose))
    except Exception:
        return BrainPurpose.NEUTRAL


def priority_of(purpose) -> int:
    purpose = _coerce_purpose(purpose)
    if purpose in _FOREGROUND_PURPOSES:
        return 100
    if purpose in _BACKGROUND_PURPOSES:
        return 10
    return 0


def current_purpose() -> BrainPurpose:
    return _CURRENT_PURPOSE.get()


def copy_current_context_callable(fn, /, *args, **kwargs):
    """Return a callable that preserves the current context across executors."""
    ctx = contextvars.copy_context()
    bound = functools.partial(fn, *args, **kwargs)
    return functools.partial(ctx.run, bound)


@contextlib.contextmanager
def with_purpose(purpose, producer: str = ""):
    """Scope a gateway purpose, and optionally name the producing stage.

    `purpose` is a SCHEDULING label — it decides priority and preemption.
    Five distinct cognitive stages share `owner_reply` (proven 2026-09-02:
    brain_loop's planner, its consent variant, the card-reply classifier
    and two self-claim audit calls), so purpose cannot say what
    computation happened.

    `producer` names the stage. It is supplied HERE, by the code that
    knows, and is never inferred afterward from sampling, token limits,
    prompt length or line numbers — the census had to do exactly that
    archaeology and it is not a way for a body to know itself.

    Scheduling is untouched: `producer` affects no priority, no ordering,
    and never reaches a message or a wire payload.
    """
    token = _CURRENT_PURPOSE.set(_coerce_purpose(purpose))
    producer_token = _CURRENT_PRODUCER.set(str(producer or ""))
    try:
        yield
    finally:
        _CURRENT_PURPOSE.reset(token)
        _CURRENT_PRODUCER.reset(producer_token)


def current_producer() -> str:
    """The producing stage for this scope, or "" when none was declared."""
    return _CURRENT_PRODUCER.get()


class _InFlight:
    def __init__(self, *, purpose: BrainPurpose, priority: int):
        self.purpose = purpose
        self.priority = priority
        self.call: CancellableBrainCall | None = None
        self.cancel_requested = False
        self.preempt_timeout = False


class BrainGateway:
    """Single-slot gateway with foreground-over-background preemption."""

    def __init__(
        self,
        *,
        preempt_timeout_s: float = 1.5,
        telemetry_sink: Callable[[dict], None] | None = None,
        max_events: int = 512,
    ):
        self._preempt_timeout_s = preempt_timeout_s
        self._telemetry_sink = telemetry_sink
        self._condition = threading.Condition(threading.RLock())
        self._in_flight: _InFlight | None = None
        self.events = deque(maxlen=max(1, int(max_events)))

    def reset_for_tests(self) -> None:
        """Clear retained singleton state between hermetic tests."""
        with self._condition:
            self.events.clear()
            self._in_flight = None
            self._condition.notify_all()

    def submit(self, *, purpose, run_streaming_fn: Callable[[], Iterable]) -> str:
        from core.learning.technical_trial import current as _trial_current
        trial = _trial_current()
        if trial is not None:
            trial.check()
        purpose = _coerce_purpose(purpose)
        priority = priority_of(purpose)
        wait_started = time.monotonic()
        slot_busy_before = False
        preempted_count = 0
        preempt_timeout = False
        record: _InFlight | None = None

        try:
            record, slot_busy_before, preempted_count, preempt_timeout = (
                self._reserve_slot(
                    purpose=purpose,
                    priority=priority,
                    slot_busy_before=slot_busy_before,
                    preempted_count=preempted_count,
                    preempt_timeout=preempt_timeout,
                )
            )
            wait_ms = (time.monotonic() - wait_started) * 1000.0
            if trial is not None:
                trial.check()
            raw_stream = run_streaming_fn()
            call = (
                raw_stream
                if isinstance(raw_stream, CancellableBrainCall)
                else CancellableBrainCall(
                    raw_stream=raw_stream,
                    preempt_timeout_s=self._preempt_timeout_s,
                )
            )
            with self._condition:
                record.call = call
                cancel_requested = record.cancel_requested
            if cancel_requested:
                if call.cancel():
                    record.preempt_timeout = True
                    preempt_timeout = True
            reply = trial.collect(call) if trial is not None else call.collect()
            self._emit_event(
                purpose=purpose,
                priority=priority,
                wait_ms=wait_ms,
                preempted=False,
                preempted_count=preempted_count,
                slot_busy_before=slot_busy_before,
                preempt_timeout=preempt_timeout or record.preempt_timeout,
            )
            return reply
        except BrainPreempted:
            self._emit_event(
                purpose=purpose,
                priority=priority,
                wait_ms=(time.monotonic() - wait_started) * 1000.0,
                preempted=True,
                preempted_count=preempted_count,
                slot_busy_before=slot_busy_before,
                preempt_timeout=preempt_timeout
                or (record.preempt_timeout if record is not None else False),
            )
            raise
        finally:
            if record is not None:
                self._release_slot(record)

    def _reserve_slot(
        self,
        *,
        purpose: BrainPurpose,
        priority: int,
        slot_busy_before: bool,
        preempted_count: int,
        preempt_timeout: bool,
    ) -> tuple[_InFlight, bool, int, bool]:
        probe_started = time.monotonic()
        from core.learning.technical_trial import current as _trial_current
        trial = _trial_current()
        while True:
            if trial is not None:
                trial.check()
            call_to_cancel = None
            with self._condition:
                current = self._in_flight
                if current is None:
                    record = _InFlight(purpose=purpose, priority=priority)
                    self._in_flight = record
                    return record, slot_busy_before, preempted_count, preempt_timeout
                slot_busy_before = True
                if priority > current.priority:
                    current.cancel_requested = True
                    call_to_cancel = current.call
                    preempted_count += 1
                    self._emit_preempt_probe(
                        purpose=purpose,
                        current_purpose=current.purpose,
                        handle_state="missing" if current.call is None else "present",
                        wait_ms=(time.monotonic() - probe_started) * 1000.0,
                        preempt_attempts=preempted_count,
                    )
                else:
                    self._condition.wait(timeout=0.05)
                    continue
            if call_to_cancel is not None and call_to_cancel.cancel():
                preempt_timeout = True
            with self._condition:
                self._condition.wait(timeout=0.05)

    def _release_slot(self, record: _InFlight) -> None:
        with self._condition:
            if self._in_flight is record:
                self._in_flight = None
                self._condition.notify_all()

    def _emit_event(
        self,
        *,
        purpose: BrainPurpose,
        priority: int,
        wait_ms: float,
        preempted: bool,
        preempted_count: int,
        slot_busy_before: bool,
        preempt_timeout: bool,
    ) -> None:
        event = {
            "event": "brain_gateway_event",
            "schema_version": 1,
            "purpose": purpose.value,
            "priority": priority,
            "wait_ms": round(wait_ms, 3),
            "preempted": bool(preempted),
            "preempted_count": int(preempted_count),
            "slot_busy_before": bool(slot_busy_before),
            "preempt_timeout": bool(preempt_timeout),
        }
        self.events.append(event)
        logger.info(
            "brain_gateway_event schema_version=%s purpose=%s priority=%s "
            "wait_ms=%s preempted=%s preempted_count=%s "
            "slot_busy_before=%s preempt_timeout=%s",
            event["schema_version"],
            event["purpose"],
            event["priority"],
            event["wait_ms"],
            event["preempted"],
            event["preempted_count"],
            event["slot_busy_before"],
            event["preempt_timeout"],
        )
        if self._telemetry_sink is not None:
            self._telemetry_sink(dict(event))

    def _emit_preempt_probe(
        self,
        *,
        purpose: BrainPurpose,
        current_purpose: BrainPurpose,
        handle_state: str,
        wait_ms: float,
        preempt_attempts: int,
    ) -> None:
        event = {
            "event": "brain_gateway_preempt_probe",
            "schema_version": 1,
            "purpose": purpose.value,
            "current_purpose": current_purpose.value,
            "handle_state": handle_state,
            "wait_ms": round(wait_ms, 3),
            "preempt_attempts": int(preempt_attempts),
        }
        self.events.append(event)
        logger.info(
            "brain_gateway_preempt_probe schema_version=%s purpose=%s "
            "current_purpose=%s handle_state=%s wait_ms=%s preempt_attempts=%s",
            event["schema_version"],
            event["purpose"],
            event["current_purpose"],
            event["handle_state"],
            event["wait_ms"],
            event["preempt_attempts"],
        )
        if self._telemetry_sink is not None:
            self._telemetry_sink(dict(event))


GATEWAY = BrainGateway()


def reset_gateway_state_for_tests() -> None:
    """Reset process-local gateway state for order-independent tests."""
    _CURRENT_PURPOSE.set(BrainPurpose.NEUTRAL)
    GATEWAY.reset_for_tests()
