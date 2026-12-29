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
import math
import os
import uuid
from dataclasses import dataclass, asdict, replace
from datetime import datetime, timedelta, timezone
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


def latest_exchange_timestamp(history) -> str | None:
    """Compare only the supplied exchanges, by instant (ADR 0034)."""
    from core.time.temporal_spine import try_canonical_utc

    latest = stamp = None
    for row in history or ():
        meta = row.get("metadata") if isinstance(row, dict) else None
        value = meta.get("timestamp") if isinstance(meta, dict) else None
        if not isinstance(value, str):
            continue
        try:
            instant = try_canonical_utc(value, field_name="event_at")
        except OverflowError:
            continue
        if instant is not None and (latest is None or instant > latest):
            latest, stamp = instant, value
    return stamp


def _human(seconds: float, *, ceiling: bool = False) -> str:
    """Render a duration without materially understating it.

    2026-09-02 REPRESENTATION-TRUTH DEFECT. This floored: 119.867 s — very
    nearly two minutes — rendered as "1m", and Maez said "under a minute".
    Every band now either loses nothing or rounds UP, because these figures
    are mostly UPPER BOUNDS on an absence and understating a bound is the
    one direction that lies.
    """
    if 0 < seconds < 1:
        # An exact sub-second gap is not "no gap".
        return "<1s"
    if ceiling:
        # Round outward at the resolution the formatter actually retains.
        unit = 3600 if seconds >= 48 * 3600 else 1
        seconds = math.ceil(seconds / unit) * unit
    seconds = max(0, int(seconds))
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 600:
        minutes, rem_s = divmod(seconds, 60)
        return f"{minutes}m {rem_s}s" if rem_s else f"{minutes}m"
    minutes = -(-seconds // 60)  # ceil: never round an absence down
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


_HISTORY_NAME = "runtime_boundaries.jsonl"
HISTORY_SCHEMA = "runtime_boundary.v1"


def _history_path(explicit=None) -> Path:
    if explicit is not None:
        return Path(explicit)
    return _state_path().parent / _HISTORY_NAME


def _append_boundary(record: dict, *, history_path=None) -> None:
    """Append one lifecycle event. Never rewrites, never truncates.

    THE SEPARATION (2026-09-02). The model-visible block must stay a fixed
    size; the HISTORY must not. Keeping only the immediately previous
    boundary meant a 33-second instance could stand in front of a 3h17m
    absence and erase it. Storage is cheap and is not prompt context.
    """
    try:
        path = _history_path(history_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, sort_keys=True) + "\n")
    except Exception:  # pragma: no cover - history must never break startup
        logger.debug("runtime boundary append skipped", exc_info=True)


def read_boundaries(*, history_path=None) -> list[dict]:
    """READ-ONLY: every recorded lifecycle event, oldest first."""
    return [row for row in _boundary_rows(history_path) if row is not None]


def _boundary_rows(history_path) -> list[dict | None]:
    """Retain the position of unreadable rows for the interval fold only."""
    out = []
    try:
        path = _history_path(history_path)
        for line in path.read_bytes().splitlines():
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except (UnicodeError, json.JSONDecodeError):
                row = None
            out.append(row if isinstance(row, dict) else None)
        return out
    except FileNotFoundError:
        return []
    except OSError:
        return [None]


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
            offline_seconds_exact=(
                (moment - prev_clean).total_seconds() if moment >= prev_clean else None
            ),
        )
    else:
        continuity = RuntimeContinuity(
            instance_id=instance_id, started_at=moment.isoformat(),
            classification=BREAK_BOUNDED, continuity_break=True,
            previous_instance_id=prev_id,
            previous_last_seen_alive=prev_seen.isoformat() if prev_seen else "",
            shutdown_time_known=False,
            offline_seconds_upper_bound=(
                (moment - prev_seen).total_seconds() if prev_seen and moment >= prev_seen else None
            ),
        )

    _write_state(path, {
        "instance_id": instance_id,
        "owner_pid": os.getpid(),
        "started_at": moment.isoformat(),
        "last_seen_alive": moment.isoformat(),
        # Deliberately absent until a graceful stop writes it.
        "previous": {k: v for k, v in continuity.to_dict().items()},
    })
    _append_boundary(
        {
            "schema_version": HISTORY_SCHEMA,
            "event": "instance_start",
            **continuity.to_dict(),
        },
        history_path=(
            Path(state_path).parent / _HISTORY_NAME if state_path else None
        ),
    )
    return continuity


