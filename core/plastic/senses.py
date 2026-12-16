"""Real-time hardware-agnostic interoception for Maez's plastic organs.

Reads live CPU affinity/load, memory pressure, and GPU vitals — including the
hardware's own reported power cap, max boost clock, and thermal operating limit
(`temperature.gpu.tlimit`) when available — into a compact 12-float vector.

Schema versioning (`SENSOR_SCHEMA_VERSION`):
- v1: original desktop-scaled vector (64-core / 256GB / 96GB / 500W / 3500MHz)
- v2: hardware-limit-normalized GPU ratios + smooth unbounded log-tanh capacities
      + unweighted physical strain across subsystems present on this host.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
import os
import shutil
import subprocess
import threading
import time

import numpy as np
import psutil

BODY_DIM = 12
SENSOR_SCHEMA_VERSION = 2

_GPU_CACHE_LOCK = threading.Lock()
_GPU_CACHE_TS = 0.0
# (util, used_mb, total_mb, temp_c, temp_limit_c, power_w, power_limit_w, sm_mhz, sm_max_mhz)
_GPU_CACHE_VAL = (0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
_GPU_TTL_S = 1.0


def _parse_csv_floats(line: str, expected: int) -> list[float]:
    parts = [p.strip() for p in line.split(",")]
    vals: list[float] = []
    for p in parts[:expected]:
        try:
            vals.append(float(p))
        except ValueError:
            vals.append(0.0)
    while len(vals) < expected:
        vals.append(0.0)
    return vals


def _read_gpu_cached(
    ttl_s: float = _GPU_TTL_S,
) -> tuple[float, float, float, float, float, float, float, float, float]:
    global _GPU_CACHE_TS, _GPU_CACHE_VAL
    now = time.monotonic()
    with _GPU_CACHE_LOCK:
        if now - _GPU_CACHE_TS < ttl_s:
            return _GPU_CACHE_VAL
    exe = shutil.which("nvidia-smi")
    if not exe:
        return (0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
    try:
        # Try extended query with hardware-reported thermal headroom, power limit, and max clock.
        proc = subprocess.run(
            [
                exe,
                "--query-gpu=utilization.gpu,memory.used,memory.total,"
                "temperature.gpu,temperature.gpu.tlimit,power.draw,power.limit,"
                "clocks.sm,clocks.max.sm",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=1.5,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            vals = _parse_csv_floats(proc.stdout.strip().splitlines()[0], 9)
            g_util, g_used, g_total, g_temp, g_tlimit, g_power, g_plim, g_sm, g_sm_max = vals
            # `temperature.gpu.tlimit` is remaining °C headroom until max operating temp.
            # Unsupported tlimit fields are parsed as zero by the generic CSV parser.
            # Only a genuinely numeric zero is evidence of exhausted headroom.
            try:
                g_tlimit = float(proc.stdout.splitlines()[0].split(",")[4])
            except (ValueError, IndexError):
                g_tlimit = float("nan")
            g_temp_limit = (g_temp + g_tlimit) if (g_temp > 0.0 and (g_temp + g_tlimit) > 25.0) else 0.0
            result = (g_util, g_used, g_total, g_temp, g_temp_limit, g_power, g_plim, g_sm, g_sm_max)
            with _GPU_CACHE_LOCK:
                _GPU_CACHE_TS = now
                _GPU_CACHE_VAL = result
            return result

        # Graceful fallback for older drivers that lack tlimit / power.limit / clocks.max.sm.
        proc_fb = subprocess.run(
            [
                exe,
                "--query-gpu=utilization.gpu,memory.used,memory.total,"
                "temperature.gpu,power.draw,clocks.sm",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=1.5,
            check=False,
        )
        if proc_fb.returncode != 0 or not proc_fb.stdout.strip():
            return _GPU_CACHE_VAL
        g_util, g_used, g_total, g_temp, g_power, g_sm = _parse_csv_floats(
            proc_fb.stdout.strip().splitlines()[0], 6
        )
        result = (g_util, g_used, g_total, g_temp, 0.0, g_power, 0.0, g_sm, 0.0)
        with _GPU_CACHE_LOCK:
            _GPU_CACHE_TS = now
            _GPU_CACHE_VAL = result
        return result
    except Exception:
        return _GPU_CACHE_VAL


def _smooth_cap(val: float, scale: float) -> float:
    """Smooth, strictly monotonic, unbounded capacity encoding in `[0, 1)`.

    Never clips hard at desktop ceilings (64 cores, 256 GB RAM, 96 GB VRAM),
    so larger hosts remain strictly distinguishable. Note: the logarithmic scale
    factors remain fixed architectural normalizers documented under schema v2.
    """
    v = max(0.0, float(val))
    return float(math.tanh(math.log1p(v) / float(scale)))


@dataclass(frozen=True)
class BodySnapshot:
    timestamp: float
    allowed_cpus: int
    total_cpus: int
    cpu_pct: float
    load_1m: float
    ram_pct: float
    ram_total_gb: float
    gpu_util_pct: float
    gpu_vram_used_mb: float
    gpu_vram_total_mb: float
    gpu_temp_c: float
    gpu_power_w: float
    gpu_sm_mhz: float
    gpu_power_limit_w: float = 0.0
    gpu_sm_max_mhz: float = 0.0
    gpu_temp_limit_c: float = 0.0
    gpu_sample_mono: float = 0.0

    def gpu_fresh(self) -> bool:
        """A cache hit after a sensor failure must not renew the measurement."""
        return (self.gpu_sample_mono > 0 and 0 <= time.monotonic() - self.gpu_sample_mono < 30
                and math.isfinite(self.gpu_temp_c) and self.gpu_temp_c > 0
                and math.isfinite(self.gpu_temp_limit_c) and self.gpu_temp_limit_c > 25)

    @property
    def vram_ratio(self) -> float:
        return (self.gpu_vram_used_mb / self.gpu_vram_total_mb) if self.gpu_vram_total_mb > 0 else 0.0

    @property
    def gpu_power_ratio(self) -> float:
        """Normalized GPU power draw against the hardware's own reported limit."""
        if self.gpu_power_limit_w > 0.0:
            return float(min(1.0, max(0.0, self.gpu_power_w / self.gpu_power_limit_w)))
        if self.gpu_power_w > 0.0:
            return _smooth_cap(self.gpu_power_w, 6.0)
        return 0.0

    @property
    def gpu_sm_ratio(self) -> float:
        """Normalized GPU SM clock against the hardware's own reported max boost clock."""
        if self.gpu_sm_max_mhz > 0.0:
            return float(min(1.0, max(0.0, self.gpu_sm_mhz / self.gpu_sm_max_mhz)))
        if self.gpu_sm_mhz > 0.0:
            return _smooth_cap(self.gpu_sm_mhz, 8.5)
        return 0.0

    @property
    def gpu_thermal_ratio(self) -> float:
        """Linear thermal utilization against the GPU's own reported max operating limit.

        Preserves high resolution near the thermal ceiling (e.g., 80°C vs 84°C on
        an 84°C-limit card) without assuming an 85°C constant when hardware reports
        its own limit.
        """
        if self.gpu_temp_c <= 0.0:
            return 0.0
        if self.gpu_temp_limit_c > 25.0:
            return float(min(1.0, max(0.0, (self.gpu_temp_c - 20.0) / (self.gpu_temp_limit_c - 20.0))))
        return float(min(1.0, max(0.0, self.gpu_temp_c / 100.0)))

    @property
    def strain(self) -> float:
        """Unweighted physical resource saturation across subsystems present on this host.

        - No arbitrary 35/25/20/20 human weights.
        - No dilution on CPU-only machines (100% CPU + 100% RAM -> 1.0).
        - Retains BOTH thermal and power channels whenever a GPU is present so a
          hot GPU drawing little power still registers thermal strain.
        """
        channels = [
            min(1.0, max(0.0, self.cpu_pct / 100.0)),
            min(1.0, max(0.0, self.ram_pct / 100.0)),
        ]
        has_gpu = self.gpu_vram_total_mb > 0.0 or self.gpu_temp_c > 0.0 or self.gpu_power_w > 0.0
        if has_gpu:
            channels.append(min(1.0, max(0.0, self.gpu_util_pct / 100.0)))
            if self.gpu_temp_c > 0.0:
                channels.append(self.gpu_thermal_ratio)
            if self.gpu_power_limit_w > 0.0 or self.gpu_power_w > 0.0:
                channels.append(self.gpu_power_ratio)
        return float(min(1.0, max(0.0, sum(channels) / float(len(channels)))))

    def to_vector(self, *, blind_hardware: bool = False) -> np.ndarray:
        """Fixed 12-float hardware-agnostic interoceptive vector (schema v2).

        When blind_hardware=True, static hardware capacity descriptors
        (allowed_cpus, total_cpus, ram_total, vram_total) are zeroed out so a
        body transplant cannot be read from a label — it must be felt through
        prediction error.
        """
        if blind_hardware:
            allowed_feat = 0.0
            total_feat = 0.0
            ram_cap_feat = 0.0
            vram_cap_feat = 0.0
            # Never divide by allowed_cpus in blind mode — zero bits of core count may leak!
            load_norm = _smooth_cap(self.load_1m, 4.0)
        else:
            allowed_feat = _smooth_cap(self.allowed_cpus, 6.0)
            total_feat = _smooth_cap(self.total_cpus, 6.0)
            ram_cap_feat = _smooth_cap(self.ram_total_gb, 8.0)
            vram_cap_feat = _smooth_cap(self.gpu_vram_total_mb, 14.0)
            load_norm = float(math.tanh(max(0.0, self.load_1m) / max(1.0, float(self.allowed_cpus))))
        vec = np.array(
            [
                allowed_feat,
                min(1.0, max(0.0, self.cpu_pct / 100.0)),
                load_norm,
                min(1.0, max(0.0, self.ram_pct / 100.0)),
                ram_cap_feat,
                min(1.0, max(0.0, self.gpu_util_pct / 100.0)),
                min(1.0, max(0.0, self.vram_ratio)),
                vram_cap_feat,
                self.gpu_thermal_ratio,
                self.gpu_power_ratio,
                self.gpu_sm_ratio,
                total_feat,
            ],
            dtype=np.float32,
        )
        return np.nan_to_num(vec, nan=0.0, posinf=1.0, neginf=0.0)


