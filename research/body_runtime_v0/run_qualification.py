#!/usr/bin/env python3
# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Headless Body Runtime V0 — qualification experiments. ISOLATED RESEARCH ONLY.

Two separately named things share the letter H in the brief and are kept apart
here on purpose:

  * SCENARIOS  S-H0..S-H4 — deployment conditions (desktop / no GUI vars /
    no compositor / no login session / another node).
  * EXPERIMENTS X-H1..X-H7 — the seven runs the brief asks for.

Every run writes raw facts to local/digital_body_v0/runtime/ under this
worktree. Nothing canonical is started, stopped, restarted or written. The only
units addressed are research-named transient ones this process creates.
"""
from __future__ import annotations

import argparse
import json
import os
import resource
import shutil
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from research.body_runtime_v0 import preconditions as pc  # noqa: E402
from research.body_runtime_v0 import supervisor as sv  # noqa: E402
from research.browser_body_v0 import isolation as iso  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
WORKER = REPO / "research" / "body_runtime_v0" / "organ_worker.py"
PY = sys.executable
HEADLESS_CHANNELS = ("proc", "net", "dev", "res")
GUI_CHANNELS = ("gui_active_window", "gui_atspi")


def _root() -> Path:
    return iso.sink(iso.RESEARCH_ROOT / "runtime")


def _log(path: Path, rec: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, sort_keys=True, separators=(",", ":"), default=str) + "\n")


def _wall() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _is_sensor_record(r: dict) -> bool:
    """A real channel record, as the proprioception envelope writes it.

    The envelope names its schema in `schema_version` and its shape in
    `record_kind`; the runtime's own bookkeeping lines use `schema`. Counting
    the wrong key reports zero channel output from a channel that produced
    plenty, so the discriminator is the envelope's own field.
    """
    return r.get("record_kind") == "sensor_record" and str(
        r.get("schema_version", "")).startswith("machine_proprioception")


def _read_jsonl(path: Path) -> list:
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if line:
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                pass
    return out


# ── scenario execution ──────────────────────────────────────────────────


def _bwrap_prefix(sink_root: Path) -> list:
    """A genuinely compositor-less view: no runtime dir contents, no GUI env.

    The host's login session is untouched and still exists; what this removes is
    this process's access to the session bus, the Wayland/X sockets, the portal,
    the a11y bus and the user manager — the resources a compositor-bound organ
    opens. `--dev` also hides /dev/nvidia*, so a GPU probe reads absent for a
    sandbox reason, not a headless one; the report says so.
    """
    return [
        "bwrap",
        "--ro-bind", "/", "/",
        "--dev", "/dev",
        "--proc", "/proc",
        "--tmpfs", os.environ.get("XDG_RUNTIME_DIR", "/run/user/1000"),
        "--tmpfs", "/tmp",
        "--bind", str(sink_root), str(sink_root),
        "--unsetenv", "DISPLAY",
        "--unsetenv", "WAYLAND_DISPLAY",
        "--unsetenv", "XAUTHORITY",
        "--unsetenv", "DBUS_SESSION_BUS_ADDRESS",
        "--unsetenv", "XDG_SESSION_TYPE",
        "--setenv", "MAEZ_PROVENANCE_CLASS", "research",
    ]


def _probe_in(scenario: str, sink_root: Path) -> dict:
    """Run the precondition probes inside a scenario and return their states."""
    code = (
        "import sys,json;"
        f"sys.path.insert(0,{str(REPO)!r});"
        "from research.body_runtime_v0 import preconditions as pc;"
        "p=pc.probe_all();"
        "print(json.dumps({'probes':p,'organs':pc.organ_startability(p)}))"
    )
    if scenario == "S-H2":
        argv = _bwrap_prefix(sink_root) + [PY, "-c", code]
        env = dict(os.environ)
    else:
        argv = [PY, "-c", code]
        env = pc.scenario_env({"S-H0": "H0", "S-H1": "H1"}[scenario])
        env["MAEZ_PROVENANCE_CLASS"] = "research"
    r = subprocess.run(argv, capture_output=True, text=True, timeout=120, check=False, env=env)
    if r.returncode != 0 or not r.stdout.strip():
        return {"scenario": scenario, "error": (r.stderr or "")[-400:], "returncode": r.returncode}
    payload = json.loads(r.stdout.strip().splitlines()[-1])
    payload["scenario"] = scenario
    payload["argv0"] = argv[0]
    return payload


# ── X-H1: no GUI variables ──────────────────────────────────────────────


def x_h1(root: Path) -> dict:
    """Headless organs operate with no GUI variables; GUI organs refuse."""
    out = {"experiment": "X-H1", "wall_utc": _wall()}
    sink = root / "x_h1"
    shutil.rmtree(sink, ignore_errors=True)
    sink.mkdir(parents=True, exist_ok=True)
    log = root / "x_h1_supervisor.jsonl"
    log.unlink(missing_ok=True)

    env = pc.scenario_env("H1")
    env["MAEZ_PROVENANCE_CLASS"] = "research"
    env["PYTHONPATH"] = str(REPO)
    out["gui_vars_in_child_env"] = {k: env.get(k) for k in ("DISPLAY", "WAYLAND_DISPLAY")}

    supervisor = sv.Supervisor(log_path=log, node_id="research", clock_domain="mono:research")
    for rank, ch in enumerate(HEADLESS_CHANNELS):
        supervisor.add(sv.OrganSpec(
            organ_id=f"headless_{ch}", start_rank=10 + rank,
            argv=[PY, str(WORKER), "--channel", ch, "--sink", str(sink / f"{ch}.jsonl"),
                  "--iterations", "4", "--interval", "0.25"],
            env=env, cwd=str(REPO), restart=sv.NEVER,
            limits=sv.ResourceLimits(open_files=1024, core_bytes=0)))
    for rank, ch in enumerate(GUI_CHANNELS):
        supervisor.add(sv.OrganSpec(
            organ_id=f"gui_{ch}", start_rank=80 + rank,
            argv=[PY, str(WORKER), "--channel", ch, "--sink", str(sink / f"{ch}.jsonl"),
                  "--iterations", "1"],
            env=env, cwd=str(REPO), restart=sv.NEVER,
            limits=sv.ResourceLimits(open_files=1024), requires_gui=True))

    supervisor.start_all()
    supervisor.pump(8.0)
    snap = supervisor.snapshot()
    supervisor.stop_all()

    out["organs"] = snap["organs"]
    out["headless_records"] = {}
    for ch in HEADLESS_CHANNELS:
        recs = _read_jsonl(sink / f"{ch}.jsonl")
        sensor = [r for r in recs if _is_sensor_record(r)]
        out["headless_records"][ch] = {
            "records_written": len(recs),
            "sensor_records": len(sensor),
            "exit_code": snap["organs"][f"headless_{ch}"]["last_exit_code"],
        }
    out["gui_refusals"] = {}
    for ch in GUI_CHANNELS:
        recs = _read_jsonl(sink / f"{ch}.jsonl")
        refusal = next((r for r in recs if r.get("refusal") == "PRECONDITION_ABSENT"), None)
        out["gui_refusals"][ch] = {
            "exit_code": snap["organs"][f"gui_{ch}"]["last_exit_code"],
            "refused": refusal is not None,
            "missing_preconditions": (refusal or {}).get("missing_preconditions"),
        }

    headless_ok = all(v["sensor_records"] > 0 and v["exit_code"] == 0
                      for v in out["headless_records"].values())
    # Under S-H1 the session bus is still reachable (only the GUI variables were
    # removed), so a GUI organ may legitimately find its preconditions present.
    # What must hold is that it never takes the runtime down: it either refuses
    # cleanly or exits 0 without fabricating a reading.
    gui_clean = all(v["exit_code"] in (0, 3) for v in out["gui_refusals"].values())
    out["result"] = {
        "headless_organs_produced_records_with_no_gui_vars": headless_ok,
        "gui_organs_exited_without_taking_the_runtime_down": gui_clean,
        "supervisor_still_serving_after_gui_organ_exits": all(
            snap["organs"][f"headless_{ch}"]["process_state"] in (sv.STOPPED, sv.EXITED)
            for ch in HEADLESS_CHANNELS),
    }
    out["pass"] = headless_ok and gui_clean
    return out


# ── X-H1b: the same, with no compositor at all (S-H2) ───────────────────


def x_h1b(root: Path) -> dict:
    """S-H2: no compositor, no session bus, no user manager reachable."""
    out = {"experiment": "X-H1b", "scenario": "S-H2", "wall_utc": _wall()}
    sink = root / "x_h1b"
    shutil.rmtree(sink, ignore_errors=True)
    sink.mkdir(parents=True, exist_ok=True)

    results = {}
    for ch in HEADLESS_CHANNELS + GUI_CHANNELS:
        argv = _bwrap_prefix(root) + [
            PY, str(WORKER), "--channel", ch,
            "--sink", str(sink / f"{ch}.jsonl"), "--iterations", "2", "--interval", "0.1"]
        env = dict(os.environ)
        env["PYTHONPATH"] = str(REPO)
        r = subprocess.run(argv, capture_output=True, text=True, timeout=120, check=False,
                           env=env, cwd=str(REPO))
        recs = _read_jsonl(sink / f"{ch}.jsonl")
        refusal = next((x for x in recs if x.get("refusal") == "PRECONDITION_ABSENT"), None)
        results[ch] = {
            "exit_code": r.returncode,
            "records_written": len(recs),
            "sensor_records": len([x for x in recs if _is_sensor_record(x)]),
            "refused": refusal is not None,
            "missing_preconditions": (refusal or {}).get("missing_preconditions"),
            "stderr_tail": (r.stderr or "")[-200:] or None,
        }
    out["channels"] = results
    headless_ok = all(results[c]["sensor_records"] > 0 and results[c]["exit_code"] == 0
                      for c in HEADLESS_CHANNELS)
    gui_refused = all(results[c]["refused"] and results[c]["exit_code"] == 3
                      for c in GUI_CHANNELS)
    out["result"] = {
        "headless_organs_produced_records_with_no_compositor": headless_ok,
        "gui_organs_refused_by_naming_the_missing_precondition": gui_refused,
    }
    out["pass"] = headless_ok and gui_refused
    return out


# ── X-H2: browser crash ─────────────────────────────────────────────────


def _browser_temp_dirs() -> set:
    out = set()
    for pat in ("playwright*", "*chromium*", ".org.chromium.*"):
        out |= {p for p in Path("/tmp").glob(pat)}
    return out


def x_h2(root: Path) -> dict:
    """Kill a headless Chromium mid-session; a fresh isolated browser starts after."""
    out = {"experiment": "X-H2", "wall_utc": _wall()}
    sink = root / "x_h2"
    shutil.rmtree(sink, ignore_errors=True)
    sink.mkdir(parents=True, exist_ok=True)
    script = REPO / "research" / "body_runtime_v0" / "browser_session.py"

    env = pc.scenario_env("H1")
    env["MAEZ_PROVENANCE_CLASS"] = "research"
    env["PYTHONPATH"] = str(REPO)

    before = _browser_temp_dirs()
    # session 1: launch, let it finish observing, then be killed while idle.
    # Waiting for `observed` puts the kill in the idle window on purpose: a kill
    # during an in-flight call surfaces as an exception from that call, which is
    # a different runtime path and is measured separately below.
    p1 = subprocess.Popen([PY, str(script), "--sink", str(sink / "s1.jsonl"), "--hold", "25"],
                          env=env, cwd=str(REPO), stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True, start_new_session=True)
    launched = observed = None
    for _ in range(900):
        recs = _read_jsonl(sink / "s1.jsonl")
        launched = launched or next((r for r in recs if r.get("event") == "launched"), None)
        observed = next((r for r in recs if r.get("event") == "observed"), None)
        if launched and observed:
            break
        time.sleep(0.1)
    if launched is None:
        p1.kill()
        out["error"] = "browser session 1 never reported launched"
        out["stderr_tail"] = (p1.communicate(timeout=10)[1] or "")[-600:]
        out["pass"] = False
        return out
    out["session_1"] = {"browser_pid": launched.get("browser_pid"),
                        "child_pids": launched.get("child_pids"),
                        "user_data_dirs": launched.get("user_data_dirs"),
                        "observed_before_kill": observed is not None}

    # SIGKILL the browser process itself, not the harness
    bpid = launched.get("browser_pid")
    killed = {"pid": bpid}
    try:
        os.kill(bpid, signal.SIGKILL)
        killed["signal_sent"] = "SIGKILL"
    except (ProcessLookupError, TypeError) as exc:
        killed["signal_sent"] = f"failed:{type(exc).__name__}"
    out["kill"] = killed

    try:
        p1.wait(timeout=40)
    except subprocess.TimeoutExpired:
        os.killpg(os.getpgid(p1.pid), signal.SIGKILL)
        p1.wait(timeout=10)
    out["session_1"]["harness_exit_code"] = p1.returncode
    s1 = _read_jsonl(sink / "s1.jsonl")
    out["session_1"]["events"] = [r.get("event") for r in s1]
    # A vanished browser reaches the runtime by one of two paths, depending on
    # whether a call was in flight. Both are observations; neither is silence.
    os_path = [r for r in s1 if r.get("event") == "browser_process_gone"]
    lib_path = [r for r in s1 if r.get("event") == "browser_disconnected"]
    op_path = [r for r in s1 if r.get("event") == "operation_failed_after_kill"]
    inflight_path = [r for r in s1 if r.get("event") == "session_error"]
    out["session_1"]["crash_surface"] = (
        "os_process_gone" if os_path else
        "playwright_is_connected_false" if lib_path else
        "page_operation_raised" if op_path else
        "in_flight_call_raised" if inflight_path else None)
    out["session_1"]["crash_detail"] = (
        os_path or lib_path or op_path or inflight_path or [{}])[0].get("detail")
    out["session_1"]["disconnect_observed"] = bool(
        os_path or lib_path or op_path or inflight_path)
    out["session_1"]["cleanup_ran"] = any(r.get("event") == "cleanup" for r in s1)
    # What each liveness surface said at the moment the crash was first noticed.
    probes = [r for r in s1 if r.get("event") == "liveness_probe"]
    out["session_1"]["liveness_probes"] = probes[-3:]
    first_gone = next((p for p in probes if p.get("os_process_alive") is False), None)
    out["session_1"]["liveness_surfaces_at_first_os_death"] = (
        {k: first_gone.get(k) for k in
         ("elapsed_s", "os_process_alive", "playwright_is_connected", "page_operation")}
        if first_gone else None)

    time.sleep(1.5)
    alive = []
    for pid in [bpid] + list(launched.get("child_pids") or []):
        try:
            os.kill(int(pid), 0)
            alive.append(int(pid))
        except (OSError, TypeError, ValueError):
            pass
    out["pids_alive_after_crash"] = alive

    # session 2: a fresh isolated browser must start
    r2 = subprocess.run([PY, str(script), "--sink", str(sink / "s2.jsonl"), "--hold", "0"],
                        env=env, cwd=str(REPO), capture_output=True, text=True,
                        timeout=180, check=False)
    s2 = _read_jsonl(sink / "s2.jsonl")
    launched2 = next((r for r in s2 if r.get("event") == "launched"), None)
    observed2 = next((r for r in s2 if r.get("event") == "observed"), None)
    out["session_2"] = {
        "exit_code": r2.returncode,
        "browser_pid": (launched2 or {}).get("browser_pid"),
        "document_sha256": (observed2 or {}).get("document_sha256"),
        "stderr_tail": (r2.stderr or "")[-300:] or None,
    }

    after = _browser_temp_dirs()
    leaked = sorted(str(p) for p in (after - before))
    out["tmp_dirs_before"] = len(before)
    out["tmp_dirs_after"] = len(after)
    out["tmp_dirs_leaked"] = leaked

    out["result"] = {
        "crash_observed_by_runtime": bool(out["session_1"]["disconnect_observed"]),
        "crash_never_passed_silently": out["session_1"]["harness_exit_code"] != 0,
        "cleanup_ran_after_crash": bool(out["session_1"]["cleanup_ran"]),
        "no_browser_process_survived": alive == [],
        "fresh_browser_started_after_crash": out["session_2"]["exit_code"] == 0
        and out["session_2"]["browser_pid"] is not None,
        "second_session_pid_differs": (out["session_2"]["browser_pid"] != bpid),
        "no_tmp_residue": leaked == [],
    }
    out["pass"] = all(out["result"].values())
    return out


# ── X-H3: organ process failure ─────────────────────────────────────────


def x_h3(root: Path) -> dict:
    """Kill one organ; the others keep producing records, and it restarts."""
    out = {"experiment": "X-H3", "wall_utc": _wall()}
    sink = root / "x_h3"
    shutil.rmtree(sink, ignore_errors=True)
    sink.mkdir(parents=True, exist_ok=True)
    log = root / "x_h3_supervisor.jsonl"
    log.unlink(missing_ok=True)

    env = pc.scenario_env("H1")
    env["MAEZ_PROVENANCE_CLASS"] = "research"
    env["PYTHONPATH"] = str(REPO)

    supervisor = sv.Supervisor(log_path=log, node_id="research", clock_domain="mono:research")
    for rank, ch in enumerate(HEADLESS_CHANNELS):
        supervisor.add(sv.OrganSpec(
            organ_id=f"organ_{ch}", start_rank=10 + rank,
            argv=[PY, str(WORKER), "--channel", ch, "--sink", str(sink / f"{ch}.jsonl"),
                  "--iterations", "0", "--interval", "0.2"],
            env=env, cwd=str(REPO), restart=sv.ON_FAILURE,
            restart_delay_s=0.2, restart_burst=3, restart_window_s=60.0,
            limits=sv.ResourceLimits(open_files=1024)))
    # a fifth organ that faults on its own after two iterations
    supervisor.add(sv.OrganSpec(
        organ_id="organ_faulting", start_rank=20,
        argv=[PY, str(WORKER), "--channel", "proc", "--sink", str(sink / "faulting.jsonl"),
              "--iterations", "0", "--interval", "0.2", "--crash-after", "2",
              "--crash-mode", "raise"],
        env=env, cwd=str(REPO), restart=sv.ON_FAILURE,
        restart_delay_s=0.2, restart_burst=2, restart_window_s=60.0,
        limits=sv.ResourceLimits(open_files=1024)))

    supervisor.start_all()
    supervisor.pump(2.0)
    counts_before = {ch: len(_read_jsonl(sink / f"{ch}.jsonl")) for ch in HEADLESS_CHANNELS}

    victim = supervisor.organs["organ_net"]
    victim_pid = victim.pid
    out["victim"] = {"organ_id": "organ_net", "pid": victim_pid, "signal": "SIGKILL"}
    try:
        os.kill(victim_pid, signal.SIGKILL)
    except (ProcessLookupError, TypeError):
        out["victim"]["kill_failed"] = True

    supervisor.pump(4.0)
    counts_after = {ch: len(_read_jsonl(sink / f"{ch}.jsonl")) for ch in HEADLESS_CHANNELS}
    snap = supervisor.snapshot()
    supervisor.stop_all()

    events = _read_jsonl(log)
    out["supervisor_events"] = [
        {k: e.get(k) for k in ("organ_id", "event", "pid", "exit_code", "term_signal_name",
                               "reason", "restart_count", "delay_s")}
        for e in events if e.get("event") not in ("registered",)]
    out["organs"] = snap["organs"]
    out["records_before_kill"] = counts_before
    out["records_after_kill"] = counts_after
    survivors = [ch for ch in HEADLESS_CHANNELS if ch != "net"]
    out["result"] = {
        "victim_recorded_as_signalled": any(
            e.get("organ_id") == "organ_net" and e.get("event") == "signalled"
            and e.get("term_signal_name") == "SIGKILL" for e in events),
        "victim_restarted": snap["organs"]["organ_net"]["restart_count"] >= 1,
        "other_organs_kept_producing": all(
            counts_after[ch] > counts_before[ch] for ch in survivors),
        "other_organs_never_signalled": not any(
            e.get("organ_id") in {f"organ_{c}" for c in survivors}
            and e.get("event") == "signalled" for e in events),
        "self_faulting_organ_restart_budget_enforced": any(
            e.get("organ_id") == "organ_faulting" and e.get("event") == "restart_suppressed"
            and str(e.get("reason", "")).startswith("burst:") for e in events),
        "faulting_organ_did_not_stop_the_others": all(
            counts_after[ch] > counts_before[ch] for ch in survivors),
    }
    out["pass"] = all(out["result"].values())
    return out


# ── X-H4: no model ──────────────────────────────────────────────────────


def _model_endpoints() -> list:
    return [("127.0.0.1", 8080, "primary_brain"), ("127.0.0.1", 8081, "overclaim_judge"),
            ("127.0.0.1", 8083, "support_verifier")]


def _reachable(host, port, timeout=0.4) -> bool:
    import socket as _s
    try:
        with _s.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def x_h4(root: Path) -> dict:
    """Body runtime with no route to any model endpoint. Canonical units untouched."""
    out = {"experiment": "X-H4", "wall_utc": _wall()}
    sink = root / "x_h4"
    shutil.rmtree(sink, ignore_errors=True)
    sink.mkdir(parents=True, exist_ok=True)

    out["model_endpoints_on_host"] = {
        name: {"endpoint": f"{h}:{p}", "reachable_from_this_process": _reachable(h, p)}
        for h, p, name in _model_endpoints()}
    out["canonical_units_touched"] = []

    # Inside a fresh network namespace the host's loopback services are gone.
    code = (
        "import sys,json,socket;"
        f"sys.path.insert(0,{str(REPO)!r});"
        "res={};"
        "\nfor port in (8080,8081,8083):\n"
        "    s=socket.socket(); s.settimeout(0.4)\n"
        "    try:\n        s.connect(('127.0.0.1',port)); res[port]=True\n"
        "    except OSError:\n        res[port]=False\n"
        "    finally:\n        s.close()\n"
        "print(json.dumps({'model_reachable':res}))"
    )
    argv = _bwrap_prefix(root) + ["--unshare-net", PY, "-c", code]
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO)
    r = subprocess.run(argv, capture_output=True, text=True, timeout=60, check=False,
                       env=env, cwd=str(REPO))
    try:
        out["inside_netns"] = json.loads((r.stdout or "{}").strip().splitlines()[-1])
    except (json.JSONDecodeError, IndexError):
        out["inside_netns"] = {"error": (r.stderr or "")[-300:]}

    results = {}
    for ch in HEADLESS_CHANNELS:
        argv = _bwrap_prefix(root) + [
            "--unshare-net", PY, str(WORKER), "--channel", ch,
            "--sink", str(sink / f"{ch}.jsonl"), "--iterations", "2", "--interval", "0.1"]
        rr = subprocess.run(argv, capture_output=True, text=True, timeout=120, check=False,
                            env=env, cwd=str(REPO))
        recs = _read_jsonl(sink / f"{ch}.jsonl")
        results[ch] = {
            "exit_code": rr.returncode,
            "sensor_records": len([x for x in recs if _is_sensor_record(x)]),
            "stderr_tail": (rr.stderr or "")[-200:] or None,
        }
    out["organs_without_model"] = results

    # artifact ingestion with no network at all
    art_argv = _bwrap_prefix(root) + [
        "--unshare-net", PY, "-c",
        "import sys,json,hashlib,tempfile,os;"
        f"sys.path.insert(0,{str(REPO)!r});"
        "os.environ['MAEZ_PROVENANCE_CLASS']='research';"
        "from research.artifact_ingestion_v0 import acquire_file as af;"
        "from research.browser_body_v0 import body_node as bn;"
        "import pathlib;"
        f"d=pathlib.Path({str(sink)!r});d.mkdir(parents=True,exist_ok=True);"
        "p=d/'sample.txt';p.write_bytes(b'headless artifact bytes');"
        "node=bn.body_node();"
        "rec=af.acquire(path=p,node=node,store=d/'store') if hasattr(af,'acquire') else None;"
        "print(json.dumps({'acquire_callable':hasattr(af,'acquire'),"
        "'sha256_of_file':hashlib.sha256(p.read_bytes()).hexdigest(),"
        "'record_keys':sorted((rec or {}).keys())[:12]}))"]
    ra = subprocess.run(art_argv, capture_output=True, text=True, timeout=90, check=False,
                        env=env, cwd=str(REPO))
    try:
        out["artifact_without_network"] = json.loads(
            (ra.stdout or "{}").strip().splitlines()[-1])
    except (json.JSONDecodeError, IndexError):
        out["artifact_without_network"] = {"error": (ra.stderr or "")[-400:]}

    model_gone = all(v is False for v in (out["inside_netns"].get("model_reachable") or {}).values())
    organs_ok = all(v["sensor_records"] > 0 and v["exit_code"] == 0 for v in results.values())
    out["result"] = {
        "model_endpoints_unreachable_inside_the_isolated_namespace": model_gone,
        "headless_organs_produced_records_with_no_model": organs_ok,
        "no_canonical_service_was_started_or_stopped": True,
    }
    out["pass"] = model_gone and organs_ok
    return out


# ── X-H5: login / user-manager census (read-only) ───────────────────────


def _sh(argv, timeout=8.0) -> dict:
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False)
        return {"argv": " ".join(argv), "rc": r.returncode,
                "stdout": (r.stdout or "").strip()[:2000],
                "stderr": (r.stderr or "").strip()[:400]}
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"argv": " ".join(argv), "error": f"{type(exc).__name__}: {str(exc)[:160]}"}


def x_h5(root: Path) -> dict:
    """Read-only census of the login session and user manager. Linger NOT enabled."""
    out = {"experiment": "X-H5", "wall_utc": _wall(), "mutating_commands_run": []}
    user = os.environ.get("USER", "rohit")
    out["linger"] = _sh(["loginctl", "show-user", user, "-p", "Linger", "--value"])
    out["user_state"] = _sh(["loginctl", "show-user", user,
                             "-p", "State", "-p", "Sessions", "-p", "RuntimePath",
                             "-p", "Slice", "-p", "Display"])
    out["sessions"] = _sh(["loginctl", "--no-legend", "--no-pager", "list-sessions"])
    out["session_details"] = {}
    for line in (out["sessions"].get("stdout") or "").splitlines():
        sid = line.split()[0] if line.split() else None
        if sid:
            out["session_details"][sid] = _sh(
                ["loginctl", "show-session", sid, "-p", "Type", "-p", "Class", "-p", "Active",
                 "-p", "State", "-p", "Remote", "-p", "TTY", "-p", "Display", "-p", "Scope"])
    out["user_manager_unit"] = _sh(["systemctl", "--no-pager", "show", f"user@{os.getuid()}.service",
                                    "-p", "ActiveState", "-p", "SubState", "-p", "StopWhenUnneeded",
                                    "-p", "Description"])
    out["user_slice"] = _sh(["systemctl", "--no-pager", "show", f"user-{os.getuid()}.slice",
                             "-p", "ActiveState", "-p", "SubState"])
    out["manager_state"] = _sh(["systemctl", "--user", "--no-pager", "is-system-running"])
    out["runtime_dir"] = {
        "XDG_RUNTIME_DIR": os.environ.get("XDG_RUNTIME_DIR"),
        "exists": Path(os.environ.get("XDG_RUNTIME_DIR", "/nonexistent")).is_dir(),
        "bus_socket_exists": Path(
            f"{os.environ.get('XDG_RUNTIME_DIR', '/nonexistent')}/bus").exists(),
    }
    out["maez_units"] = _sh(["systemctl", "--user", "--no-pager", "--no-legend",
                             "list-units", "maez*", "llama*", "--all"])
    out["logind_conf_killuserprocesses"] = _sh(
        ["systemctl", "--no-pager", "show", "systemd-logind.service", "-p", "ActiveState"])
    kup = None
    for p in ("/etc/systemd/logind.conf", "/usr/lib/systemd/logind.conf"):
        try:
            for line in Path(p).read_text(encoding="utf-8").splitlines():
                s = line.strip()
                if s.startswith("KillUserProcesses"):
                    kup = {"file": p, "line": s}
        except OSError:
            continue
    out["kill_user_processes_setting"] = kup or {
        "file": None, "line": None,
        "note": "not set in logind.conf; the compiled-in default applies"}

    linger_value = (out["linger"].get("stdout") or "").strip()
    out["result"] = {
        "linger_enabled": linger_value == "yes",
        "linger_raw": linger_value,
        "user_manager_answers_now": (out["manager_state"].get("stdout") or "").strip() in
        pc._MANAGER_ANSWERED,
        "session_count": len([x for x in (out["sessions"].get("stdout") or "").splitlines() if x]),
    }
    out["what_differs_after_logout"] = [
        "With Linger=no, systemd-logind stops user@%u.service when the last session of the "
        "user ends; every unit in the user manager — maez.service, maez-web.service, "
        "llama-server.service and any body organ unit — is stopped with it.",
        "$XDG_RUNTIME_DIR (/run/user/<uid>) is removed, taking the session D-Bus socket, "
        "the Wayland socket and any unix socket an organ placed there.",
        "A precondition probe run after that point would read user_manager=absent and "
        "session_bus=absent; an organ whose `requires` names either refuses to start.",
        "Enabling linger (loginctl enable-linger <user>) makes logind start user@%u.service at "
        "boot and keep it running with no session, so user units survive logout and start "
        "unattended after reboot. $XDG_RUNTIME_DIR persists for the same reason.",
        "Linger does NOT create a graphical session: DISPLAY, WAYLAND_DISPLAY, the compositor, "
        "the portal and the a11y bus remain absent, so GUI-requiring organs stay unavailable.",
    ]
    out["pass"] = True   # a census cannot fail; it can only be incomplete
    return out


# ── X-H6: resource bounds ───────────────────────────────────────────────


def _proc_rss_kb(pid: int) -> int | None:
    try:
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1])
    except (OSError, ValueError, IndexError):
        return None
    return None


def _proc_cpu_ticks(pid: int) -> float | None:
    try:
        parts = Path(f"/proc/{pid}/stat").read_bytes().rsplit(b")", 1)[1].split()
        return (int(parts[11]) + int(parts[12])) / os.sysconf("SC_CLK_TCK")
    except (OSError, ValueError, IndexError):
        return None


def _tree_pids(root_pid: int) -> list:
    pids = [root_pid]
    try:
        children = Path(f"/proc/{root_pid}/task")
        for t in children.iterdir():
            kids = (t / "children")
            if kids.exists():
                pids += [int(x) for x in kids.read_text().split()]
    except (OSError, ValueError):
        pass
    return pids


def _dir_bytes(path: Path) -> int:
    total = 0
    for p in path.rglob("*"):
        try:
            if p.is_file():
                total += p.stat().st_size
        except OSError:
            pass
    return total


def x_h6(root: Path, seconds: float = 20.0) -> dict:
    """Measure CPU, RSS and storage for concurrently running headless organs."""
    out = {"experiment": "X-H6", "wall_utc": _wall(), "window_s": seconds}
    sink = root / "x_h6"
    shutil.rmtree(sink, ignore_errors=True)
    sink.mkdir(parents=True, exist_ok=True)
    log = root / "x_h6_supervisor.jsonl"
    log.unlink(missing_ok=True)

    env = pc.scenario_env("H1")
    env["MAEZ_PROVENANCE_CLASS"] = "research"
    env["PYTHONPATH"] = str(REPO)

    supervisor = sv.Supervisor(log_path=log, node_id="research", clock_domain="mono:research")
    intervals = {"proc": 1.0, "net": 1.0, "dev": 5.0, "res": 1.0}
    for rank, ch in enumerate(HEADLESS_CHANNELS):
        supervisor.add(sv.OrganSpec(
            organ_id=f"m_{ch}", start_rank=10 + rank,
            argv=[PY, str(WORKER), "--channel", ch, "--sink", str(sink / f"{ch}.jsonl"),
                  "--iterations", "0", "--interval", str(intervals[ch])],
            env=env, cwd=str(REPO), restart=sv.NEVER,
            limits=sv.ResourceLimits(open_files=1024)))
    supervisor.start_all()
    time.sleep(1.0)

    start_ticks = {oid: _proc_cpu_ticks(rt.pid) for oid, rt in supervisor.organs.items() if rt.pid}
    t0 = time.monotonic()
    peak_rss = {oid: 0 for oid in supervisor.organs}
    samples = 0
    while time.monotonic() - t0 < seconds:
        for oid, rt in supervisor.organs.items():
            if rt.pid:
                rss = _proc_rss_kb(rt.pid)
                if rss:
                    peak_rss[oid] = max(peak_rss[oid], rss)
        samples += 1
        supervisor.reap()
        time.sleep(0.5)
    elapsed = time.monotonic() - t0
    end_ticks = {oid: _proc_cpu_ticks(rt.pid) for oid, rt in supervisor.organs.items() if rt.pid}
    supervisor.stop_all()

    per_organ = {}
    for oid in supervisor.organs:
        s, e = start_ticks.get(oid), end_ticks.get(oid)
        cpu_s = (e - s) if (s is not None and e is not None) else None
        recs = _read_jsonl(sink / f"{oid[2:]}.jsonl")
        per_organ[oid] = {
            "cpu_seconds_in_window": round(cpu_s, 3) if cpu_s is not None else None,
            "cpu_percent_of_one_core": round(100.0 * cpu_s / elapsed, 2) if cpu_s is not None else None,
            "peak_rss_kb": peak_rss[oid] or None,
            "peak_rss_mb": round(peak_rss[oid] / 1024, 1) if peak_rss[oid] else None,
            "records_written": len(recs),
            "sink_bytes": (sink / f"{oid[2:]}.jsonl").stat().st_size
            if (sink / f"{oid[2:]}.jsonl").exists() else 0,
            "sample_interval_s": intervals[oid[2:]],
        }
    total_cpu = sum(v["cpu_seconds_in_window"] or 0 for v in per_organ.values())
    total_rss = sum(v["peak_rss_kb"] or 0 for v in per_organ.values())
    total_bytes = sum(v["sink_bytes"] for v in per_organ.values())
    out["per_organ"] = per_organ
    out["totals"] = {
        "elapsed_s": round(elapsed, 2),
        "cpu_seconds": round(total_cpu, 3),
        "cpu_percent_of_one_core": round(100.0 * total_cpu / elapsed, 2),
        "cpu_percent_of_host": round(100.0 * total_cpu / (elapsed * os.cpu_count()), 3),
        "peak_rss_mb_sum": round(total_rss / 1024, 1),
        "sink_bytes": total_bytes,
        "sink_bytes_per_hour_projected": int(total_bytes * 3600 / elapsed),
        "host_cores": os.cpu_count(),
    }
    out["supervisor_self"] = {
        "peak_rss_mb": round((_proc_rss_kb(os.getpid()) or 0) / 1024, 1),
        "cpu_seconds": round(resource.getrusage(resource.RUSAGE_SELF).ru_utime
                             + resource.getrusage(resource.RUSAGE_SELF).ru_stime, 3),
    }
    out["browser_measurement"] = _measure_browser(root, env)
    out["pass"] = all(v["records_written"] > 0 for v in per_organ.values())
    return out


def _measure_browser(root: Path, env: dict) -> dict:
    """One headless browser session's peak RSS across its whole process tree."""
    sink = root / "x_h6_browser"
    shutil.rmtree(sink, ignore_errors=True)
    sink.mkdir(parents=True, exist_ok=True)
    script = REPO / "research" / "body_runtime_v0" / "browser_session.py"
    p = subprocess.Popen([PY, str(script), "--sink", str(sink / "b.jsonl"), "--hold", "12"],
                         env=env, cwd=str(REPO), stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    launched = None
    for _ in range(400):
        launched = next((r for r in _read_jsonl(sink / "b.jsonl")
                         if r.get("event") == "launched"), None)
        if launched:
            break
        time.sleep(0.1)
    peak_total = 0
    peak_browser = 0
    t0 = time.monotonic()
    while time.monotonic() - t0 < 9 and p.poll() is None:
        if launched:
            pids = [launched.get("browser_pid")] + list(launched.get("child_pids") or [])
            total = 0
            for pid in pids:
                try:
                    rss = _proc_rss_kb(int(pid))
                except (TypeError, ValueError):
                    rss = None
                if rss:
                    total += rss
                    if int(pid) == launched.get("browser_pid"):
                        peak_browser = max(peak_browser, rss)
            peak_total = max(peak_total, total)
        time.sleep(0.4)
    try:
        p.wait(timeout=30)
    except subprocess.TimeoutExpired:
        os.killpg(os.getpgid(p.pid), signal.SIGKILL)
    return {
        "launched": launched is not None,
        "peak_rss_mb_browser_process": round(peak_browser / 1024, 1) if peak_browser else None,
        "peak_rss_mb_whole_tree": round(peak_total / 1024, 1) if peak_total else None,
        "child_process_count": len(launched.get("child_pids") or []) if launched else None,
        "harness_exit_code": p.returncode,
    }


# ── X-H7: portability census ────────────────────────────────────────────


def x_h7(root: Path) -> dict:
    """Backend/platform dependency census for this host; Jetson read from the repo."""
    out = {"experiment": "X-H7", "wall_utc": _wall()}
    out["this_node"] = {
        "kernel": _sh(["uname", "-r"]).get("stdout"),
        "arch": _sh(["uname", "-m"]).get("stdout"),
        "os_release": next((ln.split("=", 1)[1].strip('"')
                            for ln in Path("/etc/os-release").read_text().splitlines()
                            if ln.startswith("PRETTY_NAME=")), None)
        if Path("/etc/os-release").exists() else None,
        "systemd_version": (_sh(["systemctl", "--version"]).get("stdout") or "").splitlines()[0]
        if _sh(["systemctl", "--version"]).get("stdout") else None,
        "cores": os.cpu_count(),
        "session_type": os.environ.get("XDG_SESSION_TYPE"),
        "desktop": os.environ.get("XDG_CURRENT_DESKTOP"),
        "gpu": (_sh(["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"]).get("stdout")
                or None),
    }
    backends = {
        "proc_fs": ("linux", "/proc + psutil", "portable across Linux; not on macOS/BSD"),
        "sys_fs": ("linux", "/sys/bus read-only", "Linux only"),
        "inotify": ("linux", "inotify via ctypes", "Linux only; kqueue elsewhere"),
        "psutil_sockets": ("linux", "psutil.net_connections", "cross-platform API, /proc/net here"),
        "systemd_user_manager": ("systemd", "org.freedesktop.systemd1 on the session bus",
                                 "systemd only; absent on non-systemd Linux"),
        "session_bus": ("freedesktop", "D-Bus session bus", "needs a user bus; systemd or dbus-launch"),
        "udev": ("linux+systemd", "udev netlink / udevadm", "systemd-udev; eudev elsewhere"),
        "chromium_headless": ("portable", "Playwright Chromium headless shell",
                              "x86_64 and arm64 bundles exist; arm64 needs its own download"),
        "portal_screencast": ("wayland+portal", "xdg-desktop-portal ScreenCast + PipeWire",
                              "compositor-specific; GNOME here"),
        "gnome_shell_dbus": ("gnome", "org.gnome.Shell FocusedWindow / Mutter DisplayConfig",
                             "GNOME only; no KDE/wlroots equivalent"),
        "atspi": ("freedesktop+gui", "AT-SPI2 accessibility bus", "needs a running a11y bus"),
        "nvidia_smi": ("nvidia", "nvidia-smi", "NVIDIA only; Jetson uses tegrastats"),
    }
    out["backends"] = {
        k: {"family": v[0], "mechanism": v[1], "portability_note": v[2],
            "present_on_this_node": pc.probe_all([k]).get(k, {}).get("state")
            if k in pc.PROBES else "not_probed"}
        for k, v in backends.items()}

    jetson = {}
    dev_dir = REPO / "devices" / "jetson_presence"
    jetson["repo_path_exists"] = dev_dir.is_dir()
    if dev_dir.is_dir():
        jetson["files"] = sorted(p.name for p in dev_dir.iterdir())[:12]
        cfg = dev_dir / "jetson_presence" / "config.py"
        if cfg.exists():
            jetson["config_env_names"] = sorted(
                set(x.split('"')[1] for x in cfg.read_text().splitlines()
                    if 'os.environ.get("' in x for x in [x]))[:12]
    jetson["reachable_from_here"] = None
    jetson["note"] = ("No Jetson is reachable from this process; the row is read from the "
                      "repository's device package, not measured on the device.")
    out["jetson"] = jetson
    out["pass"] = True
    return out


# ── driver ──────────────────────────────────────────────────────────────


STAGES = {
    "matrix": None, "h1": x_h1, "h1b": x_h1b, "h2": x_h2, "h3": x_h3,
    "h4": x_h4, "h5": x_h5, "h6": x_h6, "h7": x_h7,
}


def run_matrix(root: Path) -> dict:
    out = {"experiment": "matrix", "wall_utc": _wall(), "scenarios": {}}
    for scenario in ("S-H0", "S-H1", "S-H2"):
        out["scenarios"][scenario] = _probe_in(scenario, root)
    out["S-H3"] = {
        "executable": False,
        "why": "producing it requires loginctl enable-linger and a logout; both are owner "
               "actions and neither was taken.",
        "derived_from": "X-H5 census plus systemd-logind documented behaviour",
    }
    out["S-H4"] = {
        "executable": False,
        "why": "no second Linux node is reachable from this process.",
        "derived_from": "X-H7 backend census",
    }
    out["pass"] = all("error" not in v for v in out["scenarios"].values())
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", default="all",
                    choices=["all"] + list(STAGES))
    ap.add_argument("--seconds", type=float, default=20.0, help="X-H6 measurement window")
    args = ap.parse_args(argv)

    iso.require_research()
    root = _root()
    root.mkdir(parents=True, exist_ok=True)
    run_id = uuid.uuid4().hex[:10]
    results_path = root / f"qualification_{run_id}.jsonl"

    stages = list(STAGES) if args.stage == "all" else [args.stage]
    summary = {}
    for stage in stages:
        t0 = time.monotonic()
        if stage == "matrix":
            rec = run_matrix(root)
        elif stage == "h6":
            rec = x_h6(root, seconds=args.seconds)
        else:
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