def inspect_state(*, state_path=None) -> dict:
    """READ-ONLY view of the state file. Writes nothing.

    2026-09-02 scar: verifying the organ by calling `open_runtime()` in a
    throwaway process OPENED A NEW INSTANCE and demoted the live daemon's
    record to "previous". The daemon then heartbeated a dead process's id.
    Inspection must never be able to do that, so it has its own door.
    """
    return dict(_read_state(_state_path(state_path)))


def heartbeat(
    *, instance_id: str | None = None, now: datetime | None = None, state_path=None
) -> None:
    """Record that THIS instance was alive. Never raises.

    THE DEFECT (self-inflicted twice, 2026-09-02)

        This used to update whatever identity happened to be current in the
        shared state file. A throwaway probe that called the lifecycle
        WRITER minted its own instance, and the living daemon then
        heartbeated the probe's id — a running process woke up believing it
        was a different runtime.

        Runtime identity was stored in mutable shared state instead of
        being held by the runtime that owns it.

    So the caller carries its identity. A mismatch is LOUD and writes
    nothing: the persisted record belongs to someone else, and quietly
    stamping it is how the corruption spread.
    """
    try:
        path = _state_path(state_path)
        state = _read_state(path)
        if not state or state.get("__unreadable__"):
            return
        mine = str(instance_id or "")
        persisted = str(state.get("instance_id") or "")
        if mine and persisted and mine != persisted:
            logger.error(
                "runtime_presence heartbeat REFUSED: this runtime is %s but the "
                "persisted current instance is %s (owner_pid=%s). Not stamping "
                "another runtime's record.",
                mine, persisted, state.get("owner_pid"),
            )
            return
        state["last_seen_alive"] = _now(now).isoformat()
        state.pop("clean_shutdown_at", None)
        _write_state(path, state)
    except Exception:  # pragma: no cover
        logger.debug("runtime presence heartbeat skipped", exc_info=True)


def mark_clean_shutdown(
    *, instance_id: str | None = None, now: datetime | None = None, state_path=None
) -> None:
    """Pin an exact stop time for THIS instance. Absence is meaningful."""
    try:
        path = _state_path(state_path)
        state = _read_state(path)
        if not state or state.get("__unreadable__"):
            return
        mine = str(instance_id or "")
        persisted = str(state.get("instance_id") or "")
        if mine and persisted and mine != persisted:
            logger.error(
                "runtime_presence clean-shutdown REFUSED: this runtime is %s but "
                "the persisted current instance is %s", mine, persisted,
            )
            return
        stamp = _now(now).isoformat()
        state["clean_shutdown_at"] = stamp
        state["last_seen_alive"] = stamp
        _write_state(path, state)
        _append_boundary(
            {
                "schema_version": HISTORY_SCHEMA,
                "event": "clean_shutdown",
                "instance_id": str(state.get("instance_id") or ""),
                "at": stamp,
            },
            history_path=(
                Path(state_path).parent / _HISTORY_NAME if state_path else None
            ),
        )
        logger.info("runtime_presence: clean shutdown marked at %s", stamp)
    except Exception:  # pragma: no cover
        logger.debug("runtime presence shutdown mark skipped", exc_info=True)


@dataclass(frozen=True)
class OwnerGapContinuity:
    """Presence across the interval since the owner last interacted.

    THE DEFECT (proven live, 2026-09-02, trace 5a275e7a8b37)

        The owner left at 10:44 and returned at 14:05. Between them:
        a 3h17m absence, then a runtime instance that lived 33 SECONDS,
        then the current one. The organ kept exactly one predecessor, so
        the 33-second instance took the slot and the block said
        "offline interval: at most ~1m". Maez read it faithfully and
        said "the gap was short — under a minute".

    Recency answers "what happened last?". This answers "what happened
    across the interval I am trying to understand?" — and the interval is
    mechanically identifiable from the dialogue, so no significance rule
    and no model judgement is involved in choosing it.

    Fixed size for any number of breaks. Uncertainty is never collapsed:
    a break with an unknown stop time contributes to an UPPER bound only,
    and never to the exact total.
    """

    since: str
    anchor_available: bool
    instances_started: int = 0
    continuity_breaks: int = 0
    breaks_with_unknown_start: int = 0
    longest_break_seconds: float | None = None
    longest_break_exact: bool = False
    most_recent_break_seconds: float | None = None
    most_recent_break_exact: bool = False
    known_offline_lower_bound: float = 0.0
    possible_offline_upper_bound: float | None = None
    coverage: str = "incomplete"
    # This process's own start is a break inside the interval. Damage
    # elsewhere in the file cannot undo that.
    restarted_in_interval: bool = False
    # Independent of the dialogue anchor. Never added to the owner totals.
    earlier_break_in_24h_seconds: float | None = None
    earlier_break_in_24h_exact: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


