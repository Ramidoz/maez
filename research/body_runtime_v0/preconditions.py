# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Runtime preconditions — what the runtime must supply, probed mechanically.

A precondition is a resource the runtime either supplies or does not: an
environment variable, a reachable socket, a readable pseudo-filesystem, a file
on disk. Each probe answers `present` / `absent` / `probe_failed` and records
the exact basis it used. Nothing here interprets: an absent compositor is not a
fault, a present one is not permission, and no probe returns a health word.

The organ rows below declare, per organ, which preconditions that organ's own
already-qualified code opens. They are read off that code (cited per row), not
invented, and this module changes no organ.
"""
from __future__ import annotations

import os
import shutil
import socket
import subprocess
from pathlib import Path

SCHEMA = "body_runtime.precondition@1"

PRESENT = "present"
ABSENT = "absent"
PROBE_FAILED = "probe_failed"

#: Probe outcomes are facts about this process at this moment on this node.
#: They are never cached across a scenario change.


def _env_probe(name: str) -> dict:
    raw = os.environ.get(name)
    return {
        "basis": f"os.environ[{name!r}]",
        "state": PRESENT if raw not in (None, "") else ABSENT,
        "observed": raw if raw not in (None, "") else None,
    }


def _unix_socket_probe(path: str | None, *, basis: str) -> dict:
    if not path:
        return {"basis": basis, "state": ABSENT, "observed": None}
    target = path
    if target.startswith("unix:"):
        for part in target.split(","):
            if part.startswith("unix:path="):
                target = part.split("=", 1)[1]
                break
            if part.startswith("unix:abstract="):
                target = "\0" + part.split("=", 1)[1]
                break
    try:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(1.0)
        try:
            s.connect(target)
            return {"basis": basis, "state": PRESENT, "observed": path}
        finally:
            s.close()
    except (OSError, ValueError) as exc:
        return {"basis": basis, "state": ABSENT, "observed": path,
                "detail": f"{type(exc).__name__}: {str(exc)[:120]}"}


def _path_probe(path: str, *, basis: str, mode: int = os.R_OK) -> dict:
    p = Path(path)
    try:
        ok = p.exists() and os.access(p, mode)
    except OSError as exc:
        return {"basis": basis, "state": PROBE_FAILED, "observed": path,
                "detail": f"{type(exc).__name__}: {str(exc)[:120]}"}
    return {"basis": basis, "state": PRESENT if ok else ABSENT, "observed": path}


def _cmd_probe(argv: list[str], *, basis: str, timeout: float = 4.0) -> dict:
    exe = shutil.which(argv[0])
    if exe is None:
        return {"basis": basis, "state": ABSENT, "observed": None,
                "detail": f"{argv[0]} not on PATH"}
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"basis": basis, "state": PROBE_FAILED, "observed": " ".join(argv),
                "detail": f"{type(exc).__name__}: {str(exc)[:120]}"}
    return {
        "basis": basis,
        "state": PRESENT if r.returncode == 0 else ABSENT,
        "observed": " ".join(argv),
        "returncode": r.returncode,
        "detail": (r.stderr or r.stdout or "").strip()[:160] or None,
    }


def _dbus_name_probe(bus: str, name: str) -> dict:
    """Is a well-known name owned on a bus? `busctl` only; no client library."""
    argv = ["busctl", f"--{bus}", "--no-pager", "--list", "--acquired"]
    basis = f"busctl --{bus} --list | grep {name}"
    exe = shutil.which("busctl")
    if exe is None:
        return {"basis": basis, "state": PROBE_FAILED, "observed": None, "detail": "busctl absent"}
    env = dict(os.environ)
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=6.0, check=False, env=env)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"basis": basis, "state": PROBE_FAILED, "observed": name,
                "detail": f"{type(exc).__name__}: {str(exc)[:120]}"}
    if r.returncode != 0:
        return {"basis": basis, "state": ABSENT, "observed": name,
                "detail": (r.stderr or "").strip()[:160] or f"rc={r.returncode}"}
    owned = any(line.split(" ", 1)[0] == name for line in r.stdout.splitlines())
    return {"basis": basis, "state": PRESENT if owned else ABSENT, "observed": name}


def _inotify_probe() -> dict:
    basis = "ctypes inotify_init1 (the Subscribed Body v0 backend)"
    try:
        import ctypes
        import ctypes.util

        libc = ctypes.CDLL(ctypes.util.find_library("c") or "libc.so.6", use_errno=True)
        fd = libc.inotify_init1(0o2000000)  # IN_CLOEXEC
        if fd < 0:
            return {"basis": basis, "state": ABSENT, "observed": None,
                    "detail": f"errno={ctypes.get_errno()}"}
        os.close(fd)
        return {"basis": basis, "state": PRESENT, "observed": "inotify fd opened and closed"}
    except Exception as exc:  # ctypes/loader problems are probe failures, not absence
        return {"basis": basis, "state": PROBE_FAILED, "observed": None,
                "detail": f"{type(exc).__name__}: {str(exc)[:120]}"}


def _playwright_browser_probe() -> dict:
    """The cached browser executable the Browser Body harness launches.

    Two bundle layouts exist side by side on this host: the full browser
    (`chromium-<rev>/chrome-linux/chrome`) and the headless shell
    (`chromium_headless_shell-<rev>/chrome-headless-shell-linux64/chrome-headless-shell`).
    Both are recorded; the harness chooses, not this probe.
    """
    basis = "~/.cache/ms-playwright/{chromium_headless_shell,chromium}-*/**/chrome*"
    root = Path.home() / ".cache" / "ms-playwright"
    if not root.is_dir():
        return {"basis": basis, "state": ABSENT, "observed": str(root)}
    shells = sorted(root.glob("chromium_headless_shell-*/*/chrome-headless-shell"))
    shells += sorted(root.glob("chromium_headless_shell-*/*/headless_shell"))
    fulls = sorted(root.glob("chromium-*/chrome-linux*/chrome"))
    if not shells and not fulls:
        return {"basis": basis, "state": ABSENT, "observed": str(root)}
    return {
        "basis": basis,
        "state": PRESENT,
        "observed": str((shells or fulls)[-1]),
        "detail": f"headless_shell={len(shells)} full_chromium={len(fulls)}",
    }


#: What `systemctl --user is-system-running` prints when the manager answered.
#: `degraded` (a failed unit exists) exits nonzero yet the manager is plainly
#: present — treating exit status as presence is the instrument mistake this
#: constant exists to prevent.
_MANAGER_ANSWERED = {"running", "degraded", "starting", "stopping", "initializing",
                     "maintenance", "offline"}


def _user_manager_probe() -> dict:
    basis = "systemctl --user is-system-running (a state word on stdout = the manager answered)"
    if shutil.which("systemctl") is None:
        return {"basis": basis, "state": ABSENT, "observed": None, "detail": "systemctl absent"}
    try:
        r = subprocess.run(["systemctl", "--user", "--no-pager", "is-system-running"],
                           capture_output=True, text=True, timeout=6.0, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"basis": basis, "state": PROBE_FAILED, "observed": None,
                "detail": f"{type(exc).__name__}: {str(exc)[:120]}"}
    word = (r.stdout or "").strip()
    if word in _MANAGER_ANSWERED:
        return {"basis": basis, "state": PRESENT, "observed": word, "returncode": r.returncode}
    return {"basis": basis, "state": ABSENT, "observed": word or None,
            "returncode": r.returncode, "detail": (r.stderr or "").strip()[:160] or None}


def _login_session_probe() -> dict:
    r = _cmd_probe(["loginctl", "--no-legend", "--no-pager", "list-sessions"],
                   basis="loginctl list-sessions (any row = a session exists)")
    if r["state"] != PRESENT:
        return r
    try:
        out = subprocess.run(["loginctl", "--no-legend", "--no-pager", "list-sessions"],
                             capture_output=True, text=True, timeout=4.0, check=False).stdout
    except Exception:
        out = ""
    rows = [ln for ln in out.splitlines() if ln.strip()]
    r["state"] = PRESENT if rows else ABSENT
    r["detail"] = f"{len(rows)} session row(s)"
    return r


#: Every precondition this qualification knows how to probe.
PROBES = {
    "display_env": lambda: _env_probe("DISPLAY"),
    "wayland_env": lambda: _env_probe("WAYLAND_DISPLAY"),
    "xdg_runtime_dir": lambda: _path_probe(os.environ.get("XDG_RUNTIME_DIR") or "/nonexistent",
                                           basis="$XDG_RUNTIME_DIR readable", mode=os.R_OK | os.W_OK),
    "session_bus": lambda: _unix_socket_probe(
        os.environ.get("DBUS_SESSION_BUS_ADDRESS")
        or (f"{os.environ.get('XDG_RUNTIME_DIR')}/bus" if os.environ.get("XDG_RUNTIME_DIR") else None),
        basis="connect($DBUS_SESSION_BUS_ADDRESS or $XDG_RUNTIME_DIR/bus)"),
    "system_bus": lambda: _unix_socket_probe("/run/dbus/system_bus_socket",
                                             basis="connect(/run/dbus/system_bus_socket)"),
    "user_manager": _user_manager_probe,
    "login_session": _login_session_probe,
    "proc_fs": lambda: _path_probe("/proc/self/stat", basis="read /proc/self/stat"),
    "sys_fs": lambda: _path_probe("/sys/bus", basis="read /sys/bus"),
    "inotify": _inotify_probe,
    "wayland_socket": lambda: _unix_socket_probe(
        (f"{os.environ.get('XDG_RUNTIME_DIR')}/{os.environ.get('WAYLAND_DISPLAY')}"
         if os.environ.get("XDG_RUNTIME_DIR") and os.environ.get("WAYLAND_DISPLAY") else None),
        basis="connect($XDG_RUNTIME_DIR/$WAYLAND_DISPLAY)"),
    "x11_socket": lambda: _unix_socket_probe(
        (f"/tmp/.X11-unix/X{os.environ.get('DISPLAY','').lstrip(':').split('.')[0]}"
         if os.environ.get("DISPLAY", "").startswith(":") else None),
        basis="connect(/tmp/.X11-unix/X<n> from $DISPLAY)"),
    "portal_desktop": lambda: _dbus_name_probe("user", "org.freedesktop.portal.Desktop"),
    "a11y_bus": lambda: _dbus_name_probe("user", "org.a11y.Bus"),
    "gnome_shell": lambda: _dbus_name_probe("user", "org.gnome.Shell"),
    "browser_bundle": _playwright_browser_probe,
    "loopback_net": lambda: _loopback_probe(),
    "nvidia_smi": lambda: _cmd_probe(["nvidia-smi", "-L"], basis="nvidia-smi -L"),
}


def _loopback_probe() -> dict:
    basis = "bind+listen 127.0.0.1:0"
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.bind(("127.0.0.1", 0))
            s.listen(1)
            return {"basis": basis, "state": PRESENT, "observed": f"127.0.0.1:{s.getsockname()[1]}"}
        finally:
            s.close()
    except OSError as exc:
        return {"basis": basis, "state": ABSENT, "observed": None,
                "detail": f"{type(exc).__name__}: {str(exc)[:120]}"}


#: Organ rows. `opens` is what the organ's own qualified code reaches for; the
#: citation is where that is written. Nothing here is a capability grant.
ORGANS = {
    "process_sense": {
        "module": "research.machine_proprioception_v0.proc_sense",
        "cite": "BACKEND_ID = linux:/proc+psutil",
        "requires": ["proc_fs"],
        "optional": [],
        "requires_gui": False,
    },
    "socket_sense": {
        "module": "research.machine_proprioception_v0.socket_sense",
        "cite": "BACKEND_ID = psutil.net_connections(kind=inet)",
        "requires": ["proc_fs"],
        "optional": [],
        "requires_gui": False,
    },
    "filesystem_sense": {
        "module": "research.machine_proprioception_v0.fs_sense",
        "cite": "BACKEND_ID = linux:inotify(ctypes, Subscribed Body v0 watch, extended)",
        "requires": ["inotify"],
        "optional": [],
        "requires_gui": False,
    },
    "device_census": {
        "module": "research.machine_proprioception_v0.device_sense",
        "cite": "BACKEND_ID = linux:sysfs(/sys/bus/*/devices, read-only)",
        "requires": ["sys_fs"],
        "optional": [],
        "requires_gui": False,
    },
    "resource_sense": {
        "module": "research.machine_proprioception_v0.resource_sense",
        "cite": "BACKEND_ID = linux:/proc/{stat,meminfo,loadavg,uptime}+statvfs(+nvidia-smi if present)",
        "requires": ["proc_fs"],
        "optional": ["nvidia_smi"],
        "requires_gui": False,
    },
    "unit_sense": {
        "module": "research.machine_proprioception_v0.unit_sense",
        "cite": "BACKEND_ID = systemd user manager via D-Bus (dbus-fast)",
        "requires": ["session_bus", "user_manager"],
        "optional": [],
        "requires_gui": False,
    },
    "artifact_ingestion": {
        "module": "research.artifact_ingestion_v0.acquire_file",
        "cite": "local files + loopback HTTP; no GUI, no browser, no model",
        "requires": [],
        "optional": ["loopback_net"],
        "requires_gui": False,
    },
    "browser_body": {
        "module": "research.browser_body_v0.harness",
        "cite": "harness.launch(): playwright chromium headless=True",
        "requires": ["browser_bundle", "loopback_net"],
        "optional": [],
        "requires_gui": False,
    },
    "rendered_surface_nerve": {
        "module": "research.digital_body_v0.direct_acquisition",
        "cite": "xdg-desktop-portal ScreenCast + PipeWire (Native Visual Sensor V0)",
        "requires": ["session_bus", "portal_desktop"],
        "optional": [],
        "requires_gui": True,
    },
    "active_window_sensor": {
        "module": "core.body.active_window_sensor",
        "cite": "GNOME Shell FocusedWindow.Get + Mutter DisplayConfig over the session bus",
        "requires": ["session_bus", "gnome_shell"],
        "optional": [],
        "requires_gui": True,
    },
    "atspi_sensor": {
        "module": "core.body.atspi_sensor",
        "cite": "AT-SPI2 accessibility bus (atspi_projection.v1)",
        "requires": ["session_bus", "a11y_bus"],
        "optional": [],
        "requires_gui": True,
    },
}


def probe_all(names=None) -> dict:
    """Run every precondition probe in this process's current environment."""
    wanted = list(names) if names is not None else list(PROBES)
    out = {}
    for name in wanted:
        fn = PROBES.get(name)
        if fn is None:
            out[name] = {"basis": "unknown probe", "state": PROBE_FAILED, "observed": None}
            continue
        try:
            out[name] = fn()
        except Exception as exc:  # a probe that breaks is a probe failure, never absence
            out[name] = {"basis": name, "state": PROBE_FAILED, "observed": None,
                         "detail": f"{type(exc).__name__}: {str(exc)[:120]}"}
    return out


