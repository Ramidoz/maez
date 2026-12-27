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

from core.cognition.capability_discovery import registry as real_registry
from tests.test_article_reading import URL, access_pages
from tests.test_cognition_liveness_contract import _daemon_stub
from tests.test_deliberate_web_search import engine as engine, provider as provider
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


@pytest.mark.parametrize("stage", ["plan", "persist"])
def test_planner_does_not_start_a_new_stage_after_halt(monkeypatch, stage):
    from core.infra import capability_integration_plans as plans

    d = _daemon_stub()
    queue, store = Mock(), Mock()
    queue.list_open.return_value = [dict(id=i, status="queued") for i in (2, 1)]
    store.get_by_queue_id.return_value = None

    def plan(*a, **kw):
        if stage == "plan":
            _halt(d, "watchdog")
        return SimpleNamespace()

    monkeypatch.setattr(plans, "plan_next", plan)
    store.upsert.side_effect = lambda **kw: _halt(d, "watchdog") or "first"
    created = plans.poll_and_plan(queue=queue, plans=store, is_running=d._autonomy_active)
    store.claim.assert_called_once()
    if stage == "plan":
        store.upsert.assert_not_called()
        store.release_claim.assert_called_once_with(queue_id=1)
        assert not created
    else:
        assert created == ["first"]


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


@pytest.mark.parametrize(
    "case",
    [
        "unavailable",
        "exception",
        "no_text",
        "http404", "http500", "paywall", "private", "binary", "redirect", "timeout",
        "subscription", "bot_check", "waiting", "punctuation", "bare_heartbeat", "private_continuation",
        "refused",
        "no_search",
        "continuation",
        "text",
        "search",
    ],
)
def test_web_credit_requires_a_returned_observation(wake, engine, provider, monkeypatch, case):
    from core.cognition import (
        capability_router as cr,
        capability_manifest as cm,
        capability_discovery,
    )
    from core.egress import external_fetch

    d, chat, *_, bus = wake
    action = "web_search" if case in ("refused", "no_search", "search") else "fetch_url"
    params = {"query": "fixture", "subject_kind": "public_topic"} if action == "web_search" else {
        "url": "https://example.test/a", "subject_kind": "public_topic"}
    stubs = {
        "subscription": "<p>Subscription required</p>",
        "bot_check": "<p>Verify you are human</p>",
        "waiting": "<p>Please wait...</p><noscript>Enable Javascript</noscript>",
        "punctuation": "<article><h1>Results</h1><p>Survey results.</p></article>",
    }
    if case == "punctuation":
        params["max_chars"] = 1
    failures = {"private": "preflight_refused_private_range",
                "redirect": "preflight_refused_redirect_target", "timeout": "timeout"}
    fetched = SimpleNamespace(
        ok=case in stubs or case in ("text", "no_text", "http404", "http500", "paywall", "binary"),
        status_code={"http404": 404, "http500": 500, "bare_heartbeat": 404}.get(case, 200 if case not in failures else None),
        reason_codes=(failures.get(case, "unavailable"),),
        content_type="application/pdf" if case == "binary" else "text/html",
        text={**stubs, "no_text": "<script>blank</script>", "paywall": "<p>Subscribe to continue reading</p>"}
        .get(case, "<article><p>Data from the survey.</p></article>"),
    )
    fetch = Mock(return_value=fetched, side_effect=OSError() if case == "exception" else None)
    monkeypatch.setattr(external_fetch, "fetch_text", fetch)
    if case == "refused":
        params["subject_kind"] = "unknown"
    if case == "no_search":
        provider._raises = RuntimeError("unavailable")
    monkeypatch.setattr(cm, "build_manifest", lambda **kw: [SimpleNamespace(capability=action)])
    nomination = SimpleNamespace(capability=action, params=params, producer_pass_id="fixture-pass")
    receipt = cr.route_nomination(
        nomination=nomination, engine=engine, manifest_capabilities=[action]
    )
    assert receipt.executed == (case != "refused")  # diagnostics can still mean handler completion
    d._route_capability_nomination.return_value = receipt
    if case in stubs or case in ("bare_heartbeat", "unavailable", "http404", "http500", "paywall", "private", "binary", "redirect", "timeout"):
        _saturate_progress(bus, monkeypatch)
    replies = [_reply7(_call7(action, **params))]
    if case == "private_continuation":
        fetch.return_value = SimpleNamespace(ok=False, reason_codes=("preflight_refused_loopback",))
        monkeypatch.setattr(capability_discovery, "registry", lambda *_: real_registry(engine))
        dispatch_selected = capability_discovery.dispatch_selected
        monkeypatch.setattr(capability_discovery, "dispatch_selected",
                            lambda _, *args, **kw: dispatch_selected(engine, *args, **kw))
        replies.append(_reply7(_call7(action, url="https://127.0.0.1/hidden_value", subject_kind="public_topic")))
    if case == "continuation":
        d._route_capability_nomination.return_value = SimpleNamespace(
            capability=action,
            executed=False,
            failure_reason="failed",
            result_text="",
            params=params,
        )
        dispatch = Mock(
            side_effect=lambda *_a, **kw: engine.fetch_url("https://example.test/b", "fixture")
        )
        monkeypatch.setattr(capability_discovery, "dispatch_selected", dispatch)
        replies.append(_reply7(_call7(action, url="https://example.test/b", subject_kind="public_topic")))
    final = "HEARTBEAT_OK" if case == "bare_heartbeat" else "Finished.\nHEARTBEAT_OK"
    chat.side_effect = replies + [_reply7(f"<final>{final}</final>")]
    with pytest.raises(_Boundary):
        d._loop()
    if case == "private_continuation":
        assert fetch.call_count == 2, str(chat.call_args.kwargs["messages"][-1])
        assert "hidden_value" not in str(chat.call_args.kwargs["messages"])
    if case == "continuation":
        dispatch.assert_called_once()
    if case in ("unavailable", "continuation"):
        assert "RESULT (fetch_url, ok=True)" in str(chat.call_args.kwargs["messages"])
    _assert_wake_credit(wake, observed=case in ("text", "search"))