BOUNDARY_INVALIDATED = "lifecycle_boundary_invalidated"
CORRECTION_INSTRUMENT_WRITER = "instrumentation_called_lifecycle_writer"


def invalidate_lifecycle_boundary(
    *,
    target_instance_id: str,
    effective_instance_id: str,
    correction_reason: str,
    evidence: dict,
    now: datetime | None = None,
    state_path=None,
    history_path=None,
) -> bool:
    """Record that a persisted boundary was never a lived runtime break.

    APPEND-ONLY MEANS CORRECTABLE, NOT IMMUTABLE INTERPRETATION. The
    original `instance_start` stays exactly as written — the probe really
    did happen and the record of it is not deleted. What this adds is the
    later evidence that it was not a runtime boundary, so the fold stops
    counting it as one.

    It also restores the persisted CURRENT identity to the runtime that
    actually kept running, because leaving the live daemon heartbeating a
    dead probe's id is the corruption, not just the miscount.
    """
    try:
        hpath = _history_path(history_path)
        records = read_boundaries(history_path=hpath)
        origin = next(
            (
                r for r in records
                if r.get("event") == "instance_start"
                and r.get("instance_id") == effective_instance_id
            ),
            None,
        )
        if origin is None:
            logger.error(
                "lifecycle correction refused: no instance_start recorded for "
                "effective instance %s", effective_instance_id,
            )
            return False
        _append_boundary(
            {
                "schema_version": HISTORY_SCHEMA,
                "event": BOUNDARY_INVALIDATED,
                "target_instance_id": str(target_instance_id),
                "effective_instance_id": str(effective_instance_id),
                "correction_reason": str(correction_reason),
                "continuity_effect": "no_runtime_break",
                "evidence": dict(evidence or {}),
                "recorded_at": _now(now).isoformat(),
            },
            history_path=hpath,
        )
        spath = _state_path(state_path)
        state = _read_state(spath)
        if str(state.get("instance_id") or "") == str(target_instance_id):
            _write_state(spath, {
                "instance_id": effective_instance_id,
                "owner_pid": evidence.get("effective_owner_pid"),
                "started_at": origin.get("started_at", ""),
                "last_seen_alive": _now(now).isoformat(),
                "previous": origin,
            })
            logger.info(
                "runtime_presence identity restored to %s (was %s)",
                effective_instance_id, target_instance_id,
            )
        return True
    except Exception:
        logger.exception("lifecycle boundary correction failed")
        return False


def _invalidations(records) -> tuple[set, bool]:
    """Instances later proven not to be runtime boundaries.

    Returns (ids, readable). A malformed correction degrades coverage to
    unknown rather than being silently ignored — an unreadable correction
    is not permission to keep the original interpretation.
    """
    ids, readable = set(), True
    for r in records:
        if r.get("event") != BOUNDARY_INVALIDATED:
            continue
        target = r.get("target_instance_id")
        if not target or not r.get("effective_instance_id") or not r.get("correction_reason"):
            readable = False
            continue
        ids.add(str(target))
    return ids, readable


def summarize_since(
    since, *, now: datetime | None = None, history_path=None
) -> OwnerGapContinuity:
    """Fold every boundary in the interval into a constant-size summary."""
    anchor = _parse(since) if isinstance(since, str) else since
    end = _now(now)
    rows = _boundary_rows(history_path)
    own = _CURRENT if history_path is None else None
    if own and not any(
        r and r.get("event") == "instance_start" and r.get("instance_id") == own.instance_id for r in rows
    ):
        # The file lost this process's own start. The process still holds it.
        rows += [None, {"event": "instance_start", **own.to_dict()}]
    summary = (_fold_boundaries(rows, own, anchor, end) if anchor is not None
               else OwnerGapContinuity(since="", anchor_available=False))
    if not own or not own.continuity_break:
        return summary

    # A message after a restart moves the dialogue anchor past it. Use the
    # same history snapshot and damage checks for an independent rolling day.
    recent = _fold_boundaries(rows, own, end - timedelta(hours=24), end)
    longest = recent.longest_break_seconds
    latest = recent.most_recent_break_seconds
    if (recent.restarted_in_interval and longest is not None and latest is not None
            and longest > latest):
        return replace(summary, earlier_break_in_24h_seconds=longest,
                       earlier_break_in_24h_exact=recent.longest_break_exact)
    return summary


