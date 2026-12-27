"""Daemon lifecycle and delayed wake credit, with disposable organs and no live surfaces."""

from contextlib import closing
from http.client import HTTPConnection
import json
import sqlite3
import threading
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from tests.test_cognition_liveness_contract import _daemon_stub
from tests.test_slice7_unblock_cognition import _call7, _reply7
from tests.test_slice8a_continuity_and_reasoning_posture import live8 as live8


def _halt(daemon, source):
    from core.health.metacognitive_watchdog import WatchdogHalt

    if source == "watchdog":
        daemon._enter_watchdog_safe_standby(
            WatchdogHalt(
                detector="token_repetition",
                reason_code="repeated_ngram_ratio",
                observed_metrics={"repeated_ngram_ratio": 0.491},
            )
        )
    else:
        daemon._enter_cycle_exception_safe_standby(
            RuntimeError("private"), stage="deferred_actions"
        )


@pytest.mark.parametrize("source", ["watchdog", "exception"])
def test_standby_keeps_the_connected_owner_adapter_and_halts_autonomy(
    monkeypatch, tmp_path, source
):
    from skills.surface import adapter_supervisor, maez_adapter

    d = _daemon_stub(_presence=Mock(), stop=Mock())
    adapter = SimpleNamespace(
        connect=AsyncMock(return_value=True), disconnect=AsyncMock(), has_fatal_error=False
    )
    monkeypatch.setenv("MAEZ_TELEGRAM_UPDATE_WATERMARK", str(tmp_path / "mark"))
    monkeypatch.setattr(maez_adapter, "build_telegram_adapter", lambda **kw: adapter)
    supervise = adapter_supervisor.supervise_surface_adapter
    polls = []

    async def poll(_seconds):
        polls.append(d.watchdog_state)
        if len(polls) == 1:
            _halt(d, source)
        else:
            d.running = False  # explicit end of the fixture, after a poll in standby

    monkeypatch.setattr(
        adapter_supervisor, "supervise_surface_adapter", lambda **kw: supervise(sleep=poll, **kw)
    )
    d._start_surface_v2("dummy", 42)
    d._surface_v2_thread.join(timeout=5)
    assert not d._surface_v2_thread.is_alive()
    assert polls == ["observing", "safe_standby"]
    adapter.connect.assert_awaited_once()
    adapter.disconnect.assert_awaited_once()
    d._presence.close.assert_not_called()
    d.stop.assert_not_called()
    assert not d._shutdown_started.is_set()


@pytest.mark.parametrize("source", ["watchdog", "exception"])
def test_standby_health_survives_even_when_the_cycle_dependency_failed(monkeypatch, source):
    from daemon import maez_daemon as md

    d = _daemon_stub(_reasoning_loop_thread=SimpleNamespace(is_alive=lambda: False))
    ready = threading.Event()
    monkeypatch.setattr(md, "HEALTH_PORT", 0)
    monkeypatch.setattr(md, "_write_operator_startup_status", lambda _: ready.set() or True)
    monkeypatch.setattr("core.infra.systemd_notify.sd_notify", lambda _: True)
    monkeypatch.setattr(md, "perception_snapshot", Mock(side_effect=RuntimeError("private")))
    monkeypatch.setattr(md, "_s7_internal_channel_trusted", lambda _: True)
    monkeypatch.setattr(md, "cockpit_core_enabled", lambda: False)
    d.handle_message = Mock(return_value="fixture reply")
    d._birth_readiness = lambda: {}
    d._backup_freshness_class = lambda: "unavailable"
    monkeypatch.setattr(md, "_ledger_admission_health", lambda _: {})
    thread = threading.Thread(target=d._run_health_server, daemon=True)
    thread.start()
    assert ready.wait(5)
    server = d._health_server

    def request(path, payload=None):
        with closing(HTTPConnection("127.0.0.1", server.server_port, timeout=5)) as client:
            if payload is None:
                client.request("GET", path)
            else:
                client.request(
                    "POST", path, json.dumps(payload), {"Content-Type": "application/json"}
                )
            response = client.getresponse()
            assert response.status == 200
            return json.load(response)

    try:
        assert request("/operator/health")["service_mode"] == "running"
        _halt(d, source)
        body = request("/health")
        operator = request("/operator/health")
        assert request("/message", {"text": "hey"}) == {"reply": "fixture reply"}
        d.handle_message.assert_called_once()
        cockpit = request("/internal/cockpit/state")
    finally:
        server.shutdown()
        thread.join(timeout=5)
    assert not thread.is_alive()
    assert body["status"] == "safe_standby"
    assert not body["reasoning_loop"]["thread_alive"]
    assert not body["reasoning_loop"]["cycle_stalled"]
    public = body["metacognitive_watchdog"]
    assert public["watchdog_state"] == "safe_standby"
    assert public["operator_resume_required"] and public["halted_at"]
    assert "halt_summary" not in public
    assert operator["service_mode"] == "running"
    summary = operator["metacognitive_watchdog"]["halt_summary"]
    assert summary["halt_signal_id"] and summary["halt_detector"] == (
        "token_repetition" if source == "watchdog" else "cycle_exception_circuit_breaker"
    )
    assert "private" not in str(operator)
    assert cockpit["running"] and cockpit["status"] == "safe_standby"
    assert cockpit["watchdog"] == public


