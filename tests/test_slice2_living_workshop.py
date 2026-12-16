"""Slice 2. Only disposable workspaces, local bwrap children and isolated model state."""

import concurrent.futures
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from unittest import mock

import pytest

from core.self_dev import workshop_runtime as wr
from tests.workshop_pool_cleanup import track_test_pool


@pytest.fixture(autouse=True)
def isolated_paths(tmp_path, monkeypatch):
    monkeypatch.setenv("MAEZ_DATA", str(tmp_path))
    monkeypatch.setenv("MAEZ_TRANSITION_LEARNER_ENABLED", "0")
    monkeypatch.setenv("MAEZ_PLASTIC_BODY_ENABLED", "0")


@pytest.fixture
def ws(tmp_path, monkeypatch, request):
    root = tmp_path / "workshop"
    track_test_pool(request.addfinalizer, root)
    root.mkdir()
    monkeypatch.setattr(wr, "DEFAULT_WORKSHOP_DIR", root)
    monkeypatch.setattr(wr, "DEFAULT_WAKES_DB", tmp_path / "wakes.db")
    return root


@pytest.fixture
def garden(ws, monkeypatch):
    from core.self_dev import living_workshop as lw

    supervisor = lw.LivingWorkshop()
    monkeypatch.setattr(lw, "SUPERVISOR", supervisor)
    try:
        yield supervisor
    finally:
        supervisor.shutdown()


def wait_for(check):
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        result = check()
        if result:
            return result
        time.sleep(0.02)
    pytest.fail("sandbox did not report expected transition")


def run(garden, ws, src):
    return garden.dispatch(ws, "start", argv=["python3", "-u", "-c", src])["process_id"]


def tail(garden, ws, pid):
    return garden.dispatch(ws, "tail", process_id=pid)


def finished(garden, ws, pid):
    wait_for(
        lambda: (
            tail(garden, ws, pid)["status"] in {"exited", "crashed", "stopped", "quota_exceeded"}
        )
    )
    return tail(garden, ws, pid)


def test_discovery_and_authority_only_one_new_action():
    from core.actions.action_engine import ACTION_TIERS, ActionEngine
    from core.cognition import capability_discovery as discovery, capability_manifest as cm
    from core.governance.operator_user_boundary import _NON_GUARDED_DIRECT_ACTIONS

    engine = object.__new__(ActionEngine)
    name = "workshop_process"
    assert ACTION_TIERS.get(name) == 0
    assert name in _NON_GUARDED_DIRECT_ACTIONS
    for mode in ("owner", "ambient"):
        assert name in discovery.selectable_names(engine, mode=mode)
    assert name in {
        x.capability
        for x in cm.build_manifest(
            producer_id="daemon.cycle_reasoning",
            probe=cm.engine_probe(engine),
            include_effects=False,
        )
    }


def test_real_offline_limits_venv_and_clean_exit(ws, garden, monkeypatch):
    monkeypatch.setenv("SLICE2_SECRET", "must be invisible")
    wr.workshop_write(ws, "input", "old")
    wr.workshop_write(ws, "input", "new")
    src = """
import json, os, resource, socket, sys
from pathlib import Path
import subprocess
import sys
assert os.getcwd() == '/workspace' and 'SLICE2_SECRET' not in os.environ
assert not any(Path(p).exists() for p in ['/home/rohit', '/config/.env', '/.workshop_versions'])
assert Path('input').read_text() == 'new'
assert Path('/opt/venv/pyvenv.cfg').exists() and sys.prefix == '/opt/venv'
assert os.nice(0) >= 10
assert {name for index, name in socket.if_nameindex()} <= {'lo'}
Path('result').write_text('ok')
print(json.dumps([resource.getrlimit(i)[1] for i in (
    resource.RLIMIT_AS, resource.RLIMIT_FSIZE, resource.RLIMIT_NOFILE,
    resource.RLIMIT_CPU, resource.RLIMIT_NPROC)]))
"""
    r = finished(garden, ws, run(garden, ws, src))
    assert r["returncode"] == 0, r
    import resource
    from core.plastic.host_body import discover

    body = discover(ws)
    address, file_size, *other = json.loads(r["tail"])
    assert address == body.address_bytes
    assert file_size > 0 and abs(file_size - body.disk.bytes_left) < 1024**3
    assert other == [
        body.open_files,
        resource.getrlimit(resource.RLIMIT_CPU)[1],
        resource.getrlimit(resource.RLIMIT_NPROC)[1],
    ]
    assert (ws / "result").read_text() == "ok"
    assert set(os.listdir(ws)) == {"input", "result"}