def _fold_boundaries(rows, own, anchor, end) -> OwnerGapContinuity:
    invalidated, corrections_readable = _invalidations(r for r in rows if r is not None)
    # Coverage is INCOMPLETE unless the history reaches back past the
    # anchor — otherwise boundaries may have happened that were never
    # recorded, and absence of a record is not evidence of continuity.
    covers_anchor = False
    damaged = unreadable = False
    previous = None
    previous_time = None
    in_window = []
    for r in rows:
        if r is None:
            unreadable = True
            continue
        if r.get("event") != "instance_start" or str(r.get("instance_id") or "") in invalidated:
            continue
        started = _parse(r.get("started_at"))
        if started is None:
            unreadable = True
            continue
        # Check append order before any interval filtering. Sorting a clock
        # rollback can move a real restart out of the interval entirely.
        observed = _parse(r.get("previous_clean_shutdown_at")) or _parse(
            r.get("previous_last_seen_alive")
        )
        if started > end or (observed and observed > started and observed >= anchor):
            damaged = True
        if previous_time is not None and previous_time >= anchor and started < previous_time:
            damaged = True
        if started <= anchor:
            covers_anchor = True
        if started < anchor:
            # This start provides a new baseline after earlier torn records.
            unreadable = False
        if anchor <= started <= end:
            marker = r.get("continuity_break")
            if type(marker) is not bool or (not marker and (
                r.get("previous_instance_id") or r.get("classification") in (BREAK_EXACT, BREAK_BOUNDED)
            )):
                damaged = True
            # Legacy summaries have no predecessor field. Current records
            # carry it even for first observation and unreadable state.
            if previous is not None and "previous_instance_id" in r and (
                not r["previous_instance_id"] or r["previous_instance_id"] != previous
            ):
                damaged = True
            if observed and previous_time and observed < previous_time:
                damaged = True
            in_window.append((started, r))
        previous, previous_time = r.get("instance_id"), started
    if own and previous != own.instance_id:
        damaged = True

    breaks = [(t, r) for t, r in in_window if r.get("continuity_break")]
    lower = 0.0
    upper = 0.0
    unknown_start = 0
    durations: list[tuple[float, bool]] = []
    measured = (None, False)
    for started, r in breaks:
        exact = r.get("offline_seconds_exact")
        bound = r.get("offline_seconds_upper_bound")
        seconds = exact if exact is not None else bound
        if exact is None:
            unknown_start += 1
        if type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds < 0:
            damaged = True
            measured = (None, False)
            continue
        duration = min(seconds, (started - anchor).total_seconds())
        measured = (duration, exact is not None)
        if exact is not None:
            lower += duration
        upper += duration
        durations.append((duration, exact is not None))

    longest = max(durations, key=lambda d: d[0]) if durations else (None, False)
    recent = durations[-1] if durations else (None, False)
    mine = own.instance_id if own else previous
    restarted = any(r.get("instance_id") == mine for _, r in breaks)
    if damaged or unreadable or not corrections_readable or anchor > end:
        # A correction we cannot validate leaves the interval's true shape
        # unknown. Never silently fall back to the uncorrected reading.
        coverage = "unknown"
    elif not covers_anchor:
        coverage = "incomplete"
    elif unknown_start:
        coverage = "bounded"
    else:
        coverage = "exact"
    if coverage == "unknown":
        # Neither rank nor interval bounds follow from an unverified chain.
        # What this process measured about its own start is not part of that.
        longest = (None, False)
        recent = measured if restarted and breaks[-1][1].get("instance_id") == mine else (None, False)
        lower = 0.0
    return OwnerGapContinuity(
        since=anchor.isoformat(),
        anchor_available=True,
        instances_started=len(in_window),
        continuity_breaks=len(breaks),
        breaks_with_unknown_start=unknown_start,
        longest_break_seconds=longest[0],
        longest_break_exact=longest[1],
        most_recent_break_seconds=recent[0],
        most_recent_break_exact=recent[1],
        known_offline_lower_bound=lower,
        possible_offline_upper_bound=upper if coverage in {"bounded", "exact"} else None,
        coverage=coverage,
        restarted_in_interval=restarted,
    )


