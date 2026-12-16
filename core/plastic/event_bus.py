"""Always-On Push Event Medium (`BodyEventBus`) for Maez's Digital Organism Core.

ADR 0029 compliant:
- Structured, content-free numeric events ONLY (no raw file contents, no packet
  payloads, no credentials, no raw transcripts, no `/dev/pts` keystroke timing).
- Whole-device NVMe/SATA/virtio block matching (`nvme0n1`, `sda`, `vda`).
- Distinguishes `CausalOrigin.EXTERNAL` vs. `CausalOrigin.SELF_GENERATED`.
- Tags `net_flow` as `UNKNOWN` while Maez's own reasoning wake is in flight so
  Maez's own web fetches can never masquerade as independent external events
  during counterfactual evaluation!
- Background thread starts ONLY in live daemon runtime (`live_plastic_active()`),
  and stops cleanly via `stop_live_event_bus()` on daemon shutdown.
"""

from __future__ import annotations

from dataclasses import replace
import logging
import math
import os
import re
import threading
import time
from pathlib import Path
from typing import Any

from core.plastic.sensory_world import (
    CausalOrigin,
    CounterfactualCredit,
    ElapsedEvaluation,
    SensoryEvent,
    SensoryWorldModel,
)

logger = logging.getLogger("maez.plastic.event_bus")

_WHOLE_BLOCK_DEV_RE = re.compile(r"^(?:nvme\d+n\d+|sd[a-z]+|vd[a-z]+)$")

try:
    from core import paths as _paths

    DEFAULT_WORKSHOP_PATH: Path = _paths.memory_dir() / "workshop"
    DEFAULT_REPO_ROOT: Path = _paths.home()
except Exception:
    DEFAULT_REPO_ROOT = Path(__file__).resolve().parents[2]
    DEFAULT_WORKSHOP_PATH = DEFAULT_REPO_ROOT / "memory" / "workshop"


def _log_norm(val: float, scale: float = 10.0) -> float:
    v = max(0.0, float(val))
    return min(1.0, math.log1p(v) / max(1e-6, scale))