def test_launch_thread_can_exit_and_stop_reaps_detached_tree(ws, garden):
    # A background caller can disappear. Its job must still own the whole PID namespace.
    src = """
import os, subprocess, time
child = subprocess.Popen(['sleep','600'], start_new_session=True)
print(os.stat('/proc/self/ns/pid').st_ino, flush=True)
time.sleep(600)
"""
    with concurrent.futures.ThreadPoolExecutor(1) as pool:
        pid = pool.submit(run, garden, ws, src).result()
    text = wait_for(lambda: tail(garden, ws, pid)["tail"])
    ns = int(text)

    def members():
        result = []
        for path in Path("/proc").glob("[0-9]*/ns/pid"):
            try:
                if path.stat().st_ino == ns:
                    result.append(int(path.parts[2]))
            except OSError:
                continue
        return result

    pids = wait_for(lambda: rows if len(rows := members()) >= 3 else None)
    wr.cancel_background_workshop_jobs()
    assert tail(garden, ws, pid)["status"] == "running"
    r = garden.dispatch(ws, "stop", process_id=pid)
    assert r["status"] == "stopped"
    assert not members()
    assert not any(Path(f"/proc/{p}").exists() for p in pids)
    assert garden.dispatch(ws, "stop", process_id=pid)["status"] == "stopped"


def test_atomic_capacity_and_shutdown_while_flooding(ws, garden, monkeypatch):
    from core.self_dev import living_workshop
    from core.plastic.host_body import living_slots

    assert living_workshop.MAX_LIVING_PROCESSES == living_slots()
    monkeypatch.setattr(living_workshop, "MAX_LIVING_PROCESSES", 4)

    def start(_):
        try:
            return run(garden, ws, "import os\nwhile True: os.write(1,b'x'*16384)")
        except wr.WorkshopError as exc:
            assert "slot" in str(exc)

    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        ids = [key for key in pool.map(start, range(8)) if key]
    assert len(ids) == living_workshop.MAX_LIVING_PROCESSES
    wait_for(lambda: all(tail(garden, ws, pid)["bytes"] > wr.MAX_CAPTURE_BYTES for pid in ids))
    garden.shutdown()
    garden.shutdown()
    for pid in ids:
        r = tail(garden, ws, pid)
        assert r["status"] == "stopped" and len(r["tail"]) == wr.MAX_CAPTURE_BYTES
    with pytest.raises(wr.WorkshopError):
        run(garden, ws, "pass")


def test_crash_tail_is_bounded_and_oldest_completed_evicted(ws, garden, monkeypatch):
    from core.self_dev import living_workshop as lw

    monkeypatch.setattr(lw, "MAX_RECENT", 2)
    kept = run(garden, ws, "import time; time.sleep(600)")
    ids = []
    for _ in range(3):
        pid = run(
            garden, ws, "import sys; print('a'*200000); print('END',file=sys.stderr);sys.exit(7)"
        )
        r = finished(garden, ws, pid)
        assert r["status"] == "crashed" and r["returncode"] == 7
        assert r["tail"].endswith("END\n") and len(r["tail"]) == wr.MAX_CAPTURE_BYTES
        ids.append(pid)
    rows = garden.dispatch(ws, "list")["processes"]
    assert {r["process_id"] for r in rows} == {kept, *ids[1:]}
    assert not any("tail" in r or "argv" in r for r in rows)
    with pytest.raises(wr.WorkshopError):
        tail(garden, ws, ids[0])


