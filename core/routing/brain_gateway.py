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


class BrainBusy(Exception):
    """The slot was unavailable. No request ran."""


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


def _bound_turn_root() -> str:
    """The caller's turn root, or "" when none is bound. Never mints one."""
    try:
        from core.actions.execution_identity import current_turn_root
        root = current_turn_root()
        return root if type(root) is str else ""
    except Exception:
        return ""


_TURN_OBSERVER = contextvars.ContextVar("authenticated_gateway_turn_observer", default=None)


@contextlib.contextmanager
def with_turn_observer(turn_root, observer):
    """An authenticated caller supplies its exact turn witness for this extent."""
    token = _TURN_OBSERVER.set((turn_root, observer) if turn_root and
                               turn_root == _bound_turn_root() else None)
    try:
        yield
    finally:
        _TURN_OBSERVER.reset(token)


class _InFlight:
    def __init__(self, *, purpose: BrainPurpose, priority: int, witness=None):
        self.purpose = purpose
        self.priority = priority
        # Identity only: which turn holds the slot. It affects no priority or order.
        self.witness = witness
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
        self._admission_stamp = object()
        self._ordinary_waiters = 0
        # The owner reply whose optional follow-ups may still come. Between two
        # of them the slot is free and nobody waits, but the brain is not idle.
        self._investigation = None
        self.events = deque(maxlen=max(1, int(max_events)))
    @staticmethod
    def _note_turn(kind: str, witness, facts: dict) -> None:
        if witness is None:
            return
        try:
            turn_root, observer = witness
            observer(kind, turn_root, dict(facts))
        except Exception:
            pass

    def reset_for_tests(self) -> None:
        """Clear retained singleton state between hermetic tests."""
        with self._condition:
            self.events.clear()
            self._in_flight = None
            self._investigation = None
            self._admission_stamp = object()
            self._condition.notify_all()

    def end_investigation(self, investigation) -> None:
        """The reply that owned these follow-ups is finished. Another one's is left alone."""
        with self._condition:
            if self._investigation is investigation:
                self._investigation = None

    def _claim_idle(self, *, purpose: BrainPurpose, priority: int, witness, deadline) -> _InFlight:
        """Let one background call finish, without joining the queue or invalidating follow-ups."""
        if purpose is not BrainPurpose.NEUTRAL:
            raise ValueError("idle-only admission is for neutral work")
        with self._condition:
            slot, stamp = self._in_flight, self._admission_stamp
            if (slot and slot.purpose not in _FOREGROUND_PURPOSES
                    and not self._ordinary_waiters and self._investigation is None):
                grace = 2.0 if deadline is None else min(2.0, deadline - time.monotonic())
                self._condition.wait_for(lambda: self._in_flight is not slot, timeout=grace)
            now = time.monotonic()
            expires = getattr(self._investigation, "deadline", None)
            if (self._in_flight or self._ordinary_waiters or self._admission_stamp is not stamp
                    or (deadline is not None and now >= deadline)
                    or (self._investigation is not None and (expires is None or now < expires))):
                raise BrainBusy()
            self._in_flight = _InFlight(purpose=purpose, priority=priority, witness=witness)
            return self._in_flight

    def submit(self, *, purpose, run_streaming_fn: Callable[[], Iterable], investigation=None,
               deadline: float | None = None, idle_only: bool = False) -> str:
        from core.learning.technical_trial import current as _trial_current
        trial = _trial_current()
        if trial is not None:
            trial.check()
        purpose = _coerce_purpose(purpose)
        priority = priority_of(purpose)
        wait_started = time.monotonic()
        witness = _TURN_OBSERVER.get()
        if witness is not None and witness[0] != _bound_turn_root():
            witness = None
        slot_busy_before = False
        preempted_count = 0
        preempt_timeout = False
        record: _InFlight | None = None

        followup = investigation is not None and investigation.step is not None
        if idle_only:
            record = self._claim_idle(purpose=purpose, priority=priority, witness=witness, deadline=deadline)
        with self._condition:
            stamp = object()
            if not followup and not idle_only:
                # Even a waiter invalidates an optional follow-up. Regular
                # callers keep their existing priority and queue behavior.
                self._admission_stamp = stamp
                self._ordinary_waiters += 1

        try:
            if followup:
                investigation.check()
                with self._condition:
                    if (purpose is not BrainPurpose.OWNER_RECALL or trial is not None
                            or self._in_flight is not None or self._ordinary_waiters
                            or self._admission_stamp is not investigation.gateway_stamp):
                        raise BrainPreempted()
                    self._admission_stamp = investigation.gateway_stamp = stamp
                    record = _InFlight(purpose=purpose, priority=priority, witness=witness)
                    self._in_flight = record

                def check_admission():
                    with self._condition:
                        if (self._in_flight is not record or record.cancel_requested
                                or self._admission_stamp is not stamp or self._ordinary_waiters):
                            raise BrainPreempted()

                investigation.check_admission = check_admission
            elif not idle_only:
                try:
                    record, slot_busy_before, preempted_count, preempt_timeout = self._reserve_slot(
                        purpose=purpose,
                        priority=priority,
                        slot_busy_before=slot_busy_before,
                        preempted_count=preempted_count,
                        preempt_timeout=preempt_timeout,
                        deadline=deadline,
                        witness=witness,
                    )
                finally:
                    with self._condition:
                        self._ordinary_waiters -= 1
                if investigation is not None:
                    investigation.start(stamp)
                    with self._condition:
                        self._investigation = investigation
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
                witness=witness,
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
                witness=witness,
            )
            raise
        except Exception:
            self._note_turn("submit_raised", witness, {})
            raise
        finally:
            if followup:
                investigation.check_admission = None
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
        deadline: float | None = None,
        witness=None,
    ) -> tuple[_InFlight, bool, int, bool]:
        probe_started = time.monotonic()
        if priority >= 50:
            try:
                from core.self_dev.workshop_runtime import cancel_background_workshop_jobs

                cancel_background_workshop_jobs()
            except Exception:
                pass
        from core.learning.technical_trial import current as _trial_current
        trial = _trial_current()
        while True:
            if deadline is not None and time.monotonic() >= deadline:
                raise TimeoutError("brain gateway admission deadline")
            if trial is not None:
                trial.check()
            call_to_cancel = None
            with self._condition:
                current = self._in_flight
                if current is None:
                    record = _InFlight(purpose=purpose, priority=priority, witness=witness)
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
                        witness=witness,
                        current_witness=current.witness,
                    )
                else:
                    self._condition.wait(timeout=0.05)
                    continue
            if call_to_cancel is not None and call_to_cancel.cancel():
                preempt_timeout = True
            with self._condition:
                # Cancellation ran outside the lock. The holder may already
                # have released and notified. Recheck priority for a replacement.
                if self._in_flight is current:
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
        witness=None,
    ) -> None:
        self._note_turn("call_ended", witness, {
            "purpose": purpose.value, "preempted": bool(preempted),
            "preempt_timeout": bool(preempt_timeout), "slot_busy_before": bool(slot_busy_before)})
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
        witness=None,
        current_witness=None,
    ) -> None:
        self._note_turn("requested_preemption", witness,
                        {"purpose": purpose.value, "handle_state": handle_state})
        self._note_turn("preemption_requested_against", current_witness,
                        {"handle_state": handle_state})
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
