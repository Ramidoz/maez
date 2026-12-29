"""Offline fixtures run the staged source-only Jetson package."""

import ast
import asyncio
import importlib
import json
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
DEVICE = ROOT / "devices/jetson_physiology"
KEY = bytes(range(32))
BOOT = "2026-12-29T00:00:00+00:00"
HEALTH = dict(
    status="alive",
    boot_time=BOOT,
    cycle_count=7,
    last_cycle=BOOT,
    metacognitive_watchdog={"watchdog_state": "observing"},
    system={"gpu_temp_c": 51},
    memory={"private": "secret"},
)


@pytest.fixture(scope="module")
def stage(tmp_path_factory):
    dst = tmp_path_factory.mktemp("limb")
    script = DEVICE / "deploy.sh"
    subprocess.run(["bash", str(script), "--stage-only", str(dst)], check=True)
    sys.path.insert(0, str(dst))
    yield dst
    sys.path.remove(str(dst))


def limb(name):
    return importlib.import_module("jetson_physiology." + name)


def test_contract(monkeypatch):
    assert (ROOT / "core/body/jetson_physiology.py").is_file()
    from core.body import jetson_physiology as c

    flag = "MAEZ_JETSON_PHYSIOLOGY_SHADOW"
    monkeypatch.delenv(flag, raising=False)
    assert not c.jetson_physiology_shadow_enabled()
    monkeypatch.setenv(flag, "0")
    assert not c.jetson_physiology_shadow_enabled()
    monkeypatch.setenv(flag, "yes")
    assert c.jetson_physiology_shadow_enabled()
    w = dict(
        state="aurora_alive",
        boot_time=BOOT,
        last_cycle=BOOT,
        cycle_count=7,
        watchdog_state="observing",
        gpu_temp_c=None,
        rtt_ms=4,
        observed_at=100,
    )
    data = dict(
        schema_version="jetson_physiology.v0",
        seq=4,
        ts=102,
        physiology=dict.fromkeys(c.CHANNELS),
        witness=w,
    )
    signed = c.sign_envelope(data, KEY)
    read = c.parse_envelope(signed, KEY, last_seq=3)
    assert read.seq == 4
    for bad in (
        data,
        signed | {"seq": 5},
        signed | {"owner": 1},
        signed | {"signature": "ü"},
        signed | {"witness": w | {"cycle_count": 8}},
        None,
    ):
        assert c.parse_envelope(bad, KEY, last_seq=3) is None
    assert c.parse_envelope(signed, b"x" * 32, last_seq=3) is None
    for seq in (4, 5):
        assert c.parse_envelope(signed, KEY, last_seq=seq) is None
    for patch in (
        {"seq": True},
        {"witness": w | {"owner": "x"}},
        {"witness": w | {"state": "stale"}},
        {"witness": w | {"state": "unreachable_uncertain"}},
        {"witness": w | {"cycle_count": True}},
        {"physiology": {}},
        {"physiology": data["physiology"] | {"load1": float("nan")}},
    ):
        with pytest.raises(ValueError):
            c.sign_envelope(data | patch, KEY)

    def state(r, now):
        return c.effective_witness_state(r, received_at=103, now=now, stale_after=5)

    assert state(read, 104) == "aurora_alive"
    assert state(read, 106) == "stale"
    assert state(read, 999) == "stale"
    assert state(read, 98) == "unknown"
    assert state(None, 104) == "unknown"
    none = c.parse_envelope(c.sign_envelope(data | {"witness": None}, KEY), KEY, last_seq=0)
    assert state(none, 104) == "unknown"


def put(path, value):
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text(str(value) + "\n")