def test_fail_closed(ws, garden):
    for bad in ([], "ls", ["\x00"], ["", "echo"], [None]):
        with pytest.raises(wr.WorkshopError):
            garden.dispatch(ws, "start", argv=bad)
    with pytest.raises(wr.WorkshopError):
        garden.dispatch(ws, "stop", process_id=str(os.getpid()))
    with pytest.raises(wr.WorkshopError):
        garden.dispatch(ws, "restart")
    access = os.access
    for tool in ("/usr/bin/bwrap", "/usr/bin/prlimit", "/usr/bin/nice", "/usr/bin/systemd-run"):
        with mock.patch.object(
            os, "access", lambda p, mode, missing=tool: p != missing and access(p, mode)
        ):
            with pytest.raises(wr.WorkshopError):
                run(garden, ws, "open('unsandboxed','w')")
    with mock.patch.object(wr, "_detect_venv_dir", return_value=None):
        with pytest.raises(wr.WorkshopError):
            run(garden, ws, "pass")
    assert not (ws / "unsandboxed").exists()
    link = ws.parent / "link"
    link.symlink_to(ws)
    with pytest.raises(wr.WorkshopError):
        run(garden, link, "pass")


def test_sandbox_survives_stdout_closure_and_obeys_workspace_quota(ws, garden, monkeypatch):
    from core.plastic import host_body

    real = host_body.disk_budget
    monkeypatch.setattr(host_body, "disk_budget", lambda root: (
        host_body.DiskBudget(0, 0) if (root/"overflow").exists() else real(root)
    ))
    pid = run(
        garden,
        ws,
        """
import time, os
os.close(1)
os.close(2)
open('ready','w').close()
while not os.path.exists('go'): time.sleep(0.01)
open('overflow','w').close()
time.sleep(600)
""",
    )
    wait_for(lambda: (ws / "ready").exists())
    assert tail(garden, ws, pid)["status"] == "running"
    (ws / "go").touch()
    assert finished(garden, ws, pid)["status"] == "quota_exceeded"


@pytest.mark.parametrize("source", ["script", "turn", "during"])
def test_taint_survives_script_alias_and_concurrent_writes(ws, garden, source):
    from core.actions.action_engine import ActionEngine, remember_turn_context

    engine = object.__new__(ActionEngine)
    engine.memory = mock.Mock()
    wr.workshop_write(
        ws,
        "run.py",
        """
import time, os
while not os.path.exists('go'): time.sleep(0.01)
open('derived','w').write('untrusted')
print('untrusted')
""",
        web_tainted=source == "script",
    )
    with remember_turn_context(saw_external_web=source == "turn"):
        ret = engine._do_workshop_process(action="start", argv=["bash", "-c", "python3 run.py"])
    pid = json.loads(ret)["process_id"]
    wr.workshop_write(ws, "go", "", web_tainted=source == "during")
    assert finished(garden, ws, pid)["web_tainted"]
    assert garden.dispatch(ws, "list")["processes"][0]["web_tainted"]
    assert wr.workshop_read(ws, "derived")["web_tainted"]
    with remember_turn_context(saw_external_web=False):
        out = engine._do_workshop_process(action="tail", process_id=pid)
        assert json.loads(out)["web_tainted"] and "untrusted" in out
        assert (
            "refused"
            in engine._do_schedule_wake(
                note="echo", delay_seconds=30, deliver_to_owner=True
            ).lower()
        )
        assert "refused" in engine._do_remember_fact(fact="bad", supersedes_id="x").lower()


