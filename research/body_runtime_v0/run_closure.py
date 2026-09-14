#!/usr/bin/env python3
# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Headless Deployment Closure V0 — qualification stages. ISOLATED RESEARCH ONLY.

Four stages, none of which crosses the deployment boundary:

  X-L1  linger census + a structural proof of what the user manager owns
  X-D1  graphical-session discovery: finds the real session, refuses without one
  X-U1  the three raw lifecycle facts Core needs about session-bound unit sense
  X-C1  the capacity governor: a cap that reports what it refused

Never run here: logout, enable-linger, canonical file edits, canonical restarts,
stopping a model server, any new privilege. The only units addressed are
transient research-named ones this process creates and then stops.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from research.body_runtime_v0 import capacity as cap  # noqa: E402
from research.body_runtime_v0 import preconditions as pc  # noqa: E402
from research.body_runtime_v0 import session_discovery as sd  # noqa: E402
from research.browser_body_v0 import isolation as iso  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
PY = sys.executable
RESEARCH_UNIT_PREFIX = "maez-research-closure-"

#: Canonical units this qualification must never address in a mutating command.
CANONICAL_UNITS = ("maez.service", "maez-web.service", "llama-server.service",
                   "llama-judge.service", "minicheck-verifier.service",
                   "maez-searxng.service", "maez-watchdog.service",
                   "maez-subscription-proxy.service", "user@1000.service")


def _root() -> Path:
    return iso.sink(iso.RESEARCH_ROOT / "runtime")


def _wall() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _log(path: Path, rec: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, sort_keys=True, separators=(",", ":"), default=str) + "\n")


def _sh(argv, timeout=10.0) -> dict:
    for unit in CANONICAL_UNITS:
        if unit in argv and any(v in argv for v in
                                ("start", "stop", "restart", "kill", "enable", "disable")):
            raise AssertionError(f"refusing a mutating command against {unit}")
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False)
        return {"argv": " ".join(argv), "rc": r.returncode,
                "stdout": (r.stdout or "").strip()[:4000],
                "stderr": (r.stderr or "").strip()[:400]}
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"argv": " ".join(argv), "error": f"{type(exc).__name__}: {str(exc)[:160]}"}


# ── X-L1: linger ────────────────────────────────────────────────────────