def test_standby_refuses_reentry_missed_consolidation_and_planning(monkeypatch):
    from daemon import maez_daemon as md

    d = _daemon_stub(_missed_consolidation=True, _run_consolidation_pass=Mock(), _loop=Mock())
    _halt(d, "watchdog")
    monkeypatch.setenv("MAEZ_LEGACY_CLOCK_SCHEDULES", "1")
    monkeypatch.setattr(md.time, "sleep", lambda _: pytest.fail("autonomous worker still running"))
    d._run_reasoning_loop_supervised()
    d._consolidation_loop()
    d._capability_planning_loop()
    d._nightly_journal_loop()
    d._sleep_shadow_loop()
    d._loop.assert_not_called()
    d._run_consolidation_pass.assert_not_called()
    assert d.running


def test_proposal_worker_admits_no_next_job_after_standby(monkeypatch):
    from skills import evolution_engine as engine

    d = _daemon_stub()
    tick = Mock(side_effect=lambda *args: _halt(d, "watchdog"))
    monkeypatch.setattr(engine, "_worker_tick", tick)
    monkeypatch.setattr(
        engine.time, "sleep", lambda _: None if tick.call_count == 1 else pytest.fail()
    )
    engine._worker_loop(d._autonomy_active)
    tick.assert_called_once()
    assert d.running


class _Boundary(BaseException):
    """Leave the real cycle before unrelated maintenance or another decision."""


@pytest.fixture
def wake(live8, tmp_path, monkeypatch):
    from core.cognition import waking_thought
    from core.health.metacognitive_watchdog import MetacognitiveWatchdog, WatchdogConfig
    from core.plastic import attention_controller as ac, bridge, event_bus, placenta_live_body
    from daemon import maez_daemon as md

    d, chat, policy, _ = live8
    ctrl = ac.AttentionController(db_path=tmp_path / "att.db", checkpoint_path=tmp_path / "att.pt")
    state = ac.AttentionState(gpu_temp_c=40, gpu_temp_limit_c=85, telemetry_fresh=True)
    decision = ctrl.decide(state, force_action="wake")
    bus = event_bus.BodyEventBus(state_dir=tmp_path, start=False)
    monkeypatch.setattr(ac, "get_live_attention_controller", lambda: ctrl)
    monkeypatch.setattr(ac, "collect_open_threads", lambda **kw: ac.OpenThreadsSnapshot())
    monkeypatch.setattr(event_bus, "get_live_event_bus", lambda **kw: bus)
    monkeypatch.setattr(bridge, "live_plastic_active", lambda: False)
    monkeypatch.setattr(placenta_live_body, "start_live_continuous_body", lambda: None)
    monkeypatch.setattr(waking_thought, "initialize", lambda: None)
    monkeypatch.setattr(md, "continuous_time_sense_enabled", lambda: False)
    monkeypatch.setattr(
        md,
        "_cycle_doorman_gate_decision",
        lambda **kw: md._CycleDoormanGateDecision(
            True,
            True,
            md.DoormanReasonCode.WAKE_ATTENTION.value,
        ),
    )
    ctrl.decide = Mock(side_effect=[decision, _Boundary()])
    d._metacognitive_watchdog = MetacognitiveWatchdog(
        config=WatchdogConfig(log_path=tmp_path / "halts")
    )
    d.actions.execute_pending.return_value = d.actions.execute_tier2_pending.return_value = []
    d._get_wake_store = lambda: SimpleNamespace(claim_due=lambda **kw: [])
    d._last_calendar_snap = d._last_screen_obs = d.telegram = None
    d._calendar_legacy_enabled = False
    d._camera_presence_state = SimpleNamespace(enabled=False)
    d._screen_cycle_counter = d._git_cycle_counter = d._presence_cycle_counter = 0
    d.SCREEN_OBSERVE_EVERY_N_CYCLES = d.GIT_EVERY_N_CYCLES = 10
    d._reddit_counter = d._cycles_since_last_thought = d._last_git_dirty_count = 0
    d._recent_thought_axes = []
    d._m1_flush_due_windows = d._get_public_context = d._ws_broadcast = Mock()
    d._record_proprioception_sample = d._check_and_alert = Mock(return_value=False)
    d._metabolic_cycle_events = d._metabolic_store_cycle_thought = Mock()
    d._s1b_optional_presentation_payload = Mock(return_value=None)
    d._s1b_flush_residue_events = Mock()
    d._settle_body_look = Mock()
    organ = d._regulation_organ

    def snapshot():
        d._regulation_organ = organ
        return dict(
            cpu={"percent": 5}, ram={"percent": 10}, time_of_day="night", day_of_week="Friday"
        )

    d._main_cycle_snapshot = snapshot

    def stage(name):
        if name == "wondering":
            raise _Boundary()

    d._mark_cycle_stage = stage
    return d, chat, policy, ctrl, state, decision, bus


