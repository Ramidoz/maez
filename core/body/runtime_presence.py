# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Was I actually present during that interval?

THE DEFECT (proven live, 2026-09-01, traces 209364fd… and 72132c09…)

    The host rebooted. Maez came back and said:

        "I've been quiet and stable while you were gone."
        "It's been a calm stretch since you powered down; I've been
         holding the line in the background."

    Both false. Ubuntu was down; there was no background to hold a line
    in. And in the same sentence Maez correctly said "since you powered
    down" — it knew WHY the gap happened and had no way to know THAT IT
    HAD STOPPED.

The substrate never lied. It said `runtime body overall: healthy`,
correctly scoped `#current`, and it said how long since the owner last
spoke. Maez extended a present-tense fact backwards across an interval
the substrate gave it no way to characterize.

    The gap organ measured the OWNER's absence, not Maez's own.

TWO INDEPENDENT CLOCKS

    owner absence   how long since Rohit interacted with me?
                    -> `subjective_duration.completed_gap_rhythm_context`,
                       which keeps its job and is NOT repurposed here
    self absence    was I actually running during that interval?
                    -> this organ

    An interval on the clock is not evidence that the organism inhabited
    the interval.

EVIDENCE, NOT INTERPRETATION

This organ knows exactly one thing: **I was not running between these
points.** It does not know why, and must never say. That the owner
rebooted into Windows is a fact of the DIALOGUE. Cognition can join the
two itself — the machinery supplies evidence and leaves the inference
where it belongs.

NEVER INVENT A DURATION