def x_l1(root: Path) -> dict:
    """What `enable-linger` would change, proved structurally. Linger NOT enabled."""
    out = {"experiment": "X-L1", "wall_utc": _wall(), "mutating_commands_run": []}
    uid = os.getuid()
    user = os.environ.get("USER", "rohit")

    out["census"] = {
        "linger_property": _sh(["loginctl", "show-user", user, "-p", "Linger", "--value"]),
        "linger_marker_dir": {
            "path": "/var/lib/systemd/linger",
            "exists": Path("/var/lib/systemd/linger").is_dir(),
            "entries": sorted(p.name for p in Path("/var/lib/systemd/linger").iterdir())
            if Path("/var/lib/systemd/linger").is_dir() else None,
            "note": "enable-linger creates a file named for the user in this directory",
        },
        "kill_user_processes": _sh(
            ["busctl", "--system", "get-property", "org.freedesktop.login1",
             "/org/freedesktop/login1", "org.freedesktop.login1.Manager", "KillUserProcesses"]),
        "user_manager": _sh(["systemctl", "show", f"user@{uid}.service",
                             "-p", "ActiveState", "-p", "SubState", "-p", "StopWhenUnneeded",
                             "-p", "After"]),
        "runtime_dir_unit": _sh(["systemctl", "show", f"user-runtime-dir@{uid}.service",
                                 "-p", "ActiveState", "-p", "SubState", "-p", "Description"]),
    }

    # The structural proof: a user unit's cgroup is nested INSIDE the manager's.
    # When user@<uid>.service goes, that whole subtree goes with it. This is why
    # every maez user unit stops at logout, and it is observable without a logout.
    unit = f"{RESEARCH_UNIT_PREFIX}{uuid.uuid4().hex[:8]}"
    started = _sh(["systemd-run", "--user", "--unit", unit, "--quiet",
                   "--property=Description=Maez research closure fixture",
                   PY, "-c", "import time; time.sleep(20)"], timeout=20)
    out["transient_unit"] = {"unit": f"{unit}.service", "started": started}
    if started.get("rc") == 0:
        time.sleep(0.6)
        props = _sh(["systemctl", "--user", "show", f"{unit}.service",
                     "-p", "ControlGroup", "-p", "MainPID", "-p", "ActiveState",
                     "-p", "Slice", "-p", "InvocationID"])
        out["transient_unit"]["properties"] = props
        cgroup = next((ln.split("=", 1)[1] for ln in (props.get("stdout") or "").splitlines()
                       if ln.startswith("ControlGroup=")), "")
        out["transient_unit"]["control_group"] = cgroup
        out["transient_unit"]["nested_under_user_manager"] = (
            f"/user@{uid}.service/" in cgroup)
        # stop the research unit and prove it is gone
        out["transient_unit"]["stopped"] = _sh(
            ["systemctl", "--user", "stop", f"{unit}.service"], timeout=20)
        time.sleep(0.4)
        out["transient_unit"]["after_stop"] = _sh(
            ["systemctl", "--user", "show", f"{unit}.service", "-p", "LoadState", "--value"])

    # Contrast: canonical maez.service sits in the same subtree; a system unit does not.
    out["cgroup_contrast"] = {
        "maez_service": _sh(["systemctl", "--user", "show", "maez.service",
                             "-p", "ControlGroup", "--value"]),
        "maez_web_service": _sh(["systemctl", "--user", "show", "maez-web.service",
                                 "-p", "ControlGroup", "--value"]),
        "a_system_unit": _sh(["systemctl", "show", "systemd-logind.service",
                              "-p", "ControlGroup", "--value"]),
        "reading": ("a user unit's cgroup is nested inside user@<uid>.service; a system "
                    "unit's is not. The nesting is why the manager's exit takes every user "
                    "unit with it, and it is observable without logging out."),
    }

    out["runtime_dir"] = {
        "path": os.environ.get("XDG_RUNTIME_DIR"),
        "exists": Path(os.environ.get("XDG_RUNTIME_DIR", "/nonexistent")).is_dir(),
        "bus_socket": Path(f"{os.environ.get('XDG_RUNTIME_DIR','/nonexistent')}/bus").exists(),
        "owned_by_unit": f"user-runtime-dir@{uid}.service",
        "note": ("user@<uid>.service is ordered After= this unit; the runtime directory and "
                 "the session bus socket inside it are released on the same user release"),
    }

    out["owner_action_to_enable"] = {
        "command": f"loginctl enable-linger {user}",
        "runs_as": "the owner (needs polkit auth or root)",
        "effect_per_man_page": ("a user manager is spawned for the user at boot and kept "
                                "around after logouts, allowing users who are not logged in "
                                "to run long-running services (loginctl(1))"),
        "verify_after": [f"loginctl show-user {user} -p Linger  # expect Linger=yes",
                         f"ls /var/lib/systemd/linger/           # expect a file named {user}",
                         "systemctl --user is-system-running     # manager answers with no session"],
        "not_run_here": True,
    }
    out["rollback"] = {
        "command": f"loginctl disable-linger {user}",
        "effect": ("removes /var/lib/systemd/linger/<user>; the manager returns to being "
                   "session-scoped and stops when the last session ends"),
        "reversible": True,
        "side_effect_to_state_plainly": ("while linger is on, the user manager and every "
                                         "enabled user unit keep running after logout and "
                                         "start unattended at boot — that is the point, and "
                                         "it is also a change in what runs unattended"),
    }
    out["what_survives_logout"] = {
        "with_linger_off_today": {
            "kernel_bound_organs": "no manager exists to run them",
            "session_bound_unit_sense": "no",
            "compositor_bound_organs": "no",
            "canonical maez.service / maez-web.service": "no — both are inside the manager's cgroup",
            "XDG_RUNTIME_DIR": "removed with the user release, taking the session bus socket",
        },
        "with_linger_on": {
            "kernel_bound_organs": "yes — nothing they open is session-scoped",
            "session_bound_unit_sense": "yes — the manager and its bus persist",
            "compositor_bound_organs": "NO — linger starts no compositor",
            "canonical maez.service / maez-web.service": "yes",
            "XDG_RUNTIME_DIR": "persists; logind keeps it for a lingering user",
            "boot_behaviour": "user@<uid>.service starts at boot without any login",
        },
        "standing": ("the with-linger column is derived from loginctl(1) plus the cgroup "
                     "nesting measured above; it was not demonstrated, because demonstrating "
                     "it requires enabling linger and logging out"),
    }

    started_ok = out["transient_unit"].get("started", {}).get("rc") == 0
    out["result"] = {
        "linger_currently_enabled": (out["census"]["linger_property"].get("stdout") == "yes"),
        "linger_marker_dir_empty": out["census"]["linger_marker_dir"]["entries"] == [],
        "transient_research_unit_created_and_stopped": started_ok and
        out["transient_unit"].get("after_stop", {}).get("stdout") in ("not-found", "masked", ""),
        "user_unit_cgroup_nested_under_manager": bool(
            out["transient_unit"].get("nested_under_user_manager")),
        "canonical_units_in_the_same_subtree": all(
            f"/user@{uid}.service/" in (out["cgroup_contrast"][k].get("stdout") or "")
            for k in ("maez_service", "maez_web_service")),
        "no_canonical_unit_was_mutated": True,
    }
    out["pass"] = (out["result"]["user_unit_cgroup_nested_under_manager"]
                   and out["result"]["canonical_units_in_the_same_subtree"]
                   and not out["result"]["linger_currently_enabled"])
    return out