def test_native_units_dynamic_discovery_and_gaps(stage, tmp_path):
    s = limb("sensors")
    hw = tmp_path / "class/hwmon"
    rails = hw / "hwmon13"
    put(rails / "name", "ina3221")
    for i, label in enumerate(["VDD_SOC", "VDD_IN", "VDD_CPU_GPU_CV"], 1):
        put(rails / f"in{i}_label", label)
        put(rails / f"in{i}_input", 12001)
        put(rails / f"curr{i}_input", i * 100)
    put(hw / "hwmon4/name", "pwmfan")
    put(hw / "hwmon4/pwm1", 0)
    for i, (name, value) in enumerate([("cpu", 45678), ("gpu", ""), ("cv1", ""), ("tj", "bad")]):
        p = tmp_path / f"devices/virtual/thermal/thermal_zone{i}"
        put(p / "type", name + "-thermal")
        put(p / "temp", value)
    put(tmp_path / "stat", "cpu 10 0 30 60 0 0 0 0 4")
    put(tmp_path / "meminfo", "MemTotal: 200 kB\nMemAvailable: 30 kB")
    put(tmp_path / "loadavg", "0.31 0 0")
    dev = s.Sensors(sysfs_root=tmp_path, proc_root=tmp_path)
    y = dev.read()
    assert [y[k + "_mw"] for k in ["VDD_IN", "VDD_CPU_GPU_CV", "VDD_SOC"]] == pytest.approx(
        [2400.2, 3600.3, 1200.1]
    )
    assert y["fan_pwm"] == 0 and y["cpu_c"] == 45.678
    assert y["gpu_c"] is y["tj_c"] is y["cpu_pct"] is None
    assert y["ram_pct"] == 85 and y["load1"] == 0.31
    put(tmp_path / "stat", "cpu 20 0 30 70 0 0 0 0 8")
    put(rails / "curr2_input", "")
    assert dev.read()["cpu_pct"] == 50
    assert dev.read()["VDD_IN_mw"] is None
    assert set(s.Sensors(tmp_path / "absent", tmp_path / "absent").read().values()) == {None}


def test_witness_transport(stage):
    w = limb("aurora_witness")
    for url in (
        "http://192.168.1.2/health",
        "http://127.0.0.1@evil/health",
        "http://127.0.0.1/other",
    ):
        with pytest.raises(ValueError):
            w.Probe(url)

    async def check():
        async def serve(reader, writer):
            request = await reader.readuntil(b"\r\n\r\n")
            assert request.startswith(b"GET /health ")
            writer.write(response)
            await writer.drain()
            writer.close()

        server = await asyncio.start_server(serve, "127.0.0.1", 0)
        async with server:
            probe = w.Probe(f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}/health")
            response = b"HTTP/1.0 200 OK\r\n\r\n" + json.dumps(HEALTH).encode()
            a = await probe.sample()
            assert a["state"] == "aurora_alive" and a["gpu_temp_c"] == 51
            assert a["watchdog_state"] == "observing" and a["boot_time"] == a["last_cycle"] == BOOT
            assert a["rtt_ms"] >= 0 and "secret" not in json.dumps(a)
            for response in (
                b"HTTP/1.0 200 OK\r\n\r\n" + json.dumps(HEALTH | {"junk": float("nan")}).encode(),
                b"HTTP/1.0 503 Error\r\n\r\n",
                b"HTTP/1.0 200 OK\r\n\r\n{}",
                b'HTTP/1.0 200 OK\r\n\r\n{"status":"safe_standby"}',
                b"HTTP/1.0 302 Redirect\r\nLocation: http://example.org\r\n\r\n",
            ):
                assert (await probe.sample())["state"] == "host_reachable_daemon_down"
        assert (await probe.sample())["state"] == "unreachable_uncertain"

    asyncio.run(check())


def test_transitions(stage):
    transition = limb("aurora_witness").transition

    def event(prev, t, state="unreachable_uncertain", boot=None, machine="a"):
        return transition(
            prev,
            dict(state=state, boot_time=boot, observed_at=1000 + t, last_cycle=BOOT),
            mono=t,
            boot_id=machine,
        )

    a = event(None, 1, "aurora_alive", BOOT)
    b = event(a, 5)
    assert b["outage_start"] == 1005 and event(b, 10) is None
    d = event(b, 15, "host_reachable_daemon_down")
    e = event(d, 22, "aurora_alive", "2026-12-29T00:10:00+00:00")
    assert e["boot_changed"] and e["outage_end"] == 1022 and e["observed_seconds"] == 17
    assert event(b, 2, "aurora_alive", BOOT, "b")["observed_seconds"] is None


