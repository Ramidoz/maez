"""Physical actuator and replay checks. All state and guest files stay in tmp_path."""

from dataclasses import replace
import json
import os
from pathlib import Path
from statistics import fmean
import threading
import time
from unittest import mock

import pytest
import torch


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("MAEZ_DATA", str(tmp_path))
    monkeypatch.setenv("MAEZ_HOME", str(tmp_path))
    monkeypatch.setenv("MAEZ_PLASTIC_BODY_ENABLED", "0")


def sample(i=0, **changes):
    from core.plastic.body_regulator import Telemetry

    return replace(
        Telemetry(
            mono_s=10.0 + 30 * i,
            headroom=0.64,
            strain=0.2,
            cpu_load=0.2,
            ram_pressure=0.3,
            foreground_busy=False,
            active_jobs=1,
            elapsed_s=4.0,
            period_s=30,
            surprise=0.4,
            consolidation_pressure=0.1,
            telemetry_fresh=True,
            polls=10 * i,
            missed_s=0,
            replayed=0,
            crashes=0,
            pending=0,
            preempted=False,
            quota_applied=True,
            worker_ready=True,
        ),
        **changes,
    )


def test_neutral_gaps_and_foreground_override_do_not_turn_into_controls(tmp_path):
    from core.plastic.body_regulator import Allocation, BodyRegulator, get_live_body_regulator

    assert get_live_body_regulator() is None
    assert not (tmp_path / "memory").exists()
    reg = BodyRegulator(tmp_path / "regulator")
    neutral = Allocation()
    assert neutral.target_cycle_s == 30.0
    reg.step(sample())
    for invalid in (
        None,
        sample(2, telemetry_fresh=False),
        sample(3, headroom=float("nan")),
        sample(4, elapsed_s=-2),
        sample(5, cpu_load=2.0),
        sample(6, foreground_busy=True),
    ):
        assert reg.step(invalid) == neutral
        assert reg.snapshot()["mode"] == "fallback"
    assert reg.snapshot()["steps"] == reg.snapshot()["controls"] == 0
    reg.step(sample(7))
    assert reg.snapshot()["reward"] is None
    assert reg.step(sample(8, preempted=True, foreground_busy=True)) == neutral
    assert reg.snapshot()["reward"] is None
    assert reg.snapshot()["steps"] == 0


@pytest.mark.parametrize("interruption", [{"preempted": True}, {"foreground_busy": True}])
def test_interrupted_interval_has_no_actor_or_critic_update(tmp_path, interruption):
    from core.plastic.body_regulator import Allocation, BodyRegulator, consequence

    reg = BodyRegulator(tmp_path)
    reg.step(sample())
    before = {k: v.clone() for k, v in reg.net.state_dict().items()}
    interrupted = sample(1, **interruption)
    assert consequence(sample(), interrupted) is None
    assert reg.step(interrupted) == Allocation()
    reg.step(sample(2))
    assert reg.rebuild_from_ledger()["steps"] == 0
    with reg._connect() as db:
        assert not db.execute("SELECT 1 FROM ticks WHERE scored_seq IS NOT NULL").fetchall()
    for k, v in reg.net.state_dict().items():
        assert torch.equal(before[k], v)


@pytest.mark.parametrize("pool,cap", [(1, 1), (2, 1), (5, 2), (11, 4), (26, 8)])
def test_exact_neutral_actor_can_leave_upper_bounds(monkeypatch, pool, cap):
    from core.plastic import body_regulator as br

    monkeypatch.setattr(br, "WORKSHOP_CORES", pool)
    monkeypatch.setattr(br, "THREAD_CAP", cap)
    assert br._decode(torch.zeros(5)) == br.Allocation()
    mu, _ = br._Policy(23)(sample().features(br.Allocation()))
    assert br._decode(mu) == br.Allocation()
    # Continuous even at the boundary. Finite exploration can actually throttle.
    assert br._decode(mu - 1e-7).background_duty == pytest.approx(1)
    assert br._decode(mu - 2).workshop_cpu_quota_pct < 80 * pool
    assert br._decode(mu - 2).background_duty < 0.75
    assert br._decode(mu + 2).workshop_cpu_quota_pct == 100 * pool


