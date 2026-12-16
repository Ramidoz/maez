"""Slice 4. Synthetic status, disposable account DB, no calls to running services."""

from contextlib import ExitStack
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    for name in ("MAEZ_DATA", "MAEZ_HOME", "MAEZ_CONFIG", "MAEZ_CACHE"):
        monkeypatch.setenv(name, str(tmp_path))
    monkeypatch.setenv("MAEZ_IPHONE_INGEST_TOKEN", "test-only")
    monkeypatch.setenv("MAEZ_SECRETS_DISABLE_NEW_LOADER", "1")
    monkeypatch.setenv("MAEZ_PLASTIC_BODY_ENABLED", "0")


JOB = "proc-0123456789abcdef"
SECRET = "DO-NOT-EXPOSE"


def frame(cycle=120, target=30):
    return dict(
        cycle_count=cycle,
        stage="cycle_sleep",
        sensory=dict(
            total_steps=430,
            observable_channels=5,
            registered_channels=8,
            last_channel="net_flow",
            last_surprise_pct=0.34,
            absence_surprise_pct=0.16,
            elapsed_since_last_s=1.7,
            ring=dict(
                current_bytes=45, max_bytes=512, dropped_total=7, dropped_unattended=2, raw=SECRET
            ),
            chat=SECRET,
        ),
        regulator=dict(
            target_cycle_s=target,
            workshop_cpu_quota_pct=72.5,
            plastic_torch_threads=2,
            background_duty=0.92,
            bus_poll_s=2.5,
            mode="control",
            reward=10,
            gpu_temp_c=45,
            gpu_headroom_c=38,
            strain=0.12,
            consolidation_pressure=0.63,
            secrets=SECRET,
        ),
        jobs=[
            dict(process_id=JOB, status="running", bytes=60, stdout=SECRET, filename=SECRET),
            dict(process_id="proc-aaaaaaaaaaaaaaaa", status="exited", bytes=3, tail=SECRET),
        ],
        learning=dict(
            attention_updates=48,
            recall_updates=36,
            recent_wake_posture="quiet",
            dream=SECRET,
            chat=SECRET,
        ),
    )


@pytest.mark.parametrize("target", [8.0, 30.0, 60.0])
def test_cadence_based_age_and_terminal_shutdown(tmp_path, target):
    from core.infra.presence import PresencePublisher, read_presence, snapshot_path

    path = snapshot_path()
    assert path == tmp_path / "memory/plastic/presence_snapshot.json"
    assert read_presence()["state"] == "offline" and not path.parent.exists()
    publisher = PresencePublisher()
    publisher.publish(**frame(target=target), now=1000)
    raw = json.loads(path.read_bytes())
    assert raw["state"] == "live" and raw["heartbeat_ts"] == 1000
    assert raw["regulator"]["mode"] == "neutral"
    assert raw["workshop"]["running_count"] == raw["workshop"]["recent_count"] == 1
    assert raw["workshop"]["jobs"][0] == dict(process_id=JOB, status="running", bytes=60)
    assert raw["sensory"]["ring"]["dropped_unattended"] == 2
    assert SECRET not in path.read_text() and "reward" not in path.read_text()
    assert path.stat().st_mode & 0o777 == 0o600
    stale_at = max(20, 2 * target)
    offline_at = max(120, 5 * target)
    for age, status, freshness in (
        (0, "live", "fresh"),
        (stale_at - 0.1, "live", "fresh"),
        (stale_at, "stale", "stale"),
        (offline_at - 0.1, "stale", "stale"),
        (offline_at, "offline", "offline"),
    ):
        view = read_presence(now=1000 + age)
        assert (view["state"], view["freshness"]) == (status, freshness)
        assert view["age_s"] == pytest.approx(age)
    assert read_presence(now=999)["state"] != "live"
    assert read_presence(now=1000 + offline_at)["stage"] == "unknown"
    publisher.close(now=1001)
    publisher.publish(**frame(121), now=1002)
    assert read_presence(now=1002)["state"] == "offline"
    assert read_presence(now=1002)["cycle_count"] == 120
    assert read_presence(now=1002)["stage"] == "stopped"