def organ_startability(probes: dict) -> dict:
    """Per organ: can its required preconditions be opened in THIS environment?

    `startable` is a mechanical conjunction over probe states. It says nothing
    about whether the organ should run, whether its output is good, or whether
    the body is well. Missing preconditions are named.
    """
    out = {}
    for organ, spec in ORGANS.items():
        missing = [p for p in spec["requires"] if probes.get(p, {}).get("state") != PRESENT]
        failed = [p for p in spec["requires"] if probes.get(p, {}).get("state") == PROBE_FAILED]
        degraded = [p for p in spec["optional"] if probes.get(p, {}).get("state") != PRESENT]
        out[organ] = {
            "module": spec["module"],
            "cite": spec["cite"],
            "requires_gui": spec["requires_gui"],
            "requires": list(spec["requires"]),
            "missing_preconditions": missing,
            "probe_failed_preconditions": failed,
            "optional_absent": degraded,
            "startable": not missing,
        }
    return out


def scenario_env(scenario: str, base_env=None) -> dict:
    """The environment for a headless scenario, built by REMOVAL only.

    H0 is the session as it is. H1 removes the GUI variables. H2 removes the
    GUI variables and the session-bus address (a compositor-less shell). H3
    and H4 cannot be produced by removing variables — they need a logout or
    another machine — and are refused here rather than faked.
    """
    env = dict(base_env if base_env is not None else os.environ)
    if scenario == "H0":
        return env
    if scenario in ("H1", "H2"):
        for var in ("DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY"):
            env.pop(var, None)
        if scenario == "H2":
            for var in ("DBUS_SESSION_BUS_ADDRESS", "XDG_SESSION_TYPE", "XDG_SESSION_ID",
                        "XDG_SESSION_DESKTOP", "XDG_CURRENT_DESKTOP", "DESKTOP_SESSION"):
                env.pop(var, None)
        return env
    raise ValueError(
        f"{scenario} cannot be produced by removing environment variables; "
        "it requires a logout (H3) or another node (H4) and must not be simulated")