@access_pages
def test_http_200_access_page_wake_credit(wake, engine, monkeypatch, response, reason):
    from core.cognition import capability_manifest, capability_router
    from core.egress import external_fetch

    daemon, chat, *_, bus = wake
    _saturate_progress(bus, monkeypatch)
    monkeypatch.setattr(external_fetch, "fetch_text", lambda **kw: response)
    params = dict(url=URL, subject_kind="public_topic")
    nomination = SimpleNamespace(capability="fetch_url", params=params, producer_pass_id="fixture-pass")
    monkeypatch.setattr(capability_manifest, "build_manifest", lambda **kw: [nomination])
    receipt = capability_router.route_nomination(
        nomination=nomination, engine=engine, manifest_capabilities=["fetch_url"],
    )
    daemon._route_capability_nomination.return_value = receipt
    chat.side_effect = [_reply7(_call7("fetch_url", **params)), _reply7("<final>Finished.\nHEARTBEAT_OK</final>")]
    with pytest.raises(_Boundary):
        daemon._loop()
    _assert_wake_credit(wake, observed=not reason, expected_reward=-0.30 if reason else 1.50)


def _saturate_progress(bus, monkeypatch):
    # Keep the real episode and measurement path but force the maximum reward
    # if a diagnostic is ever admitted to counterfactual evaluation.
    from dataclasses import replace

    poll = bus.poll_counterfactual_credit

    def high_progress(**kwargs):
        credit = poll(**kwargs)
        return replace(credit, learning_progress=2.0) if credit and credit.settled else credit

    monkeypatch.setattr(bus, "poll_counterfactual_credit", high_progress)


@pytest.mark.parametrize("action", ["search_files", "read_file"])
@pytest.mark.parametrize("corrected", [False, True])
def test_inspection_wake_only_credits_a_corrected_observation(wake, engine, tmp_path, monkeypatch, action, corrected):
    from core.actions.inspection_scope import InspectionScope
    from core.actions.workspace_lease import request_scope
    from core.cognition import capability_discovery as disc, capability_manifest as cm, capability_router as cr

    d, chat, *_, bus = wake
    path = tmp_path / "example.py"
    path.write_text("first\nfind_me\n")
    if action == "search_files":
        bad, good = {"query": "PRIVATE_VALUE"}, {"content_query": "find_me"}
    else:
        bad, good = dict(path=str(path), lines="PRIVATE_VALUE"), dict(path=str(path), start_line=2)
    monkeypatch.setattr(cm, "build_manifest", lambda **kw: [SimpleNamespace(capability=action)])
    monkeypatch.setattr(disc, "registry", lambda *_: real_registry(engine))
    dispatch = disc.dispatch_selected
    monkeypatch.setattr(disc, "dispatch_selected", lambda _, *args, **kw: dispatch(engine, *args, **kw))
    _saturate_progress(bus, monkeypatch)
    with request_scope(inspection=InspectionScope([tmp_path])):
        receipt = cr.route_nomination(
            nomination=SimpleNamespace(capability=action, params=bad, producer_pass_id="fixture-pass"),
            engine=engine, manifest_capabilities=[action],
        )
        d._route_capability_nomination.return_value = receipt
        replies = [_call7(action, **bad)]
        if corrected:
            replies.append(_call7(action, **good))
        chat.side_effect = [_reply7(text) for text in [*replies, "DONE"]]
        with pytest.raises(_Boundary):
            d._loop()
    summary = d._last_cycle_tool_summary
    _assert_wake_credit(wake, observed=corrected, expected_reward=1.50 if corrected else -0.30)
    assert not receipt.executed and not cr.nomination_ok(receipt)
    assert summary["tool_failed"] == 1
    feedback = str(chat.call_args_list[1].kwargs["messages"])
    assert receipt.failure_reason and receipt.failure_reason in feedback
    assert "PRIVATE_VALUE" not in feedback + str(receipt.to_dict())