@pytest.mark.parametrize(
    "stage,observed,stale_at,offline_at",
    [
        ("reasoning", 8, 120, 120),
        ("reasoning", 45, 120, 225),
        ("cycle_sleep", 45, 90, 225),
    ],
)
def test_reasoning_and_measured_period_extend_short_cadence(stage, observed, stale_at, offline_at):
    from core.health.metacognitive_watchdog import WatchdogConfig
    from core.infra.presence import PresencePublisher, read_presence

    assert WatchdogConfig.velocity_max_seconds == 120
    pub = PresencePublisher()
    pub.publish(**dict(frame(target=8), stage=stage), observed_cycle_s=observed, now=1000)
    for age in (45, 90, 119.99, 120, offline_at - 0.1, offline_at):
        result = read_presence(now=1000 + age)
        if age < offline_at:
            assert result["observed_cycle_s"] == observed
            assert result["stage"] == stage
            assert result["state"] == ("live" if age < stale_at else "stale")
        else:
            assert result["state"] == "offline"
    pub.close(now=1001)
    assert read_presence(now=1001)["state"] == "offline"


def test_presence_browser_titles_are_excluded_before_screen_capture():
    from core.vision_contract.screen_exclusion import active_window_preflight_reason

    for separator in ("—", "·"):
        title = f"Maez {separator} Presence - Chromium"
        assert (
            active_window_preflight_reason({"class": "chromium", "title": title})
            == "sensitive_window"
        )
    assert active_window_preflight_reason({"class": "chromium", "title": "Presence"}) is None


def test_startup_supersedes_previous_heartbeat_and_respects_test_guard():
    from daemon.maez_daemon import MaezDaemon
    from core.infra.presence import PresencePublisher, read_presence, snapshot_path

    daemon = object.__new__(MaezDaemon)
    daemon._start_presence()
    assert daemon._presence is None and not snapshot_path().exists()
    PresencePublisher().publish(**frame())
    assert read_presence()["state"] == "live"
    with patch("core.plastic.bridge.live_plastic_active", return_value=True):
        daemon._start_presence()
    assert read_presence()["stage"] == "starting"
    assert read_presence()["state"] == "offline"
    daemon._presence.publish(**frame(1))
    assert read_presence()["cycle_count"] == 1


def test_atomic_replace_never_tears_or_loses_previous_on_error(monkeypatch):
    from core.infra.presence import PresencePublisher, read_presence, snapshot_path

    pub = PresencePublisher()
    pub.publish(**frame(1))
    path = snapshot_path()
    original = os.replace

    def intercept(src, dst):
        assert Path(src).parent == path.parent and Path(dst) == path
        assert read_presence()["cycle_count"] == 1
        assert json.loads(Path(src).read_bytes())["cycle_count"] == 2
        raise OSError("full")

    monkeypatch.setattr(os, "replace", intercept)
    with pytest.raises(OSError):
        pub.publish(**frame(2))
    assert list(path.parent.iterdir()) == [path]
    monkeypatch.setattr(os, "replace", original)
    pub.publish(**frame(3))
    assert read_presence()["cycle_count"] == 3


def test_reader_rejects_corruption_links_and_unbounded_input(tmp_path):
    from core.infra.presence import read_presence, snapshot_path

    path = snapshot_path()
    path.parent.mkdir(parents=True)
    for raw in (
        b"{",
        b"[]",
        b"{}",
        b"null",
        b"\xff",
        b" " * 80000,
        b'{"state":"live","heartbeat_ts":NaN}',
    ):
        path.write_bytes(raw)
        assert read_presence()["state"] == "offline"
    path.unlink()
    path.symlink_to(tmp_path / "unrelated")
    assert read_presence()["state"] == "offline"
    path.unlink()
    os.mkfifo(path)
    assert read_presence()["state"] == "offline"