def _successful_tool(d):
    d._route_capability_nomination.return_value = SimpleNamespace(
        capability="workshop_read",
        executed=True,
        failure_reason="",
        result_text='{"ok":true}',
        params={"path": "x"},
    )


@pytest.mark.parametrize(
    "text,tool,expected",
    [
        ("HEARTBEAT_OK", False, ("heartbeat_ok", 0, -0.25)),
        ("A quiet observation.\nHEARTBEAT_OK", False, ("heartbeat_ok", 0, -0.25)),
        ("Una observación.", False, ("grounded_reflection", 0, 0.0)),
        ("HEARTBEAT_OK is a possible output.", False, ("grounded_reflection", 0, 0.0)),
        ("I checked the file.", True, None),
    ],
)
def test_attention_prices_the_wake_that_earned_the_evidence(wake, text, tool, expected):
    from core.plastic.sensory_world import CausalOrigin, SensoryEvent

    d, chat, policy, ctrl, state, decision, bus = wake
    replies = [_reply7(f"<final>\n{text}\n</final>")]
    if tool:
        _successful_tool(d)
        replies.insert(0, _reply7(_call7("workshop_read", path="x")))
    chat.side_effect = replies

    def external(ts):
        bus.publish(SensoryEvent(ts, "disk_io", (0.2,), causal_origin=CausalOrigin.EXTERNAL))

    # The wake advances only the experienced clock. With a long quiet interval,
    # even four ordinary arrivals can give the withheld predictor much higher loss.
    external(time.monotonic() - 120)
    with pytest.raises(_Boundary):
        d._loop()
    assert d._last_cycle_tool_summary["tool_succeeded"] == int(tool)
    now = time.monotonic()
    for i in range(4):
        external(now + i + 1)
    with pytest.raises(_Boundary):
        d._loop()  # poll before the next decision
    with closing(sqlite3.connect(ctrl.db_path)) as db:
        rows = db.execute(
            "SELECT outcome_kind, tool_succeeded, reward FROM attention_outcomes "
            "WHERE episode_id=?",
            (decision.episode_id,),
        ).fetchall()
    if tool:
        from core.plastic.attention_controller import compute_attention_reward

        progress = policy.observe.call_args.kwargs["learning_progress"]
        assert progress is not None
        with closing(sqlite3.connect(ctrl.db_path)) as db:
            (cost,) = db.execute("SELECT resource_cost FROM attention_outcomes").fetchone()
        expected = (
            "learning_progress",
            1,
            compute_attention_reward(
                outcome_kind="learning_progress",
                learning_progress=progress,
                resource_cost=cost,
            ),
        )
    assert rows == [expected]
    assert getattr(d, "_pending_effort", None) is None and bus.poll_counterfactual_credit() is None
    assert policy.observe.call_count == int(tool)
    value = ctrl.predict_values(state)["wake_value"]
    if not tool:
        assert value <= decision.wake_value