def _assert_wake_credit(wake, *, observed, expected_reward=None):
    from core.plastic.sensory_world import CausalOrigin, SensoryEvent

    d, _, policy, ctrl, _, decision, bus = wake
    summary = d._last_cycle_tool_summary
    for i in range(4):
        bus.publish(
            SensoryEvent(
                time.monotonic() + i + 1, "disk_io", (0.2,), causal_origin=CausalOrigin.EXTERNAL
            )
        )
    with pytest.raises(_Boundary):
        d._loop()
    with closing(sqlite3.connect(ctrl.db_path)) as db:
        kind, success, reward = db.execute(
            "SELECT outcome_kind, tool_succeeded, reward FROM attention_outcomes "
            "WHERE episode_id=?",
            (decision.episode_id,),
        ).fetchone()
    if expected_reward is not None:
        assert reward == expected_reward
    if observed:
        assert (kind, success) == ("learning_progress", 1)
        assert policy.observe.call_args.kwargs["learning_progress"] is not None
    else:
        assert (kind, success, reward) == ("tool_failed", 0, -0.30)
        assert not any(
            c.kwargs.get("learning_progress") is not None for c in policy.observe.call_args_list
        )
    assert summary["tool_succeeded"] == int(observed)


@pytest.mark.parametrize(
    "action,params,data",
    [
        ("quote_stock", {"symbol": "XYZ"}, "Symbol,Close\nXYZ.US,45.2\n"),
        (
            "convert_currency",
            {"from_currency": "USD", "to_currency": "EUR"},
            '[{"base":"USD","quote":"EUR","rate":0.95}]',
        ),
    ],
)
@pytest.mark.parametrize("case", ["unavailable", "continuation", "success", "success_continuation"])
def test_provider_wake_credit(wake, engine, monkeypatch, action, params, data, case):
    from core.cognition import capability_discovery as disc, capability_manifest as cm
    from core.cognition import capability_router as cr
    from core.egress import external_fetch

    d, chat, *_, bus = wake
    observed = case.startswith("success")
    fetched = SimpleNamespace(ok=observed, reason_codes=("unavailable",), text=data)
    fetch = Mock(return_value=fetched)
    monkeypatch.setattr(external_fetch, "fetch_text", fetch)
    monkeypatch.setattr(cm, "build_manifest", lambda **kw: [SimpleNamespace(capability=action)])
    monkeypatch.setattr(disc, "registry", lambda *_: real_registry(engine))
    if not observed:
        _saturate_progress(bus, monkeypatch)
    replies = []
    if case.endswith("continuation"):
        d._route_capability_nomination.return_value = SimpleNamespace(
            capability=action, executed=False, failure_reason="failed", result_text="", params={}
        )
        dispatch = disc.dispatch_selected
        monkeypatch.setattr(
            disc, "dispatch_selected", lambda _, *a, **kw: dispatch(engine, *a, **kw)
        )
        replies.append(_reply7(_call7(action)))
    else:
        receipt = cr.route_nomination(
            nomination=SimpleNamespace(
                capability=action, params=params, producer_pass_id="fixture"
            ),
            engine=engine,
            manifest_capabilities=[action],
        )
        assert receipt.executed and receipt.provenance_source == "external_provider"
        d._route_capability_nomination.return_value = receipt
    replies.extend(
        [_reply7(_call7(action, **params)), _reply7("<final>Finished.\nHEARTBEAT_OK</final>")]
    )
    chat.side_effect = replies
    with pytest.raises(_Boundary):
        d._loop()
    fetch.assert_called_once()
    assert f"RESULT ({action}, ok=True)" in str(chat.call_args.kwargs["messages"])
    _assert_wake_credit(wake, observed=observed)


@pytest.mark.parametrize(
    "action,params,payload",
    [
        ("quote_stock", {"symbol": ""}, None),
        ("quote_stock", {"symbol": "XYZ"}, "Symbol,Close\nXYZ.US,N/D"),
        ("quote_stock", {"symbol": "XYZ"}, "Symbol,Close\nXYZ.US,nan"),
        ("quote_stock", {"symbol": "XYZ"}, "Symbol,Close\n,20"),
        ("quote_stock", {"symbol": "XYZ"}, "Symbol,Close\nOTHER.US,20"),
        ("convert_currency", {"from_currency": "USD", "to_currency": "USD"}, None),
        ("convert_currency", {"from_currency": "USD", "to_currency": "EUR"}, "{}"),
        ("convert_currency", {"from_currency": "USD", "to_currency": "EUR"}, '[{"rate":0.9}]'),
        (
            "convert_currency",
            {"from_currency": "USD", "to_currency": "EUR"},
            '{"rates":{"EUR":0.9}}',
        ),
        (
            "convert_currency",
            {"from_currency": "USD", "to_currency": "EUR"},
            '[{"base":"USD","quote":"EUR","rate":-1}]',
        ),
        (
            "convert_currency",
            {"from_currency": "USD", "to_currency": "EUR"},
            '[{"base":"USD","quote":"GBP","rate":0.9}]',
        ),
    ],
)
def test_provider_without_requested_data(engine, monkeypatch, action, params, payload):
    from core.cognition import capability_router as cr
    from core.egress import external_fetch

    fetch = Mock(return_value=SimpleNamespace(ok=True, text=payload))
    monkeypatch.setattr(external_fetch, "fetch_text", fetch)
    receipt = cr.route_nomination(
        nomination=SimpleNamespace(capability=action, params=params),
        engine=engine,
        manifest_capabilities=[action],
    )
    assert receipt.executed and not cr.nomination_ok(receipt)
    assert fetch.call_count == int(payload is not None)


