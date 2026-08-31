# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""A read-only sense for Maez's own running body.

WHY (D1, 2026-08-30)

Maez reached the right question on its own. It read `systemctl is-active`
returning `inactive`, concluded it was not running, was shown the
contradiction — it was plainly answering — and corrected itself:

    "systemctl is-active checks the systemd unit state, not necessarily
     the underlying process if it was started outside of systemd
     (e.g. manually, or by a different supervisor)."

It then changed the question from "what does systemd report?" to "what
process is actually running?". That is the right question, and it had no
body-native way to ask it. Six proposals across the day — memory
databases, service status, journal, /proc — every one composed as an
arbitrary shell program, every one `execution_started=no`, every one
stopped by authority because a chained shell expression cannot be
classified.

That is an ANATOMY gap, not an intent-routing gap. This module is the
missing limb: one typed capability with a closed operation vocabulary,
so the question "what is my body doing" has an answer that authority can
classify structurally instead of by guessing at shell syntax.

WHAT IT IS NOT

Observation only. It cannot start, stop, restart or reload anything; it
cannot signal a process, write a file, run a shell, or change any
configuration. Every subprocess it runs is a fixed argv with no shell,
and every target is checked against a closed vocabulary before use.

There is a scar behind that: on an earlier occasion a test suite pinned
real `systemctl` and rebooted this host three times. Nothing here may
ever accept a verb. The verbs are hardcoded, and `systemctl` is only
ever invoked as `show` / `is-active`.

NO HYPOTHESIS IS ENCODED HERE

This is a general sense for the running body. It knows nothing about
judges, timeouts, or any current investigation, and it must not be
taught to.
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

OP_SERVICE_STATUS = "service_status"
OP_PROCESS_STATUS = "process_status"
OP_RECENT_SERVICE_EVENTS = "recent_service_events"
OP_LOCAL_HEALTH = "local_health"

OPERATIONS = (
    OP_SERVICE_STATUS,
    OP_PROCESS_STATUS,
    OP_RECENT_SERVICE_EVENTS,
    OP_LOCAL_HEALTH,
)

# Both scopes are queried for a service, because the whole D1 confusion
# was a scope mismatch: a unit can be `inactive` in one scope while the
# process is very much alive under the other. The answer always names
# which scope it came from rather than making the caller guess.
SCOPES = ("user", "system")

_MAX_EVENTS = 40
_MAX_MESSAGE_CHARS = 300
_SUBPROCESS_TIMEOUT_S = 10.0
_HTTP_TIMEOUT_S = 5.0

# Closed vocabulary. A target the substrate does not already know about
# is refused rather than passed to a tool.
KNOWN_SERVICES = (
    "maez",
    "maez.service",
    "llama-server",
    "llama-server.service",
    "maez-replicate",
    "maez-replicate.service",
)

# Health endpoints the substrate already knows belong to this body.
KNOWN_HEALTH_TARGETS: dict[str, str] = {
    "brain": "http://127.0.0.1:8080/v1/models",
    "judge": "http://127.0.0.1:8081/v1/models",
}


class RuntimeObserveError(RuntimeError):
    """The sensor could not observe. This is itself an observation."""


@dataclass
class Observation:
    operation: str
    target: str
    ok: bool
    facts: dict[str, Any] = field(default_factory=dict)
    note: str = ""

    def to_dict(self) -> dict:
        return {
            "operation": self.operation,
            "target": self.target,
            "observed": self.ok,
            "facts": self.facts,
            "note": self.note,
        }

    def render(self) -> str:
        return json.dumps(self.to_dict(), indent=2, sort_keys=True, default=str)


def _sensor_env() -> dict[str, str]:
    """Child environment for the sensor's fixed-argv subprocesses.

    2026-08-30, the optic-nerve defect. The first version of this organ
    built a bespoke two-variable environment ({PATH, LC_ALL}) — and on
    its very first live use that stripped XDG_RUNTIME_DIR and
    DBUS_SESSION_BUS_ADDRESS, which the daemon actually holds, so the
    user systemd scope was unreachable from a process sitting INSIDE
    that scope. The eye was mounted where it could see; its own wiring
    filtered the signal out.

    The repair is the repo's canonical `sanitize_env()`: secrets are
    stripped by name, everything else — including the user-bus
    coordinates — passes through. This is the same sanitizer the action
    engine already uses for run_shell subprocesses, so the read-only
    sensor now sees no more of the environment than the guarded shell
    path always has.
    """
    from core.infra.secrets import sanitize_env

    env = sanitize_env()
    # Deterministic tool output for the parsers regardless of host locale.
    env["LC_ALL"] = "C"
    return env


