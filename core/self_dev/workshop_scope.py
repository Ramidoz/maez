"""Trusted, isolated pre-exec check for a single living Workshop scope.

Only stdlib imports. systemd-run --scope execs this file in the new cgroup,
before bwrap or any guest code. Never continue without the kernel limits.
"""

from __future__ import annotations

import os
from pathlib import Path
import sys


def verify_limits(leaf: Path) -> None:
    for name, ceiling in (("memory.max", 2 * 1024**3), ("memory.swap.max", 0), ("pids.max", 64)):
        value = int((leaf / name).read_text())
        if not 0 <= value <= ceiling:
            raise ValueError(name)
    quota, period = map(int, (leaf / "cpu.max").read_text().split())
    if not 0 < quota <= period:
        raise ValueError("cpu.max")


def scope_command(key: str, argv: list[str]) -> list[str]:
    unit = f"maez-workshop-{key}.scope"
    return [
        "/usr/bin/systemd-run",
        "--user",
        "--scope",
        "--quiet",
        "--collect",
        f"--unit={unit}",
        "--description=Maez Workshop",
        "--expand-environment=no",
        "-p",
        "MemoryMax=2G",
        "-p",
        "MemorySwapMax=0",
        "-p",
        "TasksMax=64",
        "-p",
        "CPUQuota=100%",
        "--",
        "/usr/bin/python3",
        "-I",
        "-S",
        "-B",
        str(Path(__file__).resolve()),
        unit,
        str(os.getpid()),
        *argv,
    ]


def _launch() -> None:
    unit, parent, *argv = sys.argv[1:]
    if os.getppid() != int(parent) or os.getpgrp() != os.getpid():
        raise ValueError("scope launcher did not preserve supervisor parentage")
    membership = Path("/proc/self/cgroup").read_text().strip()
    if not membership.startswith("0::/") or "\n" in membership:
        raise ValueError("expected unified cgroup v2")
    leaf = Path("/sys/fs/cgroup") / membership.removeprefix("0::/")
    if leaf.name != unit or ".." in leaf.parts or argv[0] != "/usr/bin/bwrap":
        raise ValueError("unexpected Workshop scope or launcher")
    verify_limits(leaf)
    os.execve(argv[0], argv, {})


if __name__ == "__main__":
    _launch()
