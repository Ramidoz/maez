"""Host-only cgroup v2 preflight before bwrap. The launcher uses stdlib only.

Per-command scopes live under one dedicated slice for the shared workspace.
The user manager owns the limits. No guest runs until the kernel reports
finite limits on both the scope and its parent.
"""

from __future__ import annotations

import fcntl
import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys
import time


def verify_limits(leaf: Path, cpu_pct: int, ram_bytes: int, tasks: int) -> None:
    for name, ceiling in (("memory.max", ram_bytes), ("memory.swap.max", 0), ("pids.max", tasks)):
        value = int((leaf / name).read_text())
        if not 0 <= value <= ceiling:
            raise ValueError(name)
    quota, period = map(int, (leaf / "cpu.max").read_text().split())
    if not 0 < quota * 100 <= period * cpu_pct:
        raise ValueError("cpu.max")


def _limit_pool(pool: Path, cpu_pct: int, tasks: int) -> None:
    """Serialize admission and let systemd maintain the shared limits."""
    if not re.fullmatch(r"maezworkshop[0-9a-f]{16}\.slice", pool.name):
        raise ValueError("invalid Workshop pool")
    if __name__ == "__main__":
        # The -I -S launcher must not import core.plastic.__init__ (PyTorch).
        # Only resolve the trusted, stdlib-only capacity module beside this code.
        sys.path.append(str(Path(__file__).resolve().parents[1] / "plastic"))
        import host_body
    else:
        from core.plastic import host_body

    fd = os.open(pool, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        total = host_body.pool_memory_bytes(pool)
        # Minimum proportional weight still allows progress under contention.
        subprocess.run(
            [
                "/usr/bin/systemctl",
                "--user",
                "--runtime",
                "set-property",
                pool.name,
                f"MemoryMax={total}",
                "MemorySwapMax=0",
                f"TasksMax={tasks}",
                f"CPUQuota={cpu_pct}%",
                "CPUWeight=1",
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            env={"XDG_RUNTIME_DIR": f"/run/user/{os.getuid()}"},
            timeout=5.0,
            check=True,
        )
        verify_limits(pool, cpu_pct, total, tasks)
        if (pool / "cpu.weight").read_text().strip() != "1":
            raise ValueError("Workshop pool CPU weight not applied")
    finally:
        os.close(fd)


def track_disposable_pool(add_cleanup, root: Path) -> str:
    # Freeze the identity before any guest runs or the tempdir disappears.
    digest = hashlib.sha256(os.fsencode(root.resolve())).hexdigest()[:16]
    name = f"maezworkshop{digest}.slice"
    runtime = Path(f"/run/user/{os.getuid()}")
    overrides = runtime / "systemd/user.control" / f"{name}.d"

    def ctl(*args):
        return subprocess.run(
            ["/usr/bin/systemctl", "--user", *args, name],
            env={"XDG_RUNTIME_DIR": str(runtime)},
            check=True,
            capture_output=True,
            text=True,
            timeout=10,
        ).stdout.strip()

    def loaded():
        return bool(ctl("list-units", "--all", "--plain", "--no-legend"))

    if loaded() or overrides.exists():
        raise ValueError(f"refusing pre-existing pool {name}")

    def cleanup():
        if loaded():
            group = ctl("show", "-p", "ControlGroup", "--value")
            if group:
                if Path(group).name != name:
                    raise RuntimeError("unexpected disposable pool identity")
                events = Path("/sys/fs/cgroup") / group.lstrip("/") / "cgroup.events"
                deadline = time.monotonic() + 5
                while events.exists() and "populated 1" in events.read_text():
                    if time.monotonic() > deadline:
                        raise ValueError(f"still populated: {name}")
                    time.sleep(0.02)
            ctl("stop")
        if overrides.exists():
            ctl("--no-reload", "revert")
        if loaded() or overrides.exists():
            raise RuntimeError(f"disposable pool remains: {name}")

    add_cleanup(cleanup)
    return name


def scope_command(key: str, argv: list[str], *, root: Path, body) -> list[str]:
    unit = f"maez-workshop-{key}.scope"
    _validate_unit(unit)
    # Only the host supplies the workspace. One-shots and living jobs share
    # its slice. Disposable test workspaces never change a live slice.
    pool = "maezworkshop" + hashlib.sha256(os.fsencode(root)).hexdigest()[:16] + ".slice"
    return [
        "/usr/bin/systemd-run",
        "--user",
        "--scope",
        "--quiet",
        "--collect",
        f"--unit={unit}",
        f"--slice={pool}",
        "--description=Maez Workshop",
        "--expand-environment=no",
        "-p",
        f"MemoryMax={body.ram_bytes}",
        "-p",
        "MemorySwapMax=0",
        "-p",
        f"TasksMax={body.tasks}",
        "-p",
        f"CPUQuota={body.cpu_pct}%",
        "--",
        "/usr/bin/python3",
        "-I",
        "-S",
        "-B",
        str(Path(__file__).resolve()),
        unit,
        pool,
        str(os.getpid()),
        str(body.cpu_pct),
        str(body.ram_bytes),
        str(body.tasks),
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
    """Worker only. A fractional share may be split among many scopes."""
    from core.plastic.host_body import cpu_pool_cores

    _validate_unit(unit)
    if not 0 < pct <= 100 * cpu_pool_cores():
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
    unit, pool, parent, cpu, ram, tasks, *argv = sys.argv[1:]
    if os.getppid() != int(parent) or os.getpgrp() != os.getpid():
        raise ValueError("scope launcher did not preserve supervisor parentage")
    if argv[0] != "/usr/bin/bwrap":
        raise ValueError("unexpected launcher")
    leaf = scope_leaf(unit, os.getpid())
    if leaf.parent.name != pool:
        raise ValueError("unexpected Workshop pool")
    ceilings = int(cpu), int(ram), int(tasks)
    verify_limits(leaf, *ceilings)
    _limit_pool(leaf.parent, int(cpu), int(tasks))
    # Scope units have no systemd ExecContext. Bias only this process and
    # its descendants toward earlier OOM selection, before entering bwrap.
    Path("/proc/self/oom_score_adj").write_text("1000")
    os.execve(argv[0], argv, {})


if __name__ == "__main__":
    _launch()