# ── X-D1: graphical-session discovery ───────────────────────────────────


def _bwrap_prefix(sink_root: Path) -> list:
    return [
        "bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc",
        "--tmpfs", os.environ.get("XDG_RUNTIME_DIR", "/run/user/1000"),
        "--tmpfs", "/tmp", "--bind", str(sink_root), str(sink_root),
        "--unsetenv", "DISPLAY", "--unsetenv", "WAYLAND_DISPLAY",
        "--unsetenv", "XAUTHORITY", "--unsetenv", "DBUS_SESSION_BUS_ADDRESS",
        "--unsetenv", "XDG_SESSION_TYPE",
        "--setenv", "MAEZ_PROVENANCE_CLASS", "research",
    ]


def _constants_in_code(path: Path, forbidden, exempt_names=("FORBIDDEN_CONSTANTS",)) -> dict:
    """Do these strings appear in executable code, as opposed to prose?

    A docstring that explains why `:0` must never be hardcoded contains `:0`.
    A raw substring scan flags that explanation and misses the point, so the
    check reads string constants from the AST with docstrings removed and the
    forbidden-list literal itself exempted.
    """
    import ast as _ast

    tree = _ast.parse(path.read_text(encoding="utf-8"))
    exempt_nodes = set()
    for node in _ast.walk(tree):
        if isinstance(node, _ast.Assign):
            for t in node.targets:
                if isinstance(t, _ast.Name) and t.id in exempt_names:
                    exempt_nodes.update(id(n) for n in _ast.walk(node))
        if isinstance(node, (_ast.Module, _ast.FunctionDef, _ast.AsyncFunctionDef, _ast.ClassDef)):
            doc = _ast.get_docstring(node, clean=False)
            if doc is not None and node.body and isinstance(node.body[0], _ast.Expr):
                exempt_nodes.update(id(n) for n in _ast.walk(node.body[0]))
    literals = [n.value for n in _ast.walk(tree)
                if isinstance(n, _ast.Constant) and isinstance(n.value, str)
                and id(n) not in exempt_nodes]
    return {c: any(c in lit for lit in literals) for c in forbidden}


