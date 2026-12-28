"""Offline Move 3 witnesses through the real daemon loop and scratch stores."""

import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core.evolution import want_pursuit_bridge as bridge, wants, wonderings
from core.memory import identity
from core.plastic import belief_ledger
from core.routing.cancellable_brain_call import BrainPreempted
from tests.test_proactive_opinion_repair import FakeCollection, _echo_rows
from tests.test_watchdog_standby_and_attention import _reply7, live8 as live8, wake as wake


@pytest.fixture
def body(wake, monkeypatch, tmp_path):
    from daemon import maez_daemon as md, wondering_cycle

    d, chat, _, ctrl, _, decision, _ = wake
    for name in ("MAEZ_DATA", "MAEZ_CONFIG", "MAEZ_CACHE", "MAEZ_HOME"):
        monkeypatch.setenv(name, str(tmp_path))
    monkeypatch.setenv(md.PROACTIVE_OPINION_FLAG, "1")
    monkeypatch.setenv("MAEZ_WANT_PURSUIT_ENABLED", "1")
    monkeypatch.setattr(identity, "user_profile_id", lambda: "current-bond")
    db = wonderings.Wonderings(tmp_path / "wonder.db")
    monkeypatch.setattr(wonderings, "_store", db)
    d.wants = wants.Wants(tmp_path / "wants.db")
    d.cards = Mock()
    d.cards.list_open_by_action.return_value = []
    d._want_pursuit_card_store = lambda: d.cards
    d._check_proactive_opinion = Mock()
    d.worker = wondering_cycle.advance_one
    d.advance = Mock(return_value=None)
    monkeypatch.setattr(wondering_cycle, "advance_one", d.advance)
    monkeypatch.setattr(md, "_maybe_read_cycle_valence", Mock())
    monkeypatch.setitem(sys.modules, "skills.evolution_engine", Mock())
    d._start_curiosity = Mock()
    d._curiosity = None
    d._metacognitive_watchdog = Mock()
    d._continuity_checkpoint_counter = 0
    d.followup_queue = Mock()
    d.followup_queue.get_pending.return_value = []
    d.memory.raw = FakeCollection(_echo_rows())
    d.cycle_count = 0
    d.SCREEN_OBSERVE_EVERY_N_CYCLES = d.GIT_EVERY_N_CYCLES = 1000
    d._reddit_counter = -1000
    ctrl.decide = Mock(return_value=decision)
    d._pace_body_cycle = Mock()
    d._reset_cycle_failure_counter = Mock()
    d._gateway_recorder_service = Mock()
    d._start_progress_window = Mock()
    d._mark_cycle_stage = Mock()
    d.dream = Mock()
    d.dream.should_run_now.return_value = False
    chat.return_value = _reply7("HEARTBEAT_OK")
    d._run_reasoning_turn = Mock(return_value="HEARTBEAT_OK")
    d._autonomy_active = lambda: d.cycle_count < d.stop
    d.stop = 2
    return d, db, chat


def test_clock_and_recent_chat_are_not_motives(body):
    d, _, _ = body
    d.stop = 105
    d._loop()
    assert d.cycle_count == d._run_reasoning_turn.call_count == 105
    d._check_proactive_opinion.assert_not_called()


@pytest.mark.parametrize("event", ["thought", "resolved", "advanced", "investigation", "wake"])
def test_opportunity_consumed_even_on_silence(body, event):
    from daemon import maez_daemon as md

    d, _, _ = body
    if event == "wake":
        del d._run_reasoning_turn
        store = Mock()
        store.claim_due.side_effect = [[{"id": "wake-1", "note": "revisit"}], []]
        d._get_wake_store = lambda: store
    elif event == "thought":

        def reflect(*args, **kwargs):
            d._last_reason_text_origin = md._DELIVERED_MODEL_OUTPUT
            return "The gauge rose." if d.cycle_count == 1 else "HEARTBEAT_OK"

        d._run_reasoning_turn.side_effect = reflect
    elif event == "investigation":

        def investigate(*args, **kwargs):
            d._last_cycle_tool_summary = {"curiosity_session_id": "one"}
            return "HEARTBEAT_OK"

        d._run_reasoning_turn.side_effect = investigate
    else:
        d.advance.side_effect = [
            {"action": event, "wondering_id": 5, "probe_id": 7, "evidence_tied": True},
            None,
        ]
    d._loop()
    if event == "wake":
        store.mark_done.assert_called_once_with("wake-1", status="fired")
    d._check_proactive_opinion.assert_called_once_with()


