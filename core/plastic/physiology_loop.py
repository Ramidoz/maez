"""Adaptive body-governed physiology loop (Phase 2A).

Separates Maez's physiological life from linguistic cognition:
1. compute_interval(): replaces fixed 30s sleep with hardware- and drive-governed
   pacing in [8s, 60s] (safe inside the watchdog's 5-120s start-to-start envelope).
2. QuietLifeController: keeps Maez's plastic body-brain alive with lightweight
   non-LLM body probes during quiet skips when cool/idle/curious, and decides
   when a genuine felt body shift or sustained surprise should wake Qwen.
"""

from __future__ import annotations

import math

AUTONOMIC_CONSOLIDATE_PRESSURE = 0.85
QUIET_PROBE_WORKLOADS = ("hash_scan", "compress", "fft")
QUIET_PROBE_SCALES = (0.06, 0.10, 0.14)


def _clip(x: float) -> float:
    if not math.isfinite(x):
        return 0.0
    return max(0.0, min(1.0, float(x)))


def compute_interval(
    *,
    gpu_temp_c: float,
    strain: float,
    surprise: float,
    curiosity_pressure: float,
    consolidation_pressure: float,
    body_shift_felt: bool,
    telemetry_fresh: bool = True,
    min_s: int = 8,
    max_s: int = 60,
    fallback_s: int = 30,
) -> int:
    """Compute Maez's next physiological cycle target (seconds) from real body state.

    - Cool, idle, high curiosity/surprise -> fast 8s pulse.
    - Cool, idle, calm -> ~31s pulse.
    - Hot GPU (>=75-80C), strained, or saturated sleep pressure -> slow 50-60s rest.
    - Stale/missing telemetry -> safe 30s fallback.
    """
    if not telemetry_fresh:
        return int(fallback_s)

    t_burden = _clip((float(gpu_temp_c) - 55.0) / 25.0)
    s_drive = _clip(float(surprise) / 3.0)
    c_drive = _clip(float(curiosity_pressure))
    p_burden = _clip(float(consolidation_pressure))
    b_drive = 1.0 if body_shift_felt else 0.0

    burden = max(t_burden, _clip(float(strain)), p_burden)
    drive = _clip(0.45 * s_drive + 0.35 * c_drive + 0.20 * b_drive)

    target = float(min_s) + float(max_s - min_s) * (
        burden + (1.0 - burden) * 0.45 * (1.0 - drive)
    )
    return max(int(min_s), min(int(max_s), int(round(target))))


class QuietLifeController:
    """Manages non-LLM body micro-probes during quiet skips and internal cortex wake authority."""

    def __init__(
        self,
        *,
        probe_cooldown_s: float = 45.0,
        maintenance_interval_s: float = 300.0,
        wake_cooldown_s: float = 600.0,
        initial_body_epoch: int = 0,
    ):
        self.probe_cooldown_s = float(probe_cooldown_s)
        self.maintenance_interval_s = float(maintenance_interval_s)
        self.wake_cooldown_s = float(wake_cooldown_s)

        self._last_probe_mono: float = -1e9
        self._probe_index: int = 0

        self._consumed_epoch: int = int(initial_body_epoch)
        self._last_wake_mono: float = -1e9
        self._last_seen_updates: int = -1
        self._consecutive_high_surprise: int = 0
        self._surprise_rearmed: bool = True

    def next_quiet_probe(
        self,
        *,
        now_mono: float,
        strain: float,
        gpu_temp_c: float,
        consolidation_pressure: float,
        curiosity_pressure: float,
        worker_idle: bool,
        foreground_busy: bool,
        telemetry_fresh: bool = True,
    ) -> tuple[str, float] | None:
        """Return (workload, size_scale) for a non-LLM plastic body probe, or None."""
        if (
            not telemetry_fresh
            or not worker_idle
            or foreground_busy
            or strain >= 0.40
            or gpu_temp_c >= 65.0
            or consolidation_pressure >= AUTONOMIC_CONSOLIDATE_PRESSURE
        ):
            return None

        elapsed = now_mono - self._last_probe_mono
        curious_due = curiosity_pressure >= 0.25 and elapsed >= self.probe_cooldown_s
        maint_due = elapsed >= self.maintenance_interval_s
        if not (curious_due or maint_due):
            return None

        workload = QUIET_PROBE_WORKLOADS[self._probe_index % len(QUIET_PROBE_WORKLOADS)]
        scale = QUIET_PROBE_SCALES[(self._probe_index // len(QUIET_PROBE_WORKLOADS)) % len(QUIET_PROBE_SCALES)]
        self._probe_index += 1
        self._last_probe_mono = now_mono
        return (workload, scale)

    def should_wake_cortex(
        self,
        *,
        now_mono: float,
        body_epoch: int,
        total_updates: int,
        surprise: float,
        strain: float,
        gpu_temp_c: float,
        foreground_busy: bool,
    ) -> bool:
        """Decide whether an internal bodily shock should break through skip_nothing_salient.

        Counts ONLY distinct learned weight updates (never repeated polls of the same step),
        consumes each new body_epoch once, rearms sustained surprise after recovery, and
        enforces a 600s cooldown so Qwen is never spammed.
        """
        # Track distinct updates for sustained-surprise trigger
        if total_updates != self._last_seen_updates:
            self._last_seen_updates = int(total_updates)
            if surprise > 2.0:
                self._consecutive_high_surprise += 1
            else:
                self._consecutive_high_surprise = 0
                if surprise < 1.2:
                    self._surprise_rearmed = True

        if foreground_busy or strain >= 0.65 or gpu_temp_c >= 75.0:
            return False
        if (now_mono - self._last_wake_mono) < self.wake_cooldown_s:
            return False

        new_epoch = int(body_epoch) > self._consumed_epoch
        sustained_surprise = self._surprise_rearmed and self._consecutive_high_surprise >= 3
        if not (new_epoch or sustained_surprise):
            return False

        self._last_wake_mono = now_mono
        if new_epoch:
            self._consumed_epoch = int(body_epoch)
        if sustained_surprise:
            self._surprise_rearmed = False
            self._consecutive_high_surprise = 0
        return True