def test_durable_rebuild_lock_checkpoint_and_restart_no_cross_boot_reward(tmp_path):
    from core.plastic.body_regulator import BodyRegulator, THREAD_CAP, WORKSHOP_CORES

    model = BodyRegulator(tmp_path, seed=128)
    with model._file_lock(), model._file_lock():
        for i in range(60):
            a = model.step(sample(i, headroom=(i % 9) / 9, strain=(i % 4) / 4, active_jobs=i % 5))
            assert 8 <= a.target_cycle_s <= 60 and 1 <= a.bus_poll_s <= 8
            assert 5 * WORKSHOP_CORES <= a.workshop_cpu_quota_pct <= 100 * WORKSHOP_CORES
            assert 0 <= a.background_duty <= 1
            assert 1 <= a.plastic_torch_threads <= THREAD_CAP
    with model._connect() as con:
        assert con.execute("pragma journal_mode").fetchone()[0] == "wal"
        assert con.execute("pragma synchronous").fetchone()[0] == 2
        assert con.execute("select count(*) from ticks").fetchone()[0] == 60
        assert (
            con.execute("select count(*) from ticks where scored_seq is not null").fetchone()[0]
            == 59
        )
    summary = model.snapshot()
    assert 0 < summary["controls"] < 60 and summary["steps"] == 59
    before = {k: v.clone() for k, v in model.net.state_dict().items()}
    model.save()
    stale = model.checkpoint_path.read_bytes()
    assert model.rebuild_from_ledger() == summary
    for k, v in model.net.state_dict().items():
        assert torch.equal(before[k], v)
    model.step(sample(60))
    model.save()
    model.checkpoint_path.write_bytes(stale)
    restored = BodyRegulator(tmp_path, seed=128)
    assert restored.snapshot()["seq"] == 61
    for k, v in restored.net.state_dict().items():
        assert torch.equal(model.net.state_dict()[k], v)
    restored.step(sample(61))
    assert restored.snapshot()["reward"] is None
    restored.checkpoint_path.write_bytes(b"torn")
    fresh = BodyRegulator(tmp_path, seed=128)
    assert fresh.snapshot()["seq"] == 62
    for k, v in fresh.net.state_dict().items():
        assert torch.equal(restored.net.state_dict()[k], v)


def test_snapshot_never_waits_for_writer(tmp_path):
    from core.plastic.body_regulator import BodyRegulator

    reg = BodyRegulator(tmp_path)
    complete = threading.Event()
    with reg._file_lock():
        reader = threading.Thread(target=lambda: (reg.snapshot(), complete.set()))
        reader.start()
        assert complete.wait(0.5)
    reader.join()


def test_v1_first_boot_interrupted_before_identity_insert_can_resume(tmp_path):
    import sqlite3
    from contextlib import closing
    from core.plastic.body_regulator import BodyRegulator

    # V1 created the tables and wrote its singleton in separate transactions.
    with closing(sqlite3.connect(tmp_path / "body_regulator.db")) as db:
        db.executescript("""
            CREATE TABLE identity(singleton INTEGER PRIMARY KEY, version INTEGER,
                                  seed INTEGER, uid TEXT);
            CREATE TABLE ticks(seq INTEGER PRIMARY KEY, mode TEXT NOT NULL,
                observation TEXT, features TEXT, latent TEXT, allocation TEXT NOT NULL,
                scored_seq INTEGER UNIQUE REFERENCES ticks(seq), reward REAL, mask TEXT);
        """)
    reg = BodyRegulator(tmp_path)
    reg.step(sample())
    reg.step(sample(1))
    assert reg.rebuild_from_ledger()["steps"] == 1