def test_new_refutation_once_no_replay_of_history(body, tmp_path, monkeypatch):
    d, _, _ = body
    ledger = belief_ledger.BeliefLedger(db_path=tmp_path / "belief.db")
    monkeypatch.setattr(belief_ledger, "get_live_belief_ledger", lambda: ledger)
    cid = ledger.record_claim("level", "stable", source_kind="maez_self", domain="verifiable_world")

    def observe(*args, **kwargs):
        if d.cycle_count == 2:
            assert ledger.record_verification(
                cid, verdict="refuted", verifier_kind="tool_execution", evidence_ref="measurement"
            )
        return "HEARTBEAT_OK"

    d.stop = 3
    d._run_reasoning_turn.side_effect = observe
    seen = []
    d._check_proactive_opinion.side_effect = lambda: seen.append(d.cycle_count)
    d._loop()
    assert seen == [2]


@pytest.mark.parametrize("interval", [8.0, 10.0, 12.0])
def test_fast_body_can_advance_and_seed_current_bond(body, interval):
    import time

    d, db, _ = body
    want_id = d.wants.record_event(statement="I want to understand the tides.")
    d.stop = 1
    d._mark_cycle_stage.side_effect = lambda stage: setattr(d, "_last_target_sleep_s", interval)
    d._loop()
    d.advance.assert_called_once()
    assert 10 < d.advance.call_args.kwargs["deadline"] - time.time() <= 25
    (row,) = db.list_by_source(bridge.source_for(want_id))
    assert row["bond_id"] == "current-bond"


@pytest.mark.parametrize(
    "reason", ["preempted", "foreground", "thermal", "strain", "consolidation_pressure"]
)
def test_background_yields(body, reason, monkeypatch):
    d, db, _ = body
    d.stop = 1
    d.wants.record_event(statement="I want to understand the tides.")
    if reason == "preempted":
        d._run_reasoning_turn.side_effect = BrainPreempted("fixture")
    elif reason == "foreground":
        from core.routing import brain_gateway

        monkeypatch.setattr(
            brain_gateway.GATEWAY,
            "_in_flight",
            SimpleNamespace(priority=brain_gateway.priority_of("owner_reply")),
        )
    else:
        # wake fixture's snapshot restores the organ after _loop startup.
        d._regulation_organ.presence_vitals.return_value[
            "gpu_temp_c" if reason == "thermal" else reason
        ] = 95 if reason == "thermal" else 1.0
    d._loop()
    d.advance.assert_not_called()
    assert not db.list_open()
    d._check_proactive_opinion.assert_not_called()


def test_owner_exchange_invalidates_preceding_development(body):
    d, _, _ = body

    def advance(*args, **kwargs):
        d._last_owner_interaction_ts += 1
        return {"action": "resolved", "wondering_id": 12}

    d.advance.side_effect = advance
    d._loop()
    d._check_proactive_opinion.assert_not_called()


def test_only_new_evidence_reopens_pursuit(tmp_path):
    db = wonderings.Wonderings(tmp_path / "wonder.db")
    row = {"want_id": "w", "statement": "I want to understand tides.", "ts": 1.0}
    cards = []
    active = SimpleNamespace(active_wants=lambda: [row])
    proposals = SimpleNamespace(list_open_by_action=lambda _: cards)

    def select(now):
        return bridge.select_want(
            active, db, proposals, cooldown_s=21600, now=now, is_hard_want=wants.is_hard_want
        )

    assert select(1) == row
    wid = bridge.seed_work_order(db, row)
    start = db.get(wid)["created_at"]
    assert select(start + 86400) is None
    db.abandon(wid, "stalled")
    assert select(start + 86400) is None
    row["ts"] = start + 1
    assert select(start + 1) is None
    assert select(start + 120) == row
    cards.append(SimpleNamespace(params={"want_id": "w"}))
    assert select(start + 120) is None
    cards.clear()
    row["statement"] = "I want to be free."
    assert select(start + 120) is None


