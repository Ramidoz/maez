"""Physical Workshop budgets, sampled on the host, never from guest input."""

from dataclasses import dataclass
import math
import os
from pathlib import Path

GiB = 1024**3


def cpu_pool_cores() -> int:
    total = os.cpu_count() or 1
    reserve = min(2, max(1, total // 8))
    return max(1, total - reserve)


def plastic_thread_cap() -> int:
    """Keep small intra-op CPU kernels from oversubscribing the daemon."""
    return max(1, min(8, (os.cpu_count() or 1) // 3))


def living_slots() -> int:
    return max(8, os.cpu_count() or 1)


def thermal_headroom_c(temperature: float, limit: float) -> float | None:
    """Use the measured device limit already sampled by the senses worker."""
    if temperature > 0 and limit > 0 and math.isfinite(temperature) and math.isfinite(limit):
        return limit - temperature
    return None


def memory_bytes(path: Path = Path("/proc/meminfo")) -> tuple[int, int]:
    values = {}
    for line in path.read_text().splitlines():
        key, _, rest = line.partition(":")
        if key in ("MemTotal", "MemAvailable"):
            number, unit = rest.split()
            if unit != "kB":
                raise ValueError("unknown memory unit")
            values[key] = int(number) * 1024
    total, available = values.get("MemTotal", 0), values.get("MemAvailable", -1)
    if not 0 <= available <= total or not total:
        raise ValueError("missing or invalid host memory measurements")
    return total, available


def _ram_budget(total: int, available: int) -> int:
    budget = max(0, available - max(4 * GiB, total // 5))
    return budget - budget % os.sysconf("SC_PAGE_SIZE")


def pool_memory_bytes(pool: Path) -> int:
    """Fresh budget for the whole pool, sampled under its launch lock.

    MemAvailable already counts reclaimable file cache. Add back only anonymous
    and shared memory charged to this slice. Never ratchet against a prior cap
    or lower the cap through live usage to admit a new job.
    """
    usage = dict(line.split() for line in (pool / "memory.stat").read_text().splitlines())
    resident = int(usage["anon"]) + int(usage["shmem"])
    total, available = memory_bytes()
    current = int((pool / "memory.current").read_text())
    budget = _ram_budget(total, min(total, available + min(resident, current)))
    if budget <= current or not _ram_budget(total, available):
        raise ValueError("insufficient Workshop pool headroom")
    return budget


@dataclass(frozen=True)
class DiskBudget:
    bytes_left: int
    entries_left: int | None  # Some filesystems allocate inodes on demand.

    @property
    def full(self) -> bool:
        return self.bytes_left <= 0 or self.entries_left == 0


def disk_budget(root: Path) -> DiskBudget:
    """Remaining allocation, already net of workspace, archives and other writers."""
    fs = os.statvfs(root)
    reserve = max(16 * GiB, fs.f_blocks * fs.f_frsize // 10)
    free = max(0, fs.f_bavail * fs.f_frsize - reserve)
    entries = max(0, fs.f_favail - max(1, fs.f_files // 10)) if fs.f_files else None
    return DiskBudget(free, entries)


@dataclass(frozen=True)
class HostBody:
    cpu_pct: int
    tasks: int
    open_files: int
    ram_bytes: int
    address_bytes: int
    disk: DiskBudget


def discover(root: Path) -> HostBody:
    total, available = memory_bytes()
    # Keep headroom in addition to already resident applications. Enforce
    # resident memory with cgroups, allowing much larger sparse virtual maps.
    tasks = max(256, (os.cpu_count() or 1) * 64)
    # Allow a descriptor per potential worker, respecting a lower host limit.
    fd_limit = os.sysconf("SC_OPEN_MAX")
    return HostBody(
        100 * cpu_pool_cores(),
        tasks,
        min(tasks, fd_limit) if fd_limit > 0 else tasks,
        _ram_budget(total, available),
        total * 4,
        disk_budget(root),
    )