def _run(argv: list[str]) -> tuple[int, str, str]:
    """Fixed-argv subprocess. Never a shell, never a caller-supplied verb."""
    proc = subprocess.run(
        argv,
        capture_output=True,
        text=True,
        timeout=_SUBPROCESS_TIMEOUT_S,
        env=_sensor_env(),
    )
    return proc.returncode, proc.stdout, proc.stderr


def _normalise_unit(target: str) -> str:
    unit = (target or "").strip()
    if unit not in KNOWN_SERVICES:
        raise RuntimeObserveError(
            f"unknown service {unit!r}; this sense knows: "
            f"{', '.join(sorted(set(KNOWN_SERVICES)))}"
        )
    return unit if unit.endswith(".service") else f"{unit}.service"


_SHOW_PROPERTIES = (
    "Id", "ActiveState", "SubState", "UnitFileState", "MainPID",
    "ExecMainStartTimestamp", "ExecMainStatus", "Result", "ControlGroup",
    "NRestarts",
)


def observe_service_status(target: str) -> Observation:
    """Unit state in BOTH scopes, each labelled with the scope queried."""
    unit = _normalise_unit(target)
    scopes: dict[str, Any] = {}
    for scope in SCOPES:
        argv = ["systemctl"]
        if scope == "user":
            argv.append("--user")
        # `show` only. This module never accepts or emits a lifecycle verb.
        argv += ["show", unit, "--no-pager",
                 "--property=" + ",".join(_SHOW_PROPERTIES)]
        try:
            code, out, err = _run(argv)
        except Exception as exc:
            scopes[scope] = {"queried": True, "error": str(exc)[:200]}
            continue
        if code != 0 and not out.strip():
            scopes[scope] = {
                "queried": True,
                "error": (err or "").strip()[:200] or f"exit {code}",
            }
            continue
        props = {}
        for line in out.splitlines():
            if "=" in line:
                key, _, value = line.partition("=")
                props[key.strip()] = value.strip()
        scopes[scope] = {
            "queried": True,
            "active_state": props.get("ActiveState", ""),
            "sub_state": props.get("SubState", ""),
            "unit_file_state": props.get("UnitFileState", ""),
            "main_pid": props.get("MainPID", ""),
            "started_at": props.get("ExecMainStartTimestamp", ""),
            "last_exit_status": props.get("ExecMainStatus", ""),
            "result": props.get("Result", ""),
            "cgroup": props.get("ControlGroup", ""),
            "restart_count": props.get("NRestarts", ""),
        }
    return Observation(
        operation=OP_SERVICE_STATUS,
        target=unit,
        ok=True,
        facts={"unit": unit, "scopes": scopes},
        note=(
            "Both systemd scopes were queried and each result is labelled "
            "with the scope it came from. A unit can be inactive in one "
            "scope while its process runs under the other."
        ),
    )


def _proc_facts(pid: int) -> dict[str, Any]:
    root = Path(f"/proc/{pid}")
    if not root.exists():
        return {"pid": pid, "alive": False}
    facts: dict[str, Any] = {"pid": pid, "alive": True}
    try:
        cmdline = (root / "cmdline").read_bytes().replace(b"\x00", b" ").decode(
            "utf-8", errors="replace"
        ).strip()
        facts["cmdline"] = cmdline[:400]
    except OSError:
        facts["cmdline"] = ""
    try:
        facts["executable"] = os.readlink(root / "exe")
    except OSError:
        facts["executable"] = ""
    try:
        for line in (root / "status").read_text().splitlines():
            if line.startswith("PPid:"):
                facts["ppid"] = int(line.split()[1])
            elif line.startswith("Name:"):
                facts["name"] = line.split(maxsplit=1)[1].strip()
    except (OSError, ValueError, IndexError):
        pass
    try:
        facts["cgroup"] = (root / "cgroup").read_text().strip().splitlines()[-1][:200]
    except (OSError, IndexError):
        facts["cgroup"] = ""
    try:
        facts["started_at"] = time.strftime(
            "%Y-%m-%dT%H:%M:%S", time.localtime(root.stat().st_ctime)
        )
    except OSError:
        facts["started_at"] = ""
    return facts


def observe_process_status(target: str) -> Observation:
    """A single PID read straight from /proc. No shell, no pgrep chain."""
    raw = (target or "").strip()
    try:
        pid = int(raw)
    except ValueError:
        raise RuntimeObserveError(
            f"process_status needs a numeric pid, got {raw!r}. Service PIDs "
            f"come from service_status (main_pid)."
        ) from None
    if pid <= 0:
        raise RuntimeObserveError(f"invalid pid {pid}")
    facts = _proc_facts(pid)
    return Observation(
        operation=OP_PROCESS_STATUS,
        target=str(pid),
        ok=True,
        facts=facts,
        note=(
            "Read directly from /proc. `alive: false` means no process "
            "holds this pid now."
        ),
    )


