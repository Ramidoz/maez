"""Trusted, isolated pre-exec check for a single living Workshop scope.

Only stdlib imports. systemd-run --scope execs this file in the new cgroup,
before bwrap or any guest code. Never continue without the kernel limits.
"""

from __future__ import annotations

import os
from pathlib import Path
import re
import subprocess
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


def _validate_unit(unit: str) -> None:
    if not re.fullmatch(r"maez-workshop-proc-[0-9a-f]{16}\.scope", unit):
        raise ValueError("invalid Workshop scope")


def scope_leaf(unit: str, pid: int) -> Path:
    _validate_unit(unit)
    membership = Path(f"/proc/{pid}/cgroup").read_text().strip()
    if not membership.startswith("0::/") or "\n" in membership:
        raise ValueError("expected unified cgroup v2")
    leaf = Path("/sys/fs/cgroup") / membership.removeprefix("0::/")
    if leaf.name != unit or ".." in leaf.parts:
        raise ValueError("unexpected Workshop scope")
    return leaf


def set_cpu_quota(unit: str, pct: float) -> None:
    """Worker only. Four scopes can split the 25% minimum total equally."""
    _validate_unit(unit)
    if not 6.25 <= pct <= 100.0:
        raise ValueError("invalid Workshop share")
    subprocess.run(
        ["/usr/bin/systemctl", "--user", "--runtime", "set-property", unit, f"CPUQuota={pct:.2f}%"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env={"XDG_RUNTIME_DIR": f"/run/user/{os.getuid()}"},
        timeout=1.0,
        check=True,
    )


def _launch() -> None:
    unit, parent, *argv = sys.argv[1:]
    if os.getppid() != int(parent) or os.getpgrp() != os.getpid():
        raise ValueError("scope launcher did not preserve supervisor parentage")
    if argv[0] != "/usr/bin/bwrap":
        raise ValueError("unexpected launcher")
    leaf = scope_leaf(unit, os.getpid())
    verify_limits(leaf)
    os.execve(argv[0], argv, {})


if __name__ == "__main__":
    _launch()
