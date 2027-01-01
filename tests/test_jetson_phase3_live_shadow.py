"""Decision 24 / ADR 0029. Synthetic sensors, isolated state and loopback only."""

import ast
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import hashlib
import hmac
import ipaddress
import json
import os
from pathlib import Path
import shutil
import socket
import sqlite3
import stat
import subprocess
import sys
import sysconfig
from threading import Thread
from types import SimpleNamespace

import pytest

from core.body import jetson_physiology as receiver
from core.body.jetson_physiology_store import JetsonPhysiologyStore
from devices.jetson_physiology.jetson_physiology import daemon, publisher, store
from devices.jetson_physiology.jetson_physiology import innovation_filter as edge
from tests.test_jetson_physiology import (
    DEVICE,
    KEY,
    ROUTE,
    SHADOW,
    aurora as aurora,
    configured as configured,
    put,
    report,
    stage as stage,
)

FLAG = "MAEZ_JETSON_INNOVATION_SHADOW"
FILTER = Path("jetson_physiology/innovation_filter.py")
BOOT = "jetson-A"
LOOPBACK = str(ipaddress.IPv4Address(socket.INADDR_LOOPBACK))


def warm():
    model = edge.EdgeInnovationFilter(boot_id=BOOT)
    for i in range(65):
        assert model.step({"load1": 1.0}, i / 1000) is None
    return model


def signed(seq=1, boot=BOOT, *, key=KEY):
    event = warm().step({"load1": 7.0}, 1.0) | {"seq": seq, "boot_id": boot}
    subkey = hmac.digest(key, b"maez:jetson_innovation.v0", "sha256")
    return event | {"signature": edge.sign_innovation(event, subkey)}


@pytest.fixture
def host(configured, monkeypatch):
    monkeypatch.setenv(FLAG, "1")
    return JetsonPhysiologyStore()


def test_domain_separation_and_authentication_before_storage(host, monkeypatch):
    payload = signed()
    event = payload.copy()
    sig = event.pop("signature")
    comparisons = []
    compare = hmac.compare_digest

    def checked(left, right):
        comparisons.append((left, right))
        return compare(left, right)

    monkeypatch.setattr(hmac, "compare_digest", checked)
    assert receiver.verify_innovation_envelope(payload, KEY) == ("accepted", event)
    assert (sig, sig) in comparisons
    for bad in (
        payload | {"signature": edge.sign_innovation(event, KEY)},
        payload | {"signature": "é" * 64},
        payload | {"boot_id": "forged"},
        payload | {"seq": 99},
        payload | {"joint_innovation": 0.0},
    ):
        assert host.ingest(bad, received_at=100).status == "unauthorized"
    for bad in (
        payload | {"provenance": "OTHER"},
        payload | {"text": "forbidden"},
        payload | {"live_influence": 1},
        payload | {"seq": True},
        payload | {"channel_residuals": {"load1": float("nan")}},
    ):
        assert host.ingest(bad, received_at=100).status != "accepted"
    unknown = event | {"channel_residuals": {"unregistered": 1}}
    subkey = hmac.digest(KEY, b"maez:jetson_innovation.v0", "sha256")
    unknown["signature"] = edge.sign_innovation(unknown, subkey)
    assert host.ingest(unknown, received_at=100).status == "invalid"
    assert host.ingest(payload, received_at=-1).status == "invalid"
    assert not host.path.exists()
    assert host.ingest_innovation_cue(payload, received_at=101).status == "accepted"
    assert host.external_witness(now=101) == ("", {})