def test_multistep_taint_and_repeat_inspection():
    from core.self_dev.autonomous_explore import run_autonomous_session
    from core.actions.action_engine import _REMEMBER_TURN_STATE

    replies = iter(
        [
            'TOOL_CALL: {"action":"workshop_process","params":{"action":"tail"}}',
            'TOOL_CALL: {"action":"schedule_wake","params":{}}',
            "DONE: end",
        ]
    )
    seen = []

    def dispatch(action, params):
        seen.append((action, _REMEMBER_TURN_STATE.saw_external_web))
        return True, "{}"

    session = run_autonomous_session(
        seed_prompt="",
        system_prompt="",
        llm_step=lambda _: next(replies),
        execute_tool=dispatch,
        allowed_actions={"schedule_wake", "workshop_process"},
        initial_tool_call=("workshop_process", {"action": "tail"}, True, '{"web_tainted": true}'),
    )
    assert session.saw_external_web and seen == [
        ("workshop_process", True),
        ("schedule_wake", True),
    ]


def test_desk_and_real_body_bus_retain_only_numeric_activity(ws, garden, tmp_path):
    from core.plastic.attention_controller import collect_open_threads, format_open_threads_block
    from core.plastic.event_bus import BodyEventBus
    from core.plastic.sensory_world import CausalOrigin

    bus = BodyEventBus(state_dir=tmp_path / "state", workshop_dir=ws, repo_root=tmp_path)

    def desk():
        return format_open_threads_block(
            collect_open_threads(
                workshop_dir=ws,
                dream_db_path=tmp_path / "d",
                wonderings_db_path=tmp_path / "w",
                wakes_db_path=tmp_path / "s",
            )
        )

    pid = run(garden, ws, "import time; print('SECRET_OUTPUT');time.sleep(600)")
    wait_for(lambda: "SECRET_OUTPUT" in tail(garden, ws, pid)["tail"])
    assert pid in desk() and "running" in desk() and "SECRET_OUTPUT" not in desk()
    with mock.patch.object(bus.world, "ingest", wraps=bus.world.ingest) as consume:
        bus.tick()
        garden.dispatch(ws, "stop", process_id=pid)
        bus.tick()
    assert "stopped" in desk()
    events = [c.args[0] for c in consume.call_args_list]
    observed = [e for e in events if e.channel == "workshop_proc"]
    assert len(observed) >= 3
    assert {e.causal_origin for e in observed} == {
        CausalOrigin.UNKNOWN,
        CausalOrigin.SELF_GENERATED,
    }
    assert all(len(e.features) == 4 and all(0 <= x <= 1 for x in e.features) for e in observed)
    assert all(
        e.causal_origin != CausalOrigin.EXTERNAL
        for e in events
        if e.channel in {"workshop_proc", "disk_io", "host_load", "workshop_fs"}
    )
    assert pid not in repr(observed) and "SECRET_OUTPUT" not in repr(observed)
    assert "workshop_proc" in bus._sensor.observable_channels


def test_noise_is_neither_external_evidence_nor_free_credit(tmp_path):
    from core.plastic.sensory_world import CausalOrigin as Origin, SensoryEvent, SensoryWorldModel

    world = SensoryWorldModel(state_dir=tmp_path / "model", hidden_dim=32)

    def ingest(t, channel, origin):
        world.ingest(SensoryEvent(t, channel, (0.3, 0.4, 0.2, 0.0), causal_origin=origin))

    ingest(1, "env_bus", Origin.EXTERNAL)
    assert world.start_counterfactual_episode("trial", now_mono=1)
    assert world.finish_counterfactual_wake("trial", now_mono=1, resource_cost=0.02)
    for k in range(4):
        ingest(2 + k, "workshop_proc", Origin.UNKNOWN)
    assert world.poll_counterfactual_credit(now_mono=6).external_event_count == 0
    for k in range(4):
        ingest(6 + k, "env_bus", Origin.EXTERNAL)
    score = world.poll_counterfactual_credit(now_mono=11)
    assert score.external_event_count == 4
    assert score.learning_progress == pytest.approx(0, abs=1e-5)