@pytest.mark.parametrize(
    "action,packet,observed",
    [
        ("untyped_provider", {"ok": True}, False),
        ("body_inquire", {"status": "unavailable"}, False),
        ("body_inquire", {"status": "ok"}, True),
        ("body_consolidate", {"samples_replayed": 0}, False),
        ("body_consolidate", {"samples_replayed": 1}, True),
        ("organ_trial", {"status": "rejected"}, False),
        ("organ_trial", {"status": "rejected", "candidate_rmse": 0.5}, True),
        (
            "runtime_observe",
            {"scopes": {"user": {"queried": True, "status": "UNAVAILABLE"}}},
            False,
        ),
        (
            "runtime_observe",
            {"scopes": {"user": {"queried": True, "active_state": "inactive"}}},
            True,
        ),
        ("capability_discover", {"status": "unknown_capability"}, False),
        ("capability_discover", {"entry": {"route_reason": "unknown_capability"}}, False),
        ("capability_discover", {"not_delivered": True}, False),
        ("capability_discover", {"entries": []}, True),
    ],
)
def test_direct_observation_contract(action, packet, observed):
    from core.cognition.capability_router import observation_ok

    assert observation_ok(action, json.dumps(packet)) is observed


def test_schedule_refusal_is_not_an_observation(engine, tmp_path, monkeypatch):
    from core.actions import action_engine as ae
    from core.cognition import capability_router as cr
    from core.self_dev import workshop_runtime as wr

    monkeypatch.setattr(wr, "DEFAULT_WAKES_DB", tmp_path / "wakes.db")
    monkeypatch.setattr(ae._REMEMBER_TURN_STATE, "saw_external_web", True, raising=False)
    for action, observed in [("list", True), ("cancel", False)]:
        receipt = cr.route_nomination(
            nomination=SimpleNamespace(capability="schedule_wake", params={"action": action}),
            engine=engine,
            manifest_capabilities=["schedule_wake"],
        )
        assert receipt.executed and cr.nomination_ok(receipt) is observed


def test_tool_wake_halt_cancels_shadow_and_effort(wake):
    d, chat, _, _, _, _, bus = wake
    _successful_tool(d)
    chat.side_effect = [_reply7(_call7("workshop_read", path="x")), _reply7("a b c d " * 40)]
    d._loop()
    assert d.watchdog_state == "safe_standby"
    assert bus.poll_counterfactual_credit() is None
    assert d._pending_effort is None and d._pending_tool_wake is None


def test_expired_comparison_freezes_until_polled(tmp_path):
    from core.plastic.sensory_world import CausalOrigin, SensoryEvent, SensoryWorldModel

    world = SensoryWorldModel(state_dir=tmp_path)
    assert world.start_counterfactual_episode("wake", now_mono=1)
    assert world.finish_counterfactual_wake("wake", now_mono=2, eval_window_s=5)
    for ts in (4, 5, 6, 7, 8):
        world.ingest(SensoryEvent(ts, "disk_io", (0.2,), causal_origin=CausalOrigin.EXTERNAL))
    assert world._shadow.last_mono_ts == 7
    assert world.poll_counterfactual_credit(now_mono=9).external_event_count == 4