class _OSDeltaSensor:
    """Reads dumb physical deltas exposed by Linux (/proc, stat mtimes)."""

    def __init__(self, *, workshop_dir: Path, repo_root: Path) -> None:
        self.workshop_dir = workshop_dir
        self.repo_root = repo_root
        self._prev_net: tuple[int, int] | None = None
        self._prev_disk: tuple[int, int] | None = None
        self._prev_ws_sig: tuple[int, float] | None = None
        self._prev_git_mtime: float | None = None
        self._prev_cpu: float | None = None
        self.observable_channels: set[str] = set()

    def poll_deltas(self, now_mono: float, *, self_wake_active: bool = False) -> list[SensoryEvent]:
        events: list[SensoryEvent] = []
        obs: set[str] = set()

        # 1. Network byte counters (/proc/net/dev — content-free traffic magnitude only).
        # During an active Maez wake, tag net_flow as UNKNOWN so Maez's own web fetches
        # never count as independent EXTERNAL evidence!
        try:
            rx_total, tx_total = 0, 0
            with open("/proc/net/dev", "r", encoding="utf-8") as fh:
                for line in fh.readlines()[2:]:
                    if ":" not in line:
                        continue
                    iface, rest = line.split(":", 1)
                    if iface.strip() == "lo":
                        continue
                    parts = rest.split()
                    if len(parts) >= 9:
                        rx_total += int(parts[0])
                        tx_total += int(parts[8])
            obs.add("net_flow")
            if self._prev_net is not None:
                drx = max(0, rx_total - self._prev_net[0])
                dtx = max(0, tx_total - self._prev_net[1])
                if drx + dtx > 0:
                    events.append(
                        SensoryEvent(
                            mono_ts=now_mono,
                            channel="net_flow",
                            features=(_log_norm(drx, 16.0), _log_norm(dtx, 16.0), _log_norm(drx + dtx, 16.0), 0.0),
                            validity_mask=(1.0, 1.0, 1.0, 0.0),
                            causal_origin=CausalOrigin.UNKNOWN if self_wake_active else CausalOrigin.EXTERNAL,
                        )
                    )
            self._prev_net = (rx_total, tx_total)
        except OSError:
            pass

        # 2. Whole-disk I/O sector counters (/proc/diskstats — includes nvme0n1!)
        try:
            r_sec, w_sec = 0, 0
            matched_dev = False
            with open("/proc/diskstats", "r", encoding="utf-8") as fh:
                for line in fh:
                    parts = line.split()
                    if len(parts) >= 10 and _WHOLE_BLOCK_DEV_RE.match(parts[2]):
                        matched_dev = True
                        r_sec += int(parts[5])
                        w_sec += int(parts[9])
            if matched_dev:
                obs.add("disk_io")
                if self._prev_disk is not None:
                    dr = max(0, r_sec - self._prev_disk[0])
                    dw = max(0, w_sec - self._prev_disk[1])
                    if dr + dw > 0:
                        events.append(
                            SensoryEvent(
                                mono_ts=now_mono,
                                channel="disk_io",
                                features=(_log_norm(dr, 14.0), _log_norm(dw, 14.0), 0.0, 0.0),
                                validity_mask=(1.0, 1.0, 0.0, 0.0),
                                causal_origin=CausalOrigin.UNKNOWN if self_wake_active else CausalOrigin.EXTERNAL,
                            )
                        )
                self._prev_disk = (r_sec, w_sec)
        except OSError:
            pass

        # 3. Workshop directory physical signature (file count + latest mtime, no file contents)
        try:
            if self.workshop_dir.exists():
                obs.add("workshop_fs")
                cnt = 0
                max_m = 0.0
                for entry in os.scandir(self.workshop_dir):
                    if entry.name.startswith("."):
                        continue
                    try:
                        st = entry.stat(follow_symlinks=False)
                        cnt += 1
                        if st.st_mtime > max_m:
                            max_m = st.st_mtime
                    except OSError:
                        continue
                sig = (cnt, round(max_m, 2))
                if self._prev_ws_sig is not None and sig != self._prev_ws_sig:
                    events.append(
                        SensoryEvent(
                            mono_ts=now_mono,
                            channel="workshop_fs",
                            features=(_log_norm(cnt, 6.0), 1.0 if cnt > self._prev_ws_sig[0] else 0.0, 1.0, 0.0),
                            validity_mask=(1.0, 1.0, 1.0, 0.0),
                            causal_origin=CausalOrigin.SELF_GENERATED if self_wake_active else CausalOrigin.EXTERNAL,
                            summary_tag="workshop_changed",
                        )
                    )
                self._prev_ws_sig = sig
        except OSError:
            pass

        # 4. Git index mtime (external repo changes without reading diffs)
        try:
            git_index = self.repo_root / ".git" / "index"
            if git_index.exists():
                obs.add("repo_fs")
                gm = round(git_index.stat().st_mtime, 2)
                if self._prev_git_mtime is not None and gm != self._prev_git_mtime:
                    events.append(
                        SensoryEvent(
                            mono_ts=now_mono,
                            channel="repo_fs",
                            features=(1.0, 0.0, 0.0, 0.0),
                            validity_mask=(1.0, 0.0, 0.0, 0.0),
                            causal_origin=CausalOrigin.EXTERNAL,
                            summary_tag="repo_index_updated",
                        )
                    )
                self._prev_git_mtime = gm
        except OSError:
            pass

        # 5. Host CPU load shifts
        try:
            load1 = os.getloadavg()[0]
            ncpu = max(1, os.cpu_count() or 1)
            load_norm = min(1.0, load1 / float(ncpu))
            obs.add("host_load")
            if self._prev_cpu is None or abs(load_norm - self._prev_cpu) >= 0.02:
                events.append(
                    SensoryEvent(
                        mono_ts=now_mono,
                        channel="host_load",
                        features=(load_norm, abs(load_norm - (self._prev_cpu or load_norm)), 0.0, 0.0),
                        validity_mask=(1.0, 1.0, 0.0, 0.0),
                        causal_origin=CausalOrigin.UNKNOWN if self_wake_active else CausalOrigin.EXTERNAL,
                    )
                )
                self._prev_cpu = load_norm
        except OSError:
            pass

        self.observable_channels = obs
        return events