def test_append_only_boot_history_replay_and_key_rotation(host, configured):
    def send(seq, boot=BOOT, key=KEY):
        # Reopen for every delivery. Arrival order cannot depend on either clock.
        return JetsonPhysiologyStore().ingest(signed(seq, boot, key=key), received_at=100).status

    assert send(4) == "accepted"
    assert send(4) == send(3) == "replay"
    assert send(6) == "accepted"
    assert send(1, "jetson-B") == "accepted"
    assert send(1, "jetson-B") == send(7) == "replay"
    assert send(2, "jetson-B") == "accepted"
    assert host.innovation_status()["last_seq"] == 2
    assert host.innovation_status()["boot_id"] == "jetson-B"
    rows = host.recent_innovation_cues(limit=3)
    assert [(r["boot_id"], r["seq"]) for r in rows] == [
        ("jetson-B", 2),
        ("jetson-B", 1),
        (BOOT, 6),
    ]
    assert [r["previous_boot_id"] for r in rows] == [None, BOOT, None]
    assert all(r["provenance"] == "SENSED" and r["live_influence"] == 0 for r in rows)
    assert all("signature" not in r for r in rows)
    configured.write_bytes(KEY[::-1])
    assert host.recent_innovation_cues() == []
    assert send(1, key=KEY[::-1]) == "accepted"
    assert len(host.recent_innovation_cues()) == 1
    configured.write_bytes(KEY)
    assert send(8) == "replay"
    assert len(host.recent_innovation_cues()) == 4
    with closing(sqlite3.connect(host.path)) as db:
        assert db.execute(
            "SELECT count(*) FROM jetson_innovation_cues WHERE provenance='SENSED' "
            "AND live_influence=0"
        ).fetchone() == (5,)
        for sql in (
            "UPDATE jetson_innovation_cues SET seq=0",
            "DELETE FROM jetson_innovation_cues",
        ):
            with pytest.raises(sqlite3.IntegrityError):
                db.execute(sql)


@pytest.mark.parametrize("row_id, seq", [("id", "seq+1"), ("NULL", "seq")])
def test_replace_cannot_rewrite_cue_history(host, row_id, seq):
    assert host.ingest(signed(), received_at=100).status == "accepted"
    with closing(sqlite3.connect(host.path)) as db:
        # SQLite REPLACE can otherwise silently delete a row on either unique constraint.
        db.execute("PRAGMA recursive_triggers=OFF")
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(
                f"INSERT OR REPLACE INTO jetson_innovation_cues "
                f"SELECT {row_id}, key_id, 999, boot_id, {seq}, previous_boot_id, "
                "provenance, live_influence, envelope FROM jetson_innovation_cues"
            )
    assert host.innovation_status()["received_at"] == 100


def test_concurrent_replays_and_failed_insert_do_not_consume_sequence(host):
    payload = signed()
    with ThreadPoolExecutor(max_workers=4) as pool:
        outcomes = list(pool.map(lambda _: host.ingest(payload, received_at=90).status, range(4)))
    assert sorted(outcomes) == ["accepted", "replay", "replay", "replay"]
    with closing(sqlite3.connect(host.path)) as db:
        db.execute("""CREATE TRIGGER fail BEFORE INSERT ON jetson_innovation_cues
                      BEGIN SELECT RAISE(ABORT, 'injected'); END""")
        with pytest.raises(sqlite3.IntegrityError, match="injected"):
            host.ingest(signed(2), received_at=91)
        assert host.innovation_status()["last_seq"] == 1
        db.execute("DROP TRIGGER fail")
    assert host.ingest(signed(2), received_at=92).status == "accepted"


def test_busy_shadow_write_yields_shared_route_within_one_tick(host):
    payload = signed()
    assert host.ingest(payload, received_at=100).status == "accepted"
    with ThreadPoolExecutor(max_workers=1) as pool, closing(sqlite3.connect(host.path)) as db:
        db.execute("BEGIN IMMEDIATE")
        future = pool.submit(host.ingest, signed(2), received_at=101)
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            future.result(timeout=1)
    assert host.innovation_status()["last_seq"] == 1
    assert host.ingest(signed(2), received_at=102).status == "accepted"


