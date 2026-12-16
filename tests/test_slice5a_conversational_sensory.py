"""Slice 5A. Disposable worlds, synthetic arrivals and matched physical traces."""

import math
import socket
import threading
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
import torch

from core.plastic.sensory_world import CausalOrigin, SensoryEvent, SensoryWorldModel
from tests.test_slice4b_chat_felt_body import chat, organs as organs

EXTERNAL = CausalOrigin.EXTERNAL
SECRET = "How are the experiments running?"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    for key in ("MAEZ_DATA", "MAEZ_HOME", "MAEZ_CACHE", "MAEZ_CONFIG"):
        monkeypatch.setenv(key, str(tmp_path))
    monkeypatch.setenv("MAEZ_PLASTIC_BODY_ENABLED", "0")
    monkeypatch.setenv("MAEZ_SECRETS_DISABLE_NEW_LOADER", "1")
    monkeypatch.setenv("MAEZ_IPHONE_INGEST_TOKEN", "dummy-test")
    monkeypatch.setattr(socket.socket, "connect", Mock(side_effect=OSError("offline")))
    monkeypatch.chdir(tmp_path)


def dialogue(ts, size=0.4):
    return SensoryEvent(ts, "dialogue", (size, 0.3, 0.0, 0.1), causal_origin=EXTERNAL)


def physical(ts):
    return SensoryEvent(ts, "net_flow", (0.1, 0.3, 0.2, 0.5), causal_origin=EXTERNAL)


def test_dialogue_trains_time_features_and_hipp_projection_but_never_settles_credit(tmp_path):
    from core.plastic.attention_controller import compute_attention_reward

    w = SensoryWorldModel(state_dir=tmp_path, hidden_dim=24)
    before = w.net.hipp_proj.weight.detach().clone()
    h = w.hidden_state.clone()
    assert w.start_counterfactual_episode("quiet", now_mono=0)
    with patch.object(w, "_step_shadow_locked", wraps=w._step_shadow_locked) as step:
        w.ingest(dialogue(1))
        assert step.call_args.kwargs["score"] is False
        assert torch.equal(w._shadow.hidden_state, w.hidden_state)
        assert not torch.equal(h, w.hidden_state)
    w.finish_counterfactual_wake("quiet", now_mono=2, eval_window_s=40)
    for ts in (4, 7, 10, 13, 16):
        w.ingest(dialogue(ts))
    assert torch.equal(w._shadow.hidden_state, w.hidden_state)
    credit = w.poll_counterfactual_credit(now_mono=17)
    assert credit.external_event_count == 0 and not credit.settled
    expired = w.poll_counterfactual_credit(now_mono=45)
    assert expired.settled and expired.learning_progress is expired.reward is None
    assert (
        compute_attention_reward(
            outcome_kind="learning_progress", learning_progress=expired.learning_progress
        )
        is None
    )

    # Compare predictions made BEFORE each gradient step on a repeating physical rhythm.
    receipts = [w.ingest(dialogue(16 + 3 * i), observable_channels=set()) for i in range(1, 81)]
    nll = [r.arrival_nll + r.survival_nll for r in receipts]
    assert all(r.survival_nll > 0 for r in receipts)
    assert sum(nll[-10:]) < sum(nll[:10])
    assert sum(r.feature_mse for r in receipts[-10:]) < sum(r.feature_mse for r in receipts[:10])
    assert not torch.equal(before, w.net.hipp_proj.weight)
    assert w.evaluate_elapsed(now_mono=300).most_overdue_channel == "dialogue"


def run_matched(root, pulses, *, reload=False):
    from core.plastic.attention_controller import compute_attention_reward

    w = SensoryWorldModel(state_dir=root, hidden_dim=16)
    for ts in range(1, 6):
        w.ingest(physical(ts))
    if "before" in pulses:
        w.ingest(dialogue(5.4))
    if reload:
        w.save()
        w = SensoryWorldModel(state_dir=root, hidden_dim=16)
    w.start_counterfactual_episode("wake", now_mono=6)
    # Force a genuinely non-identical twin. Shared training with score=False alone leaks.
    w.ingest(SensoryEvent(7, "self_cognition", (1.0,), causal_origin=CausalOrigin.SELF_GENERATED))
    if "during" in pulses:
        w.ingest(dialogue(7.01, 0.9))
    w.finish_counterfactual_wake("wake", now_mono=8)
    for ts in range(10, 18, 2):
        if "after" in pulses:
            w.ingest(dialogue(ts - 0.25, 0.05))
        w.ingest(physical(ts))
    scored = w.control_world._shadow
    raw = (tuple(scored.losses_experienced), tuple(scored.losses_withheld))
    credit = w.poll_counterfactual_credit(now_mono=20)
    assert credit.external_event_count == len(raw[0]) == len(raw[1]) == 4
    assert credit.learning_progress and credit.settled
    reward = compute_attention_reward(
        outcome_kind="learning_progress",
        learning_progress=credit.learning_progress,
        resource_cost=credit.resource_cost,
    )
    assert w._shadow is None and w.control_world._shadow is None
    return raw, credit, reward