class BodyEventBus:
    """Always-on background thread pushing real OS/organ events into SensoryWorldModel."""

    def __init__(
        self,
        *,
        state_dir: Path | None = None,
        workshop_dir: Path | None = None,
        repo_root: Path | None = None,
        poll_interval_s: float = 2.0,
        start: bool = False,
    ) -> None:
        self.world = SensoryWorldModel(state_dir=state_dir)
        self._sensor = _OSDeltaSensor(
            workshop_dir=workshop_dir or DEFAULT_WORKSHOP_PATH,
            repo_root=repo_root or DEFAULT_REPO_ROOT,
        )
        self._poll_interval_s = max(0.25, float(poll_interval_s))
        self._stop_evt = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_save_steps: int = self.world.total_steps
        self._eval_lock = threading.Lock()
        self._last_elapsed_eval = ElapsedEvaluation(0.0, 0.0, 0.0, None)
        self._self_wake_active: bool = False
        self._last_poll = time.monotonic()
        if start:
            self.start()

    def set_self_wake_active(self, active: bool) -> None:
        self._self_wake_active = bool(active)

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_evt.clear()
        self._thread = threading.Thread(
            target=self._run_loop,
            name="maez-body-event-bus",
            daemon=True,
        )
        self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop_evt.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=timeout)
        try:
            self.world.save()
        except Exception:
            pass

    def tick(self) -> None:
        """Take one bounded sample, including jobs that started and exited between polls."""
        from core.self_dev.living_workshop import SUPERVISOR

        now_m = time.monotonic()
        elapsed = max(1e-6, now_m - self._last_poll)
        self._last_poll = now_m
        active, batch = SUPERVISOR.drain(self._sensor.workshop_dir)
        deltas = self._sensor.poll_deltas(now_m, self_wake_active=self._self_wake_active)
        self._sensor.observable_channels.add("workshop_proc")
        # A job can start while /proc is being sampled. Leave its deltas for next poll.
        if active or SUPERVISOR.has_activity(self._sensor.workshop_dir):
            deltas = [
                replace(ev, causal_origin=CausalOrigin.UNKNOWN, summary_tag="workshop_activity")
                if ev.channel in {"disk_io", "workshop_fs", "host_load"} else ev
                for ev in deltas
            ]
        codes = {"output": 0.0, "running": 0.2, "stopped": 0.4,
                 "exited": 0.6, "crashed": 0.8, "quota_exceeded": 1.0}
        for status, size, lines in batch:
            commanded = status in ("running", "stopped")
            deltas.append(SensoryEvent(
                mono_ts=now_m,
                channel="workshop_proc",
                features=(codes[status], _log_norm(size, 16), _log_norm(lines), _log_norm(size / elapsed, 16)),
                causal_origin=CausalOrigin.SELF_GENERATED if commanded else CausalOrigin.UNKNOWN,
            ))
        for ev in deltas:
            self.world.ingest(
                ev,
                observable_channels=self._sensor.observable_channels,
                train=True,
            )
        ev_eval = self.world.evaluate_elapsed(
            now_mono=now_m,
            observable_channels=self._sensor.observable_channels,
        )
        with self._eval_lock:
            self._last_elapsed_eval = ev_eval
        if self.world.total_steps - self._last_save_steps >= 25:
            self.world.save()
            self._last_save_steps = self.world.total_steps

    def _run_loop(self) -> None:
        while not self._stop_evt.is_set():
            try:
                self.tick()
            except Exception as exc:
                logger.debug("BodyEventBus tick error: %s", exc)
            self._stop_evt.wait(self._poll_interval_s)

    def publish(self, event: SensoryEvent, *, train: bool = True) -> None:
        try:
            self.world.ingest(
                event,
                observable_channels=self._sensor.observable_channels or None,
                train=train,
            )
        except Exception as exc:
            logger.debug("BodyEventBus publish failed: %s", exc)

    def felt_present_snapshot(self) -> dict[str, Any]:
        snap = self.world.snapshot()
        with self._eval_lock:
            ev = self._last_elapsed_eval
        snap["absence_nll"] = round(ev.absence_nll, 4)
        snap["absence_surprise_pct"] = round(ev.surprise_percentile, 4)
        snap["elapsed_since_last_s"] = round(ev.dt_seconds, 2)
        return snap

    def start_counterfactual_episode(self, episode_id: str) -> bool:
        return self.world.start_counterfactual_episode(episode_id)

    def finish_counterfactual_wake(self, episode_id: str, *, resource_cost: float = 0.02) -> bool:
        return self.world.finish_counterfactual_wake(episode_id, resource_cost=resource_cost)

    def cancel_counterfactual_episode(self, episode_id: str | None = None) -> None:
        self.world.cancel_counterfactual_episode(episode_id)

    def poll_counterfactual_credit(self, *, min_external_events: int = 4) -> CounterfactualCredit | None:
        return self.world.poll_counterfactual_credit(min_external_events=min_external_events)


_LIVE_BUS_LOCK = threading.Lock()
_LIVE_BUS: BodyEventBus | None = None


def get_live_event_bus(*, start_if_live: bool = True) -> BodyEventBus | None:
    """Return the live BodyEventBus when live plastic runtime is active; None in tests."""
    from core.plastic.bridge import live_plastic_active

    if not live_plastic_active():
        return None
    global _LIVE_BUS
    with _LIVE_BUS_LOCK:
        if _LIVE_BUS is None:
            _LIVE_BUS = BodyEventBus(start=start_if_live)
        elif start_if_live:
            _LIVE_BUS.start()
        return _LIVE_BUS


def stop_live_event_bus() -> None:
    global _LIVE_BUS
    with _LIVE_BUS_LOCK:
        if _LIVE_BUS is not None:
            _LIVE_BUS.stop()
            _LIVE_BUS = None