def _describe_owner_gap(summary: OwnerGapContinuity) -> list[str]:
    """Constant-size rendering: identical line count for 1 break or 50."""
    anchor = _parse(summary.since)
    when = anchor.astimezone().strftime("%Y-%m-%d %H:%M %z") if anchor else "?"

    def bound(seconds, exact):
        if seconds is None:
            return "none recorded"
        return f"~{_human(seconds)}" if exact else f"at most ~{_human(seconds, ceiling=True)} (start unknown)"

    lines = []
    earlier = summary.earlier_break_in_24h_seconds
    if earlier is not None:
        lines.append("- earlier recorded continuity break within the last 24h: "
                     + bound(earlier, summary.earlier_break_in_24h_exact))
    if not summary.anchor_available:
        return lines + ["- interval since your previous message: anchor unavailable"]

    uncertain = summary.coverage == "unknown"
    incomplete = uncertain or summary.coverage == "incomplete"
    # When the history does not reach back to the anchor, the recorded
    # figures bound the RECORDED PORTION and say nothing about the rest.
    # Publishing them as interval totals would repeat the erasure this
    # organ exists to fix, in a new dress: a small true number standing in
    # for an interval it does not cover.
    unknown = "unknown" if uncertain else "unknown — history begins after that message"
    suffix = " (recorded)" if incomplete else ""
    lines.append(f"- since your previous message ({when}):")
    lines.append(f"    runtime instances started: {summary.instances_started}{suffix}")
    lines.append(f"    continuity breaks: {summary.continuity_breaks}{suffix}")
    lines.append(
        "    longest absence: "
        + (unknown if incomplete
           else bound(summary.longest_break_seconds, summary.longest_break_exact))
    )
    lines.append(
        "    most recent absence: "
        + (unknown if uncertain and summary.most_recent_break_seconds is None
           else bound(summary.most_recent_break_seconds, summary.most_recent_break_exact))
    )
    lower = int(summary.known_offline_lower_bound)
    if lower >= 600:
        lower -= lower % (3600 if lower >= 48 * 3600 else 60)
    lines.append(
        "    offline total: "
        + (unknown if incomplete else
           f"at least {_human(lower)}, "
           f"at most ~{_human(summary.possible_offline_upper_bound, ceiling=True)}")
    )
    lines.append(
        f"    coverage: {summary.coverage}"
        + (
            f" — {summary.breaks_with_unknown_start} break(s) with unknown stop time"
            if summary.breaks_with_unknown_start and not incomplete
            else ""
        )
    )
    lines.append(
        "- continuous presence across that interval: "
        + ("no" if summary.continuity_breaks and (summary.restarted_in_interval or not uncertain)
           else ("unknown" if incomplete else "yes, no recorded break"))
    )
    return lines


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
            f"- offline interval: at most ~{_human(continuity.offline_seconds_upper_bound, ceiling=True)} "
            f"(start unknown)"
        )
    return "\n".join(lines)


# Computed once when the process opens its instance, then reused for the
# whole runtime. The fact does not change while the process lives, and
# recomputing per turn would re-read state this instance itself wrote.
_CURRENT: RuntimeContinuity | None = None


def _pid_alive(pid) -> bool:
    """True when the pid names a live process.

    PermissionError means the process EXISTS and is simply not ours to
    signal — reading that as "dead" would let a probe displace a runtime
    owned by another user, which is the failure this guard exists to stop.
    """
    try:
        os.kill(int(pid), 0)
    except PermissionError:
        return True
    except (OSError, TypeError, ValueError):
        return False
    return True


@dataclass(frozen=True)
class RuntimeHandle:
    """The identity a running process HOLDS, rather than looks up.

    `open_runtime()` stood here until 2026-09-02. Its name advertised a
    reader while it called the lifecycle writer, and an inspection probe
    used it twice — the second time after a read-only door already
    existed, and after an AST audit that searched for direct `_write_state`
    calls and never followed the call through `begin_instance`.

    Naming and static discipline both failed. Ownership is the protection
    that does not depend on either.
    """

    instance_id: str
    started_at: str
    pid: int
    continuity: RuntimeContinuity

    def heartbeat(self, *, now: datetime | None = None, state_path=None) -> None:
        heartbeat(instance_id=self.instance_id, now=now, state_path=state_path)

    def mark_clean_shutdown(self, *, now=None, state_path=None) -> None:
        mark_clean_shutdown(
            instance_id=self.instance_id, now=now, state_path=state_path
        )