def observe_recent_service_events(target: str, limit: int = 20) -> Observation:
    """Bounded recent journal records for a known unit, both scopes."""
    unit = _normalise_unit(target)
    limit = max(1, min(int(limit or 20), _MAX_EVENTS))
    scopes: dict[str, Any] = {}
    for scope in SCOPES:
        argv = ["journalctl"]
        if scope == "user":
            argv.append("--user")
        argv += ["-u", unit, "-n", str(limit), "--no-pager",
                 "-o", "json", "--output-fields=__REALTIME_TIMESTAMP,PRIORITY,MESSAGE,_SYSTEMD_UNIT"]
        try:
            code, out, err = _run(argv)
        except Exception as exc:
            scopes[scope] = {"queried": True, "error": str(exc)[:200]}
            continue
        if code != 0 and not out.strip():
            scopes[scope] = {
                "queried": True,
                "error": (err or "").strip()[:200] or f"exit {code}",
            }
            continue
        events = []
        for line in out.splitlines()[:limit]:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            stamp = row.get("__REALTIME_TIMESTAMP")
            try:
                when = time.strftime(
                    "%Y-%m-%dT%H:%M:%S", time.localtime(int(stamp) / 1_000_000)
                )
            except (TypeError, ValueError):
                when = ""
            events.append({
                "at": when,
                "priority": row.get("PRIORITY", ""),
                "unit": row.get("_SYSTEMD_UNIT", unit),
                "message": str(row.get("MESSAGE", ""))[:_MAX_MESSAGE_CHARS],
            })
        scopes[scope] = {"queried": True, "event_count": len(events),
                         "events": events}
    return Observation(
        operation=OP_RECENT_SERVICE_EVENTS,
        target=unit,
        ok=True,
        facts={"unit": unit, "limit": limit, "scopes": scopes},
        note="Bounded, most recent last. Empty in a scope means that scope has no records for this unit.",
    )


def observe_local_health(target: str) -> Observation:
    """One localhost component the substrate already knows about."""
    name = (target or "").strip()
    url = KNOWN_HEALTH_TARGETS.get(name)
    if url is None:
        raise RuntimeObserveError(
            f"unknown health target {name!r}; this sense knows: "
            f"{', '.join(sorted(KNOWN_HEALTH_TARGETS))}"
        )
    started = time.monotonic()
    facts: dict[str, Any] = {"component": name, "url": url}
    try:
        with urllib.request.urlopen(url, timeout=_HTTP_TIMEOUT_S) as response:
            body = response.read(4096).decode("utf-8", errors="replace")
            facts["http_status"] = response.status
            facts["reachable"] = True
            facts["body_excerpt"] = body[:400]
    except urllib.error.HTTPError as exc:
        facts["http_status"] = exc.code
        facts["reachable"] = True
        facts["body_excerpt"] = ""
    except Exception as exc:
        facts["reachable"] = False
        facts["error"] = f"{type(exc).__name__}: {exc}"[:200]
    facts["elapsed_ms"] = int((time.monotonic() - started) * 1000)
    return Observation(
        operation=OP_LOCAL_HEALTH,
        target=name,
        ok=True,
        facts=facts,
        note=(
            "A single probe at one instant. It says the component answered "
            "now, not that it answers reliably."
        ),
    )


_DISPATCH = {
    OP_SERVICE_STATUS: observe_service_status,
    OP_PROCESS_STATUS: observe_process_status,
    OP_RECENT_SERVICE_EVENTS: observe_recent_service_events,
    OP_LOCAL_HEALTH: observe_local_health,
}


def runtime_observe(operation: str, target: str, **options: Any) -> str:
    """Entry point. Returns a rendered structured observation.

    Raises RuntimeObserveError on an unknown operation or target — a
    sensor failure is itself an observation, and the caller reports it
    as one rather than as "nothing happened".
    """
    op = (operation or "").strip()
    if op not in _DISPATCH:
        raise RuntimeObserveError(
            f"unknown operation {op!r}; this sense offers: "
            f"{', '.join(OPERATIONS)}"
        )
    handler = _DISPATCH[op]
    if op == OP_RECENT_SERVICE_EVENTS:
        return handler(target, limit=options.get("limit", 20)).render()
    return handler(target).render()
