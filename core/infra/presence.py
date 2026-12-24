"""One-way daemon → web projection. ADR 0024 and ADR 0029, rule 2.

No organ imports. The daemon owns the file. The web process re-projects
untrusted bytes through the same closed schema, without opening any ledger.
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
import re
import stat
import tempfile
import threading
import time

from core.infra import paths

# Fixed projection plus space for one bounded job descriptor per CPU slot.
_BASE_BYTES = 16 * 1024
# Mirror WatchdogConfig.velocity_max_seconds without importing daemon dependencies.
_WATCHDOG_S = 120.0
SENSORY_CHANNELS = {
    "net_flow",
    "disk_io",
    "repo_fs",
    "workshop_fs",
    "workshop_proc",
    "host_load",
    "body_regulation",
    "dialogue",
    "self_cognition",
}
_STAGES = {"reasoning", "cycle_sleep", "cycle_error_recovered", "perception_error_recovered"}
_TERMINAL = {"exited", "crashed", "stopped", "quota_exceeded"}


def snapshot_path() -> Path:
    return paths.memory_dir() / "plastic" / "presence_snapshot.json"


def _number(value, low=0, high=2**53 - 1):
    if type(value) in (int, float) and low <= value <= high and math.isfinite(value):
        return value
    return None


def _count(value):
    return _number(value) if type(value) is int else None


def _label(value, allowed, default="unknown"):
    return value if type(value) is str and value in allowed else default


def reasoning_telemetry(*, stream, posture):
    """Keep only observed controller measurements, including zero and False."""
    out = {}
    if isinstance(stream, dict):
        for key in ("stream_turns", "stream_epoch"):
            if (value := _count(stream.get(key))) is not None:
                out[key] = value
    if isinstance(posture, dict):
        if (drive := _number(posture.get("reasoning_drive"), 0, 1)) is not None:
            out["reasoning_drive"] = drive
        if type(enabled := posture.get("think_enabled")) is bool:
            out["think_enabled"] = enabled
    return out


def workshop_identity(job):
    """Closed job identity shared by the web and chat projections."""
    key = job.get("process_id")
    status = _label(job.get("status"), _TERMINAL | {"starting", "running"})
    if type(key) is str and re.fullmatch(r"proc-[0-9a-f]{16}", key) and status != "unknown":
        return key, status
    return None


def _garden(jobs):
    if jobs is None:
        return dict(running_count=None, recent_count=None, jobs=None)
    safe = []
    for job in jobs:
        if identity := workshop_identity(job):
            key, status = identity
            safe.append(dict(process_id=key, status=status, bytes=_count(job.get("bytes"))))
    return dict(
        running_count=sum(j["status"] == "running" for j in safe),
        recent_count=sum(j["status"] in _TERMINAL for j in safe),
        jobs=safe,
    )


def _continuous(raw):
    """The continuous body's numbers, or None when it is off or the file predates them."""
    if not isinstance(raw, dict) or not raw:
        return None
    return dict(
        lived_ticks=_count(raw.get("lived_ticks")),
        hardware_epoch=_count(raw.get("hardware_epoch")),
        channels=_count(raw.get("channels")),
        arrived=_count(raw.get("arrived")),
        last_look_age_s=_number(raw.get("last_look_age_s")),
        with_own_activity=_number(raw.get("with_own_activity"), low=-(2**53)),
        with_own_activity_rank=_number(raw.get("with_own_activity_rank"), 0, 1),
        without_own_activity=_number(raw.get("without_own_activity"), low=-(2**53)),
        without_own_activity_rank=_number(raw.get("without_own_activity_rank"), 0, 1),
    )


def _meaning(raw):
    """How much the owner has taught, as three numbers. A phrase has no way in."""
    raw = raw if isinstance(raw, dict) else {}
    return {key: _count(raw.get(key)) for key in ("bindings", "corrections", "picks")}


def _project(
    *,
    cycle_count,
    observed_cycle_s,
    stage,
    sensory,
    regulator,
    jobs,
    learning,
    heartbeat_ts,
    state,
    continuous_body=None,
    meaning_ledger=None,
):
    # Never pass through a dict, even an ostensibly safe cached one.
    ring = sensory.get("ring", {})
    mode = _label(regulator.get("mode"), {"control", "neutral", "policy", "fallback"}, "fallback")
    return dict(
        state=state,
        heartbeat_ts=heartbeat_ts,
        cycle_count=_count(cycle_count),
        observed_cycle_s=_number(observed_cycle_s) or None,
        stage=_label(stage, _STAGES),
        sensory=dict(
            total_steps=_count(sensory.get("total_steps")),
            observable_channels=_count(sensory.get("observable_channels")),
            registered_channels=_count(sensory.get("registered_channels")),
            last_channel=_label(sensory.get("last_channel"), SENSORY_CHANNELS),
            last_surprise_pct=_number(sensory.get("last_surprise_pct"), 0, 1),
            absence_surprise_pct=_number(sensory.get("absence_surprise_pct"), 0, 1),
            elapsed_since_last_s=_number(sensory.get("elapsed_since_last_s")),
            ring={
                k: _count(ring.get(k))
                for k in ("current_bytes", "max_bytes", "dropped_total", "dropped_unattended")
            },
        ),
        regulator=dict(
            mode="neutral" if mode == "control" else mode,
            target_cycle_s=_number(regulator.get("target_cycle_s"), 8, 60),
            workshop_cpu_quota_pct=_number(regulator.get("workshop_cpu_quota_pct")),
            workshop_capacity_pct=_number(regulator.get("workshop_capacity_pct"), 1),
            thread_cap=_number(_count(regulator.get("thread_cap")), 1),
            plastic_torch_threads=_number(_count(regulator.get("plastic_torch_threads")), 1),
            background_duty=_number(regulator.get("background_duty"), 0, 1),
            bus_poll_s=_number(regulator.get("bus_poll_s"), 1, 8),
            gpu_temp_c=_number(regulator.get("gpu_temp_c"), 0, 200),
            gpu_headroom_c=_number(regulator.get("gpu_headroom_c"), -200, 200),
            strain=_number(regulator.get("strain"), 0, 1),
            consolidation_pressure=_number(regulator.get("consolidation_pressure"), 0, 1),
        ),
        workshop=_garden(jobs),
        continuous_body=_continuous(continuous_body),
        learning=dict(
            attention_updates=_count(learning.get("attention_updates")),
            recall_updates=_count(learning.get("recall_updates")),
            recent_wake_posture=_label(
                learning.get("recent_wake_posture"), {"quiet", "wake", "preempted"}
            ),
            **(
                {
                    "recall_mode": _label(learning.get("recall_mode"), {"shadow", "live"}),
                    "recall_shadow_calls": _count(learning.get("recall_shadow_calls")),
                    "recall_shadow_disagreements": _count(learning.get("recall_shadow_disagreements")),
                }
                if _label(learning.get("recall_mode"), {"shadow", "live"}) != "unknown"
                else {}
            ),
            **reasoning_telemetry(stream=learning, posture=learning),
        ),
        **({} if meaning_ledger is None else {"meaning_ledger": _meaning(meaning_ledger)}),
    )