def test_stalled_work_order_does_not_spin_or_starve_other_questions(body, monkeypatch):
    from daemon import wondering_cycle as worker

    d, db, chat = body
    monkeypatch.setattr(worker, "advance_one", d.worker)
    monkeypatch.setattr(worker, "ambient_prompt_block", lambda: "")
    want_id = d.wants.record_event(statement="I want to study tides.")
    wid = bridge.seed_work_order(db, d.wants.current_state(want_id))
    chat.return_value = _reply7("no proposal")
    d._loop()
    chat.assert_called_once()
    assert 0 < chat.call_args.kwargs["timeout_s"] <= 25
    other = db.add("another")
    d.stop = 3
    d._loop()
    assert len(db.recent_probes(other)) == len(db.recent_probes(wid)) == 1


def test_foreign_want_order_does_not_run(body, monkeypatch):
    from daemon import wondering_cycle as worker

    d, db, chat = body
    monkeypatch.setattr(worker, "advance_one", d.worker)
    monkeypatch.setattr(worker, "ambient_prompt_block", lambda: "")
    wid = d.wants.record_event(statement="I want to study tides.")
    bridge.seed_work_order(db, d.wants.current_state(wid), bond_id="someone-else")
    d._loop()
    chat.assert_not_called()


def test_no_owner_card_or_shell_after_foreground_interrupts_probe(body, monkeypatch):
    from daemon import wondering_cycle as worker

    d, db, chat = body
    monkeypatch.setattr(worker, "advance_one", d.worker)
    monkeypatch.setattr(worker, "ambient_prompt_block", lambda: "")
    monkeypatch.setattr(worker, "run_probe_with_identity", Mock())
    monkeypatch.setattr(worker, "_queue_card", Mock())
    db.add("What files exist?")
    d.stop = 1

    def interrupted(**kwargs):
        d._last_owner_interaction_ts += 1
        return _reply7("```bash\nls\n```")

    chat.side_effect = interrupted
    d._loop()
    chat.assert_called_once()
    worker.run_probe_with_identity.assert_not_called()
    worker._queue_card.assert_not_called()


@pytest.mark.parametrize("owner_last", [True, False])
def test_owner_boundary_between_cycles(body, monkeypatch, tmp_path, owner_last):
    from daemon import maez_daemon as md

    d, _, _ = body
    ledger = belief_ledger.BeliefLedger(db_path=tmp_path / "belief.db")
    monkeypatch.setattr(belief_ledger, "get_live_belief_ledger", lambda: ledger)
    monkeypatch.setattr("core.self_dev.workshop_runtime.cancel_background_workshop_jobs", Mock())
    ledger.record_claim("level", "stable", source_kind="maez_self", domain="verifiable_world")

    def during_sleep(*args, **kwargs):
        if d.cycle_count == 1:
            if not owner_last:
                md._record_owner_interaction(d)
            ledger.record_claim("level", "rising", source_kind="peer", domain="verifiable_world")
            if owner_last:
                md._record_owner_interaction(d)

    d._pace_body_cycle.side_effect = during_sleep
    d._loop()
    assert d._check_proactive_opinion.call_count == int(not owner_last)


@pytest.fixture
def probing(body, monkeypatch):
    from daemon import wondering_cycle as worker

    d, db, chat = body
    monkeypatch.setattr(worker, "advance_one", d.worker)
    monkeypatch.setattr(worker, "ambient_prompt_block", lambda: "")
    monkeypatch.setattr(worker, "_legacy_synthetic_rc_probe_ids", frozenset)
    runner = Mock(return_value=("actual result", "", 0, "fixture-root"))
    monkeypatch.setattr(worker, "run_probe_with_identity", runner)
    wid = d.wants.record_event(statement="I want to study tides.")
    order = bridge.seed_work_order(db, d.wants.current_state(wid))
    return d, db, chat, runner, order


@pytest.mark.parametrize("delay", [23, 26])
def test_expired_proposal_cannot_spin(probing, monkeypatch, delay):
    from daemon import wondering_cycle as worker

    d, db, chat, runner, order = probing
    clock = SimpleNamespace(time=lambda: 100 + delay * chat.call_count)
    monkeypatch.setattr(worker, "time", clock)
    chat.return_value = _reply7("```bash\nls\n```")
    d._loop()
    runner.assert_not_called()
    chat.assert_called_once()
    (probe,) = db.recent_probes(order)
    assert probe["deferred"] and probe["returncode"] is None and not probe["evidence_tied"]