def test_withholding_a_clock_tick_alone_cannot_earn_learning_progress(tmp_path):
    import torch
    from core.plastic.sensory_world import CausalOrigin, SensoryEvent, SensoryWorldModel

    world = SensoryWorldModel(state_dir=tmp_path)
    # Constant identical predictions, even with an extra self-generated event.
    with torch.no_grad():
        for parameter in world.net.parameters():
            parameter.zero_()

    def external(ts):
        world.ingest(
            SensoryEvent(ts, "disk_io", (0.2,), causal_origin=CausalOrigin.EXTERNAL), train=False
        )

    external(1)
    assert world.start_counterfactual_episode("wake", now_mono=2)
    world.ingest(
        SensoryEvent(60, "self_cognition", (1.0,), causal_origin=CausalOrigin.SELF_GENERATED),
        train=False,
    )
    assert world.finish_counterfactual_wake("wake", now_mono=61, resource_cost=0.05)
    for t in range(62, 66):
        external(t)
    credit = world.poll_counterfactual_credit(now_mono=66)
    assert credit.settled and credit.external_event_count == 4
    assert credit.learning_progress == 0.0 and credit.reward == -0.05


def test_a_delayed_pre_wake_sample_is_not_new_evidence(tmp_path):
    from core.plastic.sensory_world import CausalOrigin, SensoryEvent, SensoryWorldModel

    world = SensoryWorldModel(state_dir=tmp_path)
    assert world.start_counterfactual_episode("wake", now_mono=2)
    assert world.finish_counterfactual_wake("wake", now_mono=4)
    world.ingest(
        SensoryEvent(6, "body_regulation", (1.0,), causal_origin=CausalOrigin.SELF_GENERATED)
    )
    world.ingest(SensoryEvent(1, "disk_io", (0.2,), causal_origin=CausalOrigin.EXTERNAL))
    credit = world.poll_counterfactual_credit(now_mono=7)
    assert credit.external_event_count == 0


def test_repetitive_prose_with_marker_still_trips_the_real_detector(wake):
    d, chat, *_ = wake
    chat.return_value = _reply7(
        "<final>" + "one two three four five " * 30 + "\nHEARTBEAT_OK</final>"
    )
    d._loop()
    assert d.running and d.watchdog_state == "safe_standby"
    d._metabolic_store_cycle_thought.assert_not_called()


def test_new_wake_cannot_supply_evidence_to_an_unsettled_earlier_wake(wake):
    d, chat, policy, ctrl, state, first, bus = wake
    second = type(ctrl).decide(ctrl, state, force_action="wake")
    ctrl.decide.side_effect = [first, second, _Boundary()]
    _successful_tool(d)
    chat.side_effect = [
        _reply7(_call7("workshop_read", path="x")),
        _reply7("<final>Read.</final>"),
        _reply7("<final>Quiet.\nHEARTBEAT_OK</final>"),
    ]
    with pytest.raises(_Boundary):
        d._loop()
    assert not bus.poll_counterfactual_credit().settled
    d._route_capability_nomination.return_value = None
    with pytest.raises(_Boundary):
        d._loop()
    assert bus.poll_counterfactual_credit() is None
    policy.observe.assert_not_called()
    with closing(sqlite3.connect(ctrl.db_path)) as db:
        rewards = dict(db.execute("SELECT episode_id, reward FROM attention_outcomes"))
    assert rewards == {first.episode_id: None, second.episode_id: -0.25}


def test_reasoning_failure_releases_the_comparison(wake):
    d, _, _, _, _, _, bus = wake
    d._run_reasoning_turn = Mock(side_effect=RuntimeError("failed wake"))
    with pytest.raises(RuntimeError, match="failed wake"):
        d._loop()
    assert bus.start_counterfactual_episode("next")


