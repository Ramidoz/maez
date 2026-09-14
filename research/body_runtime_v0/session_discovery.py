# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Graphical-session discovery — mechanical, session-specific, never hardcoded.

A compositor-bound organ needs the environment of the graphical session that is
actually running right now. Three facts from the runtime qualification make
hardcoding impossible rather than merely unwise:

  * `XAUTHORITY` on this host is `/run/user/<uid>/.mutter-Xwaylandauth.<random>`
    — the suffix is minted per session, so any constant is wrong after the next
    login.
  * `DISPLAY=:1` exists as a socket and is NOT the session display; `:0` is.
    A display *number* is not a stable name for a session's display.
  * `WAYLAND_DISPLAY` reaches the daemon today only because it is inherited
    from the user manager, not because any unit sets it.

So this module asks, in order of authority:

  1. the user manager's published environment (`systemctl --user show-environment`)
     — where the session's own DISPLAY / WAYLAND_DISPLAY / XAUTHORITY already are;
  2. logind's session objects — which session is graphical, active, and of what type;
  3. the filesystem — which Wayland and X11 sockets actually exist and connect;
  4. the session bus — whether the portal and the a11y bus are owned.

Every answer carries the source it came from. Nothing is defaulted, guessed, or
carried over from a previous session. When no graphical session exists the result
is a typed refusal naming what was missing — never a fabricated environment.
"""
from __future__ import annotations

import os
import shutil
import socket
import subprocess
from pathlib import Path

SCHEMA = "body_runtime.session_discovery@1"

FOUND = "found"
ABSENT = "absent"
UNREADABLE = "unreadable"

#: Variables a compositor-bound helper may receive. Nothing outside this set is
#: exported, so discovery cannot become a general environment channel.
EXPORTABLE = ("WAYLAND_DISPLAY", "DISPLAY", "XAUTHORITY", "XDG_RUNTIME_DIR",
              "DBUS_SESSION_BUS_ADDRESS", "XDG_SESSION_TYPE", "XDG_SESSION_ID",
              "XDG_CURRENT_DESKTOP")

#: Values that would mean a constant leaked into discovery. Asserted by tests.
FORBIDDEN_CONSTANTS = (":0", ":1", "/run/user/1000", "gdm/Xauthority")


def _run(argv, timeout=6.0) -> tuple:
    exe = shutil.which(argv[0])
    if exe is None:
        return None, f"{argv[0]} not on PATH"
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, f"{type(exc).__name__}: {str(exc)[:120]}"
    return r, None


def manager_environment() -> dict:
    """What the user manager publishes. The session puts its real values here."""
    r, err = _run(["systemctl", "--user", "--no-pager", "show-environment"])
    if r is None:
        return {"state": UNREADABLE, "source": "systemctl --user show-environment",
                "detail": err, "values": {}}
    if r.returncode != 0:
        return {"state": ABSENT, "source": "systemctl --user show-environment",
                "detail": (r.stderr or "").strip()[:160], "values": {}}
    values = {}
    for line in (r.stdout or "").splitlines():
        if "=" not in line:
            continue
        k, _, v = line.partition("=")
        k = k.strip()
        if k in EXPORTABLE:
            values[k] = v
    return {"state": FOUND if values else ABSENT,
            "source": "systemctl --user show-environment", "values": values}


def graphical_sessions() -> dict:
    """logind's own answer to 'which session is graphical and active'."""
    r, err = _run(["loginctl", "--no-legend", "--no-pager", "list-sessions"])
    if r is None or r.returncode != 0:
        return {"state": UNREADABLE if r is None else ABSENT,
                "source": "loginctl list-sessions",
                "detail": err or (r.stderr or "").strip()[:160], "sessions": []}
    out = []
    for line in (r.stdout or "").splitlines():
        parts = line.split()
        if not parts:
            continue
        sid = parts[0]
        d, derr = _run(["loginctl", "show-session", sid, "-p", "Type", "-p", "Class",
                        "-p", "Active", "-p", "State", "-p", "Display", "-p", "Remote",
                        "-p", "Name", "-p", "Seat"])
        if d is None or d.returncode != 0:
            out.append({"session_id": sid, "state": UNREADABLE, "detail": derr})
            continue
        props = {}
        for ln in (d.stdout or "").splitlines():
            if "=" in ln:
                k, _, v = ln.partition("=")
                props[k.strip()] = v.strip()
        props["session_id"] = sid
        props["graphical"] = props.get("Type") in ("wayland", "x11", "mir")
        out.append(props)
    graphical = [s for s in out if s.get("graphical") and s.get("Active") == "yes"]
    return {"state": FOUND if graphical else ABSENT, "source": "loginctl show-session",
            "sessions": out, "active_graphical": graphical}


def _connectable(path: str | None) -> bool:
    if not path:
        return False
    try:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(1.0)
        try:
            s.connect(path)
            return True
        finally:
            s.close()
    except OSError:
        return False


def wayland_sockets(runtime_dir: str | None) -> dict:
    """Every Wayland socket actually present in the runtime dir, by enumeration.

    The name is read off the filesystem — `wayland-0` is what this session
    happens to be called, not a constant this module knows.
    """
    if not runtime_dir:
        return {"state": ABSENT, "source": "$XDG_RUNTIME_DIR enumeration",
                "detail": "no runtime directory", "sockets": []}
    base = Path(runtime_dir)
    if not base.is_dir():
        return {"state": ABSENT, "source": str(base), "sockets": []}
    found = []
    try:
        for p in sorted(base.glob("wayland-*")):
            if p.name.endswith(".lock"):
                continue
            found.append({"name": p.name, "path": str(p), "connects": _connectable(str(p))})
    except OSError as exc:
        return {"state": UNREADABLE, "source": str(base),
                "detail": f"{type(exc).__name__}: {str(exc)[:120]}", "sockets": []}
    usable = [s for s in found if s["connects"]]
    return {"state": FOUND if usable else ABSENT, "source": f"{base}/wayland-*",
            "sockets": found, "connectable": usable}


