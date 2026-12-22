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

from collections import deque
from dataclasses import replace
from itertools import islice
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

# One atomic append per arrival, one consumer. Bound pending RAM and the
# amount of training that can delay a physical sample under sustained load.
_DIALOGUE_CAPACITY = 64
_DIALOGUE_BATCH = 4
_ARRIVALS_HELD = 256  # Arrival times kept for a reader, apart from the training queue.
_SETTLED_IDS_HELD = 1024  # Process-local arrival IDs already reflected in _arrivals.
_WORKSHOP_SAMPLE_ENTRIES = 256  # Bounds sensor syscalls, never workspace size.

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
        self._prev_ws_sig: tuple[int, float, int] | None = None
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

        # 3. Directory churn plus a bounded sample of in-place file changes.
        try:
            if self.workshop_dir.exists():
                obs.add("workshop_fs")
                cnt = 0
                max_m = 0.0
                with os.scandir(self.workshop_dir) as entries:
                    for entry in islice(entries, _WORKSHOP_SAMPLE_ENTRIES):
                        if entry.name.startswith("."):
                            continue
                        try:
                            st = entry.stat(follow_symlinks=False)
                            cnt += 1
                            max_m = max(max_m, st.st_mtime)
                        except OSError:
                            continue
                sig = (cnt, round(max_m, 2), self.workshop_dir.stat().st_mtime_ns)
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
        self._poll_changed = threading.Event()
        self._cadence_lock = threading.Lock()
        self._sampling = dict(polls=0, missed_s=0.0, surprise=0.0, mono_s=0.0,
                              delivered_s=0.0, due_s=math.inf)
        self._thread: threading.Thread | None = None
        self._last_save_steps: int = self.world.control_world.total_steps
        self._eval_lock = threading.Lock()
        self._last_elapsed_eval = ElapsedEvaluation(0.0, 0.0, 0.0, None)
        self._wake_generation = self._sampled_generation = 0
        self._self_wake_active: bool = False
        self._last_poll = time.monotonic()
        self._dialogue: deque[tuple[float, int, bool]] = deque(maxlen=_DIALOGUE_CAPACITY)
        self._previous_inbound: tuple[float, int] | None = None
        self._arrivals: tuple[tuple[float, ...], float] = ((), math.inf)
        self._arrival_state: tuple[tuple[float, ...], float, frozenset[int]] = (
            (),
            math.inf,
            frozenset(),
        )
        self._settled_ids: deque[int] = deque(maxlen=_SETTLED_IDS_HELD)
        self._arrivals_lock = threading.Lock()  # For one replacement. No reader takes it.
        if start:
            self.start()

    def set_poll_interval_s(self, seconds: float) -> None:
        if not math.isfinite(seconds):
            raise ValueError("nonfinite sensing cadence")
        interval = min(8.0, max(1.0, float(seconds)))
        with self._cadence_lock:
            if interval == self._poll_interval_s:
                return
            prev = self._sampling
            if prev["polls"]:
                # Settle lateness under the old cadence first. A faster new
                # schedule cannot be overdue before it was requested.
                now = time.monotonic()
                self._sampling = dict(
                    prev, missed_s=self._lag_at(prev, now),
                    due_s=max(now, prev["delivered_s"] + interval),
                )
            self._poll_interval_s = interval
        self._poll_changed.set()

    @staticmethod
    def _lag_at(sample, now):
        return sample["missed_s"] + max(0.0, now - sample["due_s"])

    def regulation_snapshot(self) -> dict:
        # Immutable-by-replacement. An in-flight overrun accrues across
        # decisions without being counted again when the poll completes.
        s = self._sampling
        return dict(polls=s["polls"], missed_s=self._lag_at(s, time.monotonic()),
                    surprise=s["surprise"], mono_s=s["mono_s"])

    def publish_regulation(self, allocation, *, now_mono: float | None = None) -> None:
        # The first four targets fit one sensory frame. The fifth is the physical
        # sampling interval itself, observed through inter-arrival times.
        self.publish(SensoryEvent(
            mono_ts=time.monotonic() if now_mono is None else now_mono,
            channel="body_regulation", features=allocation.normalized()[:4],
            causal_origin=CausalOrigin.SELF_GENERATED,
        ))

    def set_self_wake_active(self, active: bool) -> None:
        if self._self_wake_active != bool(active):
            self._wake_generation += 1
        self._self_wake_active = bool(active)

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        with self._arrivals_lock:
            # What came while the bus was stopped is lost, and nobody can tell what it was.
            times, _, settled = self._arrival_state
            self._arrivals = (times, math.inf)
            self._arrival_state = (times, math.inf, settled)
            self._stop_evt.clear()
            now = time.monotonic()
            self._arrivals = (times, now)
            self._arrival_state = (times, now, settled)
        self._thread = threading.Thread(
            target=self._run_loop,
            name="maez-body-event-bus",
            daemon=True,
        )
        self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop_evt.set()
        self._poll_changed.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=timeout)
        try:
            self.world.save()
        except Exception:
            pass

    def dialogue_arrivals(self) -> tuple[tuple[float, ...], float]:
        """The arrivals' own times, in order, and the time after which none is missing.

        One immutable pair, replaced whole. Training consumes its own queue, so nothing it
        does shows here. ``inf`` means that nobody has listened yet.
        """
        return self._arrivals

    def dialogue_arrivals_snapshot(self) -> tuple[tuple[float, ...], float, frozenset[int]]:
        """Atomic ``(times, whole_since, settled_arrival_ids)`` for handoff deduplication."""
        return self._arrival_state

    def note_arrival_lost(self, ts: float, *, arrival_id: int | None = None) -> None:
        """Advance ``whole_since`` when an inbound arrival could not be enqueued."""
        safe_ts = float(ts) if type(ts) in (int, float) and math.isfinite(ts) else time.monotonic()
        self._note_arrival(safe_ts, kept=False, arrival_id=arrival_id)

    def _note_arrival(self, ts: float, *, kept: bool, arrival_id: int | None = None) -> None:
        with self._arrivals_lock:
            times, whole_since, _ = self._arrival_state
            times = tuple(sorted((*times, ts))) if kept else times
            # Beyond the bound the earliest goes, however late it was reported.
            lost = times[:-_ARRIVALS_HELD] if kept else (ts,)
            times = times[-_ARRIVALS_HELD:]
            whole_since = max((whole_since, *lost[-1:]))
            if arrival_id is not None:
                self._settled_ids.append(arrival_id)
            settled = frozenset(self._settled_ids)
            self._arrivals = (times, whole_since)
            self._arrival_state = (times, whole_since, settled)

    def _drain_dialogue(self, now: float) -> None:
        for _ in range(min(len(self._dialogue), _DIALOGUE_BATCH)):
            ts, size, media = self._dialogue.popleft()
            prior = self._previous_inbound
            # Overlapping turns can complete in reverse order. Keep the newest
            # arrival as the reference, masking unknowable differences.
            if prior is not None and ts >= prior[0]:
                gap, change, valid = ts - prior[0], abs(size - prior[1]), 1.0
            else:
                gap, change, valid = 0.0, 0, 0.0
            if prior is None or ts >= prior[0]:
                self._previous_inbound = (ts, size)
            self.world.ingest(
                SensoryEvent(
                    mono_ts=min(ts, now), channel="dialogue", causal_origin=CausalOrigin.EXTERNAL,
                    features=(_log_norm(size), _log_norm(gap, 16), float(media), _log_norm(change)),
                    validity_mask=(1.0, valid, 1.0, valid),
                ),
                observable_channels=self._sensor.observable_channels,
            )

    def _observed(self) -> set[str]:
        physical = self._sensor.observable_channels
        return physical | {"dialogue"} if self.world.control_world is not self.world else physical

    def tick(self) -> None:
        """Take one bounded sample, including jobs that started and exited between polls."""
        from core.self_dev.living_workshop import SUPERVISOR

        now_m = time.monotonic()
        elapsed = max(1e-6, now_m - self._last_poll)
        self._last_poll = now_m
        active, batch = SUPERVISOR.drain(self._sensor.workshop_dir)
        # A wake can begin and end between samples. Its traffic is still endogenous.
        generation = self._wake_generation
        during_wake = self._self_wake_active or self._sampled_generation != generation
        deltas = self._sensor.poll_deltas(now_m, self_wake_active=during_wake)
        self._sampled_generation = generation
        if self._wake_generation != generation:
            deltas = [
                replace(ev, causal_origin=CausalOrigin.UNKNOWN)
                if ev.channel in {"net_flow", "disk_io", "host_load", "workshop_fs"} else ev
                for ev in deltas
            ]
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
        # Settle physical acquisition before training. A slow optimizer is
        # not a late sample. A genuinely late *next* acquisition still counts.
        with self._cadence_lock:
            prev = self._sampling
            delivered = time.monotonic()
            self._sampling = dict(
                prev, missed_s=self._lag_at(prev, delivered),
                delivered_s=delivered, due_s=delivered + self._poll_interval_s,
            )
        self._drain_dialogue(now_m)
        observed = self._observed()
        surprise = None
        for ev in deltas:
            receipt = self.world.ingest(
                ev,
                observable_channels=observed,
                train=True,
            )
            if ev.causal_origin == CausalOrigin.EXTERNAL:
                surprise = receipt.control_surprise
        # Report mixed silence to the face and chat. The attention gate and
        # homeostatic learner see only physical silence and physical surprise.
        ev_eval = self.world.control_world.evaluate_elapsed(
            now_mono=now_m,
            observable_channels=self._sensor.observable_channels,
        )
        felt_eval = self.world.evaluate_elapsed(
            now_mono=now_m, observable_channels=observed,
        ) if self.world.control_world is not self.world else ev_eval
        # Only completed samples satisfy upkeep. Retain any concurrent retiming.
        with self._cadence_lock:
            prev = self._sampling
            self._sampling = dict(
                prev, polls=prev["polls"] + 1, mono_s=now_m,
                surprise=ev_eval.surprise_percentile if surprise is None else surprise,
                absence_surprise_pct=round(felt_eval.surprise_percentile, 4),
                observable_channels=len(observed),
            )
        with self._eval_lock:
            self._last_elapsed_eval = ev_eval
        # No extra disk events from chat bursts. Shutdown still saves both predictors.
        steps = self.world.control_world.total_steps
        if steps - self._last_save_steps >= 25:
            self.world.save()
            self._last_save_steps = steps

    def _run_loop(self) -> None:
        while not self._stop_evt.is_set():
            try:
                self.tick()
            except Exception as exc:
                logger.debug("BodyEventBus tick error: %s", exc)
            while not self._stop_evt.is_set():
                self._poll_changed.clear()
                remaining = self._last_poll + self._poll_interval_s - time.monotonic()
                if remaining <= 0 or self._stop_evt.is_set() or not self._poll_changed.wait(remaining):
                    break

    def publish(self, event: SensoryEvent, *, train: bool = True) -> None:
        try:
            self.world.ingest(
                event,
                observable_channels=self._observed() or None,
                train=train,
            )
        except Exception as exc:
            logger.debug("BodyEventBus publish failed: %s", exc)

    def felt_present_snapshot(self) -> dict[str, Any]:
        """Autonomous attention input. Never use the mixed chat/presence view here."""
        snap = self.world.control_snapshot()
        with self._eval_lock:
            ev = self._last_elapsed_eval
        snap["absence_nll"] = round(ev.absence_nll, 4)
        snap["absence_surprise_pct"] = round(ev.surprise_percentile, 4)
        snap["elapsed_since_last_s"] = round(ev.dt_seconds, 2)
        return snap

    def presence_snapshot(self) -> dict[str, Any]:
        """Count the actual sensor set, without registering channels or evaluating time."""
        return self._with_poll_receipt(self._sampling, self.world.snapshot())

    def chat_snapshot(self):
        # Read the poll first. A newer event can invalidate an older absence
        # score, but a newer poll must never be attached to an older tail.
        sampled = self._sampling
        snap, events, query = self.world.cached_felt()
        fresh = self._with_poll_receipt(sampled, snap)
        return (fresh, events, query) if fresh else ({}, (), None)

    @staticmethod
    def _with_poll_receipt(sampled, snap):
        now = time.monotonic()
        if not sampled["polls"] or not 0 <= now - sampled["mono_s"] < 30:
            return {}
        # The immutable-by-replacement poll receipt avoids the evaluation lock
        # on the daemon's pre-model path.
        snap["observable_channels"] = sampled["observable_channels"]
        snap["absence_surprise_pct"] = sampled["absence_surprise_pct"]
        last = snap.get("last_mono_ts")
        snap["elapsed_since_last_s"] = round(max(0.0, now - last), 2) if last else None
        if not last:
            snap["last_surprise_pct"] = None
        # A newer internal signal invalidates the previous absence measurement.
        if not last or last > sampled["mono_s"]:
            snap["absence_surprise_pct"] = None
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


def enqueue_dialogue(
    *,
    char_len: int,
    has_media: bool,
    arrival_mono: float | None = None,
    arrival_id: int | None = None,
) -> bool:
    """Producer never starts a bus, wakes a poll, takes a model lock or retains content."""
    from core.plastic.bridge import live_plastic_active

    bus = peek_live_event_bus()
    if bus is None:
        return False
    ts = time.monotonic() if arrival_mono is None else arrival_mono
    timed = type(ts) in (int, float) and math.isfinite(ts)
    kept = (
        timed and live_plastic_active() and bus._thread is not None and bus._thread.is_alive()
        and type(char_len) is int and type(has_media) is bool and char_len >= 0
        and bool(char_len or has_media)
    )
    if kept:
        bus._dialogue.append((ts, min(char_len, 2**31 - 1), has_media))
    # A refused one leaves its time as a gap, so that silence is never claimed across it.
    bus._note_arrival(ts if timed else time.monotonic(), kept=kept, arrival_id=arrival_id)
    return kept


def peek_live_event_bus() -> BodyEventBus | None:
    """Read an existing bus without taking its lifecycle lock or starting one."""
    bus = _LIVE_BUS
    return bus if bus is not None and not bus._stop_evt.is_set() else None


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