def test_learning_and_restart(stage, tmp_path):
    c = limb("wire")
    store = limb("store")
    path = tmp_path / "body.db"
    y = dict.fromkeys(c.CHANNELS)
    with store.Journal(path, max_rows=2) as j:
        assert j.record(y | {"load1": 2}, [0], 10, 1, "a", initial_dt=1)["scores"] == {}
        pred = j.learner.core.predict_next([1], 1)[0][c.CHANNELS.index("load1")]
        r = j.record(y | {"load1": 5}, [1], 11, 2, "a", initial_dt=1)
        assert r["scores"]["load1"]["persistence"] == 3
        assert r["scores"]["load1"]["learner"] == pytest.approx(abs(pred - 5))
        j.checkpoint()
        j.record(y, [0], 12, 3, "a", initial_dt=1)
        state = j.learner.core.state_bytes()
    with store.Journal(path, max_rows=2) as j:
        assert j.learner.core.state_bytes() == state
        r = j.record(y | {"load1": 8}, [0], 100, 91, "a", initial_dt=1)
        assert r["dt"] == 88 and r["seq"] == 4 and not r["scores"]
        assert j.learner.core.ticks == 4
        r = j.record(y, [0], 151, 1, "b", initial_dt=1)
        assert r["dt"] == 51 and r["clock"] == "wall"
        assert j.db.execute("SELECT count(*) FROM ticks").fetchone()[0] == 2
        j.checkpoint()
        with j.db:
            j.db.execute("UPDATE checkpoint SET data=x'00'")
    with pytest.raises(ValueError):
        with store.Journal(path, max_rows=2):
            pass


def test_deployed_daemon(stage, tmp_path):
    from core.body import jetson_physiology as c

    key = tmp_path / "key"
    key.write_bytes(KEY)
    cmd = [
        sys.executable,
        "-IB",
        "-c",
        "import sys;sys.path.insert(0,'.');from jetson_physiology.daemon import main;main()",
        "--state-dir",
        str(tmp_path),
        "--sysfs-root",
        str(tmp_path),
        "--proc-root",
        str(tmp_path),
        "--interval",
        "0.02",
        "--key-file",
        str(key),
    ]

    def run(*args):
        return json.loads(subprocess.check_output(cmd + list(args), cwd=stage, timeout=6))

    assert run("--once")["seq"] == 1
    run("--once")
    status = run("--status")
    assert status["seq"] == 2 and status["witness_state"] == "unknown"
    assert c.parse_envelope(status["envelope"], KEY, last_seq=1).seq == 2


def test_experiment(stage):
    ex = limb("experiment")
    result = ex.simulate(steps=720, seed=7)
    assert result == ex.simulate(steps=720, seed=7)
    power = result["channels"]["VDD_IN_mw"]
    assert power["n"] == 240 and power["beats_both"]
    for control in ("blind", "persistence"):
        assert power["aware"]["mae"] < power[control]["mae"]
        assert power["skill_vs_" + control] == pytest.approx(
            1 - power["aware"]["mse"] / power[control]["mse"]
        )
    for temp in (None, 75, 93, float("nan")):
        with pytest.raises(RuntimeError):
            ex.guard({"cpu_c": temp, "tj_c": 45}, 75)


def test_source_closure_and_310(tmp_path):
    stage = tmp_path
    subprocess.run(["bash", str(DEVICE / "deploy.sh"), "--stage-only", str(stage)], check=True)
    pkg = stage / "jetson_physiology"
    assert {p.relative_to(stage).as_posix() for p in stage.rglob("*") if p.is_file()} == {
        "maez-jetson-physiology.service",
        *(
            "jetson_physiology/" + x + ".py"
            for x in (
                "__init__",
                "daemon",
                "sensors",
                "store",
                "aurora_witness",
                "learner",
                "wire",
                "placenta_lifelong_core",
                "experiment",
            )
        ),
    }
    assert (pkg / "placenta_lifelong_core.py").read_bytes() == (
        ROOT / "core/plastic/placenta_lifelong_core.py"
    ).read_bytes()
    assert (pkg / "wire.py").read_bytes() == (ROOT / "core/body/jetson_physiology.py").read_bytes()
    for file in pkg.glob("*.py"):
        for n in ast.walk(ast.parse(file.read_text(), feature_version=(3, 10))):
            if isinstance(n, (ast.Import, ast.ImportFrom)):
                assert getattr(n, "module", None) != "tomllib"
                assert not {"tomllib", "UTC", "Self", "TaskGroup", "StrEnum", "ExceptionGroup"} & {
                    a.name for a in n.names
                }
            if isinstance(n, ast.Attribute):
                assert n.attr not in ("UTC", "Self", "TaskGroup", "StrEnum", "timeout_at")