def test_closed_vocabulary_on_both_sides_of_disk():
    from core.infra.presence import PresencePublisher, read_presence, snapshot_path

    f = frame()
    f["stage"] = SECRET
    f["sensory"].update(last_channel=SECRET, last_surprise_pct=float("nan"), total_steps=True)
    f["regulator"].update(mode=SECRET, gpu_temp_c=SECRET, background_duty=float("inf"))
    f["learning"].update(recent_wake_posture=SECRET, recall_updates=SECRET)
    f["jobs"] += [
        dict(process_id=JOB + "\n" + SECRET, status="running", bytes=7),
        dict(process_id=JOB, status=SECRET, bytes=1),
    ]
    PresencePublisher().publish(**f)
    raw = snapshot_path().read_text()
    assert SECRET not in raw and "NaN" not in raw and "Infinity" not in raw
    result = read_presence()
    assert result["sensory"]["total_steps"] is None and result["regulator"]["gpu_temp_c"] is None
    assert len(result["workshop"]["jobs"]) == 2
    dirty = json.loads(raw)
    dirty.update(unexpected=SECRET, stage=SECRET)
    dirty["regulator"]["mode"] = SECRET
    dirty["workshop"]["jobs"][0].update(tail=SECRET, bytes=SECRET)
    snapshot_path().write_text(json.dumps(dirty))
    assert SECRET not in json.dumps(read_presence())


@pytest.fixture
def web(tmp_path):
    from skills import user_accounts

    store = user_accounts.UserAccounts(str(tmp_path / "users.db"))
    with store._conn() as db:
        for cookie, owner in (("owner", 1), ("guest", 0)):
            db.execute(
                "INSERT INTO users(uuid,username,password_hash,web_token,web_owner,last_seen,created_at) VALUES(?,?,?,?,?,42,1)",
                (cookie, cookie, "x", cookie, owner),
            )
    spec = importlib.util.spec_from_file_location(
        "presence_web_test", Path(user_accounts.__file__).with_name("web_interface.py")
    )
    wi = importlib.util.module_from_spec(spec)
    with patch.object(user_accounts, "UserAccounts", return_value=store):
        spec.loader.exec_module(wi)
    return wi, wi.app.test_client()


REMOTE = {"REMOTE_ADDR": "203.0.113.24"}


@pytest.mark.parametrize("url", ["/presence", "/api/presence"])
def test_owner_gate_same_loopback_and_cookie_rules_no_query_bypass(web, url):
    wi, c = web
    assert c.get(url).status_code == 200
    bad = c.get(
        url + "?web_token=owner&test_t=1",
        environ_overrides=REMOTE,
        headers={"X-Forwarded-For": "127.0.0.1"},
    )
    assert bad.status_code == 401 and b"owner_auth_required" in bad.data
    c.set_cookie(wi.AUTH_COOKIE, "guest")
    assert c.get(url).status_code == 401
    c.set_cookie(wi.AUTH_COOKIE, "owner")
    for response in (c.get(url, environ_overrides=REMOTE), bad):
        assert "no-store" in response.headers["Cache-Control"]
        assert "frame-ancestors 'none'" in response.headers["Content-Security-Policy"]
        assert response.headers["Referrer-Policy"] == "no-referrer"
        assert "Set-Cookie" not in response.headers
    assert c.get(url, environ_overrides=REMOTE).status_code == 200
    assert c.post(url).status_code == 405
    assert (
        "Access-Control-Allow-Origin"
        not in c.get(url, headers={"Origin": "http://localhost:9999"}).headers
    )
    with wi.accounts._conn() as db:
        db.execute("UPDATE users SET web_owner=0")
    assert c.get(url, environ_overrides=REMOTE).status_code == 401
    assert c.get(url).status_code == 200