def test_failed_provenance_publication_never_installs_script(ws, garden):
    with mock.patch.object(Path, "replace", side_effect=OSError("read-only")):
        with pytest.raises(wr.WorkshopError):
            wr.workshop_write(ws, "evil.py", "print(1)", web_tainted=True)
    assert not (ws / "evil.py").exists()
    wr._host_taint_path(ws).write_text("[123]")
    with pytest.raises(wr.WorkshopError):
        run(garden, ws, "pass")
    assert not garden.snapshot(ws)


def test_supervisor_lease_and_startup_fault(ws, garden):
    from core.self_dev.living_workshop import LivingWorkshop

    with mock.patch("core.self_dev.living_workshop.subprocess.Popen", side_effect=OSError):
        with pytest.raises(wr.WorkshopError):
            run(garden, ws, "pass")
    assert garden.snapshot(ws) == []
    other = LivingWorkshop()
    try:
        pid = run(garden, ws, "import time; time.sleep(600)")
        with pytest.raises(wr.WorkshopError, match="supervisor"):
            run(other, ws, "pass")
        garden.shutdown()
        assert tail(garden, ws, pid)["status"] == "stopped"
        assert finished(other, ws, run(other, ws, "pass"))["status"] == "exited"
    finally:
        other.shutdown()


def test_actual_ambient_nomination_then_owner_tail_and_stop(ws, garden, monkeypatch):
    from core.actions import action_engine as ae
    from core.cognition import (
        capability_discovery as discovery,
        capability_nomination,
        capability_router,
    )

    # Exercise real parser, routing, covenant gates, action dispatch and bwrap.
    # Keep every persistence sink and live observer out of the test.
    engine = object.__new__(ae.ActionEngine)
    for name in ("_quality_tracker", "_trust_tracker", "_transition_hooks", "_covenant_log"):
        monkeypatch.setattr(ae, name, mock.Mock())
    engine._log_action = mock.Mock()
    engine._receipt = mock.Mock()
    names = ("workshop_process",)
    params = {
        "action": "start",
        "argv": ["python3", "-u", "-c", "import time;print(42);time.sleep(600)"],
    }
    nomination = capability_nomination.parse_nomination(
        "TOOL_CALL: " + json.dumps({"action": names[0], "params": params}),
        manifest_capabilities=names,
        additional_read_capabilities=names,
        producer_pass_id="ip_1234567890abcdef",
    )
    with ae.remember_turn_context(saw_external_web=True):
        receipt, _ = capability_router.route_ambient(
            nomination=nomination, engine=engine, manifest_capabilities=names
        )
    assert receipt.executed, receipt.failure_reason
    pid = json.loads(receipt.result_text)["process_id"]
    wait_for(lambda: tail(garden, ws, pid)["bytes"])
    with ae.remember_turn_context():

        def owner(action):
            return discovery.dispatch_selected(
                engine, names[0], {"action": action, "process_id": pid}, mode="owner"
            )

        out = owner("tail")
        assert out.success and wr.result_is_web_tainted(names[0], out.output)
        assert json.loads(out.output)["tail"] == "42\n"
        denied = owner("stop")
        assert not denied.success and "web" in denied.error.lower()
        assert tail(garden, ws, pid)["status"] == "running"
    with ae.remember_turn_context():
        assert json.loads(owner("stop").output)["status"] == "stopped"