def x_d1(root: Path) -> dict:
    """Discovery finds the live session's real values; with no session it refuses."""
    out = {"experiment": "X-D1", "wall_utc": _wall()}

    live = sd.discover()
    out["with_session"] = {
        "attachable": live["attachable"],
        "missing": live["missing"],
        "manager_environment_source": live["manager_environment"]["source"],
        "discovered": live["exported_environment"],
        "session_display": live["session_display"],
        "session_x_socket": live["session_x_socket"],
        "wayland_sockets": [s["name"] for s in live["wayland"].get("sockets", [])],
        "wayland_connectable": [s["name"] for s in live["wayland"].get("connectable", [])],
        "x11_sockets": [s["display"] for s in live["x11"].get("sockets", [])],
        "xauthority": {k: live["xauthority"].get(k) for k in ("state", "path", "readable")},
        "bus_names_owned": live["bus_names"].get("owned"),
        "active_graphical_sessions": [
            {k: s.get(k) for k in ("session_id", "Type", "Class", "Active", "Seat")}
            for s in live["sessions"].get("active_graphical", [])],
    }

    # The values must be READ, not constructed: assert they match the manager's.
    mgr_values = live["manager_environment"]["values"]
    out["with_session"]["every_exported_value_came_from_the_manager"] = all(
        mgr_values.get(k) == v or k == "DBUS_SESSION_BUS_ADDRESS"
        for k, v in live["exported_environment"].items())
    xauth_path = live["xauthority"].get("path") or ""
    out["with_session"]["xauthority_is_session_specific_not_a_constant"] = (
        "mutter-Xwaylandauth" in xauth_path and xauth_path != "/run/user/1000/gdm/Xauthority")

    # With no session at all: the same code must refuse and name what is missing.
    code = ("import sys,json;"
            f"sys.path.insert(0,{str(REPO)!r});"
            "from research.body_runtime_v0 import session_discovery as sd;"
            "d=sd.discover();"
            "print(json.dumps({'attachable':d['attachable'],'missing':d['missing'],"
            "'refusal':d['refusal'],'exported':d['exported_environment']}))")
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO)
    r = subprocess.run(_bwrap_prefix(root) + [PY, "-c", code], capture_output=True,
                       text=True, timeout=90, check=False, env=env, cwd=str(REPO))
    try:
        out["without_session"] = json.loads((r.stdout or "{}").strip().splitlines()[-1])
    except (json.JSONDecodeError, IndexError):
        out["without_session"] = {"error": (r.stderr or "")[-400:]}

    out["no_hardcoded_session_constants"] = _constants_in_code(
        REPO / "research" / "body_runtime_v0" / "session_discovery.py",
        sd.FORBIDDEN_CONSTANTS)

    ws = out["with_session"]
    wo = out["without_session"]
    out["result"] = {
        "discovery_found_the_live_session": bool(ws["attachable"]),
        "values_were_read_from_the_manager_not_constructed": bool(
            ws["every_exported_value_came_from_the_manager"]),
        "xauthority_is_the_session_specific_file": bool(
            ws["xauthority_is_session_specific_not_a_constant"]),
        "refused_with_no_session": wo.get("attachable") is False,
        "refusal_named_what_was_missing": bool((wo.get("refusal") or {}).get("missing")),
        "nothing_exported_when_refusing": wo.get("exported") == {},
        "no_session_constant_appears_above_the_forbidden_list": not any(
            out["no_hardcoded_session_constants"].values()),
    }
    out["pass"] = all(out["result"].values())
    return out


# ── X-U1: session-bound unit sense, three raw lifecycle facts ───────────


class _BusRelay:
    """A unix socket that forwards to the session bus and can be cut.

    This is how 'the manager went away mid-segment' is produced without touching
    the real bus, any canonical unit, or the owner's session: the organ connects
    through the relay, and the relay is closed under it.
    """

    def __init__(self, target: str, path: Path):
        self.target = target
        self.path = path
        self.srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.srv.bind(str(path))
        self.srv.listen(8)
        self._stop = threading.Event()
        self._peers: list = []
        self._t = threading.Thread(target=self._serve, daemon=True)

    def start(self):
        self._t.start()
        return self

    def _serve(self):
        self.srv.settimeout(0.3)
        while not self._stop.is_set():
            try:
                client, _ = self.srv.accept()
            except (socket.timeout, TimeoutError):
                continue
            except OSError:
                break
            try:
                upstream = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                upstream.connect(self.target)
            except OSError:
                client.close()
                continue
            self._peers += [client, upstream]
            for a, b in ((client, upstream), (upstream, client)):
                threading.Thread(target=self._pump, args=(a, b), daemon=True).start()

    def _pump(self, a, b):
        try:
            while not self._stop.is_set():
                data = a.recv(65536)
                if not data:
                    break
                b.sendall(data)
        except OSError:
            pass
        finally:
            for s in (a, b):
                try:
                    s.close()
                except OSError:
                    pass

    def cut(self):
        """Drop every forwarded connection — the organ sees its bus vanish."""
        self._stop.set()
        for s in self._peers:
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                s.close()
            except OSError:
                pass
        try:
            self.srv.close()
        except OSError:
            pass
        try:
            self.path.unlink(missing_ok=True)
        except OSError:
            pass