def test_only_authenticated_bytes_survive_a_caller_mutation(host, monkeypatch):
    payload = signed()
    expected = payload["channel_residuals"].copy()
    connect = sqlite3.connect

    def change_at_open(*args, **kwargs):
        payload["channel_residuals"]["load1"] = 999.0
        return connect(*args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(sqlite3, "connect", change_at_open)
        assert host.ingest(payload, received_at=100).status == "accepted"
    assert host.recent_innovation_cues()[0]["channel_residuals"] == expected


def test_read_only_bounded_shadow_leaves_witness_unchanged(host, configured, monkeypatch):
    assert host.recent_innovation_cues() == []
    assert host.innovation_status()["state"] == "unavailable"
    assert not host.path.exists()
    heartbeat = receiver.sign_report(report(recent_transitions=[]), KEY)
    assert host.ingest(heartbeat, received_at=100).status == "accepted"
    before = host.external_witness(now=101)
    for seq in range(1, 103):
        assert host.ingest(signed(seq), received_at=200).status == "accepted"
    assert host.external_witness(now=101) == before
    assert len(host.recent_innovation_cues(limit=10000)) == 100
    assert host.recent_innovation_cues(limit=-1) == []
    assert host.recent_innovation_cues(limit=1)[0]["seq"] == 102
    configured.chmod(0o644)
    assert host.ingest(signed(103), received_at=200).status == "misconfigured"
    assert host.recent_innovation_cues() == []
    configured.chmod(0o600)
    for flag in (FLAG, SHADOW):
        with monkeypatch.context() as patch:
            patch.setenv(flag, "0")
            assert host.ingest_innovation_cue(signed(103), received_at=201).status == "disabled"
            assert host.recent_innovation_cues() == []
            assert host.innovation_status()["state"] == "disabled"
    assert host.innovation_status()["last_seq"] == 102


def args_for(root, *, once=True):
    put(root / "sys/kernel/random/boot_id", BOOT)
    put(root / "loadavg", 7)
    return SimpleNamespace(
        sysfs_root=root,
        proc_root=root,
        once=once,
        max_rows=100,
        interval=1.0,
        health_url=None,
        health_timeout=None,
        health_interval=None,
        innovation_state=root / "filter.json",
    )


@pytest.mark.parametrize("flag", [None, "0"])
def test_off_exact_legacy_bytes_no_filter_or_new_table(tmp_path, configured, monkeypatch, flag):
    if flag is None:
        monkeypatch.delenv(FLAG, raising=False)
    else:
        monkeypatch.setenv(FLAG, flag)
    args = args_for(tmp_path)
    clock = iter([4.0, 5.0, 5.0])
    monkeypatch.setattr(daemon, "monotonic", lambda: next(clock))
    monkeypatch.setattr(daemon, "time", SimpleNamespace(time=lambda: 100.0))
    for name in ("load", "__init__", "step"):
        monkeypatch.setattr(edge.EdgeInnovationFilter, name, lambda *a, **kw: pytest.fail("filter"))
    posts = []

    async def post(payload):
        posts.append(store.encode(payload))
        return True

    sender = publisher.Publisher(f"http://{LOOPBACK}:1{ROUTE}", KEY)
    monkeypatch.setattr(sender, "_post", post)
    tick = asyncio.run(daemon.run(args, tmp_path / "body.db", publisher=sender))
    local = store.encode(daemon.status(tick, KEY)["envelope"])
    # Golden SHA-256 over the b700ef2f v0 status and v1 POST at ts=100, BOOTTIME=5.
    assert [hashlib.sha256(b).hexdigest() for b in [local, *posts]] == [
        "6a5263506bdba677f4e93912ca03f6ed460f84712f37ccb2974fa618d3b10fe9",
        "dacc8b43eeff37368c3e786e58e93dba39c976eb3d3609ab88686ab85b0c7b34",
    ]
    assert not args.innovation_state.exists()
    host = JetsonPhysiologyStore()
    assert host.ingest(json.loads(posts[0]), received_at=100).status == "accepted"
    with closing(sqlite3.connect(host.path)) as db:
        assert {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")} == {
            "high_water",
            "latest",
            "transitions",
        }


@pytest.fixture
def endpoint(aurora):
    from werkzeug.serving import make_server

    app, _ = aurora
    with make_server(LOOPBACK, 0, app) as server:
        thread = Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        try:
            yield f"http://{LOOPBACK}:{server.server_port}{ROUTE}"
        finally:
            server.shutdown()
            thread.join()


def test_cli_loopback_filter_resume_reboot_and_real_aurora_route(
    tmp_path,
    aurora,
    configured,
    host,
    endpoint,
):
    args = args_for(tmp_path)
    warm().save(args.innovation_state)
    for seq, value in enumerate([7, 7, 1, 1, 1], 1):
        put(tmp_path / "loadavg", value)
        if seq == 5:
            put(tmp_path / "sys/kernel/random/boot_id", "jetson-B")
        # Exercise explicit CLI opt-in and then environment-only restarts.
        env = os.environ.copy()
        cmd = [
            sys.executable,
            "-B",
            "-m",
            "jetson_physiology.daemon",
            "--once",
            "--interval",
            "0.01",
            "--state-dir",
            str(tmp_path),
            "--proc-root",
            str(tmp_path),
            "--sysfs-root",
            str(tmp_path),
            "--publish-url",
            endpoint,
            "--key-file",
            str(configured),
            "--innovation-state",
            str(args.innovation_state),
        ]
        if seq == 1:
            env.pop(FLAG)
            cmd.append("--innovation-shadow")
        status = json.loads(subprocess.check_output(cmd, cwd=DEVICE, env=env, timeout=8))
        assert status["envelope"]["schema_version"] == "jetson_physiology.v0"
        assert host.health_snapshot()["last_seq"] == seq
        model = edge.EdgeInnovationFilter.load(args.innovation_state)
        if seq == 5:
            assert (model.boot_id, model.ticks, model.seq) == ("jetson-B", 1, 0)
        else:
            latest = host.recent_innovation_cues(limit=1)[0]
            assert latest["seq"] == model.seq == seq
            assert latest["ts_boottime"] == status["mono"] == model.last_time
            assert (
                latest["state_sha256"]
                == hashlib.sha256(store.encode(model.to_state_dict())).hexdigest()
            )
    assert [r["event_kind"] for r in reversed(host.recent_innovation_cues())] == [
        "impulse",
        "regime_shift",
        "impulse",
        "recovery",
    ]
    client = aurora[0].test_client()
    assert client.post(ROUTE, json=signed(4)).status_code == 409
    assert client.post(ROUTE, json=signed(5) | {"seq": 6}).status_code == 401
    assert host.innovation_status()["last_seq"] == 4
    assert "innovation" not in json.dumps(host.health_snapshot())


def test_quiet_shutdown_and_default_checkpoint(tmp_path, monkeypatch):
    args = args_for(tmp_path)
    args.innovation_state = None
    args.interval = 0.01
    monkeypatch.setenv(FLAG, "1")
    for i in (1, 2):
        tick = asyncio.run(daemon.run(args, tmp_path / "body.db"))
        restored = edge.EdgeInnovationFilter.load(tmp_path / "innovation.json")
        assert (restored.ticks, restored.seq, restored.boot_id) == (i, 0, BOOT)
        assert restored.last_time == tick["mono"]


def test_stage_includes_innovation_filter_verbatim(stage):
    staged = stage / FILTER
    assert staged.is_file() and not staged.is_symlink()
    assert stat.S_IMODE(staged.stat().st_mode) == 0o644
    assert staged.read_bytes() == (DEVICE / FILTER).read_bytes()


def run_staged_once(stage, tmp_path, configured, endpoint):
    args_for(tmp_path)
    env = os.environ.copy()
    env.pop(FLAG, None)  # Only the Aurora fixture should inherit the host opt-in.
    # Include NumPy without processing editable-checkout .pth files.
    env["PYTHONPATH"] = os.pathsep.join((str(stage), sysconfig.get_path("purelib")))
    return subprocess.run(
        [
            sys.executable,
            "-SB",
            "-m",
            "jetson_physiology.daemon",
            "--once",
            "--innovation-shadow",
            "--state-dir",
            str(tmp_path),
            "--proc-root",
            str(tmp_path),
            "--sysfs-root",
            str(tmp_path),
            "--key-file",
            str(configured),
            "--interval",
            "0.01",
            "--publish-url",
            endpoint,
        ],
        cwd=stage,
        env=env,
        capture_output=True,
        timeout=8,
        check=True,
    )


def test_staged_cli_publishes_authenticated_innovation(stage, tmp_path, configured, host, endpoint):
    warm().save(tmp_path / "innovation.json")
    result = run_staged_once(stage, tmp_path, configured, endpoint)
    assert not result.stderr
    assert receiver.parse_envelope(json.loads(result.stdout)["envelope"], KEY, last_seq=0)
    assert host.health_snapshot()["last_seq"] == 1
    # Aurora re-verifies each stored signature with the derived key on read.
    (cue,) = host.recent_innovation_cues()
    assert cue["schema_version"] == "jetson_innovation.v0"
    assert (cue["boot_id"], cue["seq"], cue["event_kind"]) == (BOOT, 1, "impulse")
    assert cue["provenance"] == "SENSED" and cue["live_influence"] == 0


def test_stage_without_optional_filter_preserves_sampler(
    stage, tmp_path, configured, host, endpoint
):
    incomplete = shutil.copytree(stage, tmp_path / "incomplete")
    (incomplete / FILTER).unlink()
    result = run_staged_once(incomplete, tmp_path, configured, endpoint)
    assert host.health_snapshot()["last_seq"] == 1
    assert host.recent_innovation_cues() == []
    assert b"innovation_filter.py" in result.stderr
    assert receiver.parse_envelope(json.loads(result.stdout)["envelope"], KEY, last_seq=0)
    assert not (tmp_path / "innovation.json").exists()


@pytest.mark.parametrize("kind", ["fifo", "sparse", "symlink"])
def test_bad_state_path_cannot_block_sampler_before_first_tick(tmp_path, monkeypatch, kind):
    args = args_for(tmp_path)
    args.innovation_shadow = True
    args.interval = 0.01
    path = args.innovation_state
    if kind == "fifo":
        os.mkfifo(path)
    elif kind == "sparse":
        with path.open("wb") as stream:
            stream.truncate(2 * 1024**2)
    else:
        path.symlink_to(tmp_path / "loadavg")
    monkeypatch.setattr(
        edge.EdgeInnovationFilter,
        "load",
        lambda *a: pytest.fail("unsafe unbounded read"),
    )
    tick = asyncio.run(daemon.run(args, tmp_path / "body.db"))
    assert tick["seq"] == 1


@pytest.mark.parametrize("fault", ["save", "corrupt", "no_boot"])
def test_checkpoint_fault_cannot_publish_or_break_heartbeat(tmp_path, monkeypatch, fault, caplog):
    args = args_for(tmp_path)
    args.innovation_shadow = True
    args.interval = 0.01
    warm().save(args.innovation_state)
    attempts = []

    def fail_save(self, path):
        attempts.append(self.seq)
        raise OSError("disk full")

    if fault == "corrupt":
        args.innovation_state.write_bytes(b"broken")
    elif fault == "no_boot":
        (tmp_path / "sys/kernel/random/boot_id").unlink()
    else:
        monkeypatch.setattr(edge.EdgeInnovationFilter, "save", fail_save)
    original = args.innovation_state.read_bytes()
    sender = publisher.Publisher(f"http://{LOOPBACK}:1{ROUTE}", KEY)
    posts = []

    async def post(payload):
        posts.append(payload["schema_version"])
        return True

    monkeypatch.setattr(sender, "_post", post)
    asyncio.run(daemon.run(args, tmp_path / "body.db", publisher=sender))
    assert posts == ["jetson_physiology.v1"]
    assert attempts == ([1] if fault == "save" else [])
    assert args.innovation_state.read_bytes() == original
    assert "innovation" in caplog.text.lower()


def test_stalled_cue_does_not_block_sampling_or_heartbeat(tmp_path, monkeypatch):
    args = args_for(tmp_path, once=False)
    args.innovation_shadow = True
    args.interval = 0.01
    warm().save(args.innovation_state)
    sender = publisher.Publisher(f"http://{LOOPBACK}:1{ROUTE}", KEY)
    heartbeats, cues = [], []

    async def exercise():
        stop = None
        sampled = asyncio.Event()
        read = daemon.Sensors.read
        reads = 0

        def observe(sensor):
            nonlocal reads
            reads += 1
            if reads == 3:
                sampled.set()
            return read(sensor)

        async def next_probe(_delay):
            # Release a second heartbeat only after sensing has continued
            # across the blocked first cue and the queued regime shift.
            if sampled.is_set():
                await asyncio.Event().wait()
            await sampled.wait()

        def register(sig, callback):
            nonlocal stop
            stop = callback

        async def post(payload):
            if payload["schema_version"] == edge.SCHEMA_VERSION:
                assert edge.EdgeInnovationFilter.load(args.innovation_state).seq >= payload["seq"]
                cues.append(payload["seq"])
                await asyncio.Event().wait()
            heartbeats.append(payload["seq"])
            if len(heartbeats) == 2:
                stop()
            return True

        monkeypatch.setattr(asyncio.get_running_loop(), "add_signal_handler", register)
        monkeypatch.setattr(daemon.Sensors, "read", observe)
        monkeypatch.setattr(daemon.asyncio, "sleep", next_probe)
        monkeypatch.setattr(sender, "_post", post)
        return await asyncio.wait_for(daemon.run(args, tmp_path / "body.db", publisher=sender), 3)

    tick = asyncio.run(exercise())
    model = edge.EdgeInnovationFilter.load(args.innovation_state)
    assert heartbeats == [1, 2] and cues == [1]
    assert tick["seq"] >= 3 and model.ticks == tick["seq"] + 65 and model.seq == 2


def test_bounded_cue_backlog_and_transport_failure(monkeypatch):
    sender = publisher.Publisher(f"http://{LOOPBACK}:1{ROUTE}", KEY)
    seen = []

    async def post(payload):
        seen.append(payload["seq"])
        if len(seen) == 1:
            raise OSError("unreachable")
        return True

    monkeypatch.setattr(sender, "_post", post)

    async def exercise():
        event = warm().step({"load1": 7.0}, 1.0)
        admitted = [
            n for n in range(1, 101) if sender.enqueue_innovation(event | {"seq": n}, timeout=1.0)
        ]
        assert 1 < len(admitted) < 100
        await asyncio.wait_for(sender.finish_innovations(drain=True), 2)
        assert seen == admitted

    asyncio.run(exercise())


def test_python310_syntax():
    for module in (daemon, publisher, receiver):
        ast.parse(Path(module.__file__).read_text(), feature_version=(3, 10))


def test_publisher_requires_canonical_native_loopback_without_ip_literals():
    ipv6 = ipaddress.IPv6Address(1)
    mapped = ipaddress.IPv6Address(f"::ffff:{LOOPBACK}")
    for addr in (LOOPBACK, f"[{ipv6}]"):
        publisher.Publisher(f"http://{addr}:1{ROUTE}", KEY)
    for addr in (
        ipaddress.IPv4Address(socket.INADDR_LOOPBACK + 1),
        f"[{ipv6}%lo]",
        f"[{ipv6.exploded}]",
        f"[{mapped}]",
    ):
        with pytest.raises(ValueError):
            publisher.Publisher(f"http://{addr}:1{ROUTE}", KEY)
    tree = ast.parse(Path(publisher.__file__).read_text(), feature_version=(3, 10))
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            with pytest.raises(ValueError):
                ipaddress.ip_address(node.value.strip("[]"))


def test_v1_checkpoint_recalibrates_without_reusing_sequence(tmp_path):
    path = tmp_path / "innovation.json"
    model = warm()
    assert model.step({"load1": 7}, 1)["seq"] == 1
    state = model.to_state_dict()
    state["schema_version"] = "jetson_innovation_state.v1"
    row = state["channels"]["load1"]
    for key in set(row) - set(
        "level previous seen pairs support power cross rho variance tail_mass tail_excess "
        "up down pending origin origin_limit".split()
    ):
        del row[key]

    def write_legacy():
        packet = {"state": state, "sha256": hashlib.sha256(edge._canonical(state)).hexdigest()}
        path.write_bytes(edge._canonical(packet))

    write_legacy()
    with pytest.raises(ValueError):
        edge.EdgeInnovationFilter.from_state_dict(state)
    shadow = daemon._InnovationShadow(path, BOOT)
    assert shadow.model.channels == {}
    assert shadow.model.tokens == state["tokens"]
    for t in range(2, 67):
        assert shadow.model.step({"load1": 7}, t) is None
    assert shadow.model.step({"load1": 1}, 67)["seq"] == 2
    asyncio.run(shadow.checkpoint())
    assert json.loads(path.read_bytes())["state"]["schema_version"] == "jetson_innovation_state.v2"

    row["variance"] = -1
    write_legacy()
    with pytest.raises(ValueError):
        edge.EdgeInnovationFilter.load(path)