def x11_sockets() -> dict:
    """Every X11 socket present, with its display number read off the name."""
    base = Path("/tmp/.X11-unix")
    if not base.is_dir():
        return {"state": ABSENT, "source": str(base), "sockets": []}
    found = []
    try:
        for p in sorted(base.glob("X*")):
            number = p.name[1:]
            if not number.isdigit():
                continue
            found.append({"display": f":{number}", "path": str(p),
                          "connects": _connectable(str(p))})
    except OSError as exc:
        return {"state": UNREADABLE, "source": str(base),
                "detail": f"{type(exc).__name__}: {str(exc)[:120]}", "sockets": []}
    usable = [s for s in found if s["connects"]]
    return {"state": FOUND if usable else ABSENT, "source": "/tmp/.X11-unix/X*",
            "sockets": found, "connectable": usable,
            "note": ("a connectable X socket is not the session display; the session's own "
                     "DISPLAY from the manager environment decides which of these is it")}


def xauthority(manager_values: dict) -> dict:
    """The session's X auth file, read from the manager environment and verified.

    Never constructed. On this host the real value carries a per-session random
    suffix, so a constructed path is wrong by design.
    """
    path = manager_values.get("XAUTHORITY")
    if not path:
        return {"state": ABSENT, "source": "manager environment XAUTHORITY",
                "detail": "the session published no XAUTHORITY"}
    p = Path(path)
    try:
        exists = p.exists()
        readable = exists and os.access(p, os.R_OK)
    except OSError as exc:
        return {"state": UNREADABLE, "source": "manager environment XAUTHORITY",
                "path": path, "detail": f"{type(exc).__name__}: {str(exc)[:120]}"}
    return {"state": FOUND if readable else ABSENT, "source": "manager environment XAUTHORITY",
            "path": path, "exists": exists, "readable": readable}


def bus_names(names=("org.freedesktop.portal.Desktop", "org.a11y.Bus", "org.gnome.Shell")) -> dict:
    """Which well-known names the session bus actually has owners for."""
    r, err = _run(["busctl", "--user", "--no-pager", "--list", "--acquired"])
    if r is None or r.returncode != 0:
        return {"state": UNREADABLE if r is None else ABSENT, "source": "busctl --user --list",
                "detail": err or (r.stderr or "").strip()[:160],
                "owned": {n: False for n in names}}
    acquired = {ln.split(" ", 1)[0] for ln in (r.stdout or "").splitlines()}
    owned = {n: (n in acquired) for n in names}
    return {"state": FOUND if any(owned.values()) else ABSENT,
            "source": "busctl --user --list --acquired", "owned": owned}


def discover(env=None) -> dict:
    """One mechanical discovery pass. Returns findings plus a typed verdict.

    `attachable` means only: a graphical session was found and the resources a
    compositor-bound organ opens were enumerated. It is not a health word, not a
    permission, and not a claim that any particular organ will succeed.
    """
    env = dict(env if env is not None else os.environ)
    mgr = manager_environment()
    sessions = graphical_sessions()
    runtime_dir = mgr["values"].get("XDG_RUNTIME_DIR") or env.get("XDG_RUNTIME_DIR")
    wl = wayland_sockets(runtime_dir)
    x11 = x11_sockets()
    xauth = xauthority(mgr["values"])
    buses = bus_names()

    # The session's own DISPLAY decides which X socket is the session display.
    session_display = mgr["values"].get("DISPLAY")
    session_x_socket = next(
        (s for s in x11.get("connectable", []) if s["display"] == session_display), None)

    missing = []
    if sessions["state"] != FOUND:
        missing.append("active_graphical_session")
    if wl["state"] != FOUND and not session_x_socket:
        missing.append("compositor_socket")
    if mgr["state"] != FOUND:
        missing.append("manager_environment")

    exported = {}
    if not missing:
        for key in EXPORTABLE:
            if key in mgr["values"]:
                exported[key] = mgr["values"][key]
        if runtime_dir and "XDG_RUNTIME_DIR" not in exported:
            exported["XDG_RUNTIME_DIR"] = runtime_dir
        if "DBUS_SESSION_BUS_ADDRESS" not in exported and runtime_dir:
            bus_path = Path(runtime_dir) / "bus"
            if bus_path.exists():
                exported["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path={bus_path}"
        # An unreadable XAUTHORITY is not exported: a helper that received it
        # would fail at connect time with a confusing error instead of here.
        if xauth["state"] != FOUND:
            exported.pop("XAUTHORITY", None)
        # A DISPLAY whose socket does not connect is likewise withheld.
        if session_display and not session_x_socket:
            exported.pop("DISPLAY", None)

    return {
        "schema": SCHEMA,
        "manager_environment": mgr,
        "sessions": sessions,
        "wayland": wl,
        "x11": x11,
        "xauthority": xauth,
        "bus_names": buses,
        "session_display": session_display,
        "session_x_socket": session_x_socket,
        "attachable": not missing,
        "missing": missing,
        "exported_environment": exported,
        "refusal": None if not missing else {
            "refusal": "NO_GRAPHICAL_SESSION",
            "missing": missing,
            "detail": "compositor-bound organs remain unavailable; nothing was fabricated",
        },
    }