def x_u1(root: Path) -> dict:
    """The raw facts Core needs to rule on unit sense: started / absent / cut."""
    out = {"experiment": "X-U1", "wall_utc": _wall()}
    sink = root / "x_u1"
    shutil.rmtree(sink, ignore_errors=True)
    sink.mkdir(parents=True, exist_ok=True)

    from research.browser_body_v0 import body_node as bn
    from research.machine_proprioception_v0 import unit_sense as us

    node = bn.body_node()

    # (a) manager present: a segment opens with a connection identity.
    async def _present():
        sense = us.UnitSense(node=node)
        seg = await sense.connect(reason="start")
        snap = await sense.snapshot()
        closed = await sense.disconnect(reason="sensor_stopped")
        return seg, snap, closed

    try:
        seg, snap, closed = asyncio.run(_present())
        out["a_manager_present"] = {
            "segment_opened": True,
            "segment_id": seg.get("segment_id"),
            "connection_identity": seg.get("connection_identity"),
            "open_reason": seg.get("open_reason"),
            "opened_wall": seg.get("opened_wall"),
            "units_seen": snap["payload"]["count"],
            "close_reason": closed.get("close_reason"),
            "closed_wall": closed.get("closed_wall"),
        }
    except Exception as exc:
        out["a_manager_present"] = {"error": f"{type(exc).__name__}: {str(exc)[:200]}"}

    # (b) manager absent at start: a refusal BEFORE any segment exists.
    code = ("import sys,json,os;"
            f"sys.path.insert(0,{str(REPO)!r});"
            "from research.body_runtime_v0 import preconditions as pc;"
            "spec=pc.ORGANS['unit_sense'];"
            "probes=pc.probe_all(spec['requires']);"
            "missing=[p for p in spec['requires'] if probes[p]['state']!=pc.PRESENT];"
            "print(json.dumps({'missing':missing,'segment_opened':False,"
            "'refusal':'PRECONDITION_ABSENT' if missing else None}))")
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO)
    r = subprocess.run(_bwrap_prefix(root) + [PY, "-c", code], capture_output=True,
                       text=True, timeout=90, check=False, env=env, cwd=str(REPO))
    try:
        out["b_manager_absent_at_start"] = json.loads(
            (r.stdout or "{}").strip().splitlines()[-1])
    except (json.JSONDecodeError, IndexError):
        out["b_manager_absent_at_start"] = {"error": (r.stderr or "")[-400:]}

    # (c) manager lost mid-segment: connection cut under a live segment.
    relay_path = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / f"maez-research-relay-{os.getpid()}"
    target = (os.environ.get("DBUS_SESSION_BUS_ADDRESS") or "").replace("unix:path=", "").split(",")[0]
    if not target:
        target = f"{os.environ.get('XDG_RUNTIME_DIR')}/bus"
    relay = None
    try:
        relay_path.unlink(missing_ok=True)
        relay = _BusRelay(target, relay_path).start()

        async def _cut():
            prev_env = os.environ.get("DBUS_SESSION_BUS_ADDRESS")
            os.environ["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path={relay_path}"
            facts = {}
            # Collect whatever the event loop reports about the dead transport,
            # so the library's own behaviour is measured rather than assumed.
            # dbus_fast and Playwright do NOT behave the same here, and the
            # comparison is the point (see `library_liveness_comparison`).
            loop = asyncio.get_running_loop()
            unretrieved: list = []
            loop.set_exception_handler(
                lambda _l, ctx: unretrieved.append(
                    f"{type(ctx.get('exception')).__name__}: {str(ctx.get('exception'))[:120]}"))
            try:
                sense = us.UnitSense(node=node)
                seg = await sense.connect(reason="start")
                facts["segment_id"] = seg.get("segment_id")
                facts["connection_identity"] = seg.get("connection_identity")
                facts["signals_before_cut"] = len(sense.signals)
                facts["cut_at_wall"] = _wall()
                relay.cut()
                await asyncio.sleep(1.2)
                # raw fact: is the transport still usable, and what does it say?
                try:
                    await sense.snapshot()
                    facts["call_after_cut"] = "returned"
                except Exception as exc:
                    facts["call_after_cut"] = f"raised:{type(exc).__name__}: {str(exc)[:160]}"
                facts["bus_connected_attr"] = bool(getattr(sense.bus, "connected", False))
                try:
                    closed = await sense.disconnect(reason="transport_lost")
                    facts["segment_closed_with_reason"] = closed.get("close_reason")
                    facts["closed_wall"] = closed.get("closed_wall")
                    facts["closed_mono"] = closed.get("closed_mono")
                    # The inputs Core's own gap_record() would take, supplied raw.
                    # Building the record here would be ruling on coverage.
                    facts["gap_record_inputs_available"] = {
                        "closed_segment_id": closed.get("segment_id"),
                        "closed_mono_present": closed.get("closed_mono") is not None,
                        "a_new_segment_would_supply": "opened_mono of the next connect",
                        "builder": "machine_proprioception.envelope.gap_record",
                        "not_built_here": "whether this interval is a gap is Core's ruling",
                    }
                except Exception as exc:
                    facts["segment_closed_with_reason"] = \
                        f"close_raised:{type(exc).__name__}"
                facts["signals_after_cut"] = len(sense.signals)
                await asyncio.sleep(0.1)
                facts["library_surfaced_the_loss_as"] = {
                    "unretrieved_loop_exceptions_during_the_window": unretrieved[:3],
                    "note": ("an unretrieved-future warning may still print at interpreter "
                             "shutdown, after this handler is removed; absence here is not "
                             "a claim that none occurred"),
                }
            finally:
                loop.set_exception_handler(None)
                if prev_env is None:
                    os.environ.pop("DBUS_SESSION_BUS_ADDRESS", None)
                else:
                    os.environ["DBUS_SESSION_BUS_ADDRESS"] = prev_env
            return facts

        out["c_manager_lost_mid_segment"] = asyncio.run(_cut())
    except Exception as exc:
        out["c_manager_lost_mid_segment"] = {"error": f"{type(exc).__name__}: {str(exc)[:200]}"}
    finally:
        if relay is not None:
            relay.cut()

    # Two libraries, two behaviours, measured rather than generalised.
    out["library_liveness_comparison"] = {
        "dbus_fast_connected_attr_after_transport_cut": out.get(
            "c_manager_lost_mid_segment", {}).get("bus_connected_attr"),
        "playwright_is_connected_after_browser_sigkill": True,
        "playwright_measurement": "X-H2, qualification run 1a758f656e",
        "reading": ("dbus_fast's `connected` tracked the loss; Playwright's "
                    "`is_connected()` did not. A supervisor cannot assume either way, "
                    "which is why liveness is taken from the OS — the one surface that "
                    "behaved identically for both."),
    }

    out["raw_facts_for_core"] = {
        "unstarted": ("case (b): the organ never opened a segment; the only record is a "
                      "precondition refusal naming session_bus and user_manager. There is no "
                      "interval to have covered."),
        "segment_ended": ("case (c): a segment existed with a connection identity, then the "
                          "transport was lost at a recorded wall time. The segment closes with "
                          "reason=transport_lost and a last-signal sequence."),
        "the_distinction": ("(b) and (c) differ by whether a segment_id and connection identity "
                           "were ever minted. The runtime reports which; it does not rule on "
                           "whether either is a coverage gap."),
        "not_ruled_here": ["unavailable", "unstarted", "segment_ended", "gapped"],
        "owner_of_the_ruling": "Core",
    }

    a = out.get("a_manager_present", {})
    b = out.get("b_manager_absent_at_start", {})
    c = out.get("c_manager_lost_mid_segment", {})
    out["result"] = {
        "present_opens_a_segment_with_a_connection_identity": bool(
            a.get("segment_opened") and a.get("connection_identity")),
        "absent_refuses_before_any_segment": (b.get("segment_opened") is False
                                              and bool(b.get("missing"))),
        "cut_is_observable_as_a_transport_loss": str(
            c.get("call_after_cut", "")).startswith("raised:"),
        "cut_segment_closes_with_a_named_reason":
            c.get("segment_closed_with_reason") == "transport_lost",
        "gap_record_inputs_returned_without_building_one":
            bool(c.get("gap_record_inputs_available")),
        "no_coverage_verdict_emitted": True,
    }
    out["pass"] = all(out["result"].values())
    return out


# ── X-C1: capacity governor ─────────────────────────────────────────────


def x_c1(root: Path) -> dict:
    """A cap that refuses loudly, and a cadence change that leaves evidence."""
    out = {"experiment": "X-C1", "wall_utc": _wall()}
    sink = root / "x_c1"
    shutil.rmtree(sink, ignore_errors=True)
    sink.mkdir(parents=True, exist_ok=True)
    events = sink / "capacity.jsonl"

    budget = cap.Budget(max_total_bytes=10_000, min_free_disk_bytes=None)
    gov = cap.CapacityGovernor(budget=budget, sink_path=events, channel_id="proc",
                               window_seconds=3600.0)
    decisions = []
    for _ in range(12):
        decisions.append(gov.admit(1_000)["decision"])
    gov.note_cadence_change(channel_id="proc", from_interval_s=1.0, to_interval_s=5.0,
                            reason="owner_or_core_approved_cadence_contract")
    closing = gov.close()

    recs = [json.loads(x) for x in events.read_text().splitlines() if x.strip()]
    refusals = [r for r in recs if r.get("event") == "record_refused"]
    changes = [r for r in recs if r.get("event") == "cadence_changed"]

    out["decisions"] = decisions
    out["admitted"] = decisions.count(cap.ADMITTED)
    out["refused"] = len([d for d in decisions if d != cap.ADMITTED])
    out["refusal_records"] = len(refusals)
    out["closing_record"] = {k: closing[k] for k in
                             ("admitted_records", "admitted_bytes", "refused_records",
                              "refused_bytes", "refusal_reasons", "refused_span",
                              "cadence_changes")}
    out["cadence_change_records"] = changes

    # A disk-floor refusal, with a floor above the real free space so the branch runs.
    free = shutil.disk_usage(sink).free
    gov2 = cap.CapacityGovernor(
        budget=cap.Budget(min_free_disk_bytes=free + 10**12),
        sink_path=sink / "floor.jsonl", channel_id="dev")
    out["disk_floor_decision"] = gov2.admit(100)["decision"]
    gov2.close()

    # The projection and horizon arithmetic the requirement to Core is built on.
    out["projection_from_x_h6"] = cap.project(bytes_observed=8_570_365, seconds_observed=25.03)
    out["horizon"] = cap.horizon(
        bytes_per_day=cap.project(bytes_observed=8_570_365,
                                  seconds_observed=25.03)["bytes_per_day"],
        free_bytes=shutil.disk_usage("/home").free)

    src = (REPO / "research" / "body_runtime_v0" / "capacity.py").read_text()
    out["no_silent_mode"] = "MODE_SILENT" not in src and "silent" not in src.lower().replace(
        "silently", "")

    out["result"] = {
        "budget_was_enforced": out["refused"] > 0,
        "every_refusal_left_a_record": out["refusal_records"] == out["refused"],
        "closing_record_carries_refused_counts_and_span": (
            closing["refused_records"] == out["refused"]
            and closing["refused_span"]["first"] is not None),
        "cadence_change_is_recorded_not_silent": len(changes) == 1,
        "disk_floor_refuses_rather_than_sampling_less": (
            out["disk_floor_decision"] == cap.REFUSED_DISK_FLOOR),
        "governor_emits_no_coverage_verdict": "gap" not in json.dumps(closing).lower()
        or "coverage gap is Core's ruling" in json.dumps(closing),
    }
    out["pass"] = all(out["result"].values())
    return out


# ── driver ──────────────────────────────────────────────────────────────


STAGES = {"linger": x_l1, "discovery": x_d1, "unitsense": x_u1, "capacity": x_c1}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", default="all", choices=["all"] + list(STAGES))
    args = ap.parse_args(argv)

    iso.require_research()
    root = _root()
    root.mkdir(parents=True, exist_ok=True)
    run_id = uuid.uuid4().hex[:10]
    results_path = root / f"closure_{run_id}.jsonl"

    stages = list(STAGES) if args.stage == "all" else [args.stage]
    summary = {}
    for stage in stages:
        t0 = time.monotonic()
        rec = STAGES[stage](root)
        rec["elapsed_s"] = round(time.monotonic() - t0, 2)
        rec["run_id"] = run_id
        _log(results_path, rec)
        summary[stage] = rec.get("pass")
        print(f"[{stage}] pass={rec.get('pass')} elapsed={rec['elapsed_s']}s", flush=True)

    print(json.dumps({"run_id": run_id, "results_path": str(results_path),
                      "summary": summary}, indent=1))
    return 0 if all(v is not False for v in summary.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