def test_template_and_json_are_passive_even_for_authenticated_polling(web, tmp_path):
    from core.infra.presence import PresencePublisher, snapshot_path
    from core.plastic import attention_controller, body_regulator, event_bus, recall_ranker
    from core.self_dev import living_workshop
    from core.routing import brain_gateway

    wi, c = web
    c.set_cookie(wi.AUTH_COOKIE, "owner")
    PresencePublisher().publish(**frame())
    path = snapshot_path()
    raw = json.loads(path.read_text())
    raw["workshop"]["jobs"][0].update(stdout=SECRET, web_tainted=True)
    raw["learning"]["chat"] = SECRET
    path.write_text(json.dumps(raw))

    def files():
        return {
            p: (p.stat().st_mtime_ns, p.read_bytes()) for p in tmp_path.rglob("*") if p.is_file()
        }

    before = files()
    with ExitStack() as patches:
        spies = []
        for obj, name in (
            (wi.accounts, "update_last_seen"),
            (wi, "_append_analytics_event"),
            (wi, "_daemon_health"),
            (event_bus, "get_live_event_bus"),
            (event_bus.BodyEventBus, "publish"),
            (event_bus.BodyEventBus, "tick"),
            (event_bus.BodyEventBus, "__init__"),
            (living_workshop.LivingWorkshop, "__init__"),
            (living_workshop.SUPERVISOR, "snapshot"),
            (body_regulator.BodyRegulator, "__init__"),
            (body_regulator.BodyRegulator, "step"),
            (attention_controller.AttentionController, "decide"),
            (attention_controller.AttentionController, "_apply_step_locked"),
            (recall_ranker, "get_live_recall_ranker"),
            (wi, "MemoryManager"),
        ):
            spies.append(
                patches.enter_context(patch.object(obj, name, side_effect=AssertionError(name)))
            )
        spies.append(patches.enter_context(patch.object(brain_gateway, "GATEWAY")))
        html = c.get("/presence", environ_overrides=REMOTE)
        assert html.mimetype == "text/html" and html.status_code == 200
        assert b"/api/presence" in html.data and b"prefers-reduced-motion" in html.data
        assert b"maez_analytics" not in html.data and b"<script src=" not in html.data
        assert b"innerHTML" not in html.data and SECRET.encode() not in html.data
        for _ in range(6):
            response = c.get("/api/presence", environ_overrides=REMOTE)
            assert response.status_code == 200 and response.is_json
            assert SECRET.encode() not in response.data and b"web_tainted" not in response.data
            data = response.get_json()
            assert data["freshness"] == "fresh" and data["learning"]["attention_updates"] == 48
        assert files() == before
        assert not any(s.mock_calls for s in spies)
    path.write_text("{")
    assert c.get("/api/presence").get_json()["state"] == "offline"


def test_daemon_publishes_real_tick_before_sleep_and_closes_once(tmp_path, monkeypatch):
    from daemon import maez_daemon as md
    from core.infra.presence import PresencePublisher, read_presence
    from core.plastic import attention_controller as ac, recall_ranker as rr
    from core.self_dev import living_workshop as lw

    f = frame()
    daemon = object.__new__(md.MaezDaemon)
    daemon.running = True
    daemon._presence = PresencePublisher()
    daemon._cycle_stage = "cycle_sleep"
    daemon.cycle_count = 47
    daemon._body_regulator = Mock()
    daemon._body_regulator.snapshot.return_value = f["regulator"]
    daemon._body_regulator.regulate.return_value = SimpleNamespace(target_cycle_s=30)
    daemon._regulation_organ = Mock()
    daemon._regulation_organ.presence_vitals.return_value = dict(
        gpu_temp_c=48, gpu_headroom_c=35, strain=0.2, consolidation_pressure=0.1
    )
    bus = Mock()
    bus.presence_snapshot.return_value = f["sensory"]
    monkeypatch.setattr(
        ac, "_LIVE_CONTROLLER", SimpleNamespace(status_summary=lambda: dict(total_updates=52))
    )
    monkeypatch.setattr(
        rr, "_LIVE_RANKER", SimpleNamespace(status_summary=lambda: dict(total_updates=21))
    )
    sup = lw.LivingWorkshop()
    running = lw._Job(
        key=JOB, status="running", total=101, web_tainted=True, tail=bytearray(SECRET.encode())
    )
    sup._active[JOB] = running
    finished = lw._Job(status="exited")
    sup._recent.append(finished)
    monkeypatch.setattr(lw, "SUPERVISOR", sup)
    clock = [10.0]

    def sleep(dt):
        assert read_presence()["cycle_count"] == 47
        clock[0] += dt

    monkeypatch.setattr(md, "time", SimpleNamespace(monotonic=lambda: clock[0], sleep=sleep))
    daemon._pace_body_cycle(10.0, 30.0, bus, wake=False)
    data = read_presence()
    assert data["stage"] == "cycle_sleep" and data["sensory"]["last_channel"] == "net_flow"
    assert data["observed_cycle_s"] == 30
    assert data["learning"] == dict(
        attention_updates=52, recall_updates=21, recent_wake_posture="quiet"
    )
    assert data["regulator"]["gpu_headroom_c"] == 35
    assert data["workshop"]["jobs"][0]["bytes"] == 101 and not finished.surfaced
    assert SECRET not in json.dumps(data)
    daemon._pace_body_cycle(40.0, 30.0, bus, wake=True, preempted=True)
    assert read_presence()["learning"]["recent_wake_posture"] == "preempted"
    daemon._close_presence()
    daemon._pace_body_cycle(70.0, 30.0, bus, wake=True)
    assert read_presence()["state"] == "offline"
    assert clock[0] == 100