@pytest.mark.parametrize("pattern", ["quiet", "restart", "interleaved", "flat", "burst"])
def test_scalar_halt_stops_before_inference(wake, tmp_path, pattern):
    from core.evolution.temperament import Temperament

    d, chat, *_ = wake
    d.temperament = Temperament(tmp_path / "temperament.db")
    d.watchdog_state = "observing"
    watchdog = d._metacognitive_watchdog
    first, second, *_ = sorted(watchdog.config.scalar_allowlist)
    if pattern == "restart":
        for _ in range(10):
            d.temperament.record_event(parameter=first, value=0.5)
        d.temperament = Temperament(d.temperament.db_path)
    # End each pass just after the real watchdog sampling boundary.
    d._mark_cycle_stage = Mock(side_effect=_Boundary)
    for i in range(25):
        if i == 0 or pattern == "flat":
            d.temperament.record_event(parameter=first, value=0.5)
        elif pattern == "interleaved":
            d.temperament.record_event(parameter=second, value=i % 2)
        elif pattern == "burst" and i == 1:
            for _ in range(9):
                d.temperament.record_event(parameter=first, value=0.5)
        try:
            d._loop()
        except _Boundary:
            continue
        break
    if pattern in ("quiet", "restart", "interleaved"):
        assert d.watchdog_state == "observing" and d._mark_cycle_stage.call_count == 25
        assert list(watchdog._scalars[first]) == [0.5]
        return
    assert d._mark_cycle_stage.call_count == (9 if pattern == "flat" else 1)
    chat.assert_not_called()
    assert d.running and d.watchdog_state == "safe_standby"
    assert d._watchdog_halt_summary["halt_detector"] == "drive_scalar_flatline"


@pytest.mark.parametrize("fault", ["cancel_counterfactual_episode", "record_outcome"])
def test_cancellation_error_does_not_abort_the_next_wake(wake, fault):
    d, chat, _, ctrl, state, first, bus = wake
    second = type(ctrl).decide(ctrl, state, force_action="wake")
    ctrl.decide.side_effect = [first, second]
    _successful_tool(d)
    chat.side_effect = [
        _reply7(_call7("workshop_read", path="x")),
        _reply7("Read."),
        _reply7("HEARTBEAT_OK"),
    ]
    with pytest.raises(_Boundary):
        d._loop()
    assert d._pending_effort
    d._route_capability_nomination.return_value = None
    target = ctrl if fault == "record_outcome" else bus
    setattr(target, fault, Mock(side_effect=sqlite3.OperationalError("database is locked")))
    with pytest.raises(_Boundary):
        d._loop()
    assert chat.call_count == 3
    assert d._pending_effort is None and d._pending_tool_wake is None


def test_planning_halt_blocks_card_handoff(monkeypatch):
    from daemon import maez_daemon as md
    from core.infra import (
        capability_integration_plans as plans,
        capability_acquisition_queue as queue,
    )

    d = _daemon_stub(_surface_integration_plan_card=Mock())
    monkeypatch.setattr(md.time, "sleep", lambda _: None)
    monkeypatch.setattr(queue, "AcquisitionQueue", Mock())
    monkeypatch.setattr(
        plans, "IntegrationPlanStore", lambda: SimpleNamespace(list_pending_review=lambda: [])
    )
    monkeypatch.setattr(plans, "poll_and_plan", lambda **kw: _halt(d, "watchdog") or ["draft"])
    d._capability_planning_loop()
    d._surface_integration_plan_card.assert_not_called()


@pytest.mark.parametrize("stage", ["inference", "store"])
def test_journal_halt_stops_before_next_write_or_heartbeat(monkeypatch, tmp_path, stage):
    from daemon import maez_daemon as md
    from core import llm_client

    d = _daemon_stub(
        memory=Mock(),
        system_prompt="fixture",
        _build_audit_evidence_envelope=Mock(return_value=None),
        _write_developmental_heartbeat=Mock(),
    )
    d.memory.memory_stats.return_value = dict(raw=1, daily=0, core=0)
    monkeypatch.setattr(md, "BASE_DIR", tmp_path)
    monkeypatch.setattr(
        md, "perception_snapshot", lambda: dict(cpu=dict(percent=0), ram=dict(percent=0), disk={})
    )
    monkeypatch.setattr("core.safety.audited_output.audit_assistant_text", lambda text, **kw: text)
    monkeypatch.setenv("MAEZ_LEGACY_CLOCK_SCHEDULES", "1")

    def chat(**kw):
        if stage == "inference":
            _halt(d, "watchdog")
        return _reply7("Journal entry.")

    monkeypatch.setattr(llm_client, "chat", chat)
    if stage == "store":
        d.memory.store_core.side_effect = lambda *a, **kw: _halt(d, "watchdog")
    d._write_journal_entry()
    assert d.watchdog_state == "safe_standby"
    if stage == "inference":
        assert not (tmp_path / "PROGRESS.md").exists()
        d.memory.store_core.assert_not_called()
    d._write_developmental_heartbeat.assert_not_called()