@pytest.mark.parametrize("phase", ["after_probe", "synthesis"])
def test_preemption_preserves_attempt_without_retry(probing, monkeypatch, phase):
    d, db, chat, runner, order = probing
    monkeypatch.setenv("MAEZ_WONDERING_OUTCOME_INTEGRITY_ENABLED", "1")
    chat.side_effect = [_reply7("```bash\nls\n```"), BrainPreempted("foreground")]
    if phase == "after_probe":

        def interrupt(*args, **kwargs):
            d._last_owner_interaction_ts += 1
            return "actual result", "", 0, "fixture-root"

        runner.side_effect = interrupt
    d._loop()
    runner.assert_called_once()
    (probe,) = db.recent_probes(order)
    assert probe["execution_root_id"] == "fixture-root"
    assert probe["stdout"] == "actual result" and probe["returncode"] == 0
    assert not probe["evidence_tied"]
    d._check_proactive_opinion.assert_not_called()


def test_repeated_evidence_does_not_reopen_outreach(probing):
    d, db, chat, runner, order = probing
    d.stop = 3
    chat.side_effect = [_reply7("```bash\nls\n```"), _reply7("actual result")] * 2
    d._loop()
    assert runner.call_count == len(db.recent_probes(order)) == 2
    d._check_proactive_opinion.assert_called_once()


@pytest.mark.parametrize("decline", [True, False])
def test_real_outreach_consumes_change_on_decline_or_chat_echo(body, monkeypatch, decline):
    from tests.test_proactive_opinion_repair import DISTINCT, NOW

    d, _, chat = body
    del d._check_proactive_opinion
    d._send_telegram_notice = Mock(return_value=True)
    d._record_speech_transition = Mock()
    d._build_audit_evidence_envelope = Mock(return_value=None)
    d.advance.side_effect = [{"action": "resolved", "wondering_id": 3}, None]
    rows = _echo_rows()[:-1] + [
        (
            "reply",
            f"the owner (telegram): Any change?\nMaez: {DISTINCT} More later.",
            NOW,
            "",
            "telegram_exchange",
        )
    ]
    d.memory.raw = FakeCollection(rows)
    chat.return_value = _reply7("NOTHING" if decline else DISTINCT)

    def audit(text, *, outcome, **kwargs):
        outcome.update(mode="noop", rewritten=False, flag_count=0)
        return text

    monkeypatch.setattr("core.memory.root_ancestry.read_all", lambda: [])
    monkeypatch.setattr("core.memory.root_ancestry.record", Mock())
    monkeypatch.setattr("core.cognition.cognitive_ancestry.enabled", lambda: False)
    monkeypatch.setattr("core.safety.audited_output.audit_assistant_text", audit)
    d._loop()
    chat.assert_called_once()
    assert "[recent_telegram_exchange]" in chat.call_args.kwargs["messages"][0]["content"]
    d._send_telegram_notice.assert_not_called()
    d._record_speech_transition.assert_called_once()
    assert d._record_speech_transition.call_args.kwargs["delivery_reason"] == (
        "model_declined_to_speak" if decline else "duplicate_recent_proactive"
    )


def test_update_already_seen_by_last_attempt_cannot_reseed(body, monkeypatch):
    d, db, _ = body
    row = {"want_id": "w", "statement": "Study tides.", "ts": 105.0}
    monkeypatch.setattr(wonderings, "time", SimpleNamespace(time=lambda: 100.0))
    wid = bridge.seed_work_order(db, row)
    monkeypatch.setattr(wonderings, "time", SimpleNamespace(time=lambda: 110.0))
    db.record_probe(wid, "ls", "", "", None, "no evidence", False, deferred=True)
    db.abandon(wid, "stalled")
    assert (
        bridge.select_want(
            SimpleNamespace(active_wants=lambda: [row]),
            db,
            d.cards,
            now=86400,
            is_hard_want=wants.is_hard_want,
        )
        is None
    )