@pytest.mark.parametrize(
    "pulses,reload",
    [
        ({"during", "after"}, False),
        ({"after"}, False),
        ({"before", "during", "after"}, False),
        ({"before"}, True),
    ],
)
def test_dialogue_has_bit_exact_zero_impact_on_nonzero_wake_credit(tmp_path, pulses, reload):
    baseline = run_matched(tmp_path / "silent", set(), reload=reload)
    assert run_matched(tmp_path / "talk", pulses, reload=reload) == baseline


def test_cancellation_clears_both_twins_and_no_action_means_zero_credit(tmp_path):
    w = SensoryWorldModel(state_dir=tmp_path, hidden_dim=16)
    w.ingest(dialogue(1))
    w.start_counterfactual_episode("cancel", now_mono=2)
    w.cancel_counterfactual_episode("cancel")
    assert w.control_world._shadow is w._shadow is None
    assert w.start_counterfactual_episode("next", now_mono=3)
    w.finish_counterfactual_wake("next", resource_cost=0.0, now_mono=4)
    for ts in range(5, 9):
        w.ingest(dialogue(ts - 0.2))
        w.ingest(physical(ts))
    credit = w.poll_counterfactual_credit(now_mono=10)
    assert credit.learning_progress == credit.reward == 0.0


def test_quiet_night_and_surprising_dialogue_cannot_change_attention_or_upkeep(
    tmp_path, monkeypatch
):
    from core.plastic import event_bus as eb

    clock = [100.0]
    monkeypatch.setattr(eb, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    buses = []
    for name in ("quiet", "talk"):
        bus = eb.BodyEventBus(
            state_dir=tmp_path / name, repo_root=tmp_path, workshop_dir=tmp_path / "ws"
        )
        bus._sensor.poll_deltas = Mock(return_value=[])
        buses.append(bus)
    quiet, talk = buses
    talk._thread = threading.current_thread()
    monkeypatch.setattr(eb, "_LIVE_BUS", talk)
    monkeypatch.setenv("MAEZ_PLASTIC_BODY_ENABLED", "1")

    def compare():
        for bus in buses:
            bus.tick()
        assert quiet.regulation_snapshot() == talk.regulation_snapshot()
        baseline, with_chat = [b.felt_present_snapshot() for b in buses]
        for key in ("last_surprise_pct", "absence_surprise_pct", "last_channel"):
            assert baseline[key] == with_chat[key]
        return with_chat

    for i in range(20):
        clock[0] += 2
        assert eb.enqueue_dialogue(char_len=20 if i < 19 else 10**6, has_media=i == 19)
        compare()
    assert talk.world.snapshot()["last_channel"] == "dialogue"
    for _ in range(8 * 60):
        clock[0] += 60
        gate = compare()
        assert max(gate["last_surprise_pct"], gate["absence_surprise_pct"]) < 0.90
    assert talk.presence_snapshot()["absence_surprise_pct"] >= 0.90
    for _ in range(6):
        clock[0] += 1
        for bus in buses:
            bus._sensor.poll_deltas.return_value = [physical(clock[0])]
            bus._sensor.observable_channels = {"net_flow"}
        compare()
    assert talk.world.last_mono_ts == clock[0]
    assert "dialogue" in talk.world._channel_to_idx
    assert "dialogue" not in talk.world.control_world._channel_to_idx


def test_real_owner_and_peer_arrivals_only_once_after_snapshot(organs, monkeypatch, tmp_path):
    from core.infra import presence
    from core.plastic import event_bus as eb
    from core.plastic.chat_felt_body import chat_felt_body
    from daemon.maez_daemon import MaezDaemon

    bus = organs.bus
    bus._thread = threading.current_thread()  # manually driven bus
    bus._sensor.poll_deltas = lambda *a, **kw: []
    original = MaezDaemon.handle_message
    surface = ["telegram_surface"]

    def inbound(self, text, **kw):
        return original(self, SECRET, **dict(kw, source=surface[0]))

    monkeypatch.setattr(MaezDaemon, "handle_message", inbound)
    order = []
    real_enqueue = eb.enqueue_dialogue

    def snapshot(*a, **kw):
        order.append("read")
        return chat_felt_body(*a, **kw)

    def enqueue(**kw):
        order.append("enqueue")
        return real_enqueue(**kw)

    with (
        patch("core.plastic.chat_felt_body.chat_felt_body", side_effect=snapshot),
        patch.object(eb, "enqueue_dialogue", side_effect=enqueue),
    ):
        first = chat(organs)
        assert "dialogue/external" not in first["messages"][-1]["content"]
        assert order == ["read", "enqueue"]
        surface[0] = "web"
        chat(organs, owner=False, special="photo")
        surface[0] = "unknown"
        chat(organs, owner=False)
        assert order == ["read", "enqueue", "enqueue"]
    assert len(bus._dialogue) == 2
    assert SECRET not in repr(bus._dialogue)
    bus.tick()
    rows = [e for e in bus.world.ring.recent_events() if e.channel == "dialogue"]
    assert len(rows) == 2  # no Qwen replies, history, tool or synthetic turns
    for e in rows:
        assert e.causal_origin == EXTERNAL and not e.summary_tag
        assert len(e.features) == 4 and all(0 <= v <= 1 for v in e.features)
        assert e.features[0] == pytest.approx(math.log1p(len(SECRET)) / 10)
    assert rows[0].validity_mask[1] == rows[0].features[2] == 0
    assert rows[1].validity_mask[1] == rows[1].features[2] == 1
    assert rows[1].features[1] > 0
    facts, _ = chat_felt_body(organs.daemon, {})
    assert "dialogue/external" in facts
    path = tmp_path / "presence_snapshot.json"
    monkeypatch.setattr(presence, "snapshot_path", lambda: path)
    presence.PresencePublisher().publish(
        cycle_count=1,
        stage="cycle_sleep",
        sensory=bus.presence_snapshot(),
        regulator={"target_cycle_s": 30},
        jobs=[],
        learning={},
    )
    assert presence.read_presence()["sensory"]["last_channel"] == "dialogue"
    for raw in (facts, repr(rows), path.read_text()):
        assert SECRET not in raw and "telegram_surface" not in raw and "owner" not in raw


def test_inactive_missing_or_stopped_no_op_and_byte_identity(organs, monkeypatch):
    from core.plastic import event_bus as eb

    bus = organs.bus
    assert not eb.enqueue_dialogue(char_len=5, has_media=False)
    baseline = chat(organs, owner=False)["messages"]
    bus._thread = threading.current_thread()
    monkeypatch.setenv("MAEZ_PLASTIC_BODY_ENABLED", "0")
    assert not eb.enqueue_dialogue(char_len=5, has_media=False)
    disabled = chat(organs, owner=False)["messages"]
    monkeypatch.setenv("MAEZ_PLASTIC_BODY_ENABLED", "1")
    assert disabled == baseline
    bus._dialogue.clear()
    bus._stop_evt.set()
    assert not eb.enqueue_dialogue(char_len=5, has_media=False)
    monkeypatch.setattr(eb, "_LIVE_BUS", None)
    assert chat(organs, owner=False)["messages"] == disabled
    assert not bus._dialogue and eb._LIVE_BUS is None


def test_bounded_nonblocking_drop_oldest_and_worker_only_training(organs):
    from core.plastic import event_bus as eb

    bus = organs.bus
    bus._thread = threading.current_thread()
    done = threading.Event()
    before = bus.world.total_steps

    def producer():
        for n in range(1, bus._dialogue.maxlen + 5):
            assert eb.enqueue_dialogue(char_len=n, has_media=False)
        done.set()

    with bus.world._lock, eb._LIVE_BUS_LOCK, bus._cadence_lock, bus._eval_lock:
        worker = threading.Thread(target=producer, daemon=True)
        worker.start()
        assert done.wait(1.0)
        assert bus.world.total_steps == before
    worker.join(1)
    assert len(bus._dialogue) == bus._dialogue.maxlen
    bus._sensor.poll_deltas = lambda *a, **kw: []
    bus.tick()
    assert bus._dialogue  # bounded drain even during a flood
    rows = [e for e in bus.world.ring.recent_events() if e.channel == "dialogue"]
    assert rows[0].features[0] == pytest.approx(math.log1p(5) / 10)


def test_running_background_thread_drains_without_an_extra_poll(organs):
    from core.plastic import event_bus as eb

    bus = organs.bus
    bus._sensor.poll_deltas = lambda *a, **kw: []
    bus._poll_interval_s = 0.25
    seen = threading.Event()
    real_ingest = bus.world.ingest

    def observe(event, **kw):
        result = real_ingest(event, **kw)
        if event.channel == "dialogue" and threading.current_thread() is bus._thread:
            seen.set()
        return result

    with patch.object(bus.world, "ingest", side_effect=observe):
        bus.start()
        try:
            assert eb.enqueue_dialogue(char_len=23, has_media=False)
            assert seen.wait(3.0)
        finally:
            bus.stop()
    assert not bus._thread.is_alive()
    assert len([e for e in bus.world.ring.recent_events() if e.channel == "dialogue"]) == 1


def test_telegram_media_and_internal_veto_survive_executor_handoff(organs, monkeypatch):
    import asyncio
    from core.routing.brain_gateway import copy_current_context_callable
    from skills.surface import maez_adapter as adapter
    from skills.surface.platform_base import MessageEvent, MessageType

    bus = organs.bus
    bus._thread = threading.current_thread()
    handler = adapter.MaezMessageHandler(Mock())
    monkeypatch.setattr(adapter, "inbound_core_v2_enabled", lambda: True)
    monkeypatch.setattr(handler, "_build_inbound_descriptor", lambda event: {})

    async def dispatch(**kw):
        await asyncio.get_running_loop().run_in_executor(
            None, copy_current_context_callable(lambda: chat(organs, owner=False))
        )
        return "An outbound reply"

    monkeypatch.setattr(adapter, "run_inbound_turn", dispatch)
    asyncio.run(handler(MessageEvent(text="private synthetic output", internal=True)))
    assert not bus._dialogue
    media = MessageEvent(
        text="caption plus generated description",
        message_type=MessageType.PHOTO,
        raw_message=SimpleNamespace(caption="abc", text=None),
    )
    asyncio.run(handler(media))
    assert len(bus._dialogue) == 1
    assert bus._dialogue[-1][1:] == (3, True)

    # No final synthesis in this branch, still a genuine incoming message.
    async def intercept(**kw):
        return "an early return"

    monkeypatch.setattr(adapter, "run_inbound_turn", intercept)
    asyncio.run(handler(MessageEvent(text=SECRET)))
    assert len(bus._dialogue) == 2 and bus._dialogue[-1][1:] == (len(SECRET), False)


def test_delayed_arrivals_do_not_rewind_ring_or_clock(tmp_path):
    w = SensoryWorldModel(state_dir=tmp_path, hidden_dim=16)
    w.ingest(physical(10))
    w.ingest(physical(20))
    w.ingest(dialogue(12))
    assert [e.channel for e in w.ring.events_after(15)] == ["net_flow", "dialogue"]
    assert w.last_mono_ts >= 20
    assert w.ingest(physical(23)).dt_seconds == pytest.approx(3)


def test_multi_sensor_registration_order_and_roll_back(tmp_path):
    w = SensoryWorldModel(state_dir=tmp_path, hidden_dim=16)
    w.ingest(dialogue(1))
    channels = {f"physical_{i}" for i in range(15)}
    w.ingest(physical(2), observable_channels=channels | {"dialogue"})
    expected = ["net_flow", *sorted(channels)]
    assert list(w.control_world._channel_to_idx) == expected
    w.save()
    # A pre-5A reader can re-save a mixed v2 file without its control key.
    payload = torch.load(w.checkpoint_path, weights_only=True)
    payload.pop("control")
    torch.save(payload, w.checkpoint_path)
    restored = SensoryWorldModel(state_dir=tmp_path, hidden_dim=16)
    assert torch.equal(w.hidden_state, restored.hidden_state)
    assert restored.control_world.total_steps == 0
    assert "dialogue" not in restored.control_world._channel_to_idx


def test_acquisition_lag_excludes_dialogue_training_and_chat_does_not_trigger_disk_io(
    organs, monkeypatch
):
    from core.plastic import event_bus as eb

    clock = [100.0]
    monkeypatch.setattr(eb, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    bus = eb.BodyEventBus(
        state_dir=organs.bus.world.state_dir.parent / "clock",
        workshop_dir=organs.bus._sensor.workshop_dir,
        repo_root=organs.bus._sensor.repo_root,
    )
    bus._sensor.poll_deltas = lambda *a, **kw: []
    bus.tick()
    real_ingest = bus.world.ingest

    def slow(event, **kw):
        clock[0] += 0.05
        return real_ingest(event, **kw)

    with (
        patch.object(bus.world, "ingest", side_effect=slow),
        patch.object(bus.world, "save") as save,
    ):
        for i in range(1, 27):
            clock[0] = 100.0 + 2 * i
            bus._dialogue.append((clock[0], 10, False))
            bus.tick()
            assert bus.regulation_snapshot()["missed_s"] == 0.0
        save.assert_not_called()


@pytest.mark.parametrize("unified", [False, True])
def test_cockpit_routes_take_one_inbound_sample_and_ignore_rejected_posts(
    organs, monkeypatch, unified
):
    from tests.test_cockpit_inbound_core import CockpitFeltTimeMessageRouteMarker

    bus = organs.bus
    bus._thread = threading.current_thread()
    monkeypatch.setenv("MAEZ_COCKPIT_CORE", str(int(unified)))
    monkeypatch.setenv("S7_INTERNAL_CHANNEL_TOKEN", "test-cockpit-channel")
    client = CockpitFeltTimeMessageRouteMarker()._client(
        lambda daemon: setattr(daemon, "handle_message", lambda *a, **kw: "fallback reply")
    )

    async def early(**kwargs):
        return "intercepted"

    with patch("daemon.inbound_core.run_inbound_turn", early):
        assert client.post("/message", json={"text": "rejected"}).status_code == 403
        assert not bus._dialogue
        response = client.post(
            "/message",
            json={"text": SECRET},
            headers={"X-Maez-S7-Internal-Channel": "test-cockpit-channel"},
        )
    assert response.status_code == 200
    assert response.json["reply"] == ("intercepted" if unified else "fallback reply")
    assert len(bus._dialogue) == 1 and bus._dialogue[0][1:] == (len(SECRET), False)


def test_arrival_model_distinguishes_two_rates_with_identical_marks(tmp_path):
    # A falling total loss could mean only that the features became predictable.
    # Hold them fixed, then cross-evaluate the two learned inter-arrival models.
    gaps = (1.0, 24.0)
    costs = {}
    for gap in gaps:
        w = SensoryWorldModel(state_dir=tmp_path / str(gap), hidden_dim=24)
        for i in range(60):
            w.ingest(dialogue(i * gap))
        idx = w.channel_index("dialogue")
        for dt in gaps:
            with torch.no_grad():
                _, _, arrival, survival, _ = w._compute_step_loss(
                    w.net,
                    w.hidden_state,
                    dt=dt,
                    chan_idx=idx,
                    feats=dialogue(0).features,
                    mask=dialogue(0).validity_mask,
                    obs_indices=frozenset({idx}),
                )
            costs[gap, dt] = arrival + survival
    assert costs[1, 1] < costs[24, 1]
    assert costs[24, 24] < costs[1, 24]


def test_concurrent_slow_turn_does_not_invent_a_zero_gap_or_replace_the_prior(organs):
    bus = organs.bus
    bus._sensor.poll_deltas = lambda *a, **kw: []
    stamp = bus.world.last_mono_ts
    # Two overlapping turns finish in reverse order, then a third arrives.
    bus._dialogue.extend([(stamp - 3, 18, False), (stamp - 8, 900, False), (stamp - 1, 23, True)])
    bus.tick()
    _, late, latest = [e for e in bus.world.ring.recent_events() if e.channel == "dialogue"]
    assert late.normalized_mask() == (1.0, 0.0, 1.0, 0.0)
    assert latest.features[1] == pytest.approx(math.log1p(2) / 16)
    assert latest.features[3] == pytest.approx(math.log1p(5) / 10)


def test_chat_handler_returns_while_model_and_bus_locks_are_held(organs):
    from core.plastic import event_bus as eb

    bus = organs.bus
    bus._thread = threading.current_thread()
    # Warm imports first, so the deadline measures only the locked path.
    chat(organs)
    bus._dialogue.clear()
    ready = threading.Event()
    result = []

    def observe():
        result.append(chat(organs))
        ready.set()

    t = threading.Thread(target=observe, daemon=True)
    with bus.world._lock, eb._LIVE_BUS_LOCK, bus._cadence_lock, bus._eval_lock:
        t.start()
        success = ready.wait(2.0)
    t.join(3)
    assert success and result[0]["reply"] and len(bus._dialogue) == 1