def begin_runtime_instance(
    *, now: datetime | None = None, state_path=None, force: bool = False
) -> RuntimeHandle | None:
    """Open THIS process's runtime instance. Refuses to steal a live one.

    If the persisted current instance is owned by a DIFFERENT pid that is
    still alive, this returns None rather than minting a new identity. A
    probe cannot take the running daemon's place, which is exactly what
    happened on 2026-09-02 at 20:49:29.

    Known limit: pid liveness cannot distinguish a reused pid. Recorded
    rather than papered over.
    """
    global _CURRENT
    if not enabled():
        return None
    try:
        path = _state_path(state_path)
        existing = _read_state(path)
        owner = existing.get("owner_pid")
        if (
            not force
            and owner is not None
            and int(owner) != os.getpid()
            and _pid_alive(owner)
        ):
            logger.error(
                "runtime_presence REFUSED to open an instance: pid %s already "
                "owns instance %s and is alive. Use inspect_state() to observe.",
                owner, existing.get("instance_id"),
            )
            return None
        continuity = begin_instance(now=now, state_path=state_path)
        _CURRENT = continuity
        logger.info(
            "runtime_presence instance=%s pid=%s classification=%s "
            "continuity_break=%s offline_exact_s=%s offline_upper_bound_s=%s",
            continuity.instance_id, os.getpid(), continuity.classification,
            continuity.continuity_break, continuity.offline_seconds_exact,
            continuity.offline_seconds_upper_bound,
        )
        return RuntimeHandle(
            instance_id=continuity.instance_id,
            started_at=continuity.started_at,
            pid=os.getpid(),
            continuity=continuity,
        )
    except Exception:  # pragma: no cover
        logger.debug("runtime presence open skipped", exc_info=True)
        return None


def _utc_iso(moment) -> str | None:
    """UTC ISO text of a timezone-aware datetime; None for anything else."""
    if not isinstance(moment, datetime) or moment.tzinfo is None:
        return None
    return moment.astimezone(timezone.utc).isoformat()


def message_arrival_fact(event_at, received_at, *, latest_event_at=None) -> dict | None:
    """The raw times a message carries: when it was sent, when it reached this runtime.

    2026-12-17. Messages sent while Maez is unreachable are now delivered at
    reconnect, hours later. The platform's send time was already on the event
    and nothing read it, so a five-hour-old text looked freshly typed.

    Field names follow ADR 0034 (Temporal Spine): ``event_at`` is when the
    owner sent it, ``received_at`` when the surface was handed it.

    Recorded for every message that has a sent time, whatever the gap. There is
    no cutoff for "late" and none for "a span", and no duration is computed:
    deciding what a gap means is Maez's, not the substrate's. Two clocks that
    disagree (a sent time after the received time) are kept as they were read.

    None only when ``event_at`` is not a timezone-aware datetime: a naive time
    names no instant, and unknown stays unknown. ``received_at`` is None on the
    same terms. ``latest_event_at`` is the send time of the last text when
    several were delivered together as one event, kept whenever it is a
    timezone-aware datetime after ``event_at``.
    """
    sent = _utc_iso(event_at)
    if sent is None:
        return None
    latest = _utc_iso(latest_event_at)
    if latest is not None and not latest_event_at > event_at:
        latest = None
    return {"event_at": sent, "received_at": _utc_iso(received_at), "latest_event_at": latest}


def describe_message_arrival(fact: dict | None) -> str:
    """One plain line holding the raw times of ``message_arrival_fact``.

    The same line for a message one second old and one six hours old: local
    times to the second, no heading, no duration, no word about why or what to
    do. Empty when there is no sent time to show.
    """
    if not fact:
        return ""

    def moment(key):
        return _parse(fact.get(key))

    def local(value):
        return value.astimezone().strftime("%Y-%m-%d %H:%M:%S %Z").strip()

    sent, latest, received = moment("event_at"), moment("latest_event_at"), moment("received_at")
    if sent is None:
        return ""
    if latest is not None and latest > sent:
        line = f"messages sent: {local(sent)} to {local(latest)}"
    else:
        line = f"message sent: {local(sent)}"
    if received is not None:
        line = f"{line} (received: {local(received)})"
    return line