@pytest.mark.parametrize("stage", ["select", "claim", "process", "exception"])
def test_proposal_halt_blocks_claim_processing_and_completion(tmp_path, monkeypatch, stage):
    from contextlib import contextmanager
    from skills import evolution_engine as ee

    d = _daemon_stub()
    monkeypatch.setattr(ee, "EVOLUTION_DB", str(tmp_path / "rail.db"))
    ee._init_rail_schema()
    rail = ee._rail_conn
    with rail() as db:
        db.execute("INSERT INTO proposal_jobs (id) VALUES (1)")

    @contextmanager
    def guarded():
        with rail() as db:

            def execute(sql, *args):
                cur = db.execute(sql, *args)
                if (stage == "select" and sql.startswith("SELECT id FROM proposal_jobs")) or (
                    stage == "claim" and "SET state='processing'" in sql
                ):
                    _halt(d, "watchdog")
                return cur

            yield SimpleNamespace(execute=execute, commit=db.commit, rollback=db.rollback)

    def process(*args, **kwargs):
        _halt(d, "watchdog")
        if stage == "exception":
            raise RuntimeError("interrupted")
        return {"candidate_id": 42}

    monkeypatch.setattr(ee, "_rail_conn", guarded)
    monkeypatch.setattr(ee, "process_proposal_job", Mock(side_effect=process))
    ee._worker_tick(d._autonomy_active)
    if stage in ("select", "claim"):
        ee.process_proposal_job.assert_not_called()
    with rail() as db:
        row = db.execute(
            "SELECT state, attempt_count, candidate_id, finished_at FROM proposal_jobs"
        ).fetchone()
    assert row == ("pending", 0, None, None)


@pytest.mark.parametrize("standby", [False, True])
@pytest.mark.parametrize("connected", [False, True])
def test_websocket_releases_listener_and_loop_only_at_ordinary_stop(
    tmp_path, monkeypatch, standby, connected
):
    from websockets.sync.client import connect
    import socket
    from contextlib import asynccontextmanager
    from daemon import maez_daemon as md

    d = _daemon_stub(
        memory=Mock(),
        _ws_clients=set(),
        _remove_pid=Mock(),
        _ensure_recall_shadow_worker=Mock(),
        _close_gateway_recorder=Mock(),
    )
    del d.stop  # exercise the production stop ladder
    monkeypatch.setattr(md, "SHUTDOWN_FILE", tmp_path / "shutdown")
    for fn in ("continuity_shutdown", "wake_word_stop", "voice_output_shutdown"):
        monkeypatch.setattr(md, fn, Mock())
    for fn in (
        "core.cognition.waking_thought.shutdown",
        "core.self_dev.living_workshop.SUPERVISOR.shutdown",
        "core.plastic.event_bus.stop_live_event_bus",
        "core.plastic.placenta_live_body.stop_live_continuous_body",
        "core.health.shared_executor.shutdown_shared_executor",
    ):
        monkeypatch.setattr(fn, Mock())
    listen = md.websockets.serve
    ready = threading.Event()
    addresses = []

    @asynccontextmanager
    async def local_server(handler, host, port, **kw):
        async with listen(handler, host, 0, **kw) as server:
            addresses.append(server.sockets[0].getsockname())
            ready.set()
            yield server

    monkeypatch.setattr(md.websockets, "serve", local_server)
    worker = threading.Thread(target=d._run_ws_server, daemon=True)
    worker.start()
    assert ready.wait(5)
    loop = d._ws_loop
    host, port = addresses[0]
    peer = connect(f"ws://{host}:{port}", close_timeout=1, open_timeout=2) if connected else None
    try:
        if standby:
            _halt(d, "watchdog")
        if peer:
            assert peer.ping().wait(2) and d._ws_clients
        else:
            with socket.create_connection(addresses[0], timeout=2):
                pass
        started = time.monotonic()
        d.stop()
        assert time.monotonic() - started < 4
        assert not worker.is_alive() and loop.is_closed() and not d._ws_clients
        if peer:
            assert peer.close_code == 1001
        with (
            pytest.raises(ConnectionRefusedError),
            socket.create_connection(addresses[0], timeout=2),
        ):
            pass
    finally:
        if peer:
            peer.close()
        worker.join(5)


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("rejected,expected", [
    (_call7("workshop_reed", path="y"), "productive_tool"),
    (_call7("web_search", query="reef"), "tool_failed"),
    (_call7("fetch_url", url=URL), "tool_failed"),
    (_call7("frontier_investigate"), "tool_failed"),
    (_call7("fixture_external_provider"), "tool_failed"),
    ("TOOL_CALL: {", "tool_failed"),
    ('TOOL_CALL: {"action": true}', "tool_failed"),
    ('TOOL_CALL: {"action": {"query": "bad"}}', "tool_failed"),
])
def test_corrected_workshop_read_retains_local_wake_credit(wake, monkeypatch, rejected, expected, stream):
    from core.cognition import capability_discovery, waking_thought
    from daemon.maez_daemon import _cycle_wake_outcome

    d, chat, _, _, _, decision, _ = wake
    _successful_tool(d)
    if not stream:
        monkeypatch.setattr(waking_thought.WakingThought, "begin", lambda *args: None)
    monkeypatch.setattr(capability_discovery, "registry", lambda engine: {
        "fixture_external_provider": {"family": "public-provider"},
    })
    read = Mock(return_value=SimpleNamespace(execution_completed=True, success=True, output='{"ok":true}'))
    monkeypatch.setattr(capability_discovery, "dispatch_selected", read)
    chat.side_effect = [_reply7(reply) for reply in (
        _call7("workshop_read", path="x"), rejected, _call7("workshop_read", path="y"), "DONE",
    )]
    with pytest.raises(_Boundary):
        d._loop()
    read.assert_called_once()
    assert read.call_args.args[1:] == ("workshop_read", {"path": "y"})
    summary = d._last_cycle_tool_summary
    assert (summary["tool_total"], summary["tool_failed"], summary["tool_succeeded"]) == (3, 1, 2)
    assert _cycle_wake_outcome("DONE", summary, preempted=False) == expected
    assert (getattr(d, "_pending_tool_wake", None) == decision.episode_id) == (expected == "productive_tool")