def test_checkout_entry_point():
    subprocess.run(
        [
            sys.executable,
            "-IB",
            "-c",
            "import sys; sys.path.insert(0,'.'); import jetson_physiology.experiment, jetson_physiology.daemon; assert 'torch' not in sys.modules",
        ],
        cwd=DEVICE,
        check=True,
    )


def test_same_instant_is_not_restart(stage):
    transition = limb("aurora_witness").transition
    w = dict(state="aurora_alive", boot_time=BOOT, observed_at=100)
    event = transition(None, w, mono=1, boot_id="a")
    assert (
        transition(event, w | {"boot_time": BOOT.replace("+00:00", "Z")}, mono=2, boot_id="a")
        is None
    )
    assert not limb("wire").instant(BOOT.replace("T", "X"))


def test_no_unobserved_pulse(stage, monkeypatch):
    ex = limb("experiment")
    from types import SimpleNamespace

    # Simulate scheduler oversleep. No actual work or live hardware access.
    now = [1.0]

    def oversleep(_seconds):
        now[0] += 1

    monkeypatch.setattr(ex, "time", SimpleNamespace(monotonic=lambda: now[0], sleep=oversleep))
    y = dict(cpu_c=40, tj_c=41, VDD_IN_mw=3000)
    monkeypatch.setattr(
        ex,
        "Sensors",
        lambda: SimpleNamespace(temperatures=lambda: dict(cpu_c=40, tj_c=41), read=lambda: y),
    )
    with pytest.raises(RuntimeError, match="missed"):
        ex.live(steps=3, seed=7, ceiling=75)


def test_events_survive_without_ticks(stage, tmp_path):
    store = limb("store")
    path = tmp_path / "physiology.db"
    w = dict(state="unreachable_uncertain", boot_time=None, observed_at=100)
    with store.Journal(path, max_rows=1) as j:
        j.probed(w, 10, "a")
        j.probed(w, 11, "a")
    with store.Journal(path, max_rows=1) as j:
        j.probed(w | dict(state="aurora_alive", boot_time=BOOT, observed_at=105), 15, "a")
        for t in range(3):
            j.record(dict.fromkeys(limb("wire").CHANNELS), [0], 110 + t, 20 + t, "a", initial_dt=1)
        assert j.db.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 2
        assert j.event["observed_seconds"] == 5 and j.event["crossed_session"]
        assert (
            j.db.execute("PRAGMA max_page_count").fetchone()[0]
            * j.db.execute("PRAGMA page_size").fetchone()[0]
            <= 512 * 1024**2
        )
        assert j.db.execute("PRAGMA integrity_check").fetchone() == ("ok",)


def test_http_truncation_and_timeout(stage):
    w = limb("aurora_witness")

    async def check():
        async def serve(reader, writer):
            try:
                await reader.readuntil(b"\r\n\r\n")
                if slow:
                    await reader.read()
                else:
                    writer.write(
                        b"HTTP/1.0 200 OK\r\nContent-Length: 9999\r\n\r\n"
                        + json.dumps(HEALTH).encode()
                    )
                    await writer.drain()
            finally:
                writer.close()

        server = await asyncio.start_server(serve, "127.0.0.1", 0)
        async with server:
            probe = w.Probe(
                f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}/health", timeout=0.15
            )
            for slow in (False, True):
                assert (await probe.sample())["state"] == "unreachable_uncertain"

    asyncio.run(check())


def test_paired_skill_survives_pruning_replay_and_clock_reset(stage, tmp_path):
    store = limb("store")
    path = tmp_path / "scores.db"
    y = dict.fromkeys(store.CHANNELS)
    with store.Journal(path, max_rows=3) as j:
        for i, value in enumerate([1, 3, 6, 9, None]):
            j.record(y | {"cpu_c": value}, [0], 10 + i, 1 + i, "a", initial_dt=1)
    with store.Journal(path, max_rows=3) as j:
        scores = j.learner.summary()
        assert store.diagnostics(j.db)["paired_errors"] == scores
        assert set(scores) == {"cpu_c"}
        assert scores["cpu_c"]["n"] == 3
        assert scores["cpu_c"]["persistence_mae"] == pytest.approx(8 / 3)
        r = j.record(y | {"cpu_c": 7}, [0], 1, 1, "b", initial_dt=0.5)
        assert r["clock"] == "reset" and r["dt"] == 0.5 and not r["scores"]
        assert j.learner.core.ticks == 6