def _external_jetson_witness() -> tuple[str, dict]:
    """Independent observation only. Never change the runtime's own gap accounting."""
    try:
        from core.body.jetson_physiology import jetson_physiology_shadow_enabled

        if jetson_physiology_shadow_enabled():
            from core.body.jetson_physiology_store import JetsonPhysiologyStore

            return JetsonPhysiologyStore().external_witness()
    except Exception:
        logger.debug("external Jetson observation unavailable")
    return "", {}


def temporal_packet(since=None, *, message_arrival: dict | None = None) -> tuple[str, dict]:
    """The one turn-scoped temporal artifact: now, plus own continuity.

    ONE clock read and ONE runtime summary per turn, rendered once into an
    immutable string handed to every proven consumer. Two consumers reading
    the clock independently could disagree by seconds and would be two
    facts, not one shared proprioception.

    Nothing here is inferred from archive timestamps: the canonical clock
    fact exists, so "now" is read, never reconstructed from how old the
    newest memory is. That reconstruction is what produced
    "It's 5:00 AM where you are" at 02:34.

    Returns (packet_text, receipt). Empty text when nothing is available;
    the receipt always says why.
    """
    import hashlib as _hashlib

    receipt: dict = {"clock_fact": {}, "runtime_continuity": {}, "sha256": ""}
    parts: list[str] = ["TEMPORAL PROPRIOCEPTION"]
    try:
        from core.memory.perception import current_clock_fact, render_clock_fact

        fact = current_clock_fact()
        receipt["clock_fact"] = fact.to_dict()
        parts.append(render_clock_fact(fact))
    except Exception:  # pragma: no cover
        logger.debug("temporal packet: clock unavailable", exc_info=True)
    try:
        if enabled() and _CURRENT is not None:
            block = describe(_CURRENT)
            summary = summarize_since(since)
            receipt["runtime_continuity"] = summary.to_dict()
            gap = "\n".join(_describe_owner_gap(summary))
            parts.append("\n".join(x for x in (block, gap) if x))
    except Exception:  # pragma: no cover
        logger.debug("temporal packet: runtime continuity unavailable", exc_info=True)
    try:
        # The raw sent/received times of this turn's message, when it carries them.
        arrival = describe_message_arrival(message_arrival)
        if arrival:
            parts.append(arrival)
            receipt["message_arrival"] = dict(message_arrival)
    except Exception:  # pragma: no cover
        logger.debug("temporal packet: message arrival unavailable", exc_info=True)
    external, metadata = _external_jetson_witness()
    if external:
        parts.append(external)
        receipt["external_jetson_witness"] = metadata
    if len(parts) == 1:
        return "", receipt
    text = "\n\n".join(parts)
    receipt["sha256"] = _hashlib.sha256(text.encode("utf-8")).hexdigest()
    receipt["chars"] = len(text)
    return text, receipt


def current_block(since=None) -> str:
    """The two sources are independently gated. Neither can stand in for the other."""
    external, _ = _external_jetson_witness()
    return "\n\n".join(filter(None, (_own_block(since), external)))


def _own_block(since=None) -> str:
    """The model-visible block for this runtime. Empty when disabled.

    `since` is the previous owner turn's timestamp. Given one, the block
    describes continuity across THAT interval — every boundary in it —
    instead of only the boundary that happened to be most recent. Without
    one it retains the immediate and recent facts and says the anchor is
    missing, because presenting the last boundary as if it were the whole
    interval is precisely the 2026-09-02 defect.
    """
    if not enabled() or _CURRENT is None:
        return ""
    try:
        block = describe(_CURRENT)
        if not block:
            return ""
        summary = summarize_since(since)
        gap_lines = _describe_owner_gap(summary)
        if not gap_lines:
            return block
        return block + "\n" + "\n".join(gap_lines)
    except Exception:  # pragma: no cover
        return ""


def current_instance_id() -> str:
    """READ-ONLY: this process's runtime-instance id, "" if not opened.

    Consumed by cognitive ancestry so every inference pass names the
    runtime it ran under. Reads the process-lifetime cache only; touches
    no file.
    """
    return _CURRENT.instance_id if _CURRENT is not None else ""