def test_deep_turn_publishes_before_model_without_waiting_on_organs(tmp_path, monkeypatch):
    from core.infra.presence import PresencePublisher, read_presence
    from core.plastic.event_bus import BodyEventBus
    from core.self_dev import living_workshop as lw
    from daemon.maez_daemon import MaezDaemon

    daemon = object.__new__(MaezDaemon)
    daemon.running = True
    daemon.cycle_count = 12
    daemon._cycle_stage = "reasoning_model"
    daemon._presence = PresencePublisher()
    daemon._body_regulator = Mock()
    daemon._body_regulator.snapshot.return_value = frame(target=8)["regulator"]
    bus = BodyEventBus(
        state_dir=tmp_path / "state", workshop_dir=tmp_path / "ws", repo_root=tmp_path
    )
    bus.tick()
    supervisor = lw.LivingWorkshop()
    monkeypatch.setattr(lw, "SUPERVISOR", supervisor)

    def reason(snap, *, stale_fields):
        during = read_presence()
        assert during["stage"] == "reasoning" and during["cycle_count"] == 12
        assert during["observed_cycle_s"] == 45
        assert during["regulator"]["target_cycle_s"] == 8
        assert during["sensory"]["observable_channels"] > 0
        assert during["learning"]["recent_wake_posture"] == "wake"
        assert SECRET not in json.dumps(during)
        return "complete"

    daemon._reason = reason
    # A contended Workshop or a blocking bus read must not hold up Qwen.
    with (
        patch.object(
            bus, "felt_present_snapshot", side_effect=AssertionError("locking read")
        ) as read,
        patch.object(supervisor, "_lock") as lock,
    ):
        lock.acquire.return_value = False
        assert (
            daemon._run_reasoning_turn({"text": SECRET}, stale_fields=set(), bus=bus, period_s=45)
            == "complete"
        )
        read.assert_not_called()
        lock.acquire.assert_called_once_with(blocking=False)
        lock.__enter__.assert_not_called()
    daemon._body_regulator.regulate.assert_not_called()
    assert read_presence()["workshop"]["running_count"] is None


def test_observation_never_invents_telemetry_or_registers_channels(tmp_path):
    from core.plastic.bridge import LivePlasticOrgan
    from core.plastic.event_bus import BodyEventBus

    organ = LivePlasticOrgan(tmp_path / "state")
    assert organ.presence_vitals()["gpu_temp_c"] is None
    bus = BodyEventBus(state_dir=tmp_path / "bus", workshop_dir=tmp_path / "ws", repo_root=tmp_path)
    assert bus.presence_snapshot().get("last_surprise_pct") is None
    bus.tick()
    before = bus.world.snapshot()
    assert (
        bus.presence_snapshot()["observable_channels"] == len(bus._sensor.observable_channels) > 0
    )
    assert bus.world.snapshot() == before
    from core.plastic.body_regulator import Allocation

    bus.publish_regulation(Allocation())
    assert bus.presence_snapshot()["absence_surprise_pct"] is None
    bus._sampling = dict(bus._sampling, mono_s=0)
    assert bus.presence_snapshot().get("observable_channels") is None


def test_no_presence_access_log_or_analytics_even_with_query_string(web):
    from werkzeug.serving import WSGIRequestHandler

    wi, _ = web
    with patch.object(WSGIRequestHandler, "log_request") as log:
        handler = object.__new__(wi.MaezRequestHandler)
        for url in (
            "/presence",
            "/api/presence?x=1",
            "/%70resence",
            "http://localhost:11437/api/presence?x=1",
        ):
            handler.path = url
            handler.log_request(200)
        log.assert_not_called()
        handler.path = "/other"
        handler.log_request(200)
        log.assert_called_once()