class PresencePublisher:
    """Single daemon instance. A late reasoning tick cannot undo shutdown."""

    def __init__(self):
        self.path = snapshot_path()
        self._lock = threading.Lock()
        self._closed = False
        self._cycle = None

    def _write(self, data):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = tempfile.NamedTemporaryFile("w", dir=self.path.parent, delete=False, encoding="utf-8")
        try:
            with tmp:
                json.dump(data, tmp, allow_nan=False, separators=(",", ":"))
            os.replace(tmp.name, self.path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)

    def start(self):
        """Invalidate the previous lifetime before the first completed cycle."""
        with self._lock:
            if not self._closed and self._cycle is None:
                self._write(
                    dict(state="offline", stage="starting", heartbeat_ts=None, cycle_count=None)
                )

    def publish(
        self,
        *,
        cycle_count,
        stage,
        sensory,
        regulator,
        jobs,
        learning,
        observed_cycle_s=None,
        continuous_body=None,
        meaning_ledger=None,
        now=None,
    ):
        data = _project(
            state="live",
            heartbeat_ts=time.time() if now is None else now,
            cycle_count=cycle_count,
            observed_cycle_s=observed_cycle_s,
            stage=stage,
            sensory=sensory,
            regulator=regulator,
            jobs=jobs,
            learning=learning,
            continuous_body=continuous_body,
            meaning_ledger=meaning_ledger,
        )
        with self._lock:
            if not self._closed:
                self._write(data)
                self._cycle = data["cycle_count"]

    def close(self, *, now=None):
        with self._lock:
            if not self._closed:
                self._closed = True
                self._write(
                    dict(
                        state="offline",
                        stage="stopped",
                        cycle_count=self._cycle,
                        heartbeat_ts=time.time() if now is None else now,
                    )
                )


def _offline(ts=None, cycle=None, age=None, stage="unknown"):
    return dict(
        state="offline",
        freshness="offline",
        heartbeat_ts=ts,
        age_s=age,
        cycle_count=cycle,
        stage=stage,
    )


def read_presence(*, now=None) -> dict:
    """Use the slower of the target and the last measured start-to-start period."""
    try:
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_NOATIME
        fd = os.open(snapshot_path(), flags)
        try:
            st = os.fstat(fd)
            capacity = _BASE_BYTES + 128 * (os.cpu_count() or 1)
            if not stat.S_ISREG(st.st_mode) or not 0 < st.st_size <= capacity:
                return _offline()
            raw = json.loads(os.read(fd, capacity))
        finally:
            os.close(fd)
        ts = _number(raw["heartbeat_ts"])
        cycle = _count(raw["cycle_count"])
        if raw["state"] == "offline" and raw["stage"] == "starting":
            return _offline(stage="starting")
        if not ts:
            return _offline()
        age = (time.time() if now is None else now) - ts
        if raw["state"] == "offline":
            return _offline(ts, cycle, max(0, age), _label(raw["stage"], {"stopped"}))
        if raw["state"] != "live" or cycle is None:
            return _offline()
        data = _project(
            state="live",
            heartbeat_ts=ts,
            cycle_count=cycle,
            observed_cycle_s=raw.get("observed_cycle_s"),
            stage=raw["stage"],
            sensory=raw["sensory"],
            regulator=raw["regulator"],
            jobs=raw["workshop"]["jobs"],
            learning=raw["learning"],
            continuous_body=raw.get("continuous_body"),
            meaning_ledger=raw.get("meaning_ledger"),
        )
        target = data["regulator"]["target_cycle_s"]
        if target is None:
            return _offline(ts, cycle, max(0, age))
        basis = max(target, data["observed_cycle_s"] or 0.0)
        if age >= max(_WATCHDOG_S, 5 * basis):
            return _offline(ts, cycle, max(0, age))
        # A deep turn can legitimately occupy the full watchdog window.
        floor = _WATCHDOG_S if data["stage"] == "reasoning" else 20.0
        fresh = 0 <= age < max(floor, 2 * basis)
        data.update(
            state="live" if fresh else "stale",
            freshness="fresh" if fresh else "stale",
            age_s=round(age, 3) if age >= 0 else None,
        )
        return data
    except (
        OSError,
        ValueError,
        TypeError,
        AttributeError,
        KeyError,
        RecursionError,
        OverflowError,
    ):
        return _offline()
