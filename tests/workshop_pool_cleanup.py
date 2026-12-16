"""Own and retire only systemd slices generated for fresh disposable test roots."""

import hashlib
import os
from pathlib import Path
import subprocess
import time


def track_test_pool(add_cleanup, root: Path) -> str:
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
        raise AssertionError(f"refusing pre-existing pool {name}")

    def cleanup():
        if loaded():
            group = ctl("show", "-p", "ControlGroup", "--value")
            if group:
                assert Path(group).name == name
                events = Path("/sys/fs/cgroup") / group.lstrip("/") / "cgroup.events"
                deadline = time.monotonic() + 5
                while events.exists() and "populated 1" in events.read_text():
                    if time.monotonic() > deadline:
                        raise AssertionError(f"still populated: {name}")
                    time.sleep(0.02)
            ctl("stop")
        if overrides.exists():
            ctl("--no-reload", "revert")
        assert not loaded() and not overrides.exists(), name

    add_cleanup(cleanup)
    return name