def sense_body(*, include_gpu: bool = True) -> BodySnapshot:
    """Capture a fresh snapshot of this machine's physical state."""
    try:
        allowed_cpus = len(os.sched_getaffinity(0))
    except Exception:
        allowed_cpus = os.cpu_count() or 1
    total_cpus = os.cpu_count() or allowed_cpus
    cpu_pct = float(psutil.cpu_percent(interval=None))
    try:
        load_1m = float(os.getloadavg()[0])
    except OSError:
        load_1m = 0.0
    vm = psutil.virtual_memory()
    ram_pct = float(vm.percent)
    ram_total_gb = float(vm.total) / (1024.0**3)
    gpu_sample_mono = 0.0
    if include_gpu:
        gpu = _read_gpu_cached()
        with _GPU_CACHE_LOCK:
            if gpu is _GPU_CACHE_VAL:
                gpu_sample_mono = _GPU_CACHE_TS
        g_util, g_used, g_total, g_temp, g_tlim, g_power, g_plim, g_sm, g_sm_max = gpu
    else:
        g_util = g_used = g_total = g_temp = g_tlim = g_power = g_plim = g_sm = g_sm_max = 0.0

    return BodySnapshot(
        timestamp=time.time(),
        allowed_cpus=allowed_cpus,
        total_cpus=total_cpus,
        cpu_pct=cpu_pct,
        load_1m=load_1m,
        ram_pct=ram_pct,
        ram_total_gb=ram_total_gb,
        gpu_util_pct=g_util,
        gpu_vram_used_mb=g_used,
        gpu_vram_total_mb=g_total,
        gpu_temp_c=g_temp,
        gpu_power_w=g_power,
        gpu_sm_mhz=g_sm,
        gpu_power_limit_w=g_plim,
        gpu_sm_max_mhz=g_sm_max,
        gpu_temp_limit_c=g_tlim,
        gpu_sample_mono=gpu_sample_mono,
    )