def test_regulator_caps_intra_op_without_losing_guest_cores(tmp_path):
    from core.plastic import body_regulator as br, host_body

    snapshot = br.BodyRegulator(tmp_path).snapshot()
    assert snapshot["workshop_capacity_pct"] == 100 * host_body.cpu_pool_cores()
    assert snapshot["thread_cap"] == max(1, min(8, (os.cpu_count() or 1) // 3))
    assert br._decode(torch.full((5,), 100.0)).plastic_torch_threads == snapshot["thread_cap"]


def test_early_v2_rows_keep_original_joint_scale_on_replay(tmp_path, monkeypatch):
    from contextlib import closing
    import sqlite3
    from core.plastic import body_regulator as br

    monkeypatch.setattr(br, "WORKSHOP_CORES", 26, raising=False)
    monkeypatch.setattr(br, "THREAD_CAP", 8)
    target = json.dumps({"workshop_cpu_quota_pct": 1900, "plastic_torch_threads": 26})
    with closing(sqlite3.connect(tmp_path / "body_regulator.db")) as db, db:
        db.executescript("""
            CREATE TABLE identity(singleton INTEGER PRIMARY KEY, version INTEGER,
                                  seed INTEGER, uid TEXT);
            INSERT INTO identity VALUES (1,2,3721,'original');
            CREATE TABLE ticks(seq INTEGER PRIMARY KEY, mode TEXT NOT NULL,
                observation TEXT, features TEXT, latent TEXT, allocation TEXT NOT NULL,
                scored_seq INTEGER UNIQUE REFERENCES ticks(seq), reward REAL, mask TEXT,
                pool_cores INTEGER NOT NULL);
        """)
        db.execute("INSERT INTO ticks(seq,mode,allocation,pool_cores) VALUES (1,'policy',?,26)", (target,))
    reg = br.BodyRegulator(tmp_path)
    result = reg.rebuild_from_ledger()
    assert result["workshop_cpu_quota_pct"] == 1900
    assert result["plastic_torch_threads"] == 8
    reg.step(sample())
    with closing(reg._connect()) as db:
        assert db.execute("SELECT uid FROM identity").fetchone() == ("original",)
        assert db.execute("SELECT allocation FROM ticks WHERE seq=1").fetchone() == (target,)
        assert db.execute("SELECT pool_cores,thread_cap FROM ticks ORDER BY seq").fetchall() == [
            (26, None), (26, 8),
        ]
    prior = reg.snapshot()
    assert reg.rebuild_from_ledger() == prior


def test_replay_skips_nonfinite_rows_and_keeps_later_updates(tmp_path, caplog):
    from core.plastic.body_regulator import BodyRegulator

    reg = BodyRegulator(tmp_path)
    for i in range(8):
        reg.step(sample(i))
    # Corrupt the disposable fixture only. A bad decision vector affects the
    # score on the following row, not the update recorded on its own row.
    with reg._connect() as db:
        db.execute("UPDATE ticks SET reward=? WHERE seq IN (2,8)", (float("inf"),))
        db.execute("UPDATE ticks SET features=? WHERE seq=3", (json.dumps([float("nan")] * 15),))
        db.execute("UPDATE ticks SET latent=? WHERE seq=5", (json.dumps([float("inf")] * 5),))
    restored = BodyRegulator(tmp_path)
    assert restored.snapshot()["seq"] == 8 and restored.snapshot()["steps"] == 3
    assert all(f"seq={i}" in caplog.text for i in (2, 4, 6, 8))
    before = {k: v.clone() for k, v in restored.net.state_dict().items()}
    assert restored.rebuild_from_ledger()["reward"] is None
    for k, v in restored.net.state_dict().items():
        assert torch.isfinite(v).all() and torch.equal(v, before[k])
    restored.step(sample(8))
    restored.step(sample(9))
    assert restored.snapshot()["steps"] == 4
    with restored._connect() as db:
        assert db.execute("SELECT count(*) FROM ticks").fetchone()[0] == 10


def test_rebuild_never_publishes_a_nonfinite_target(tmp_path, caplog):
    from core.plastic.body_regulator import Allocation, BodyRegulator

    reg = BodyRegulator(tmp_path)
    reg.step(sample())
    with reg._connect() as db:
        db.execute("UPDATE ticks SET allocation=? WHERE seq=1", ('{"bus_poll_s":1e999}',))
    snap = reg.rebuild_from_ledger()
    assert snap["mode"] == "fallback" and snap["bus_poll_s"] == Allocation.bus_poll_s
    assert "seq=1" in caplog.text


def test_measured_cost_not_activity_or_self_generated_surprise():
    from core.plastic.body_regulator import consequence

    start = sample()
    stable = sample(1)
    idle = consequence(start, stable)
    assert idle <= 0
    assert consequence(start, replace(stable, polls=1000, replayed=200, surprise=1)) == idle
    for change in (
        dict(headroom=0.05),
        dict(strain=0.97),
        dict(period_s=115),
        dict(crashes=1),
        dict(missed_s=15),
        dict(pending=30),
    ):
        assert consequence(start, replace(stable, **change)) < idle
    debt = replace(start, consolidation_pressure=0.94)
    hot = replace(stable, consolidation_pressure=0.95)
    assert consequence(debt, hot) < consequence(debt, replace(hot, replayed=8))
    assert consequence(start, replace(stable, telemetry_fresh=False)) is None
    assert consequence(start, start) is None


def test_pressure_recovery_and_spare_capacity_are_distinct_from_activity():
    from core.plastic.body_regulator import Allocation, consequence

    start = sample(consolidation_pressure=0.9)
    recovered = sample(1, consolidation_pressure=0.1, replayed=24)
    neutral = Allocation()
    score = consequence(start, recovered, neutral)
    assert score > 0
    assert score > consequence(start, replace(recovered, consolidation_pressure=0.9), neutral)
    slow = replace(neutral, bus_poll_s=8)
    throttled = replace(neutral, workshop_cpu_quota_pct=neutral.workshop_cpu_quota_pct / 4)
    assert score > consequence(start, recovered, throttled)
    assert score > consequence(start, recovered, slow)
    assert consequence(start, replace(recovered, missed_s=2), slow) < consequence(
        start, recovered, slow
    )
    empty = replace(start, active_jobs=0)
    assert consequence(empty, recovered, throttled) == consequence(empty, recovered, neutral)
    saturated = replace(recovered, headroom=0)
    assert consequence(start, saturated, throttled) == consequence(start, saturated, neutral)
    assert consequence(start, saturated, slow) == consequence(start, saturated, neutral)
    assert consequence(start, saturated, neutral) == consequence(
        start, replace(saturated, consolidation_pressure=0.9), neutral
    )


def simulate_workshop(root, seed, hot, ticks=500):
    from core.plastic.body_regulator import BodyRegulator, WORKSHOP_CORES

    reg = BodyRegulator(root, seed=seed)
    t = sample(headroom=0.85, strain=0.1)
    tail = []
    for i in range(ticks):
        a = reg.step(t)
        if i >= ticks - 100 and reg.snapshot()["mode"] == "policy":
            tail.append(a)
        # In the constrained plant, a larger CPU share and more frequent
        # sensor work consume measurable headroom. No action labels.
        share = a.normalized()[1]
        load = 0.38 + 0.38 * share + 0.18 * (8 - a.bus_poll_s) / 7
        t = sample(
            i + 1,
            mono_s=t.mono_s + a.target_cycle_s,
            period_s=a.target_cycle_s,
            polls=t.polls + int(a.target_cycle_s / a.bus_poll_s),
            headroom=1 - load if hot else 0.85,
            strain=load if hot else 0.1,
        )
    assert reg.snapshot()["steps"] == ticks - 1 and reg.snapshot()["controls"] > 0
    return (
        fmean(a.workshop_cpu_quota_pct for a in tail) / WORKSHOP_CORES,
        fmean(a.bus_poll_s for a in tail),
        fmean(a.target_cycle_s for a in tail),
    )


@pytest.mark.parametrize("seed", [83, 128, 3721])
def test_cool_workshop_stays_responsive_and_hot_workshop_throttles(tmp_path, seed):
    cool = simulate_workshop(tmp_path / "cool", seed, False)
    hot = simulate_workshop(tmp_path / "hot", seed, True)
    assert cool[0] > 90 and cool[1] < 3 and cool[2] < 40, cool
    assert hot[0] + 20 < cool[0], (hot, cool)
    assert hot[1] > cool[1], (hot, cool)


def test_real_gradient_opposite_action_consequences_learn_different_shares(tmp_path):
    from core.plastic.body_regulator import BodyRegulator, WORKSHOP_CORES

    # The same policy and seed see two plants. One overheats with more compute,
    # the other builds up a measured queue when starved. No target action labels.
    learned = []
    for regime in ("heat", "queue"):
        r = BodyRegulator(tmp_path / regime, seed=83)
        t = sample()
        for i in range(1, 161):
            action = r.step(t)
            share = action.normalized()[1]
            t = (
                sample(i, headroom=1 - share, strain=share)
                if regime == "heat"
                else sample(i, pending=round(128 * (1 - share)))
            )
        learned.append(r.expected_allocation(sample(161)).workshop_cpu_quota_pct / WORKSHOP_CORES)
        assert r.snapshot()["steps"] == 159 and r.snapshot()["controls"] > 0
    assert learned[0] + 12 < learned[1], learned


def test_scope_name_and_number_validation_cannot_touch_foreign_units():
    from core.plastic.body_regulator import WORKSHOP_CORES
    from core.self_dev import workshop_scope as scope

    with mock.patch.object(scope, "subprocess") as sp:
        for name in (
            "maez.service",
            "llama-server.service",
            "maez-workshop-*.scope",
            "maez-workshop-foo.scope",
            "maez-workshop-proc-0123456789abcdef.scope\n",
            "--all",
            "../maez-workshop-proc-0123456789abcdef.scope",
        ):
            with pytest.raises(ValueError):
                scope.set_cpu_quota(name, 54.0)
        for bad in (100 * WORKSHOP_CORES + 1, 0, float("nan"), float("inf")):
            with pytest.raises(ValueError):
                scope.set_cpu_quota("maez-workshop-proc-0123456789abcdef.scope", bad)
        sp.run.assert_not_called()


def until(fn, timeout=7.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if fn():
            return
        time.sleep(0.03)
    pytest.fail("physical actuator did not settle")


def test_live_quota_async_readback_and_new_scopes(tmp_path, monkeypatch, request):
    from tests.workshop_pool_cleanup import track_test_pool
    from core.plastic.body_regulator import WORKSHOP_CORES
    from core.self_dev import living_workshop as lw, workshop_scope

    sup = lw.LivingWorkshop()
    try:
        ws = tmp_path / "workshop"
        track_test_pool(request.addfinalizer, ws)
        jobs = []

        def start():
            job = sup.dispatch(ws, "start", argv=["sleep", "120"])["process_id"]
            jobs.append(job)
            return next(
                Path(
                    f"/sys/fs/cgroup/user.slice/user-{os.getuid()}.slice/user@{os.getuid()}.service"
                ).glob(f"*/maez-workshop-{job}.scope")
            )

        leaf = start()
        started, release = threading.Event(), threading.Event()
        actual = workshop_scope.set_cpu_quota

        def blocked(*args):
            started.set()
            assert release.wait(3)
            return actual(*args)

        monkeypatch.setattr(workshop_scope, "set_cpu_quota", blocked)
        target = 51.5 * WORKSHOP_CORES
        sup.apply_cpu_quota_pct(target)
        assert started.wait(3)
        assert sup.snapshot(ws)[0]["status"] == "running"
        release.set()

        def pct(directory):
            quota, period = map(int, (directory / "cpu.max").read_text().split())
            return quota * 100 / period

        until(lambda: abs(pct(leaf) - target) < 0.2 and sup.regulation_snapshot()["quota_applied"])
        second = start()
        until(lambda: abs(pct(leaf) + pct(second) - target) < 0.3)
        sup.dispatch(ws, "stop", process_id=jobs.pop())
        until(lambda: abs(pct(leaf) - target) < 0.2)
        assert sup.regulation_snapshot()["crashes"] == 0
        sup.dispatch(ws, "start", argv=["false"])
        until(lambda: sup.regulation_snapshot()["crashes"] == 1)
        assert sup.regulation_snapshot()["crashes"] == 1
    finally:
        sup.shutdown()


def test_quota_restarts_dead_worker_and_excludes_starting_jobs(tmp_path, monkeypatch):
    from core.plastic.body_regulator import WORKSHOP_CORES
    from core.self_dev import living_workshop as lw

    sup = lw.LivingWorkshop()
    running, starting = lw._Job(status="running"), lw._Job()
    sup._active = {job.key: job for job in (running, starting)}
    sup._quota_thread = dead = threading.Thread(target=lambda: None)
    dead.start()
    dead.join()
    target = 50 * WORKSHOP_CORES
    (tmp_path / "cpu.max").write_text(f"{1000 * target} 100000")
    monkeypatch.setattr(lw.workshop_scope, "scope_leaf", lambda *_: tmp_path)
    apply = mock.Mock()
    monkeypatch.setattr(lw.workshop_scope, "set_cpu_quota", apply)
    try:
        sup.apply_cpu_quota_pct(target)
        assert sup._quota_thread is not dead and sup._quota_thread.is_alive()
        until(lambda: sup.regulation_snapshot()["quota_applied"])
        assert sup.regulation_snapshot()["active_jobs"] == 1
        apply.assert_called_once_with(f"maez-workshop-{running.key}.scope", target)
    finally:
        with sup._lock:
            sup._active.clear()
        sup.shutdown()


def test_bus_pacing_and_self_actuation_does_not_manufacture_credit(tmp_path):
    from core.plastic.event_bus import BodyEventBus
    from core.plastic.body_regulator import Allocation
    from core.plastic.sensory_world import CausalOrigin, SensoryEvent

    bus = BodyEventBus(state_dir=tmp_path / "bus", workshop_dir=tmp_path / "ws", repo_root=tmp_path)
    bus.set_poll_interval_s(100)
    assert bus._poll_interval_s == 8
    bus.set_poll_interval_s(0.1)
    assert bus._poll_interval_s == 1
    world = bus.world

    def external(t):
        world.ingest(
            SensoryEvent(t, "net_flow", (0.5, 0.0, 0.0, 0.0), causal_origin=CausalOrigin.EXTERNAL)
        )

    external(1)
    assert world.start_counterfactual_episode("reg", now_mono=1)
    assert world.finish_counterfactual_wake("reg", now_mono=1)
    with mock.patch.object(world, "ingest", wraps=world.ingest) as consume:
        bus.publish_regulation(Allocation(), now_mono=2)
        event = consume.call_args.args[0]
        assert (
            event.channel == "body_regulation"
            and event.causal_origin == CausalOrigin.SELF_GENERATED
        )
        assert len(event.features) == 4 and all(0 <= x <= 1 for x in event.features)
    assert bus.regulation_snapshot()["polls"] == 0
    for i in range(4):
        external(3 + i)
    res = world.poll_counterfactual_credit(now_mono=8)
    assert res.external_event_count == 4 and res.learning_progress == pytest.approx(0, abs=1e-5)


def test_cached_gpu_failure_is_not_a_fresh_measurement(monkeypatch):
    from core.plastic import senses

    monkeypatch.setattr(senses, "_GPU_CACHE_TS", time.monotonic() - 200)
    monkeypatch.setattr(senses, "_GPU_CACHE_VAL", (5, 10, 1000, 45, 84, 1, 2, 3, 4))
    with (
        mock.patch.object(senses.shutil, "which", return_value="/usr/bin/nvidia-smi"),
        mock.patch.object(senses.subprocess, "run", side_effect=OSError),
    ):
        snap = senses.sense_body()
    assert not snap.gpu_fresh()


def test_daemon_thread_budget_only_lowers_excess_in_live_process(monkeypatch):
    from core.plastic import bridge

    with mock.patch.object(torch, "set_num_threads") as set_threads:
        bridge.bound_plastic_threads()
        set_threads.assert_not_called()
        monkeypatch.setattr(bridge, "live_plastic_active", lambda: True)
        with mock.patch.object(torch, "get_num_threads", return_value=1):
            bridge.bound_plastic_threads()
            set_threads.assert_not_called()
        with mock.patch.object(torch, "get_num_threads", return_value=128):
            bridge.bound_plastic_threads()
            set_threads.assert_called_once_with(max(1, min(8, (os.cpu_count() or 1) // 3)))


def test_worker_budget_changes_threads_and_preserves_mandatory_learning(tmp_path):
    from core.plastic.body_regulator import Allocation, THREAD_CAP, WORKSHOP_CORES
    from core.plastic.bridge import LivePlasticOrgan

    organ = LivePlasticOrgan(tmp_path / "worker")
    cap = THREAD_CAP
    observed = []
    old = organ.observe_action

    def observe(**kw):
        observed.append((threading.current_thread().name, torch.get_num_threads()))
        return old(**kw)

    try:
        with mock.patch.object(organ, "observe_action", side_effect=observe):
            for n in (1, cap):
                organ.apply_regulation(Allocation(plastic_torch_threads=n, background_duty=0.0))
                assert not organ.enqueue_quiet_probe()
                assert organ.enqueue_action(action_kind="read_file", duration_ms=6.0)
                organ._queue.join()
        assert observed == [("maez-plastic-body-brain", 1), ("maez-plastic-body-brain", cap)]
        assert organ.cortex_brain.total_updates == 2
        report = organ.format_body_feel()
        assert f"/{WORKSHOP_CORES} cores" in report
        assert f"threads {cap}/{THREAD_CAP}" in report
        organ.apply_regulation(Allocation(background_duty=1.0))
        assert organ.enqueue_quiet_probe()
        organ._queue.join()
        assert organ.brain.total_updates > 0
    finally:
        organ._stop.set()
        if organ._worker:
            organ._worker.join(timeout=4)


def test_cycle_dispatches_all_actuators_and_elapsed_time_is_not_extra_sleep(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import daemon.maez_daemon as md
    from core.plastic.body_regulator import BodyRegulator, Allocation
    from core.routing import brain_gateway as bg
    from core.self_dev import living_workshop

    clock = [6.0]

    def sleep(seconds):
        assert 0 < seconds <= 1
        clock[0] += seconds

    monkeypatch.setattr(md, "time", SimpleNamespace(monotonic=lambda: clock[0], sleep=sleep))
    daemon = object.__new__(md.MaezDaemon)
    daemon.running = True
    daemon._body_regulator = BodyRegulator(tmp_path, seed=83)
    daemon._regulation_organ = organ = mock.Mock()
    organ.regulation_snapshot.return_value = dict(
        headroom=0.75,
        strain=0.2,
        cpu_load=0.12,
        ram_pressure=0.6,
        consolidation_pressure=0.2,
        telemetry_fresh=True,
        pending=0,
        replayed=0,
        worker_ready=True,
    )
    bus = mock.Mock()
    bus.regulation_snapshot.return_value = dict(polls=2, missed_s=0.0, surprise=0.6, mono_s=5.5)
    supervisor = mock.Mock()
    supervisor.regulation_snapshot.return_value = dict(active_jobs=1, crashes=0, quota_applied=True)
    monkeypatch.setattr(living_workshop, "SUPERVISOR", supervisor)
    monkeypatch.setattr(bg.GATEWAY, "_in_flight", None)
    daemon._pace_body_cycle(0, 30, bus, preempted=False)
    command = organ.apply_regulation.call_args.args[0]
    assert command != Allocation()
    assert clock[0] == pytest.approx(command.target_cycle_s)
    assert daemon._last_target_sleep_s == clock[0]
    bus.set_poll_interval_s.assert_called_with(command.bus_poll_s)
    supervisor.apply_cpu_quota_pct.assert_called_with(command.workshop_cpu_quota_pct)
    bus.publish_regulation.assert_called_once_with(command)
    start = clock[0]
    clock[0] += 3
    bus.regulation_snapshot.return_value.update(mono_s=clock[0], polls=6)
    monkeypatch.setattr(bg.GATEWAY, "_in_flight", SimpleNamespace(priority=100))
    daemon._pace_body_cycle(start, start, bus, preempted=True)
    assert clock[0] == pytest.approx(start + 30)
    assert daemon._body_regulator.snapshot()["reward"] is None
    assert daemon._body_regulator.snapshot()["steps"] == 0
    assert organ.apply_regulation.call_args.args[0] == Allocation()
    supervisor.apply_cpu_quota_pct.assert_called_with(Allocation().workshop_cpu_quota_pct)
    bus.set_poll_interval_s.assert_called_with(2.0)
    monkeypatch.setattr(bg.GATEWAY, "_in_flight", None)
    start = clock[0]
    clock[0] += 85
    daemon._pace_body_cycle(start, 30, bus, preempted=False)
    assert daemon._body_regulator.snapshot()["mode"] == "fallback"
    assert clock[0] == start + 85
    organ.regulation_snapshot.return_value.pop("cpu_load")
    daemon._pace_body_cycle(clock[0], 85, bus, preempted=False)
    assert daemon._body_regulator.snapshot()["mode"] == "fallback"
    daemon._body_regulator.close()
    assert (tmp_path / "body_regulator.pt").exists()


def test_worker_fractional_admission_only_limits_quiet_probes(tmp_path):
    from core.plastic.bridge import LivePlasticOrgan
    from core.plastic.body_regulator import Allocation

    organ = LivePlasticOrgan(tmp_path / "worker")
    organ.apply_regulation(Allocation(background_duty=0.25))
    assert sum(organ._admit_quiet_probe() for _ in range(20)) == 5
    organ.apply_regulation(Allocation(background_duty=0.0))
    assert not organ._admit_quiet_probe()


def test_real_bus_retimes_and_samples_even_with_no_arrivals(tmp_path):
    from core.plastic.event_bus import BodyEventBus

    bus = BodyEventBus(
        state_dir=tmp_path / "model",
        workshop_dir=tmp_path / "space",
        repo_root=tmp_path,
        poll_interval_s=8,
    )
    with mock.patch.object(bus._sensor, "poll_deltas", return_value=[]):
        try:
            bus.start()
            until(lambda: bus.regulation_snapshot()["polls"] >= 1)
            bus.set_poll_interval_s(1)
            until(lambda: bus.regulation_snapshot()["polls"] >= 2, timeout=3)
            assert bus.regulation_snapshot()["mono_s"] > 0
        finally:
            bus.stop()


def test_invalid_and_regressing_ticks_break_the_episode(tmp_path):
    from core.plastic.body_regulator import BodyRegulator, Allocation

    reg = BodyRegulator(tmp_path)
    for changes in (
        {"foreground_busy": None},
        {"headroom": None},
        {"crashes": 0.5},
        {"quota_applied": 2},
        {"preempted": float("nan")},
        {"polls": 0},
        {"mono_s": 1},
    ):
        reg.step(sample(1))
        assert reg.step(sample(2, **changes)) == Allocation()
        assert reg.snapshot()["mode"] == "fallback" and reg.snapshot()["reward"] is None
    assert reg.snapshot()["steps"] == 0


def test_masks_do_not_select_survivors_or_long_sampled_intervals(tmp_path):
    from core.plastic.body_regulator import BodyRegulator

    reg = BodyRegulator(tmp_path, seed=83)
    a = reg.step(sample(0, elapsed_s=59))
    assert a.target_cycle_s < 59
    reg.step(sample(1, active_jobs=0, crashes=1, quota_applied=False))
    with reg._connect() as db:
        reward, mask = db.execute("SELECT reward,mask FROM ticks WHERE seq=2").fetchone()
    assert reward < -1 and json.loads(mask)[:2] == [True, True]


def test_no_retroactive_poll_loss_or_unseen_wake_between_polls(tmp_path, monkeypatch):
    from core.plastic import event_bus as eb
    from types import SimpleNamespace

    bus = eb.BodyEventBus(
        state_dir=tmp_path / "model",
        workshop_dir=tmp_path / "ws",
        repo_root=tmp_path,
        poll_interval_s=8,
    )
    clock = [100.0]
    monkeypatch.setattr(eb, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    with mock.patch.object(bus._sensor, "poll_deltas", return_value=[]) as read:
        bus.tick()
        bus.set_self_wake_active(True)
        bus.set_self_wake_active(False)
        clock[0] += 7
        bus.set_poll_interval_s(1)
        bus.tick()
        assert bus.regulation_snapshot()["missed_s"] == 0
        assert read.call_args.kwargs["self_wake_active"]
        clock[0] += 2
        bus.tick()
        assert bus.regulation_snapshot()["missed_s"] == 1
        assert not read.call_args.kwargs["self_wake_active"]


def test_poll_lag_survives_retiming_once_without_a_missed_tick_cliff(tmp_path, monkeypatch):
    from core.plastic import event_bus as eb
    from core.plastic.body_regulator import Allocation, consequence
    from types import SimpleNamespace

    clock = [100.0]
    monkeypatch.setattr(eb, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    bus = eb.BodyEventBus(
        state_dir=tmp_path / "bus",
        workshop_dir=tmp_path / "ws",
        repo_root=tmp_path,
        poll_interval_s=2,
    )
    with mock.patch.object(bus._sensor, "poll_deltas", return_value=[]):
        bus.tick()
        clock[0] += 3.5
        assert bus.regulation_snapshot()["missed_s"] == 1.5
        bus.set_poll_interval_s(8)
        clock[0] += 4.5
        bus.tick()
        assert bus.regulation_snapshot()["missed_s"] == 1.5
        clock[0] += 9
        bus.tick()
        assert bus.regulation_snapshot()["missed_s"] == 2.5
    # At the deadline an in-flight poll is not eight seconds overdue.
    before = sample(polls=1)
    after = sample(1, mono_s=before.mono_s + 8, polls=1)
    slow = Allocation(bus_poll_s=8)
    assert consequence(before, after, slow) == consequence(before, replace(after, polls=2), slow)


def test_missing_bus_resets_last_installed_actuator_and_contended_ledger_yields(tmp_path):
    import fcntl
    from core.plastic.body_regulator import BodyRegulator, Allocation

    r = BodyRegulator(tmp_path)
    bus, organ, ws = mock.Mock(), mock.Mock(), mock.Mock()
    bus.regulation_snapshot.return_value = {"polls": 0, "mono_s": 0}
    args = dict(mono_s=10, elapsed_s=2, period_s=30, foreground_busy=False, preempted=False)
    r.regulate(organ, bus, ws, **args)
    bus.reset_mock()
    r.regulate(organ, None, ws, **args)
    bus.set_poll_interval_s.assert_called_once_with(2.0)
    with (tmp_path / "body_regulator.lock").open("a+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        done = threading.Event()
        results = []

        def blocked():
            results.append(r.regulate(organ, bus, ws, **args))
            done.set()

        th = threading.Thread(target=blocked)
        th.start()
        assert done.wait(1)
    th.join(1)
    assert results == [Allocation()]


def test_real_auto_consolidation_unconditional_at_floor_even_with_zero_duty(tmp_path):
    from core.plastic.bridge import LivePlasticOrgan
    from core.plastic.body_regulator import Allocation

    organ = LivePlasticOrgan(tmp_path / "test")
    organ.apply_regulation(Allocation(background_duty=0.0))
    organ.probe_body(workload="hash_scan", size_scale=0.06)
    organ.brain._consolidation_pressure = 0.85
    try:
        organ._ensure_worker()
        until(lambda: organ.regulation_snapshot()["replayed"] > 0)
        assert organ.brain.total_consolidations >= 1
        assert organ.brain.physiology.consolidation_pressure < 0.85
    finally:
        organ._stop.set()
        organ._worker.join(timeout=4)


def test_cortex_sleep_floor_checked_even_with_work_queued(tmp_path):
    from core.plastic.bridge import LivePlasticOrgan
    from core.plastic.body_regulator import Allocation

    organ = LivePlasticOrgan(tmp_path / "worker")
    organ.apply_regulation(Allocation(background_duty=0.0))
    organ.cortex_brain._consolidation_pressure = 0.85
    order = []

    def sleep(**kwargs):
        order.append("sleep")
        organ.cortex_brain._consolidation_pressure = 0
        return mock.Mock(samples_replayed=1)

    def observe(**kwargs):
        order.append("observe")
        organ._stop.set()

    organ._queue.put_nowait(
        dict(
            action_kind="read_file",
            duration_ms=1,
            size_hint=1,
            ok=True,
            body_before=None,
            body_after=None,
        )
    )
    with (
        mock.patch.object(organ, "observe_action", side_effect=observe),
        mock.patch.object(organ, "consolidate", side_effect=sleep),
    ):
        organ._ensure_worker()
        organ._worker.join(timeout=4)
        organ._stop.set()
    assert order == ["sleep", "observe"]


def test_neutral_control_does_not_train_actor(tmp_path):
    from core.plastic import body_regulator as br

    r = br.BodyRegulator(tmp_path)
    with mock.patch.object(br, "CONTROL_PROB", 1.0):
        assert r.step(sample()) == br.Allocation()
        assert r.snapshot()["mode"] == "control"
    assert r.step(sample(1, headroom=0.1))
    assert r.snapshot()["steps"] == 1
    assert torch.count_nonzero(r.net.actor) == 0
    assert torch.count_nonzero(r.net.critic) > 0
