# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""
Maez Perception Module — Collects system state into a single context snapshot.
Importable by the daemon, callable every cycle.
"""

import json
import logging
import subprocess
import time
from dataclasses import dataclass
from datetime import datetime, timezone as _dt_timezone
from pathlib import Path
from typing import TypedDict

import psutil

logger = logging.getLogger(__name__)


class GpuStats(TypedDict, total=False):
    utilization_pct: float
    memory_used_mb: float
    memory_total_mb: float
    temperature_c: float


class PerceptionSnapshot(TypedDict):
    timestamp: str
    day_of_week: str
    hour: int
    time_of_day: str
    cpu: dict
    ram: dict
    gpu: GpuStats | None
    disk: dict
    network: dict
    top_processes_cpu: list[dict]
    top_processes_mem: list[dict]


# Module-level state for network throughput calculation
_last_net = {"time": 0.0, "bytes_sent": 0, "bytes_recv": 0}


def _time_of_day(hour: int) -> str:
    if 5 <= hour < 12:
        return "morning"
    elif 12 <= hour < 17:
        return "afternoon"
    elif 17 <= hour < 21:
        return "evening"
    return "night"


def _collect_cpu() -> dict:
    overall = psutil.cpu_percent(interval=1)
    per_core = psutil.cpu_percent(interval=0, percpu=True)
    freq = psutil.cpu_freq()

    result = {
        "percent": overall,
        "per_core": per_core,
        "core_count": psutil.cpu_count(logical=True),
        "freq_mhz": round(freq.current, 1) if freq else None,
    }

    try:
        temps = psutil.sensors_temperatures()
        if "coretemp" in temps:
            readings = temps["coretemp"]
            result["temperature_c"] = max(r.current for r in readings)
        elif temps:
            first_key = next(iter(temps))
            readings = temps[first_key]
            result["temperature_c"] = max(r.current for r in readings)
    except (AttributeError, StopIteration):
        pass

    return result


def _collect_ram() -> dict:
    mem = psutil.virtual_memory()
    return {
        "total_gb": round(mem.total / (1024 ** 3), 1),
        "used_gb": round(mem.used / (1024 ** 3), 1),
        "available_gb": round(mem.available / (1024 ** 3), 1),
        "percent": mem.percent,
    }


def _collect_gpu() -> GpuStats | None:
    try:
        result = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=utilization.gpu,memory.used,memory.total,temperature.gpu",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True, text=True, timeout=5,
        )
        if result.returncode != 0:
            return None

        parts = result.stdout.strip().split(", ")
        return {
            "utilization_pct": float(parts[0]),
            "memory_used_mb": float(parts[1]),
            "memory_total_mb": float(parts[2]),
            "temperature_c": float(parts[3]),
        }
    except (OSError, subprocess.TimeoutExpired, IndexError, ValueError):
        # OSError covers FileNotFoundError (nvidia-smi absent) AND, critically,
        # EMFILE [Errno 24] when the process is out of file descriptors and the
        # subprocess pipe can't be created. Under FD exhaustion this used to
        # raise straight into the cognition cycle and kill it.
        return None


def _collect_disk() -> dict:
    disks = {}
    for mount in ["/", "/home"]:
        try:
            usage = psutil.disk_usage(mount)
            disks[mount] = {
                "total_gb": round(usage.total / (1024 ** 3), 1),
                "used_gb": round(usage.used / (1024 ** 3), 1),
                "free_gb": round(usage.free / (1024 ** 3), 1),
                "percent": usage.percent,
            }
        except FileNotFoundError:
            pass
    return disks


def _collect_network() -> dict:
    global _last_net

    counters = psutil.net_io_counters()
    now = time.time()
    elapsed = now - _last_net["time"] if _last_net["time"] > 0 else 0

    sent_bytes = counters.bytes_sent
    recv_bytes = counters.bytes_recv

    if elapsed > 0:
        sent_rate = (sent_bytes - _last_net["bytes_sent"]) / elapsed
        recv_rate = (recv_bytes - _last_net["bytes_recv"]) / elapsed
    else:
        sent_rate = 0.0
        recv_rate = 0.0

    _last_net = {"time": now, "bytes_sent": sent_bytes, "bytes_recv": recv_bytes}

    return {
        "bytes_sent_total": sent_bytes,
        "bytes_recv_total": recv_bytes,
        "send_rate_mbps": round(sent_rate * 8 / 1_000_000, 2),
        "recv_rate_mbps": round(recv_rate * 8 / 1_000_000, 2),
    }


def _collect_top_processes(by: str, n: int = 10) -> list[dict]:
    procs = []
    for p in psutil.process_iter(["pid", "name", "cpu_percent", "memory_percent"]):
        try:
            info = p.info
            if info["cpu_percent"] is not None and info["memory_percent"] is not None:
                procs.append(info)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue

    key = "cpu_percent" if by == "cpu" else "memory_percent"
    procs.sort(key=lambda p: p[key], reverse=True)

    return [
        {
            "pid": p["pid"],
            "name": p["name"],
            "cpu_pct": round(p["cpu_percent"], 1),
            "mem_pct": round(p["memory_percent"], 1),
        }
        for p in procs[:n]
    ]


try:
    from core.paths import memory_dir as _memory_dir
    _PERCEPTION_CACHE_PATH = str(_memory_dir() / "perception_cache.json")
except Exception:
    _PERCEPTION_CACHE_PATH = str(
        Path(__file__).resolve().parents[2]
        / "memory" / "perception_cache.json"
    )


def _persist_cache(snap: "PerceptionSnapshot") -> None:
    """Write the most recent snapshot to memory/perception_cache.json
    so external consumers (the cockpit, observability tools, future
    skills) can read the current perceived state without needing to
    call into the daemon. Atomic rename to avoid a reader seeing a
    half-written file. Silent on any failure — perception must not
    block on cache I/O."""
    try:
        tmp = _PERCEPTION_CACHE_PATH + ".tmp"
        with open(tmp, "w") as f:
            json.dump(snap, f, default=str)
        import os as _os
        _os.replace(tmp, _PERCEPTION_CACHE_PATH)
    except Exception:
        pass


def _safe(collector, default, label: str, *, witness=None):
    """Run a sensor collector; on ANY failure (notably a transient EMFILE /
    Errno 24 under file-descriptor exhaustion) return a shaped default instead
    of letting the exception escape.

    Covenant: a sensor blip degrades that one field — it must NEVER propagate
    into and kill Maez's cognition cycle. The default preserves the snapshot's
    shape so the loop's dereferences (cpu.percent, ram.percent, disk dict)
    stay valid and the heartbeat continues. The fresh dict/list literals the
    caller passes per call avoid any shared-mutable-default aliasing."""
    started = None
    if witness is not None:
        try:
            started = time.monotonic()
        except Exception:
            witness = None
    try:
        result = collector()
    except Exception as exc:  # noqa: BLE001 — proprioception over crashing
        logger.warning(
            "perception: '%s' sensor degraded (%s: %s) — using fallback so "
            "the cognition cycle continues",
            label,
            type(exc).__name__,
            exc,
        )
        if witness is not None:
            try:
                witness(label, 'ERROR', None, started, time.monotonic())
            except Exception:
                pass
        return default
    if witness is not None:
        try:
            witness(label, 'SUCCESS', result.get('percent'), started, time.monotonic())
        except Exception:
            pass  # a witness fault never changes the native sensor result
    return result


@dataclass(frozen=True)
class ClockFact:
    """The present moment, as the host clock reports it.

    THE DEFECT (proven live, 2026-09-02 07:34:29Z / 02:34 CDT)

        The proactive mouth said "It's 5:00 AM where you are." Its prompt
        carried the archive window — UTC stamps and relative ages — and no
        statement of the current time or the timezone. The organ that
        speaks to the owner unprompted was the one prompt with no clock in
        it, so the claim could not have been right except by luck.

        Past timestamps are not a clock. An organism that can observe its
        own history still needs a native representation of NOW.

    One producer. `snapshot()` reads its clock through this, so there is a
    single `datetime.now().astimezone()` in this module and every consumer
    sees the same moment described the same way.
    """

    moment: datetime
    observed_at_utc: str
    local_iso: str
    local_human: str
    timezone_name: str
    utc_offset: str
    provenance: str = "host_system_clock"

    def to_dict(self) -> dict:
        """JSON-safe fields for a receipt. `moment` stays out on purpose."""
        return {
            "observed_at_utc": self.observed_at_utc,
            "local_iso": self.local_iso,
            "local_human": self.local_human,
            "timezone_name": self.timezone_name,
            "utc_offset": self.utc_offset,
            "provenance": self.provenance,
        }


def current_clock_fact() -> ClockFact:
    """Read the host clock now. Never cached — `now` has to be now."""
    moment = datetime.now().astimezone()
    offset = moment.strftime("%z")
    return ClockFact(
        moment=moment,
        observed_at_utc=moment.astimezone(_dt_timezone.utc).isoformat(),
        local_iso=moment.isoformat(),
        local_human=moment.strftime("%A, %B %d, %Y at %I:%M %p").replace(" 0", " ", 1),
        timezone_name=moment.strftime("%Z") or "unknown",
        utc_offset=f"{offset[:3]}:{offset[3:]}" if len(offset) == 5 else offset,
    )


def render_clock_fact(fact: ClockFact) -> str:
    """The clock as a prompt block.

    Declarative only. It states what the fact is and where it came from —
    no instruction about how to use it, no daypart substitute, no reading
    of how the moment ought to feel. Whether Maez reasons well about the
    time is a separate question from whether Maez was told it.
    """
    return (
        "CURRENT CLOCK\n"
        f"provenance: {fact.provenance}, read at prompt assembly. This is "
        "the present moment, not an entry from the archive below.\n"
        f"local: {fact.local_human} {fact.timezone_name} "
        f"(UTC{fact.utc_offset})\n"
        f"utc: {fact.observed_at_utc}"
    )


def snapshot(*, witness=None) -> PerceptionSnapshot:
    """Collect a full system state snapshot. Side-effect: writes the
    result to memory/perception_cache.json for external consumers.

    Each sensor is wrapped in `_safe` so a transient OS resource blip degrades
    that field rather than crashing the caller (the cognition cycle)."""
    # Single clock read for this module: the snapshot's own time fields and
    # every other consumer describe the SAME moment.
    now = current_clock_fact().moment
    hour = now.hour

    snap: PerceptionSnapshot = {
        "timestamp": now.strftime("%Y-%m-%d %H:%M:%S %Z"),
        "day_of_week": now.strftime("%A"),
        "hour": hour,
        "time_of_day": _time_of_day(hour),
        "cpu": _safe(
            _collect_cpu,
            {"percent": 0.0, "per_core": [], "core_count": None, "freq_mhz": None},
            "cpu",
            witness=witness,
        ),
        "ram": _safe(
            _collect_ram,
            {"total_gb": 0.0, "used_gb": 0.0, "available_gb": 0.0, "percent": 0.0},
            "ram",
            witness=witness,
        ),
        "gpu": _safe(_collect_gpu, None, "gpu"),
        "disk": _safe(_collect_disk, {}, "disk"),
        "network": _safe(
            _collect_network,
            {
                "bytes_sent_total": 0,
                "bytes_recv_total": 0,
                "send_rate_mbps": 0.0,
                "recv_rate_mbps": 0.0,
            },
            "network",
        ),
        "top_processes_cpu": _safe(lambda: _collect_top_processes("cpu"), [], "top_processes_cpu"),
        "top_processes_mem": _safe(lambda: _collect_top_processes("mem"), [], "top_processes_mem"),
    }
    _persist_cache(snap)
    return snap


def format_snapshot(snap: PerceptionSnapshot) -> str:
    """Format a snapshot into a human-readable string for prompt injection."""
    lines = [
        f"=== System State: {snap['timestamp']} ({snap['day_of_week']} {snap['time_of_day']}) ===",
        "",
        f"CPU: {snap['cpu']['percent']}% overall across {snap['cpu']['core_count']} cores"
        + (f" @ {snap['cpu']['freq_mhz']} MHz" if snap['cpu'].get('freq_mhz') else "")
        + (f", {snap['cpu']['temperature_c']}°C" if snap['cpu'].get('temperature_c') else ""),
        f"RAM: {snap['ram']['used_gb']}/{snap['ram']['total_gb']} GB ({snap['ram']['percent']}%)",
    ]

    gpu = snap.get("gpu")
    if gpu:
        lines.append(
            f"GPU: {gpu['utilization_pct']}% util, "
            f"{gpu['memory_used_mb']:.0f}/{gpu['memory_total_mb']:.0f} MB VRAM, "
            f"{gpu['temperature_c']}°C"
        )

    lines.append("")
    for mount, info in snap["disk"].items():
        lines.append(f"Disk {mount}: {info['used_gb']}/{info['total_gb']} GB ({info['percent']}%)")

    net = snap["network"]
    lines.append(f"Network: ↑ {net['send_rate_mbps']} Mbps, ↓ {net['recv_rate_mbps']} Mbps")

    lines.append("")
    lines.append("Top processes (CPU):")
    for p in snap["top_processes_cpu"][:5]:
        lines.append(f"  {p['name']:<25} CPU: {p['cpu_pct']:>5.1f}%  MEM: {p['mem_pct']:>5.1f}%")

    lines.append("Top processes (MEM):")
    for p in snap["top_processes_mem"][:5]:
        lines.append(f"  {p['name']:<25} CPU: {p['cpu_pct']:>5.1f}%  MEM: {p['mem_pct']:>5.1f}%")

    return "\n".join(lines)


if __name__ == "__main__":
    snap = snapshot()
    print(format_snapshot(snap))
    print("\n--- Raw JSON ---")
    print(json.dumps(snap, indent=2))
