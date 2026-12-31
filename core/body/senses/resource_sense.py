# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
# PROMOTED 2026-09-13 from research/machine_proprioception_v0/resource_sense.py (research-qualified donor; contracts preserved).
# The research module remains the reference fixture; this copy is the canonical runtime.
"""Resource sense — measurements with units, and nothing about health."""
from __future__ import annotations

import os
import shutil
import subprocess

from core.body.senses import envelope as en

BACKEND_ID = "linux:/proc/{stat,meminfo,loadavg,uptime}+statvfs(+nvidia-smi if present)"


def _meminfo():
    out = {}
    with open("/proc/meminfo", encoding="utf-8") as fh:
        for line in fh:
            k, _, v = line.partition(":")
            parts = v.split()
            if parts and parts[0].isdigit():
                out[k] = int(parts[0]) * (1024 if len(parts) > 1 and parts[1] == "kB" else 1)
    return out


def _cpu():
    with open("/proc/stat", encoding="utf-8") as fh:
        first = fh.readline().split()
    names = ("user", "nice", "system", "idle", "iowait", "irq", "softirq", "steal")
    return {"cumulative_ticks": dict(zip(names, map(int, first[1:9]), strict=False)), "cpus": os.cpu_count(),
            "clock_ticks_per_s": os.sysconf("SC_CLK_TCK")}


def _gpu():
    exe = shutil.which("nvidia-smi")
    if not exe:
        return {"available": False, "reason": "nvidia-smi not on PATH"}
    try:
        out = subprocess.run([exe, "--query-gpu=index,memory.used,memory.total,utilization.gpu",
                              "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=5)
    except Exception as exc:
        return {"available": False, "reason": f"{type(exc).__name__}"}
    if out.returncode != 0:
        return {"available": False, "reason": f"rc={out.returncode}"}
    rows = []
    for line in out.stdout.strip().splitlines():
        i, used, total, util = [x.strip() for x in line.split(",")]
        rows.append({"index": int(i), "memory_used_mib": int(used), "memory_total_mib": int(total),
                     "utilization_pct": int(util)})
    return {"available": True, "backend": "nvidia-smi --query-gpu", "gpus": rows}


def snapshot(*, node, segment, sequence, fs_paths=("/",)) -> dict:
    mem = _meminfo()
    with open("/proc/loadavg", encoding="utf-8") as fh:
        la = fh.read().split()
    with open("/proc/uptime", encoding="utf-8") as fh:
        up = float(fh.read().split()[0])
    fss = []
    for p in fs_paths:
        st = os.statvfs(p)
        fss.append({"path": p, "total_bytes": st.f_frsize * st.f_blocks,
                    "free_bytes": st.f_frsize * st.f_bavail, "units": "bytes"})
    payload = {"cpu": _cpu(),
               "memory": {"total_bytes": mem.get("MemTotal"), "available_bytes": mem.get("MemAvailable"),
                          "free_bytes": mem.get("MemFree"), "swap_total_bytes": mem.get("SwapTotal"),
                          "swap_free_bytes": mem.get("SwapFree"), "units": "bytes"},
               "load": {"avg_1m": float(la[0]), "avg_5m": float(la[1]), "avg_15m": float(la[2]),
                        "running_over_total": la[3]},
               "uptime": {"seconds": up, "boot_id": node["boot_id"]},
               "filesystems": fss, "gpu": _gpu(),
               "note": "measurements only; no condition is defined here"}
    return en.sensor_record(segment=segment, node=node, channel_id="res", backend_id=BACKEND_ID,
                            kind="res.snapshot@1", evidence_kind="snapshot", standing="SENSED",
                            payload=payload, source_native_identity={"basis": "/proc and statvfs"},
                            sequence=sequence, coverage={"kind": "snapshot", "instant_only": True})
