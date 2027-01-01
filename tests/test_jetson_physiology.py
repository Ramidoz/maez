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
                b"HTTP/1.0 200 OK\r\ninvalid\r\n\r\n" + json.dumps(HEALTH).encode(),
                b"HTTP/1.0 200 OK\r\nContent-Length : 9999\r\n\r\n" + json.dumps(HEALTH).encode(),
                b"HTTP/1.0 200 OK\r\nContent-Length: 524289\r\n\r\n",
                b"HTTP/1.0 200 OK\r\n\r\n" + b"x" * 524289,
                b"HTTP/1.1 503 Error\r\nContent-Length: 10\r\n\r\noops",
            ):
                assert (await probe.sample())["state"] == "unreachable_uncertain"
            for response in (
                b"HTTP/1.0 200 OK\r\n\r\nnot JSON",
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
                "publisher",
                "innovation_filter",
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
            for count, sig in enumerate((signal.SIGTERM, signal.SIGINT), 1):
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
                    summary = limb("store").diagnostics(j.db)["witness_model"]
                    assert summary["samples"] == count
                    assert j.witness_model.next_timeout() == summary["timeout_s"]
                    assert j.witness_model.next_interval() == summary["interval_s"]
                    prior = j.saved
        finally:
            server.shutdown()
            thread.join(timeout=2)


def test_witness_probe_timeout_and_cli_options(stage, tmp_path):
    w = limb("aurora_witness")
    probe = w.Probe("http://127.0.0.1:21435/health")
    assert probe.timeout == w.AdaptiveWitness().next_timeout()
    assert w.Probe("http://localhost/health", timeout=30).timeout == 30
    with pytest.raises(ValueError):
        w.Probe("http://localhost/health", timeout=31)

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
    subprocess.run(base + ["--once", "--health-timeout", "11"], cwd=stage, check=True, timeout=6)
    for bad in (
        ["--once", "--health-timeout", "0"],
        ["--once", "--health-timeout", "31"],
        ["--once", "--health-interval", "0"],
    ):
        res = subprocess.run(base + bad, cwd=stage, capture_output=True, text=True, timeout=6)
        assert res.returncode != 0


def observation(seconds, state="aurora_alive", seen=100):
    alive = state == "aurora_alive"
    return dict(
        state=state,
        rtt_ms=seconds * 1000,
        observed_at=seen,
        boot_time=BOOT if alive else None,
        last_cycle=None,
        cycle_count=7 if alive else None,
        watchdog_state=None,
        gpu_temp_c=None,
    )


def skewed_replay():
    # Interpolate the supplied live quantiles. The raw trace was not available.
    import random

    anchors = [(0, 1.16), (50, 2.43), (95, 4.74), (99, 4.95), (100, 4.99)]
    values = [
        lo + (hi - lo) * i / (b - a)
        for (a, lo), (b, hi) in zip(anchors[:-1], anchors[1:], strict=True)
        for i in range(b - a)
    ] + [4.99]
    random.Random(24).shuffle(values)
    return values


def test_skewed_replay_with_censoring_and_contraction(stage):
    w = limb("aurora_witness")
    model = w.AdaptiveWitness()
    # Never train on a response that would have missed the current deadline.
    for seconds in skewed_replay():
        assert seconds < model.next_timeout()
        model.observe(observation(seconds))
    assert model.summary()["p50_ms"] == pytest.approx(2430)
    assert model.summary()["p95_ms"] == pytest.approx(4740)
    for seconds in (skewed_replay() + [5.5]) * 8:
        assert model.next_timeout() > 5.5
        model.observe(observation(seconds))
    summary = model.summary()
    assert summary["samples"] == summary["sample_count"] == model.WINDOW
    assert 2000 < summary["p50_ms"] < 3000
    assert 4500 < summary["p95_ms"] < 5500
    assert summary["phi"] > 0
    assert summary["stale_after_s"] > summary["interval_s"] + summary["timeout_s"]
    for seconds in [4, 5] * 128:
        model.observe(observation(seconds))
    slow = model.summary()
    assert slow["timeout_s"] > 5.5
    for _ in range(256):
        model.observe(observation(0.15))
    fast = model.summary()
    assert fast["p50_ms"] == fast["p95_ms"] == 150
    assert 0.5 <= fast["timeout_s"] < slow["timeout_s"] / 3
    assert 2 <= fast["interval_s"] < slow["interval_s"] / 3
    assert fast["stale_after_s"] < slow["stale_after_s"]


def test_abrupt_slowdown_only_learns_from_replies_within_budget(stage):
    w = limb("aurora_witness")
    model = w.AdaptiveWitness()
    for _ in range(model.WINDOW):
        model.observe(observation(1.1))
    initial = model.summary()
    assert initial["timeout_s"] < 4.9
    for _ in range(3):
        budget = model.next_timeout()
        if budget >= 4.9:
            model.observe(observation(4.9))
            break
        model.observe(observation(budget, w.UNCERTAIN))
    assert model.next_interval() > initial["interval_s"]
    for seconds in ([4.9] * 10 + [5.5]) * 20:
        assert seconds < model.next_timeout()
        model.observe(observation(seconds))
    assert model.summary()["p50_ms"] == pytest.approx(4900)


def test_outage_backoff_and_recovery(stage, tmp_path):
    w = limb("aurora_witness")
    with limb("store").Journal(tmp_path / "body.db") as j:
        model = j.witness_model
        for i in range(20):
            j.probed(observation(1.1), i, "a")
        before = model.summary()
        for i in range(100):
            timeout, interval = model.next_timeout(), model.next_interval()
            j.probed(observation(timeout, w.UNCERTAIN), 20 + i, "a")
            assert j.event["state"] == w.UNCERTAIN
            assert model.next_timeout() == min(30, 2 * timeout)
            assert model.next_interval() == min(60, 2 * interval)
        assert model.summary()["samples"] == before["samples"]
        assert model.summary()["phi"] > before["phi"]
        j.checkpoint()  # no sensor tick yet
    with limb("store").Journal(tmp_path / "body.db") as j:
        assert j.witness_model.summary() == model.summary()
        status = limb("daemon").status(limb("store").diagnostics(j.db), KEY)
        assert status["witness_state"] == "unknown"
        assert status["witness_model"] == model.summary()
        j.probed(observation(1.1), 120, "a")
        assert j.event["state"] == w.ALIVE
        assert j.witness_model.next_timeout() == pytest.approx(before["timeout_s"])
        assert j.witness_model.next_interval() == pytest.approx(before["interval_s"])
        j.probed(observation(4.9, w.DOWN), 121, "a")
        assert j.witness_model.summary()["samples"] == 22
        assert j.witness_model.next_timeout() > 4.9


def test_sparse_ticks_bound_probe_replay_without_losing_history(stage, tmp_path):
    store = limb("store")
    path = tmp_path / "physiology.db"
    with store.Journal(path) as j:
        window = j.witness_model.WINDOW
        for i in range(window + 3):
            j.probed(observation(1 + i / window), i, "a")
        expected = j.witness_model.summary()
        tick = j.record(dict.fromkeys(store.CHANNELS), [0], 250, 150, "a", initial_dt=150)
        assert len(tick["witness_updates"]) <= window
    with store.Journal(path) as j:
        assert j.witness_model.summary() == expected


def test_legacy_checkpoint_upgrade_and_freshness(stage, tmp_path, monkeypatch):
    import hashlib

    store, daemon = limb("store"), limb("daemon")
    path = tmp_path / "physiology.db"
    y = dict.fromkeys(store.CHANNELS)
    with store.Journal(path) as j:
        j.record(y, [0], 98, 1, "a", initial_dt=1)
        j.checkpoint()
        # Recreate the old metadata format and its actual checksum, plus a tail.
        meta, data = j.db.execute("SELECT meta,data FROM checkpoint").fetchone()
        old = json.loads(meta)
        meta = store.encode(
            {k: old[k] for k in ("seq", "previous", "totals", "channels", "schema")}
        )
        with j.db:
            j.db.execute(
                "UPDATE checkpoint SET meta=?,digest=?",
                (meta, hashlib.sha256(meta + data).digest()),
            )
        j.record(y, [0], 99, 2, "a", initial_dt=1)
        state = j.learner.core.state_bytes()
        with j.db:
            for row in list(j.db.execute("SELECT * FROM ticks")):
                legacy = store.unpack(row)
                legacy.pop("witness_model", None)
                legacy.pop("witness_updates", None)
                legacy["witness"] = observation(2.43, seen=98)
                legacy["probe_mono"] = 1
                j.db.execute(
                    "UPDATE ticks SET data=?,digest=? WHERE seq=?", (*store.packed(legacy), row[0])
                )
        rows = list(j.db.execute("SELECT * FROM ticks ORDER BY seq"))
    with store.Journal(path) as j:
        with monkeypatch.context() as patch:
            patch.setattr(daemon.time, "time", lambda: 123)
            for tick in (store.last_tick(j.db), store.diagnostics(j.db)):
                status = daemon.status(tick, KEY)
                assert status["witness_state"] == "unknown"
                assert status["envelope"]["witness"]["state"] == "aurora_alive"
        assert j.learner.core.state_bytes() == state
        assert j.witness_model.summary()["samples"] == 0
        j.probed(observation(0.15), 3, "a")
        for i in range(3):
            j.record(y, [0], 100 + i, 3 + i, "a", initial_dt=1)
        tick = store.diagnostics(j.db)  # before periodic checkpoint
        assert tick["witness_model"]["samples"] == 1
        assert list(j.db.execute("SELECT * FROM ticks ORDER BY seq LIMIT 2")) == rows
    with store.Journal(path) as j:
        assert j.witness_model.summary()["samples"] == 1  # replay once per probe
        j.checkpoint()
        j.probed(observation(4.9, seen=103), 6, "a")
        j.checkpoint()  # no new tick since checkpoint
        expected = j.witness_model.summary()
        assert expected["samples"] == 2
    with store.Journal(path) as j:
        assert j.witness_model.summary() == expected
        tick = store.diagnostics(j.db)
        assert tick["seq"] == j.learner.core.ticks == 5
        horizon = tick["witness_model"]["stale_after_s"]
        assert horizon < expected["stale_after_s"]
        for delta, state in [(-0.01, "aurora_alive"), (0.01, "stale")]:
            monkeypatch.setattr(daemon.time, "time", lambda delta=delta: 100 + horizon + delta)
            status = daemon.status(tick, KEY)
            assert status["witness_state"] == state
            assert "witness_model" not in status["envelope"]


def test_watch_uses_updated_budgets(stage, tmp_path, monkeypatch):
    from types import SimpleNamespace

    daemon = limb("daemon")
    w = limb("aurora_witness")
    timeouts, sleeps = [], []
    replies = [observation(4.5), observation(13.5, w.UNCERTAIN), observation(4.5)]

    class Probe:
        def __init__(self, url, *, timeout):
            timeouts.append(timeout)

        async def sample(self):
            return replies[len(timeouts) - 1]

    async def sleep(delay):
        sleeps.append(delay)
        if len(sleeps) == len(replies):
            stop()
            await asyncio.Event().wait()

    async def exercise():
        nonlocal stop
        loop = asyncio.get_running_loop()

        def register(sig, callback):
            nonlocal stop
            stop = callback

        monkeypatch.setattr(loop, "add_signal_handler", register)
        monkeypatch.setattr(daemon, "Probe", Probe)
        monkeypatch.setattr(daemon.asyncio, "sleep", sleep)
        args = SimpleNamespace(
            sysfs_root=tmp_path,
            proc_root=tmp_path,
            health_url="http://localhost/health",
            health_timeout=None,
            health_interval=None,
            max_rows=20,
            once=False,
            interval=1,
        )
        await daemon.run(args, tmp_path / "body.db")

    stop = None
    asyncio.run(exercise())
    model = w.AdaptiveWitness()
    for reply, timeout, delay in zip(replies, timeouts, sleeps, strict=True):
        assert timeout == model.next_timeout()
        model.observe(reply)
        assert delay == model.next_interval()
    assert timeouts[2] > timeouts[1]
    assert sleeps[1] > sleeps[0] == sleeps[2]


SHADOW = "MAEZ_JETSON_PHYSIOLOGY_SHADOW"
KEY_FILE = "MAEZ_JETSON_PHYSIOLOGY_KEY_FILE"
ROUTE = "/body/jetson_physiology"
TAG = "[EXTERNAL JETSON WITNESS — quarantined limb observation, not lived memory]"


def recovery(**changes):
    return (
        dict(
            seq=3,
            state="aurora_alive",
            observed_at=100,
            boot_id="jetson.1",
            last_boot=BOOT,
            boot_changed=True,
            outage_start=90,
            outage_end=100,
            observed_seconds=9.8,
            crossed_session=False,
        )
        | changes
    )


def report(**changes):
    from core.body.jetson_physiology import CHANNELS

    return (
        dict(
            schema_version="jetson_physiology.v1",
            seq=1,
            ts=100,
            uptime_s=45,
            boot_id="jetson.1",
            stale_after_s=7.5,
            witness=observation(1),
            physiology=dict.fromkeys(CHANNELS) | {"VDD_IN_mw": 4500, "cpu_c": 40},
            witness_model=None,
            recent_transitions=[recovery()],
        )
        | changes
    )


def test_report_contract():
    from core.body import jetson_physiology as c

    signed = c.sign_report(report(), KEY)
    parsed = c.parse_report(signed, KEY, last_seq=0)
    assert parsed.recent_transitions == [recovery()]
    assert c.parse_report(signed, KEY, last_seq=1) is None
    assert c.parse_report(signed | {"ts": 101}, KEY, last_seq=0) is None
    assert c.parse_report(signed, KEY, last_seq=False) is None
    assert c.effective_report_freshness(parsed, received_at=155, now=162.5) == "fresh"
    assert c.effective_report_freshness(parsed, received_at=155, now=162.51) == "stale"
    assert c.effective_report_freshness(parsed, received_at=155, now=154) == "unknown"
    assert c.effective_report_freshness(None, received_at=None, now=0) == "unknown"
    for changes in (
        dict(text="raw"),
        dict(seq=True),
        dict(seq=2**63),
        dict(boot_id="not valid"),
        dict(boot_id="é"),
        dict(boot_id="X" * 65),
        dict(boot_id=""),
        dict(ts=-1),
        dict(uptime_s=float("inf")),
        dict(physiology={}),
        dict(witness={}),
        dict(stale_after_s=0),
        dict(stale_after_s=300.01),
        dict(witness_model={}),
        dict(recent_transitions=[recovery()] * 9),
        *(
            dict(recent_transitions=[recovery(**bad)])
            for bad in (
                dict(seq=0),
                dict(state="other"),
                dict(boot_changed=1),
                dict(crossed_session=0),
                dict(raw="text"),
                dict(last_boot="yesterday"),
                dict(observed_at=True),
                dict(observed_seconds=-1),
                dict(outage_start=None),
                dict(boot_id="x y"),
            )
        ),
    ):
        with pytest.raises(ValueError):
            c.sign_report(report(**changes), KEY)
        assert c.parse_report(signed | changes, KEY, last_seq=0) is None


@pytest.fixture
def configured(tmp_path, monkeypatch):
    monkeypatch.setenv("MAEZ_DATA", str(tmp_path))
    monkeypatch.setenv(SHADOW, "1")
    monkeypatch.setenv("MAEZ_OWNER_TIMEZONE", "America/Chicago")
    path = tmp_path / "key"
    path.write_bytes(KEY)
    path.chmod(0o600)
    monkeypatch.setenv(KEY_FILE, str(path))
    return path


def test_quarantine_key_scope_and_freshness(configured, tmp_path, monkeypatch):
    from core.body.jetson_physiology_store import JetsonPhysiologyStore
    from core.body.jetson_physiology import sign_report

    path = tmp_path / "custom.db"
    host = JetsonPhysiologyStore(db_path=path)
    signed = sign_report(report(), KEY)
    assert host.health_snapshot(now=100)["state"] == "unavailable"
    assert host.describe_external_witness(now=100) == ""
    assert not path.exists()
    link = tmp_path / "link"
    link.symlink_to(configured)
    for bad in (link, tmp_path / "missing"):
        monkeypatch.setenv(KEY_FILE, str(bad))
        assert host.ingest(signed, received_at=100).status == "misconfigured"
    monkeypatch.setenv(KEY_FILE, str(configured))
    configured.chmod(0o644)
    assert host.ingest(signed, received_at=100).status == "misconfigured"
    configured.chmod(0o600)
    configured.write_bytes(KEY[:-1])
    assert host.ingest(signed, received_at=100).status == "misconfigured"
    configured.write_bytes(KEY)
    assert host.ingest(signed, received_at=100).status == "accepted"
    host = JetsonPhysiologyStore(db_path=path)
    assert host.ingest(signed, received_at=110).status == "replay"
    assert host.health_snapshot(now=110)["state"] == "stale"
    assert host.health_snapshot(now=110)["age_seconds"] == 10
    fresh = host.describe_external_witness(now=105)
    assert TAG in fresh and "4.5 W" in fresh and "40 °C" in fresh
    assert "1970-01-01T00:01:30" in fresh and "-06:00" in fresh
    assert "boot_time changed" in fresh and "10 s" in fresh
    stale = host.describe_external_witness(now=110)
    assert "stale" in stale and "4.5 W" not in stale
    assert "1970-01-01" not in host.describe_external_witness(now=86501)
    assert host.ingest(sign_report(report(seq=2), KEY), received_at=111).status == "accepted"
    assert host.health_snapshot(now=111)["verified_transition_count"] == 1
    configured.write_bytes(KEY[::-1])
    assert host.describe_external_witness(now=112) == ""
    assert host.ingest(sign_report(report(), KEY[::-1]), received_at=112).status == "accepted"
    configured.write_bytes(KEY)
    assert host.ingest(signed, received_at=113).status == "replay"
    monkeypatch.setenv(SHADOW, "0")
    assert host.describe_external_witness(now=113) == ""
    assert host.ingest(signed, received_at=113).status == "disabled"


@pytest.fixture
def aurora(tmp_path, monkeypatch, configured):
    from unittest.mock import Mock
    import werkzeug.serving

    # Keep import-time action loggers and trust DB inside the fixture.
    monkeypatch.setenv("MAEZ_HOME", str(tmp_path))
    (tmp_path / "memory").mkdir()
    from daemon import maez_daemon as md

    d = md.MaezDaemon.__new__(md.MaezDaemon)
    d.boot_time, d.last_cycle_time, d.cycle_count = BOOT, BOOT, 1
    d.memory = Mock()
    d.memory.memory_stats.return_value = {}
    for name in (
        "_cycle_heartbeat_health",
        "_watchdog_health",
        "_camera_presence_health",
        "_desktop_presence_health",
        "_m1_staleness_health",
        "_m1_status_health",
        "_calendar_health",
        "_github_health",
        "_voice_continuity_health",
        "_body_health",
    ):
        setattr(d, name, Mock(return_value={}))
    d._health_status_from_reasoning_loop = Mock(return_value="alive")
    for name in (
        "_credential_health",
        "temporal_spine_health",
        "clinical_boundary_health",
        "successor_governance_health",
    ):
        monkeypatch.setattr(md, name, Mock(return_value={}))
    monkeypatch.setattr(
        md, "perception_snapshot", lambda: dict(cpu=dict(percent=0), ram=dict(percent=0))
    )
    capture = Mock(side_effect=RuntimeError("captured app"))
    with monkeypatch.context() as ctx:
        ctx.setattr(werkzeug.serving, "make_server", capture)
        with pytest.raises(RuntimeError, match="captured app"):
            d._run_health_server()
    return capture.call_args.args[2], d


def test_jetson_route_and_health(aurora, monkeypatch, configured):
    import time
    from core.body import jetson_physiology as c

    client = aurora[0].test_client()
    monkeypatch.setenv(SHADOW, "0")
    assert client.post(ROUTE).json == {"ok": False, "error": "disabled"}
    assert client.post(ROUTE).status_code == 404
    assert client.get("/health").json["jetson_physiology"]["state"] == "disabled"
    monkeypatch.setenv(SHADOW, "1")
    assert client.post(ROUTE, environ_base={"REMOTE_ADDR": "10.0.0.2"}).status_code == 403
    assert client.post(ROUTE, data=b"x" * 65537).status_code == 413
    for raw in (b"x" * 65536, b'{"a":1,"a":2}', b"[", b"null"):
        assert client.post(ROUTE, data=raw, content_type="application/json").status_code == 400
    signed = c.sign_report(report(), KEY)
    configured.chmod(0o644)
    assert client.post(ROUTE, json=signed).status_code == 503
    configured.chmod(0o600)
    assert client.post(ROUTE, json=signed | {"seq": 2}).status_code == 401
    reply = client.post(ROUTE, json=signed)
    assert reply.status_code == 200 and reply.json == {"ok": True, "seq": 1}
    assert client.post(ROUTE, json=signed).status_code == 409
    snap = client.get("/health").json["jetson_physiology"]
    assert snap["state"] == "fresh" and snap["last_seq"] == 1
    assert snap["latest_outage"]["observed_seconds"] == 9.8
    assert str(configured) not in str(snap) and "signature" not in snap
    later = time.time() + 8
    monkeypatch.setattr(time, "time", lambda: later)
    assert client.get("/health").json["jetson_physiology"]["state"] == "stale"


def test_publisher_target_and_key(stage, configured, monkeypatch):
    daemon = limb("daemon")
    url = "http://127.0.0.1:21435" + ROUTE
    configured.chmod(0o644)
    for extra in ([], ["--key-file", str(configured)]):
        monkeypatch.setattr(sys, "argv", ["daemon", "--publish-url", url, *extra])
        with pytest.raises(SystemExit):
            daemon.main()
    publisher = limb("publisher").Publisher
    publisher(url, KEY)
    publisher("http://[::1]:1234" + ROUTE, KEY)
    for target in (
        "http://192.168.1.1:1234",
        "http://user@127.0.0.1:1",
        "https://127.0.0.1:3",
        "http://localhost:1",
        "http://127.0.0.1",
        "http://127.0.0.1:0",
    ):
        with pytest.raises(ValueError):
            publisher(target + ROUTE, KEY)
    for suffix in ("?", "?x=1", "#abc", "/", "\n"):
        with pytest.raises(ValueError):
            publisher(url + suffix, KEY)


def test_publish_checkpoint_legacy_and_crash(stage, tmp_path):
    import hashlib

    store = limb("store")
    path = tmp_path / "physiology.db"
    with store.Journal(path) as j:
        j.record(report()["physiology"], [0], 100, 45, "j", initial_dt=1)
        j.checkpoint()
        meta, data = j.db.execute("SELECT meta,data FROM checkpoint").fetchone()
        old = json.loads(meta)
        old.pop("publish_seq", None)
        meta = store.encode(old)
        with j.db:
            j.db.execute(
                "UPDATE checkpoint SET meta=?,digest=?",
                (meta, hashlib.sha256(meta + data).digest()),
            )
    with store.Journal(path) as j:
        assert j.publish_seq == 0 and j.last["seq"] == 1
        assert j.reserve_publish_seq() == 1
    with store.Journal(path) as j:
        assert j.reserve_publish_seq() == 2 and j.learner.core.ticks == 1


def test_loopback_continuity(stage, aurora, tmp_path, monkeypatch):
    import time
    from threading import Thread
    from werkzeug.serving import make_server
    from core.body import runtime_presence as rp

    app, daemon = aurora
    probe = limb("aurora_witness")
    publisher = limb("publisher")
    journal = limb("store").Journal(tmp_path / "physiology.db")
    server = make_server("127.0.0.1", 0, app)
    port = server.server_port
    base = f"http://127.0.0.1:{port}"
    sender = publisher.Publisher(base + ROUTE, KEY)

    async def cycle(mono, state, accepted):
        model = journal.witness_model
        w = await probe.Probe(base + "/health", timeout=model.next_timeout()).sample()
        assert w["state"] == state
        journal.probed(w, mono, "jetson")
        journal.record(report()["physiology"], [0], time.time(), mono, "jetson", initial_dt=1)
        assert await sender.publish(journal, publication_s=1) is accepted

    def served(mono):
        with make_server("127.0.0.1", port, app) as srv:
            thread = Thread(target=srv.serve_forever, args=(0.01,), daemon=True)
            thread.start()
            try:
                asyncio.run(cycle(mono, "aurora_alive", True))
            finally:
                srv.shutdown()
                thread.join()

    server.server_close()
    with journal:
        served(1)
        asyncio.run(cycle(3, "unreachable_uncertain", False))
        daemon.boot_time = "2026-12-29T01:00:00+00:00"
        served(13)
        assert journal.event["boot_changed"] and journal.event["observed_seconds"] == 10
    snapshot = app.test_client().get("/health").json["jetson_physiology"]
    assert snapshot["last_seq"] == 3 and snapshot["verified_transition_count"] == 3
    assert snapshot["latest_outage"]["boot_changed"]
    assert snapshot["stale_after_s"] == journal.witness_model.summary()["stale_after_s"]
    assert (tmp_path / "memory/jetson_physiology_witness.db").exists()
    monkeypatch.setattr(rp, "_CURRENT", None)
    packet, receipt = rp.temporal_packet()
    assert receipt["external_jetson_witness"]["last_seq"] == 3
    for text in (rp.current_block(), packet):
        assert TAG in text and "boot_time changed" in text and "10 s" in text
        assert "power failed" not in text and "kernel crashed" not in text
    monkeypatch.setenv(SHADOW, "0")
    assert rp.current_block() == ""
    packet, receipt = rp.temporal_packet()
    assert TAG not in packet and "external_jetson_witness" not in receipt


def test_daemon_publishes_each_probe_without_blocking_ticks(
    stage, tmp_path, monkeypatch, configured
):
    from types import SimpleNamespace

    daemon = limb("daemon")
    publisher = limb("publisher")
    probes, sends = [], []
    ready = asyncio.Event()
    stop = None

    async def sample(self):
        probes.append(self.timeout)
        return observation(0.15, seen=100 + len(probes))

    async def post(self, signed):
        sends.append(signed)
        if len(sends) == 2:
            ready.set()
        await asyncio.Event().wait()  # A stuck POST must not block probing or ticks.

    async def sleep(delay):
        assert delay == 2
        if len(probes) == 1:
            while not sends:
                await original_sleep(0)
        else:
            await ready.wait()
            await original_sleep(0.06)
            stop()
            await asyncio.Event().wait()

    async def exercise():
        def register(sig, callback):
            nonlocal stop
            stop = callback

        monkeypatch.setattr(asyncio.get_running_loop(), "add_signal_handler", register)
        monkeypatch.setattr(daemon.Probe, "sample", sample)
        monkeypatch.setattr(publisher.Publisher, "_post", post)
        monkeypatch.setattr(daemon.asyncio, "sleep", sleep)
        args = SimpleNamespace(
            sysfs_root=tmp_path,
            proc_root=tmp_path,
            health_url="http://127.0.0.1:7/health",
            health_timeout=None,
            health_interval=None,
            max_rows=20,
            once=False,
            interval=0.01,
            publish_url="http://127.0.0.1:7" + ROUTE,
            key_file=configured,
        )
        return await asyncio.wait_for(daemon.run(args, tmp_path / "body.db"), 4)

    original_sleep = asyncio.sleep
    tick = asyncio.run(exercise())
    assert tick["seq"] >= 2 and [s["seq"] for s in sends] == [1, 2]
    assert [s["witness_model"]["samples"] for s in sends] == [1, 2]
    assert sends[0]["recent_transitions"] == sends[1]["recent_transitions"]


def test_clock_correction_and_crossed_session(configured):
    from core.body.jetson_physiology_store import JetsonPhysiologyStore
    from core.body.jetson_physiology import sign_report

    host = JetsonPhysiologyStore()
    crossed = recovery(crossed_session=True, observed_seconds=None)
    future = recovery(seq=5, observed_at=999, outage_end=999)
    data = report(recent_transitions=[crossed, future])
    assert host.ingest(sign_report(data, KEY), received_at=101).status == "accepted"
    assert host.health_snapshot(now=102)["latest_outage"] == future
    text, receipt = host.external_witness(now=102)
    assert "bounded" in text and "duration unknown" in text
    assert receipt["latest_outage"] == crossed
    assert host.describe_external_witness(now=102, window_hours=0).count("bounded") == 0


def test_publish_projection_and_physical_bound(stage, tmp_path):
    from core.body.jetson_physiology import parse_report

    publisher = limb("publisher").Publisher("http://127.0.0.1:21435" + ROUTE, KEY)
    with limb("store").Journal(tmp_path / "jetson.db") as journal:
        for i in range(11):
            state = "unreachable_uncertain" if i % 2 else "aurora_alive"
            journal.probed(observation(0.1, state, seen=100 + i), i, "jetson")
        journal.record(report()["physiology"], [0], 111, 11, "jetson", initial_dt=1)
        signed = publisher._report(journal, publication_s=300)
        parsed = parse_report(signed, KEY, last_seq=0)
        assert parsed.stale_after_s == parsed.witness_model["stale_after_s"] == 300
        assert [e["seq"] for e in parsed.recent_transitions] == list(range(4, 12))
        assert journal.db.execute("SELECT count(*) FROM events").fetchone() == (11,)


def test_atomic_rollback_and_history_bound(configured, tmp_path):
    import sqlite3
    from contextlib import closing
    from core.body.jetson_physiology import sign_report
    from core.body.jetson_physiology_store import JetsonPhysiologyStore

    path = tmp_path / "history.db"
    host = JetsonPhysiologyStore(path)

    def send(seq):
        events = [recovery(seq=8 * (seq - 1) + k) for k in range(1, 9)]
        return host.ingest(
            sign_report(report(seq=seq, recent_transitions=events), KEY), received_at=100
        ).status

    assert send(1) == "accepted"
    with closing(sqlite3.connect(path)) as db:
        db.execute("""CREATE TRIGGER fail BEFORE INSERT ON transitions
                      BEGIN SELECT RAISE(ABORT, 'injected'); END""")
        with pytest.raises(sqlite3.IntegrityError, match="injected"):
            send(2)
        assert host.health_snapshot(now=101)["last_seq"] == 1
        db.execute("DROP TRIGGER fail")
        for i in range(2, 34):
            assert send(i) == "accepted"
        assert db.execute("SELECT count(*),min(event_seq) FROM transitions").fetchone() == (256, 9)
    assert send(33) == "replay"


def test_model_rejection_and_stale_witness(stage, configured):
    from core.body.jetson_physiology import sign_report
    from core.body.jetson_physiology_store import JetsonPhysiologyStore

    summary = limb("aurora_witness").AdaptiveWitness().summary()
    summary.pop("sample_count")
    data = report(witness_model=summary, stale_after_s=summary["stale_after_s"])
    for change in (
        dict(phi=True),
        dict(timeout_s=0),
        dict(stale_after_s=1),
        dict(samples=0.5),
        dict(p95_ms="0"),
        dict(sample_count=0),
    ):
        with pytest.raises(ValueError):
            sign_report(data | {"witness_model": summary | change}, KEY)
    # Newly delivered physiology must not renew an old probe observation.
    host = JetsonPhysiologyStore()
    signed = sign_report(data | {"ts": 200}, KEY)
    assert host.ingest(signed, received_at=200).status == "accepted"
    snap = host.health_snapshot(now=201)
    assert snap["state"] == "fresh" and snap["witness_state"] == "stale"


def test_recovery_before_first_tick_never_republishes_previous_boot(stage, tmp_path):
    publisher = limb("publisher").Publisher("http://127.0.0.1:21435" + ROUTE, KEY)
    store = limb("store")
    db = tmp_path / "jetson.db"
    with store.Journal(db) as journal:
        journal.probed(observation(0.1, "unreachable_uncertain", seen=10), 55, "old")
        journal.record(report()["physiology"], [0], 10, 55, "old", initial_dt=1)
    with store.Journal(db) as journal:
        journal.probed(observation(0.1, seen=40), 2, "new")
        signed = publisher._report(journal, publication_s=1)
        assert signed["boot_id"] == "new" and signed["uptime_s"] == 2 and signed["ts"] == 40
        assert set(signed["physiology"].values()) == {None}
        assert signed["recent_transitions"][-1]["crossed_session"]
        assert signed["recent_transitions"][-1]["observed_seconds"] is None


def test_staged_cli_restarts_publish_over_loopback(stage, aurora, configured, tmp_path):
    from threading import Thread
    from werkzeug.serving import make_server

    app, _ = aurora
    put(tmp_path / "sys/kernel/random/boot_id", "fixture-boot")
    with make_server("127.0.0.1", 0, app) as server:
        base = f"http://127.0.0.1:{server.server_port}"
        thread = Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        try:
            cmd = [
                sys.executable,
                "-B",
                "-m",
                "jetson_physiology.daemon",
                "--once",
                "--state-dir",
                str(tmp_path),
                "--interval",
                "0.01",
                "--sysfs-root",
                str(tmp_path),
                "--proc-root",
                str(tmp_path),
                "--health-url",
                base + "/health",
                "--publish-url",
                base + ROUTE,
                "--key-file",
                str(configured),
            ]
            for seq in (1, 2):
                status = json.loads(subprocess.check_output(cmd, cwd=stage, timeout=6))
                assert status["envelope"]["schema_version"] == "jetson_physiology.v0"
                snap = app.test_client().get("/health").json["jetson_physiology"]
                assert snap["last_seq"] == seq and snap["jetson_boot_id"] == "fixture-boot"
                assert snap["verified_transition_count"] == 1
                assert snap["witness_state"] == "aurora_alive"
        finally:
            server.shutdown()
            thread.join()
