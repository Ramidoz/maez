"""Real-time hardware interoception for Maez's plastic body-brain.

Reads live Linux CPU affinity/load, memory pressure, and NVIDIA GPU vitals
directly into a compact normalized numerical vector (no prose).
"""

from __future__ import annotations

from dataclasses import dataclass
import os
import shutil
import subprocess
import threading
import time

import numpy as np
import psutil

BODY_DIM = 12

_GPU_CACHE_LOCK = threading.Lock()
_GPU_CACHE_TS = 0.0
_GPU_CACHE_VAL = (0.0, 0.0, 0.0, 0.0, 0.0, 0.0)  # util, used_mb, total_mb, temp_c, power_w, sm_mhz
_GPU_TTL_S = 1.0


def _read_gpu_cached(ttl_s: float = _GPU_TTL_S) -> tuple[float, float, float, float, float, float]:
    global _GPU_CACHE_TS, _GPU_CACHE_VAL
    now = time.monotonic()
    with _GPU_CACHE_LOCK:
        if now - _GPU_CACHE_TS < ttl_s:
            return _GPU_CACHE_VAL
    exe = shutil.which("nvidia-smi")
    if not exe:
        return (0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
    try:
        proc = subprocess.run(
            [
                exe,
                "--query-gpu=utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw,clocks.sm",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=1.5,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return _GPU_CACHE_VAL
        first = proc.stdout.strip().splitlines()[0]
        parts = [p.strip() for p in first.split(",")]
        vals = []
        for p in parts[:6]:
            try:
                vals.append(float(p))
            except ValueError:
                vals.append(0.0)
        while len(vals) < 6:
            vals.append(0.0)
        result = tuple(vals)  # type: ignore[assignment]
        with _GPU_CACHE_LOCK:
            _GPU_CACHE_TS = now
            _GPU_CACHE_VAL = result
        return result
    except Exception:
        return _GPU_CACHE_VAL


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

    @property
    def vram_ratio(self) -> float:
        return (self.gpu_vram_used_mb / self.gpu_vram_total_mb) if self.gpu_vram_total_mb > 0 else 0.0

    @property
    def strain(self) -> float:
        """Continuous scalar physical strain in [0, 1] from live thermal, CPU, RAM, and VRAM load."""
        cpu_s = min(1.0, max(0.0, self.cpu_pct / 100.0))
        ram_s = min(1.0, max(0.0, self.ram_pct / 100.0))
        gpu_s = min(1.0, max(0.0, self.gpu_util_pct / 100.0))
        temp_s = min(1.0, max(0.0, (self.gpu_temp_c - 35.0) / 55.0)) if self.gpu_temp_c > 0 else 0.0
        return float(0.35 * cpu_s + 0.25 * ram_s + 0.20 * gpu_s + 0.20 * temp_s)

    def to_vector(self, *, blind_hardware: bool = False) -> np.ndarray:
        """Fixed 12-float normalized interoceptive vector.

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
            load_norm = min(2.0, self.load_1m / 16.0) / 2.0
        else:
            allowed_feat = min(1.0, np.log2(max(1, self.allowed_cpus)) / 6.0)
            total_feat = min(1.0, np.log2(max(1, self.total_cpus)) / 6.0)
            ram_cap_feat = min(1.0, self.ram_total_gb / 256.0)
            vram_cap_feat = min(1.0, self.gpu_vram_total_mb / 98304.0)
            load_norm = min(2.0, self.load_1m / max(1, self.allowed_cpus)) / 2.0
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
                min(1.0, max(0.0, self.gpu_temp_c / 100.0)),
                min(1.0, max(0.0, self.gpu_power_w / 500.0)),
                min(1.0, max(0.0, self.gpu_sm_mhz / 3500.0)),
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
    if include_gpu:
        g_util, g_used, g_total, g_temp, g_power, g_sm = _read_gpu_cached()
    else:
        g_util = g_used = g_total = g_temp = g_power = g_sm = 0.0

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
    )