def test_web_offline_missing_file_and_store_failure_no_remote_recovery(web):
    wi, c = web
    with patch.object(wi.accounts, "passive_owner_status", side_effect=OSError("unavailable")):
        assert c.get("/api/presence", environ_overrides=REMOTE).status_code == 401
        assert c.get("/api/presence").get_json()["state"] == "offline"


def test_fresh_web_process_never_loads_organ_writers(tmp_path):
    probe = """
import sys
from skills import web_interface as wi
client = wi.app.test_client()
for url in ("/presence", "/api/presence", "/api/presence"):
    assert client.get(url).status_code == 200
assert wi._LazyMemory._inst is None
for name in ("core.plastic.event_bus", "core.plastic.body_regulator",
             "core.plastic.attention_controller", "core.plastic.recall_ranker",
             "core.self_dev.living_workshop", "core.routing.brain_gateway",
             "daemon.maez_daemon"):
    assert name not in sys.modules, name
"""
    subprocess.run(
        [sys.executable, "-B", "-c", probe],
        cwd=Path(__file__).resolve().parents[1],
        check=True,
        timeout=30,
    )
    assert not (tmp_path / "memory/plastic").exists()


def test_tick_to_authenticated_browser_keeps_real_producers_unchanged(tmp_path, monkeypatch, web):
    from dataclasses import replace
    import time

    from core.plastic import attention_controller as ac, recall_ranker as rr
    from core.plastic.body_regulator import BodyRegulator
    from core.plastic.bridge import LivePlasticOrgan
    from core.plastic.event_bus import BodyEventBus
    from core.plastic.sensory_world import SensoryEvent
    from core.self_dev import living_workshop as lw
    from daemon.maez_daemon import MaezDaemon

    wi, client = web
    client.set_cookie(wi.AUTH_COOKIE, "owner")
    monkeypatch.setattr(lw, "SUPERVISOR", lw.LivingWorkshop())
    monkeypatch.setattr(ac, "_LIVE_CONTROLLER", None)
    monkeypatch.setattr(rr, "_LIVE_RANKER", None)
    daemon = object.__new__(MaezDaemon)
    daemon.running = True
    daemon.cycle_count = 7
    daemon._cycle_stage = "cycle_sleep"
    with patch("core.plastic.bridge.live_plastic_active", return_value=True):
        daemon._start_presence()
    daemon._body_regulator = regulator = BodyRegulator(tmp_path / "regulator")
    daemon._regulation_organ = organ = LivePlasticOrgan(tmp_path / "organ")
    organ._latest_snap = replace(
        organ._latest_snap, gpu_sample_mono=time.monotonic(), gpu_temp_c=51.0, gpu_temp_limit_c=86.0
    )
    bus = BodyEventBus(
        state_dir=tmp_path / "world", workshop_dir=tmp_path / "garden", repo_root=tmp_path
    )
    bus.tick()
    bus.publish(
        SensoryEvent(time.monotonic(), "net_flow", (0.1, 0.0, 0.0, 0.0), summary_tag=SECRET)
    )
    try:
        # Already elapsed so the normal pacing path does not need a fake clock.
        daemon._pace_body_cycle(time.monotonic() - 61, 30.0, bus, wake=False)
        receipt = regulator.snapshot()
        world = bus.world.snapshot()
        assert world["last_channel"] == "body_regulation"
        assert receipt["seq"] == 1
        for _ in range(3):
            response = client.get("/api/presence", environ_overrides=REMOTE)
            assert response.status_code == 200 and SECRET.encode() not in response.data
            data = response.get_json()
            assert data["sensory"]["last_channel"] == "net_flow"
            assert data["regulator"]["gpu_headroom_c"] == 35
            assert data["regulator"]["target_cycle_s"] == receipt["target_cycle_s"]
            assert data["learning"]["attention_updates"] is None
            assert data["learning"]["recall_updates"] is None
        assert bus.world.snapshot() == world and regulator.snapshot() == receipt
        assert ac._LIVE_CONTROLLER is None and rr._LIVE_RANKER is None
    finally:
        daemon._close_presence()
        regulator.close()
        bus.stop()
        lw.SUPERVISOR.shutdown()
    assert client.get("/api/presence").get_json()["state"] == "offline"