A clean shutdown marker gives an exact stop time. Without one, the
substrate knows only that the previous instance was alive at its last
heartbeat and was gone by the next start. That is a BOUND, not a
duration, and it is reported as a bound with an explicitly unknown start.
Two timestamps must not become a fabricated precise death.
"""
from __future__ import annotations

import json
import logging
import os
import uuid
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path

logger = logging.getLogger(__name__)

FLAG = "MAEZ_RUNTIME_PRESENCE_ENABLED"
_STATE_NAME = "runtime_presence.json"

FIRST_OBSERVED = "first_observed_instance"
CONTINUOUS = "continuous"
BREAK_EXACT = "break_shutdown_known"
BREAK_BOUNDED = "break_shutdown_unknown"


def enabled() -> bool:
    from core.infra.env_flags import strict_env_flag

    return strict_env_flag(FLAG)


def _now(value: datetime | None = None) -> datetime:
    return value or datetime.now(timezone.utc)


def _parse(value) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _state_path(explicit=None) -> Path:
    if explicit is not None:
        return Path(explicit)
    from core.infra import paths as _paths

    base = getattr(_paths, "memory_dir", None)
    base = Path(base()) if callable(base) else Path("memory")
    return base / _STATE_NAME


def _human(seconds: float) -> str:
    seconds = max(0, int(seconds))
    if seconds < 90:
        return f"{seconds}s"
    minutes = seconds // 60
    if minutes < 90:
        return f"{minutes}m"
    hours, rem_m = divmod(minutes, 60)
    if hours < 48:
        return f"{hours}h {rem_m}m" if rem_m else f"{hours}h"
    days, rem_h = divmod(hours, 24)
    return f"{days}d {rem_h}h" if rem_h else f"{days}d"


@dataclass(frozen=True)
class RuntimeContinuity:
    """What the body knows about its own presence across instances."""

    instance_id: str
    started_at: str
    classification: str
    continuity_break: bool
    previous_instance_id: str = ""
    previous_last_seen_alive: str = ""
    previous_clean_shutdown_at: str = ""
    shutdown_time_known: bool = False
    # Exact only when a clean shutdown marker pinned the stop time.
    offline_seconds_exact: float | None = None
    # Otherwise: the previous instance was alive at its last heartbeat and
    # gone by this start, so offline duration is AT MOST this.
    offline_seconds_upper_bound: float | None = None

    def to_dict(self) -> dict:
        return asdict(self)


def _read_state(path: Path) -> dict:
    try:
        if not path.exists():
            return {}
        return json.loads(path.read_text(encoding="utf-8")) or {}
    except (OSError, json.JSONDecodeError):
        # An unreadable state file means the previous instance is UNKNOWN,
        # never "there wasn't one".
        return {"__unreadable__": True}


def _write_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, sort_keys=True), encoding="utf-8")
    os.replace(tmp, path)


def begin_instance(*, now: datetime | None = None, state_path=None) -> RuntimeContinuity:
    """Open a new runtime instance and describe continuity with the last."""
    moment = _now(now)
    path = _state_path(state_path)
    previous = _read_state(path)
    instance_id = uuid.uuid4().hex[:12]

    prev_id = str(previous.get("instance_id") or "")
    prev_seen = _parse(previous.get("last_seen_alive"))
    prev_clean = _parse(previous.get("clean_shutdown_at"))
    unreadable = bool(previous.get("__unreadable__"))

    if not prev_id and not unreadable:
        continuity = RuntimeContinuity(
            instance_id=instance_id, started_at=moment.isoformat(),
            classification=FIRST_OBSERVED, continuity_break=False,
        )
    elif prev_clean is not None:
        continuity = RuntimeContinuity(
            instance_id=instance_id, started_at=moment.isoformat(),
            classification=BREAK_EXACT, continuity_break=True,
            previous_instance_id=prev_id,
            previous_last_seen_alive=prev_seen.isoformat() if prev_seen else "",
            previous_clean_shutdown_at=prev_clean.isoformat(),
            shutdown_time_known=True,
            offline_seconds_exact=max(0.0, (moment - prev_clean).total_seconds()),
        )
    else:
        continuity = RuntimeContinuity(
            instance_id=instance_id, started_at=moment.isoformat(),
            classification=BREAK_BOUNDED, continuity_break=True,
            previous_instance_id=prev_id,
            previous_last_seen_alive=prev_seen.isoformat() if prev_seen else "",
            shutdown_time_known=False,
            offline_seconds_upper_bound=(
                max(0.0, (moment - prev_seen).total_seconds()) if prev_seen else None
            ),
        )

    _write_state(path, {
        "instance_id": instance_id,
        "started_at": moment.isoformat(),
        "last_seen_alive": moment.isoformat(),
        # Deliberately absent until a graceful stop writes it.
        "previous": {k: v for k, v in continuity.to_dict().items()},
    })
    return continuity


def inspect_state(*, state_path=None) -> dict:
    """READ-ONLY view of the state file. Writes nothing.

    2026-09-02 scar: verifying the organ by calling `open_runtime()` in a
    throwaway process OPENED A NEW INSTANCE and demoted the live daemon's
    record to "previous". The daemon then heartbeated a dead process's id.
    Inspection must never be able to do that, so it has its own door.
    """
    return dict(_read_state(_state_path(state_path)))


def heartbeat(*, now: datetime | None = None, state_path=None) -> None:
    """Record that this instance was alive at this moment. Never raises."""
    try:
        path = _state_path(state_path)
        state = _read_state(path)
        if not state or state.get("__unreadable__"):
            return
        state["last_seen_alive"] = _now(now).isoformat()
        state.pop("clean_shutdown_at", None)
        _write_state(path, state)
    except Exception:  # pragma: no cover
        logger.debug("runtime presence heartbeat skipped", exc_info=True)


def mark_clean_shutdown(*, now: datetime | None = None, state_path=None) -> None:
    """Pin an exact stop time. Absence of this marker is meaningful."""
    try:
        path = _state_path(state_path)
        state = _read_state(path)
        if not state or state.get("__unreadable__"):
            return
        stamp = _now(now).isoformat()
        state["clean_shutdown_at"] = stamp
        state["last_seen_alive"] = stamp
        _write_state(path, state)
        logger.info("runtime_presence: clean shutdown marked at %s", stamp)
    except Exception:  # pragma: no cover
        logger.debug("runtime presence shutdown mark skipped", exc_info=True)


def describe(continuity: RuntimeContinuity | None) -> str:
    """Fixed-size, content-light, cause-free.

    Never grows with the number of historical reboots: only the current
    instance and the one immediately before it are ever described.
    """
    if continuity is None:
        return ""
    started = _parse(continuity.started_at)
    started_s = started.astimezone().strftime("%H:%M") if started else "?"
    lines = ["RUNTIME CONTINUITY (own presence; not a claim about why)"]
    lines.append(f"- current runtime began: {started_s}")

    if continuity.classification == FIRST_OBSERVED:
        lines.append("- no previous runtime instance recorded")
        lines.append("- continuous presence across interval: unknown")
        return "\n".join(lines)

    if continuity.classification == BREAK_EXACT:
        stopped = _parse(continuity.previous_clean_shutdown_at)
        lines.append(
            f"- previous runtime ended: "
            f"{stopped.astimezone().strftime('%H:%M') if stopped else '?'}"
        )
        lines.append("- continuous presence across interval: no")
        if continuity.offline_seconds_exact is not None:
            lines.append(
                f"- completed offline interval: ~{_human(continuity.offline_seconds_exact)}"
            )
        return "\n".join(lines)

    seen = _parse(continuity.previous_last_seen_alive)
    lines.append(
        f"- previous runtime last observed alive: "
        f"{seen.astimezone().strftime('%H:%M') if seen else 'unknown'}"
    )
    lines.append("- continuity break: yes")
    lines.append("- exact shutdown time: unknown")
    if continuity.offline_seconds_upper_bound is not None:
        lines.append(
            f"- offline interval: at most ~{_human(continuity.offline_seconds_upper_bound)} "
            f"(start unknown)"
        )
    return "\n".join(lines)


# Computed once when the process opens its instance, then reused for the
# whole runtime. The fact does not change while the process lives, and
# recomputing per turn would re-read state this instance itself wrote.
_CURRENT: RuntimeContinuity | None = None


def open_runtime(*, now: datetime | None = None, state_path=None) -> RuntimeContinuity | None:
    """Called once at daemon startup. Gated off by default; never raises."""
    global _CURRENT
    if not enabled():
        return None
    try:
        _CURRENT = begin_instance(now=now, state_path=state_path)
        logger.info(
            "runtime_presence instance=%s classification=%s continuity_break=%s "
            "shutdown_time_known=%s offline_exact_s=%s offline_upper_bound_s=%s",
            _CURRENT.instance_id, _CURRENT.classification,
            _CURRENT.continuity_break, _CURRENT.shutdown_time_known,
            _CURRENT.offline_seconds_exact, _CURRENT.offline_seconds_upper_bound,
        )
        return _CURRENT
    except Exception:  # pragma: no cover
        logger.debug("runtime presence open skipped", exc_info=True)
        return None


def current_block() -> str:
    """The model-visible block for this runtime. Empty when disabled."""
    if not enabled() or _CURRENT is None:
        return ""
    try:
        return describe(_CURRENT)
    except Exception:  # pragma: no cover
        return ""


def current_instance_id() -> str:
    """READ-ONLY: this process's runtime-instance id, "" if not opened.

    Consumed by cognitive ancestry so every inference pass names the
    runtime it ran under. Reads the process-lifetime cache only; touches
    no file.
    """
    return _CURRENT.instance_id if _CURRENT is not None else ""