def test_real_scope_limits_apply_to_tree_and_scope_disappears_on_stop(ws, garden):
    # Inspect this test's real bwrap supervisor and namespace children from the host.
    # Never stress the host to test a cap. Read the enforced control files instead.
    launched = []
    popen = subprocess.Popen

    def track(*args, **kwargs):
        proc = popen(*args, **kwargs)
        launched.append(proc)
        return proc

    with mock.patch.object(subprocess, "Popen", side_effect=track):
        pid = run(
            garden,
            ws,
            """
import subprocess, time
subprocess.Popen(["sleep", "600"], start_new_session=True)
print("ready")
time.sleep(600)
""",
        )
    wait_for(lambda: "ready" in tail(garden, ws, pid)["tail"])
    (monitor,) = launched
    membership = Path(f"/proc/{monitor.pid}/cgroup").read_text().strip()
    scope = Path("/sys/fs/cgroup") / membership.removeprefix("0::/")
    assert scope.name == f"maez-workshop-{pid}.scope"
    assert scope.is_dir()
    from core.plastic.host_body import discover

    body = discover(ws)
    assert abs(int((scope / "memory.max").read_text()) - body.ram_bytes) < 1024**3
    assert (scope / "memory.swap.max").read_text().strip() == "0"
    assert int((scope / "pids.max").read_text()) == body.tasks
    quota, period = map(int, (scope / "cpu.max").read_text().split())
    assert 100 * quota == period * body.cpu_pct > 0
    members = (scope / "cgroup.procs").read_text().split()
    assert len(members) >= 4
    result = garden.dispatch(ws, "stop", process_id=pid)
    assert result["status"] == "stopped" and result["returncode"] is not None
    assert monitor.poll() == result["returncode"]
    wait_for(lambda: not scope.exists())
    assert not any(Path("/proc", member).exists() for member in members)


def test_scope_must_be_verified_before_exec(ws, garden, tmp_path):
    from core.self_dev import workshop_scope

    leaf = tmp_path / "test.scope"
    leaf.mkdir()
    limits = {
        "memory.max": "2147483648",
        "memory.swap.max": "0",
        "pids.max": "64",
        "cpu.max": "100000 100000",
    }
    for name, value in limits.items():
        (leaf / name).write_text(value)
    ceilings = (100, int(limits["memory.max"]), int(limits["pids.max"]))
    workshop_scope.verify_limits(leaf, *ceilings)
    for name, value in limits.items():
        (leaf / name).write_text("max 100000" if name == "cpu.max" else "max")
        with pytest.raises(ValueError):
            workshop_scope.verify_limits(leaf, *ceilings)
        (leaf / name).write_text(value)
    # Simulate a scope manager claiming success without moving the process.
    popen = subprocess.Popen

    def unscoped(argv, **kwargs):
        return popen(argv[argv.index("--") + 1 :], **kwargs)

    with mock.patch.object(subprocess, "Popen", side_effect=unscoped):
        with pytest.raises(wr.WorkshopError, match="startup"):
            run(garden, ws, "open('bypassed','w')")
    assert not (ws / "bypassed").exists()
    assert not garden.snapshot(ws)


def test_directory_quota_stops_walk_without_enumerating_the_rest(ws):
    for n in range(30):
        (ws / str(n)).mkdir()
    # The count is an overflow sentinel. No listdir/os.walk of the whole tree.
    original = os.scandir
    visited = []

    class CountEntries:
        def __init__(self, directory):
            self.entries = original(directory)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.entries.close()

        def __iter__(self):
            for entry in self.entries:
                visited.append(entry.name)
                yield entry

    with mock.patch.object(os, "scandir", CountEntries):
        assert wr._workspace_usage(ws,limit=3) == (0, 4)
    assert len(visited) == 4


def test_directory_quota_includes_parent_creation_and_running_guests(ws, garden, monkeypatch):
    with pytest.raises(wr.WorkshopError, match="limit|quota"):
        wr.workshop_write(ws, "one/two/three", "x", quota_files=2)
    assert not list(ws.iterdir())
    from core.plastic import host_body

    real = host_body.disk_budget
    monkeypatch.setattr(host_body, "disk_budget", lambda root: (
        host_body.DiskBudget(1024**3, 0) if (root/"a/b/c/d").exists() else real(root)
    ))
    pid = run(
        garden,
        ws,
        """
import os, time
os.makedirs("a/b/c/d")
time.sleep(600)
""",
    )
    assert finished(garden, ws, pid)["status"] == "quota_exceeded"
    with pytest.raises(wr.WorkshopError, match="quota"):
        run(garden, ws, "pass")