def test_failed_workshop_receipt_does_not_admit_a_comparison(wake):
    d, chat, _, _, _, _, bus = wake
    _successful_tool(d)
    d._route_capability_nomination.return_value.result_text = '{"ok":false}'
    chat.side_effect = [
        _reply7(_call7("workshop_read", path="x")),
        _reply7("Finished.\nHEARTBEAT_OK"),
    ]
    with pytest.raises(_Boundary):
        d._loop()
    assert d._last_cycle_tool_summary["tool_succeeded"] == 0
    assert bus.poll_counterfactual_credit() is None


def test_proposal_halt_during_intent_blocks_retry(tmp_path, monkeypatch):
    from skills import evolution_engine as ee

    d = _daemon_stub()
    monkeypatch.setattr(ee, "EVOLUTION_DB", str(tmp_path / "rail.db"))
    ee._init_rail_schema()
    with ee._rail_conn() as db:
        db.execute("INSERT INTO proposal_jobs (id, weakness_description) VALUES (1, 'fixture')")
    monkeypatch.setattr(
        ee,
        "_extract_editable_targets",
        lambda _: [
            dict(
                name="SCORE_WEIGHT_GROUNDING", type="int", current_value=20, lineno=1, target_rank=1
            )
        ],
    )
    intent = Mock(side_effect=lambda _: _halt(d, "watchdog") or ("invalid", None))
    monkeypatch.setattr(ee, "_call_ollama_for_intent", intent)
    ee._worker_tick(d._autonomy_active)
    assert intent.call_count == 1
    with ee._rail_conn() as db:
        assert db.execute("SELECT state, attempt_count FROM proposal_jobs").fetchone() == (
            "pending",
            0,
        )


def test_workshop_process_list_is_an_observation(wake, engine, monkeypatch, tmp_path):
    from core.self_dev import workshop_runtime

    d, chat, _, _, _, _, bus = wake

    monkeypatch.setattr(workshop_runtime, "DEFAULT_WORKSHOP_DIR", tmp_path / "workshop")
    response = engine.workshop_process("list")
    assert response.success and "processes" in json.loads(response.output)
    d._route_capability_nomination.return_value = SimpleNamespace(
        capability="workshop_process",
        executed=True,
        failure_reason="",
        result_text=response.output,
        params={"action": "list"},
    )
    chat.side_effect = [_reply7("List processes."), _reply7("Finished.")]
    with pytest.raises(_Boundary):
        d._loop()
    assert d._last_cycle_tool_summary["tool_succeeded"] == 1
    assert bus.poll_counterfactual_credit() is not None


@pytest.mark.parametrize("failure", ["poll", "finish"])
def test_failed_credit_transport_cannot_leave_a_shadow(wake, monkeypatch, failure):
    d, chat, _, _, _, _, bus = wake
    _successful_tool(d)
    chat.side_effect = [
        _reply7(_call7("workshop_read", path="x")),
        _reply7("Read."),
        _reply7("HEARTBEAT_OK"),
    ]
    error = Mock(side_effect=sqlite3.OperationalError("database is locked"))
    if failure == "finish":
        monkeypatch.setattr(bus, "finish_counterfactual_wake", error)
    with pytest.raises(_Boundary):
        d._loop()
    if failure == "poll":
        monkeypatch.setattr(bus, "poll_counterfactual_credit", error)
        d._route_capability_nomination.return_value = None
        with pytest.raises(_Boundary):
            d._loop()
    assert bus.start_counterfactual_episode("next")
    assert d._pending_effort is None


def test_halt_in_developmental_heartbeat_prevents_audit_inference(monkeypatch):
    from core import llm_client
    from core.brain import developmental_heartbeat

    d = _daemon_stub(
        system_prompt="fixture",
        memory=Mock(),
        _build_audit_evidence_envelope=Mock(return_value=None),
    )
    monkeypatch.setattr(developmental_heartbeat, "already_recorded", lambda *a: False)
    monkeypatch.setattr("core.brain.continuity_ledger.summarize_day", lambda _: "")
    monkeypatch.setattr(llm_client, "chat", lambda **kw: _halt(d, "watchdog") or _reply7("entry"))
    audit = Mock()
    monkeypatch.setattr("core.safety.audited_output.audit_assistant_text", audit)
    d._write_developmental_heartbeat(
        date_str="2026-01-01",
        day_name="Thursday",
        journal_summary="fixture",
        cycle_count=1,
        error_count=0,
        warning_count=0,
        action_count=0,
        alert_count=0,
        stats={},
    )
    assert d.watchdog_state == "safe_standby"
    audit.assert_not_called()
    d.memory.store_core.assert_not_called()