def test_live_preflight_missing_rail_does_no_work(stage, monkeypatch):
    from types import SimpleNamespace

    ex = limb("experiment")
    temp = dict(cpu_c=40, tj_c=41)
    monkeypatch.setattr(
        ex,
        "Sensors",
        lambda: SimpleNamespace(temperatures=lambda: temp, read=lambda: temp | {"VDD_IN_mw": None}),
    )
    monkeypatch.setattr(ex, "trial", lambda *a, **kw: pytest.fail("started without rail"))
    with pytest.raises(RuntimeError, match="power"):
        ex.live(steps=3, seed=7, ceiling=75)


def test_service_loop_witness_and_signal_checkpoint(stage, tmp_path):
    import signal
    import sqlite3
    import time
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from threading import Thread

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = json.dumps(HEALTH).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    path = tmp_path / "physiology.db"
    prior = 0
    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        try:
            for sig in (signal.SIGTERM, signal.SIGINT):
                cmd = [
                    sys.executable,
                    "-B",
                    "-m",
                    "jetson_physiology.daemon",
                    "--state-dir",
                    str(tmp_path),
                    "--sysfs-root",
                    str(tmp_path),
                    "--proc-root",
                    str(tmp_path),
                    "--health-url",
                    f"http://127.0.0.1:{server.server_port}/health",
                    "--interval",
                    "0.05",
                ]
                with subprocess.Popen(cmd, cwd=stage) as child:
                    try:
                        deadline = time.monotonic() + 6
                        while time.monotonic() < deadline and child.poll() is None:
                            if path.exists():
                                db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
                                try:
                                    row = db.execute(
                                        "SELECT data FROM ticks ORDER BY seq DESC LIMIT 1"
                                    ).fetchone()
                                    if (
                                        row
                                        and json.loads(row[0])["witness"]
                                        and json.loads(row[0])["seq"] > prior
                                    ):
                                        break
                                except sqlite3.OperationalError:
                                    pass
                                finally:
                                    db.close()
                            time.sleep(0.02)
                        else:
                            pytest.fail("no witness tick")
                        child.send_signal(sig)
                        assert child.wait(timeout=4) == 0
                    finally:
                        if child.poll() is None:
                            child.kill()
                with limb("store").Journal(path) as j:
                    assert j.saved == j.last["seq"] == j.learner.core.ticks
                    assert j.event["state"] == "aurora_alive"
                    prior = j.saved
        finally:
            server.shutdown()
            thread.join(timeout=2)


def test_witness_probe_timeout_and_cli_options(stage, tmp_path):
    w = limb("aurora_witness")
    probe = w.Probe("http://127.0.0.1:21435/health")
    assert probe.timeout == 5.0

    # Verify daemon accepts --health-timeout and --health-interval and rejects invalid values.
    sysfs, proc = tmp_path / "sys", tmp_path / "proc"
    sysfs.mkdir()
    proc.mkdir()
    state_dir = tmp_path / "state"
    base = [
        sys.executable,
        "-m",
        "jetson_physiology.daemon",
        "--state-dir",
        str(state_dir),
        "--sysfs-root",
        str(sysfs),
        "--proc-root",
        str(proc),
        "--interval",
        "0.01",
    ]
    out = json.loads(
        subprocess.check_output(
            base + ["--once", "--health-timeout", "5.0", "--health-interval", "10.0"],
            cwd=stage,
            timeout=6,
        )
    )
    assert out["seq"] == 1
    for bad in (
        ["--once", "--health-timeout", "0"],
        ["--once", "--health-timeout", "11"],
        ["--once", "--health-interval", "0"],
    ):
        res = subprocess.run(base + bad, cwd=stage, capture_output=True, text=True, timeout=6)
        assert res.returncode != 0