def test_survival_loss_uses_both_endpoints_of_the_common_interval(tmp_path):
    import torch
    from core.plastic.sensory_world import SensoryWorldModel

    world = SensoryWorldModel(state_dir=tmp_path)
    net = world.net
    h = torch.ones(world.hidden_dim)
    with torch.no_grad():
        _, _, _, survival, _ = world._compute_step_loss(
            net,
            h,
            dt=60,
            target_dt=2,
            chan_idx=0,
            feats=(0.0,) * 4,
            mask=(1.0,) * 4,
            obs_indices=frozenset({0}),
        )
        expected = sum(net.rates(net.decay_state(h, t)[0])[0].item() for t in (58, 60))
    assert survival == pytest.approx(expected)


def test_halt_in_consolidation_preserves_backlog_without_starting_the_next_pass(
    tmp_path, monkeypatch
):
    from daemon import maez_daemon as md

    memory = Mock(
        _last_consolidation_was_stub=False, _LAST_EXTERNAL_CONSOLIDATION_FILE=tmp_path / "cutoff"
    )
    d = _daemon_stub(memory=memory, actions=Mock())
    memory.consolidate_daily.side_effect = lambda **kw: _halt(d, "watchdog") or "complete"
    for name in ("send_dev", "_run_reflection_synthesis_nightly", "self_analyze"):
        monkeypatch.setattr(md, name, Mock())
    d._run_consolidation_pass()
    memory.consolidate_external_exploration.assert_not_called()
    memory._save_last_external_consolidation.assert_called_once_with(
        memory._get_last_consolidation()
    )
    memory.migrate_wings.assert_not_called()
    md.send_dev.assert_not_called()


def test_planner_finishes_one_claim_without_starting_the_next_after_halt(monkeypatch):
    from core.infra import capability_integration_plans as plans

    d = _daemon_stub()
    queue, store = Mock(), Mock()
    queue.list_open.return_value = [dict(id=i, status="queued") for i in (2, 1)]
    store.get_by_queue_id.return_value = None
    store.upsert.return_value = "first"
    monkeypatch.setattr(
        plans, "plan_next", lambda *a, **kw: _halt(d, "watchdog") or SimpleNamespace()
    )
    assert plans.poll_and_plan(queue=queue, plans=store, is_running=d._autonomy_active) == ["first"]
    store.claim.assert_called_once()


def test_proposal_worker_rechecks_before_claim_after_stale_recovery(monkeypatch):
    from contextlib import nullcontext
    from skills import evolution_engine as engine

    d = _daemon_stub()
    conn = Mock()
    conn.execute.return_value.fetchall.return_value = []
    conn.commit.side_effect = lambda: _halt(d, "watchdog")
    monkeypatch.setattr(engine, "_rail_conn", lambda: nullcontext(conn))
    engine._worker_tick(d._autonomy_active)
    conn.execute.assert_called_once()


@pytest.mark.parametrize(
    "stage", ["check_promotions", "get_weaknesses", "run_evolution_cycle", "analyze"]
)
def test_halt_between_nightly_steps_stops_handoffs(monkeypatch, stage):
    from daemon import maez_daemon as md
    from skills import dev_notifier, evolution_engine, self_analysis

    memory = Mock()
    memory.consolidate_daily.return_value = memory.consolidate_external_exploration.return_value = (
        None
    )
    d = _daemon_stub(memory=memory, actions=Mock())
    monkeypatch.setenv(md.NIGHTLY_EVOLUTION_FLAG, "1")
    monkeypatch.setattr(md, "_run_reflection_synthesis_nightly", Mock())
    monkeypatch.setattr(md, "self_analyze", Mock(return_value=None))
    monkeypatch.setattr(md, "send_dev", Mock())
    monkeypatch.setattr(dev_notifier, "send_nightly_card", Mock())
    steps = [
        (
            d.actions,
            "check_promotions",
            [{"action_type": "test"}] if stage == "check_promotions" else [],
        ),
        (self_analysis, "get_weaknesses", ["test"]),
        (evolution_engine, "run_evolution_cycle", {}),
        (self_analysis, "analyze", {}),
    ]
    for obj, name, result in steps:
        fn = Mock(return_value=result)
        if name == stage:
            fn.side_effect = lambda *a, result=result, **kw: _halt(d, "watchdog") or result
        monkeypatch.setattr(obj, name, fn)
    d._run_consolidation_pass()
    assert d.watchdog_state == "safe_standby"
    for obj, name, _ in reversed(steps):
        if name == stage:
            break
        getattr(obj, name).assert_not_called()
    md.send_dev.assert_not_called()
    dev_notifier.send_nightly_card.assert_not_called()