@pytest.mark.parametrize("halt", [False, True])
def test_candidate_publication_requires_both_validators_while_active(tmp_path, monkeypatch, halt):
    from skills import evolution_engine as ee

    d = _daemon_stub()
    monkeypatch.setattr(ee, "EVOLUTION_DB", str(tmp_path / "rail.db"))
    ee._init_rail_schema()
    with ee._rail_conn() as db:
        db.execute("INSERT INTO proposal_jobs (id, weakness_description) VALUES (1, 'fixture')")
    for name, value in {
        "_extract_editable_targets": ["x"],
        "_generate_patch_intent": dict(target_name="x", proposed_value=1),
        "_validate_patch_intent": (True, ""),
        "_synthesize_edit": ("x=0", "x=1"),
        "score_proposal_usefulness": {"overall": "strong"},
        "_validate_diff_structure": (True, ""),
        "_file_sha256": "fixture",
        "load_candidate_for_display": None,
        "_log_evolution": None,
    }.items():
        monkeypatch.setattr(ee, name, Mock(return_value=value))
    monkeypatch.setattr("core.continuity.set_mode_override", Mock())

    def validator(*args, **kwargs):
        if halt:
            _halt(d, "watchdog")
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(ee, "_subprocess", SimpleNamespace(run=Mock(side_effect=validator)))
    ee._worker_tick(d._autonomy_active)
    assert ee._subprocess.run.call_count == (1 if halt else 2)
    with ee._rail_conn() as db:
        job = db.execute("SELECT state, candidate_id FROM proposal_jobs").fetchone()
        candidates = db.execute("SELECT id FROM candidates").fetchall()
    assert (job, candidates) == ((("pending", None), []) if halt else (("done", 1), [(1,)]))


def test_next_operator_start_recovers_only_unsurfaced_draft(tmp_path, monkeypatch):
    from daemon import maez_daemon as md
    from core.decision import pending_cards
    from core.infra import (
        capability_integration_plans as plans,
        capability_acquisition_queue as queue,
    )

    store = plans.IntegrationPlanStore(tmp_path / "plans.db")
    cards = pending_cards.PendingCardStore(tmp_path / "cards.db")
    monkeypatch.setattr(plans, "IntegrationPlanStore", lambda: store)
    monkeypatch.setattr(queue, "_DEFAULT_QUEUE_PATH", tmp_path / "queue.db")
    from tests.test_capability_search_scope import queued_acquisition
    queued_acquisition(cards)
    plan_id, = plans.poll_and_plan(queue=queue.AcquisitionQueue(), plans=store)
    monkeypatch.setattr(pending_cards, "PendingCardStore", lambda: cards)
    monkeypatch.setattr(plans, "poll_and_plan", lambda **kw: [])

    def boot():
        d = _daemon_stub()

        def sleep(seconds):
            if seconds > 10:
                d.running = False

        monkeypatch.setattr(md.time, "sleep", sleep)
        d._capability_planning_loop()

    boot()
    (card,) = cards.list_open_by_action("integration.review_plan")
    assert card.params["plan_id"] == plan_id
    cards.deny(card.request_id, user_id=card.user_id, via="test")
    boot()
    assert not cards.list_open_by_action("integration.review_plan")


def test_planning_retries_when_acquisition_finishes_after_draft(tmp_path, monkeypatch):
    from daemon import maez_daemon as md
    from core.decision import pending_cards
    from core.infra import capability_acquisition_queue as queue, capability_integration_plans as plans
    from tests.test_capability_search_scope import queued_acquisition

    cards = pending_cards.PendingCardStore(tmp_path / "cards.db")
    monkeypatch.setattr(queue, "_DEFAULT_QUEUE_PATH", tmp_path / "queue.db")
    monkeypatch.setenv("MAEZ_CAPABILITY_PLANS_DB", str(tmp_path / "plans.db"))
    monkeypatch.setattr(pending_cards, "PendingCardStore", lambda: cards)
    origin, output = queued_acquisition(cards, complete=False)
    daemon = _daemon_stub()
    observed = []
    poll = plans.poll_and_plan

    def tick(**kwargs):
        observed.append(len(cards.list_open_by_action("integration.review_plan")))
        if len(observed) == 2:
            cards.mark_done(origin, output)
        if len(observed) == 3:
            daemon.running = False
        return poll(**kwargs)

    monkeypatch.setattr(plans, "poll_and_plan", tick)
    monkeypatch.setattr(md.time, "sleep", lambda _: None)
    daemon._capability_planning_loop()
    assert observed == [0, 0, 1]
