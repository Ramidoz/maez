from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Mapping


class ReasonCode(str, Enum):
    WAKE_PERCEPTION_CHANGED = "wake_perception_changed"
    WAKE_NEW_FAILURE = "wake_new_failure"
    WAKE_OPEN_WANT = "wake_open_want"
    WAKE_MEMORY_DELTA = "wake_memory_delta"
    WAKE_SIGNAL_AVAILABILITY_CHANGED = "wake_signal_availability_changed"
    WAKE_SCHEDULED = "wake_scheduled"
    WAKE_MIN_FLOOR = "wake_min_floor"
    WAKE_PLASTIC_SHIFT = "wake_plastic_shift"
    WAKE_ATTENTION = "wake_attention"
    WAKE_FAIL_OPEN = "wake_fail_open"
    SKIP_NOTHING_SALIENT = "skip_nothing_salient"
    SKIP_UNCHANGED = "skip_unchanged"


@dataclass
class DoormanSignals:
    perception_changed: bool
    new_failures: int
    open_wants: int
    memory_delta: bool
    signal_availability_changed: bool
    scheduled_due: bool
    quiet_skips: int
    min_floor: int | None
    # Carried for telemetry only. The deterministic wake path must not read it.
    presence: str = "unknown"
    # Internal edge-triggered plastic body shift or sustained surprise wake signal.
    plastic_shift: bool = False
    # Learned attention controller decision to wake on Maez's own open threads/curiosity.
    attention_wake: bool = False


@dataclass(frozen=True)
class DoormanVerdict:
    wake: bool
    reason_code: ReasonCode
    signals_present: tuple[str, ...] = ()


def _nonnegative_int(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError("expected nonnegative int")
    if value < 0:
        raise ValueError("expected nonnegative int")
    return value


def _bool(value: object) -> bool:
    if not isinstance(value, bool):
        raise TypeError("expected bool")
    return value


def _fail_open() -> DoormanVerdict:
    return DoormanVerdict(True, ReasonCode.WAKE_FAIL_OPEN, ())


_SALIENT_PERCEPTION_KEYS = (
    "screen_state",
    "screen_success",
    "screen_activity",
    "screen_application",
    "screen_focus_level",
    "signal_availability",
)


def _normalize_salient_value(value: object) -> str | bool | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() or None


def _salient_perception_view(state: object) -> tuple[tuple[str, str | bool | None], ...] | None:
    if not isinstance(state, Mapping):
        return None
    return tuple(
        (key, _normalize_salient_value(state.get(key)))
        for key in _SALIENT_PERCEPTION_KEYS
    )


def salient_perception_changed(previous: object, current: object) -> bool:
    """Return whether sourced perception changed in a way worth waking the cycle.

    This is deliberately narrower than the legacy fixation signature. Disk
    percentages, process counts, git dirtiness, timestamps, and similar runtime
    drift are not meaningful "moments" for the doorman.
    """
    previous_view = _salient_perception_view(previous)
    current_view = _salient_perception_view(current)
    if previous_view is None or current_view is None:
        return True
    return previous_view != current_view


def decide(signals: object) -> DoormanVerdict:
    """Decide whether the cycle should wake the deep brain.

    The decider is deliberately conservative: malformed or uncertain inputs
    wake instead of skip. Missing a real moment is worse than wasting a cycle.
    """
    if not isinstance(signals, DoormanSignals):
        return _fail_open()

    try:
        new_failures = _nonnegative_int(signals.new_failures)
        open_wants = _nonnegative_int(signals.open_wants)
        quiet_skips = _nonnegative_int(signals.quiet_skips)
        min_floor = None if signals.min_floor is None else _nonnegative_int(signals.min_floor)
        perception_changed = _bool(signals.perception_changed)
        memory_delta = _bool(signals.memory_delta)
        signal_availability_changed = _bool(signals.signal_availability_changed)
        scheduled_due = _bool(signals.scheduled_due)
        plastic_shift = _bool(signals.plastic_shift)
        attention_wake = _bool(signals.attention_wake)

        present: list[str] = []
        if new_failures > 0:
            present.append("new_failure")
        if open_wants > 0:
            present.append("open_want")
        if memory_delta:
            present.append("memory_delta")
        if signal_availability_changed:
            present.append("signal_availability_changed")
        if perception_changed:
            present.append("perception_changed")
        if plastic_shift:
            present.append("plastic_shift")
        if attention_wake:
            present.append("attention_wake")
        if scheduled_due:
            present.append("scheduled_due")
        if min_floor is not None and quiet_skips >= min_floor:
            present.append("min_floor_due")

        signals_present = tuple(present)
        if new_failures > 0:
            return DoormanVerdict(True, ReasonCode.WAKE_NEW_FAILURE, signals_present)
        if open_wants > 0:
            return DoormanVerdict(True, ReasonCode.WAKE_OPEN_WANT, signals_present)
        if memory_delta:
            return DoormanVerdict(True, ReasonCode.WAKE_MEMORY_DELTA, signals_present)
        if signal_availability_changed:
            return DoormanVerdict(
                True,
                ReasonCode.WAKE_SIGNAL_AVAILABILITY_CHANGED,
                signals_present,
            )
        if perception_changed:
            return DoormanVerdict(
                True,
                ReasonCode.WAKE_PERCEPTION_CHANGED,
                signals_present,
            )
        if plastic_shift:
            return DoormanVerdict(
                True,
                ReasonCode.WAKE_PLASTIC_SHIFT,
                signals_present,
            )
        if scheduled_due:
            return DoormanVerdict(True, ReasonCode.WAKE_SCHEDULED, signals_present)
        if attention_wake:
            return DoormanVerdict(True, ReasonCode.WAKE_ATTENTION, signals_present)
        if min_floor is not None and quiet_skips >= min_floor:
            return DoormanVerdict(True, ReasonCode.WAKE_MIN_FLOOR, signals_present)
        return DoormanVerdict(False, ReasonCode.SKIP_NOTHING_SALIENT, signals_present)
    except Exception:
        return _fail_open()