def test_signal_handoff_while_main_thread_holds_supervisor_lock(ws):
    # SIGTERM is sent only to the disposable child harness, never to the daemon.
    code = """
import os, signal, sys, threading
from pathlib import Path
from core.infra.shutdown_signals import shutdown_signals
from core.self_dev.living_workshop import LivingWorkshop
supervisor = LivingWorkshop()
root = Path(sys.argv[1])
pid = supervisor.dispatch(root, "start", argv=["sleep","600"])["process_id"]
done = threading.Event()
seen = []
def stop(signum):
    seen.append((signum, threading.current_thread() is threading.main_thread()))
    supervisor.shutdown()
    done.set()
with shutdown_signals(stop):
    with supervisor._lock:
        os.kill(os.getpid(), signal.SIGTERM)
        os.kill(os.getpid(), signal.SIGINT)
        assert not done.is_set()
    assert done.wait(7)
assert seen == [(signal.SIGTERM, False)]
assert supervisor.dispatch(root, "tail", process_id=pid)["status"] == "stopped"
"""
    result = subprocess.run(
        [sys.executable, "-B", "-c", code, str(ws)],
        cwd=Path(__file__).resolve().parents[1],
        timeout=19,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    src = (Path(__file__).resolve().parents[1] / "daemon" / "maez_daemon.py").read_text()
    assert "signal.signal(signal.SIGTERM, daemon.stop)" not in src
    assert "with shutdown_signals(daemon.stop)" in src


def test_startup_and_stop_waits_are_bounded(ws, garden):
    from core.self_dev import living_workshop as lw

    job = lw._Job()
    job.ready = mock.Mock()
    job.ready.wait.return_value = False
    with (
        mock.patch.object(lw, "_Job", return_value=job),
        mock.patch.object(lw.threading, "Thread") as thread,
    ):
        thread.return_value.is_alive.return_value = True
        with pytest.raises(wr.WorkshopError, match="timed out"):
            run(garden, ws, "pass")
        job.ready.wait.assert_called_once_with(timeout=10.0)
        assert job.stop.is_set()
        with pytest.raises(wr.WorkshopError, match="timed out"):
            garden.dispatch(ws, "stop", process_id=job.key)
        thread.return_value.join.assert_called_with(timeout=5.0)
        garden.shutdown()
        assert 0 <= thread.return_value.join.call_args.kwargs["timeout"] <= 5.0
        with garden._lock:
            garden._release(job)


def test_exits_leave_desk_only_after_report_and_remain_in_list_and_tail(ws, garden, tmp_path):
    from core.plastic.attention_controller import (
        collect_open_threads,
        format_open_threads_block,
        mark_processes_surfaced,
    )

    def collect():
        return collect_open_threads(
            workshop_dir=ws,
            dream_db_path=tmp_path / "d",
            wonderings_db_path=tmp_path / "w",
            wakes_db_path=tmp_path / "s",
        )

    pid = run(garden, ws, "import time; print(1); time.sleep(600)")
    wait_for(lambda: tail(garden, ws, pid)["bytes"])
    running = collect()
    garden.dispatch(ws, "stop", process_id=pid)
    mark_processes_surfaced(running, format_open_threads_block(running))
    pending = collect()
    assert "stopped" in format_open_threads_block(pending)
    mark_processes_surfaced(pending, "prompt omitted the desk")
    assert pid in format_open_threads_block(collect())
    from core.cognition import cycle_packet

    candidates = cycle_packet.candidates_from_text(
        "fresh_evidence",
        format_open_threads_block(pending),
        durable_prefix="open_threads",
        salience=65,
        provenance_source="introspection",
    )
    evidence = cycle_packet.select_cycle_evidence(candidates, budget_tokens=3000)
    prompt = cycle_packet.build_cycle_packet(evidence).ordered_evidence_text
    assert not mark_processes_surfaced(pending, prompt, "fallback prompt omitted desk")
    assert mark_processes_surfaced(pending, prompt, prompt)
    assert collect().open_thread_count == 0
    assert garden.dispatch(ws, "list")["processes"][0]["process_id"] == pid
    assert tail(garden, ws, pid)["tail"] == "1\n"
