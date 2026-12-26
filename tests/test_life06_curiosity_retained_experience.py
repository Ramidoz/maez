"""TEST_ONLY. A surfaced question, a probe and an external report are different events."""
from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest

from core.evolution import drive_driven_curiosity as drive
from core.evolution.wondering_pursuit import decide_pursuit, score_wondering_for_pursuit
from core.evolution.wonderings import LEARNING_SYNTH_BLOCKED, Wonderings
from core.memory.working_self import Goal, GoalHierarchy

FLAG = "MAEZ_WONDERING_OUTCOME_INTEGRITY_ENABLED"
TOPIC = "Which filter did the fictional quartz kite use?"
GOALS = GoalHierarchy((Goal(text=TOPIC, source="cares_about", weight=0.95),))


@pytest.fixture
def inquiry(tmp_path, monkeypatch):
    monkeypatch.setenv(FLAG, "1")
    store = Wonderings(tmp_path / "wonderings.db")
    wid = store.add(TOPIC, source="wondering_generated", bond_id="fixture-bond")
    drive.record_wondering_drive_metadata(
        store, wondering_id=wid, bond_id="fixture-bond", encounter_source="wondering_generated",
        encounter_ref_digest="hmac-sha256:" + "a" * 64, priority_class="world_knowledge",
        salience=0.5, subject_kind=drive.SubjectKind.PUBLIC_TOPIC,
    )
    return store, wid


def defer(store, wid, root, card=None):
    store.record_probe(
        wid, cmd="cat local-instrument-index", stdout="", stderr="", rc=None,
        learning=LEARNING_SYNTH_BLOCKED, evidence_tied=False, deferred=True,
        pending_card_id=card, execution_root_id=root,
    )


def settle(store, wid, root, output="fixture index available"):
    store.unblock_from_card(
        wid, stdout=output, stderr="", rc=0, learning=output, evidence_tied=True,
        execution_root_id=root,
    )


@pytest.mark.parametrize("missing", [True, False])
def test_unmatched_result_cannot_create_a_pursuit_opportunity(inquiry, missing):
    store, wid = inquiry
    defer(store, wid, uuid4().hex)
    store.mark_blocked(wid, 0)
    parent, probes = store.get(wid), store.recent_probes(wid)
    settle(store, wid, None if missing else uuid4().hex)
    cold = Wonderings(store.db_path)
    assert cold.recent_probes(wid) == probes
    assert cold.get(wid) == parent
    assert cold.pick_next() is None
    assert decide_pursuit(cold.list_open(), goals=GOALS) is None


def test_delayed_duplicate_cannot_rewrite_history_or_increase_quality(inquiry):
    store, wid = inquiry
    root = uuid4().hex
    defer(store, wid, root)
    store.mark_blocked(wid, 0)
    settle(store, wid, root)
    parent, probes = store.get(wid), store.recent_probes(wid)
    assert parent["status"] == "active" and parent["advance_count"] == 1
    assert probes[0]["execution_root_id"] == root and probes[0]["deferred"] == 0
    assert probes[0]["stdout"] == "fixture index available"
    now = datetime.fromtimestamp(parent["last_advanced"] + 3600, UTC)
    before = score_wondering_for_pursuit(parent, goals=GOALS, now=now)
    settle(Wonderings(store.db_path), wid, root, "contradictory replay")
    cold = Wonderings(store.db_path)
    assert cold.recent_probes(wid) == probes
    after = score_wondering_for_pursuit(cold.get(wid), goals=GOALS, now=now)
    assert after["components"]["quality"] == before["components"]["quality"] == 0.25
    assert cold.get(wid) == parent


@pytest.mark.parametrize("terminal", ["resolved", "abandoned"])
def test_late_real_result_keeps_history_but_cannot_reopen(inquiry, terminal):
    store, wid = inquiry
    root = uuid4().hex
    defer(store, wid, root)
    if terminal == "resolved":
        drive.resolve_curiosity_object(
            store, wondering_id=wid, conclusion="I have finished with this.",
            resolution_marker_type="explicit_self_resolved", resolution_marker_utc=1779710400.0,
        )
    else:
        store.abandon(wid, "I am leaving it there.")
    prior = store.get(wid)
    settle(store, wid, root)
    cold = Wonderings(store.db_path)
    assert cold.recent_probes(wid)[0]["stdout"] == "fixture index available"
    assert cold.get(wid) == prior
    assert not drive.list_open_drive_curiosity_objects(cold, bond_id="fixture-bond")
    assert cold.pick_next() is None
    assert decide_pursuit(cold.list_open(), goals=GOALS) is None


def test_ambiguous_root_must_not_guess_a_winner(inquiry):
    store, wid = inquiry
    root = uuid4().hex
    defer(store, wid, root)
    defer(store, wid, root)
    prior = store.recent_probes(wid)
    settle(store, wid, root)
    assert store.recent_probes(wid) == prior
    assert store.get(wid)["advance_count"] == 0


def test_older_result_cannot_clear_a_newer_pending_card(inquiry):
    store, wid = inquiry
    first, second = uuid4().hex, uuid4().hex
    defer(store, wid, first)
    defer(store, wid, second)
    # The cycle uses zero when the real request_id is not an integer.
    store.mark_blocked(wid, 0)
    settle(store, wid, first)
    cold = Wonderings(store.db_path)
    assert [row["deferred"] for row in cold.recent_probes(wid)] == [1, 0]
    assert cold.pick_next() is None
    assert cold.get(wid)["pending_card_id"] == 0
    settle(cold, wid, second)
    assert cold.pick_next()["id"] == wid
    assert cold.get(wid)["advance_count"] == 2


@pytest.mark.parametrize("probe_count", [0, 2])
def test_surface_is_neither_a_probe_nor_a_replacement_for_probes(inquiry, probe_count):
    store, wid = inquiry
    decision = decide_pursuit(store.list_open(), goals=GOALS)
    assert decision is not None and decision.wondering_id == wid
    store.record_pursuit(
        wid, decision=decision.decision, score=decision.proactive_score,
        components=decision.components,
    )
    for _ in range(probe_count):
        root = uuid4().hex
        defer(store, wid, root)
        settle(store, wid, root)
    cold = Wonderings(store.db_path)
    assert cold.get(wid)["advance_count"] == probe_count
    assert len(cold.recent_pursuits(wid)) == cold.get(wid)["pursuit_count"] == 1
    assert drive.project_curiosity_object(cold, wid).advance_count == probe_count
    obj, = drive.list_open_drive_curiosity_objects(cold, bond_id="fixture-bond")
    assert obj.advance_count == probe_count
    classification = drive.classify_meaningful_exchange(
        curiosity_object=obj, subjective_duration=None, now_utc=obj.created_at + 1,
    )
    expected = drive.MeaningfulExchangeEligibility
    assert classification is (
        expected.NOT_ELIGIBLE_LOW_CONFIDENCE if probe_count else expected.NOT_ELIGIBLE_ROUTINE_FACT
    )


def test_existing_reader_is_unchanged_by_default(inquiry, monkeypatch):
    store, wid = inquiry
    monkeypatch.delenv(FLAG)
    store.record_pursuit(wid, decision="surface")
    assert drive.project_curiosity_object(store, wid).advance_count == 1
    assert store.get(wid)["advance_count"] == 0


def test_deferred_refusal_is_not_an_empty_card_slot(inquiry):
    store, wid = inquiry
    root = uuid4().hex
    store.record_probe(
        wid, cmd="fixture", stdout="", stderr="refused: fixture", rc=None,
        learning=LEARNING_SYNTH_BLOCKED, evidence_tied=False, deferred=True,
        execution_root_id=root,
    )
    prior = store.recent_probes(wid)
    settle(store, wid, root)
    assert store.recent_probes(wid) == prior
    assert store.get(wid)["advance_count"] == 0


def test_older_approval_cannot_clear_a_different_explicit_card(inquiry):
    store, wid = inquiry
    root = uuid4().hex
    defer(store, wid, root, card=41)
    store.mark_blocked(wid, 42)
    settle(store, wid, root)
    assert store.get(wid)["pending_card_id"] == 42
    assert store.pick_next() is None


def test_unsupported_probe_answer_is_withheld_on_the_next_cycle(inquiry, monkeypatch, tmp_path):
    from daemon import wondering_cycle as cycle

    store, wid = inquiry
    memory = Mock()
    daemon = SimpleNamespace(memory=memory)
    monkeypatch.setenv("MAEZ_PROVENANCE_CLASS", "test")
    monkeypatch.setenv("MAEZ_EXECUTION_RECEIPTS_LOG", str(tmp_path / "probes.jsonl"))
    monkeypatch.setattr(cycle._wonderings, "get_store", lambda: Wonderings(store.db_path))
    monkeypatch.setattr(cycle, "ambient_prompt_block", lambda: "")
    monkeypatch.setattr(cycle, "_legacy_synthetic_rc_probe_ids", frozenset)
    runner = Mock(return_value=("local index missing", "", 0))
    monkeypatch.setattr(cycle.tool_loop, "run_shell", runner)
    invention = "violet optic 42"
    replies = Mock(side_effect=["```bash\ncat local-index\n```", invention, ""])
    monkeypatch.setattr(cycle, "_call_llm", replies)
    outcome = cycle.advance_one(daemon)
    assert outcome["evidence_tied"] is False and outcome["learning"] == LEARNING_SYNTH_BLOCKED
    assert store.recent_probes(wid)[0]["stdout"] == "local index missing"
    assert cycle.advance_one(daemon)["action"] == "no_probe"
    later = replies.call_args.args[1]
    assert LEARNING_SYNTH_BLOCKED in later and invention not in later
    runner.assert_called_once()
    memory.store.assert_not_called()
    assert store.get(wid)["advance_count"] == 1


@pytest.fixture
def pending_approval(monkeypatch):
    # Reuse the R5 isolated stores, synthetic grant and subprocess double.
    from tests.test_r5_wondering_card_root import WonderingCardRootThroughS7

    monkeypatch.setenv(FLAG, "1")
    fixture = WonderingCardRootThroughS7()
    try:
        fixture.setUp()
        assert fixture.advance()["action"] == "card_queued"
        yield fixture
    finally:
        assert fixture.doCleanups()


def test_late_approval_through_the_real_pipeline(pending_approval):
    fixture = pending_approval
    card = fixture.the_card()
    fixture.wstore.abandon(fixture.wid, "I am leaving it there.")
    fixture.s7_approve(card)
    cold = Wonderings(fixture.wstore.db_path)
    probe, = cold.recent_probes(fixture.wid)
    receipt, = fixture.receipts_rows()
    assert probe["execution_root_id"] == receipt["execution_root_id"] == card.execution_root_id
    assert probe["returncode"] == 0 and probe["deferred"] == 0
    assert cold.get(fixture.wid)["status"] == "abandoned"
    assert cold.pick_next() is None


@pytest.mark.parametrize("started", [False, True])
def test_card_without_a_process_exit_carries_diagnostics_but_no_advance(
    pending_approval, started, monkeypatch,
):
    from core.actions.action_engine import ActionResult

    fixture = pending_approval
    card = fixture.the_card()
    fixture.wstore.mark_blocked(fixture.wid, 0)
    before = fixture.wstore.get(fixture.wid)
    reason = "fixture timeout" if started else "dispatch refused"
    result = ActionResult(
        "run_shell", 0, False, error=reason, execution_root_id=card.execution_root_id,
        execution_started=started, execution_completed=False, returncode=None,
    )
    monkeypatch.setattr(fixture.engine, "_execute_action", Mock(return_value=result))
    fixture.s7_approve(card)
    cold = Wonderings(fixture.wstore.db_path)
    probe, = cold.recent_probes(fixture.wid)
    assert probe["returncode"] is None and probe["stderr"] == reason
    assert probe["deferred"] == 0 and probe["resolved_from_card_at"] is not None
    parent = cold.get(fixture.wid)
    assert parent["advance_count"] == 0 and parent["last_advanced"] == before["last_advanced"]
    assert parent["deferral_count"] == before["deferral_count"]
    assert parent["pending_card_id"] is None and parent["status"] == "open"
    assert probe["evidence_tied"] == 0 and not cold.stats()["invalidated"]
    assert fixture.subprocess_calls == []


def test_nonzero_exit_is_a_completed_probe_not_an_answer(inquiry):
    store, wid = inquiry
    root = uuid4().hex
    defer(store, wid, root)
    store.unblock_from_card(
        wid, stdout="", stderr="empty fixture index", rc=2,
        learning="empty fixture index", evidence_tied=True, execution_root_id=root,
    )
    row, = store.recent_probes(wid)
    assert row["returncode"] == 2 and row["stderr"] == row["learning"]
    assert store.get(wid)["advance_count"] == 1 and store.get(wid)["conclusion"] is None


def test_interrupted_direct_probe_does_not_become_lived_learning(inquiry, tmp_path, monkeypatch):
    from daemon import wondering_cycle as cycle

    store, wid = inquiry
    daemon = SimpleNamespace(memory=Mock())
    monkeypatch.setenv("MAEZ_EXECUTION_RECEIPTS_LOG", str(tmp_path / "attempts.jsonl"))
    monkeypatch.setenv("MAEZ_PROVENANCE_CLASS", "test")
    monkeypatch.setattr(cycle._wonderings, "get_store", lambda: Wonderings(store.db_path))
    monkeypatch.setattr(cycle, "ambient_prompt_block", lambda: "")
    monkeypatch.setattr(cycle, "_legacy_synthetic_rc_probe_ids", frozenset)
    diagnostic = "[timeout after 3s]"
    command = "```bash\ncat local-index\n```"
    monkeypatch.setattr(cycle.tool_loop, "run_shell", Mock(side_effect=[
        ("", diagnostic, None), ("amber optic 71", "", 0),
    ]))
    replies = Mock(side_effect=[command, diagnostic])
    monkeypatch.setattr(cycle, "_call_llm", replies)
    first = cycle.advance_one(daemon)
    cold = Wonderings(store.db_path)
    failed, = cold.recent_probes(wid)
    assert failed["stderr"] == diagnostic and failed["returncode"] is None
    assert (first["evidence_tied"], daemon.memory.store.call_count,
            failed["evidence_tied"], cold.get(wid)["advance_count"]) == (False, 0, 0, 0)
    assert failed["learning"] != diagnostic and cold.get(wid)["status"] == "open"
    assert cold.stats()["invalidated"] == 0
    # A fresh proposal may try again. Only this completed attempt can be mirrored.
    replies = Mock(side_effect=[command, "amber optic 71"])
    monkeypatch.setattr(cycle, "_call_llm", replies)
    assert cycle.advance_one(daemon)["evidence_tied"]
    assert failed["learning"] in replies.call_args_list[0].args[1]
    completed, original = cold.recent_probes(wid)
    assert original == failed and completed["learning"] == "amber optic 71"
    assert cold.get(wid)["advance_count"] == 1
    daemon.memory.store.assert_called_once()


def test_incomplete_attempt_preserves_rotation_and_deferrals(inquiry):
    store, wid = inquiry
    defer(store, wid, uuid4().hex)
    other = store.add("How wide was the synthetic prism?", source="fixture")
    assert store.pick_next()["id"] == wid
    store.record_probe(
        wid, cmd="fixture", stdout="", stderr="runner error", rc=None,
        learning="runner error", evidence_tied=True,
    )
    assert store.pick_next()["id"] == other
    assert store.get(wid)["deferral_count"] == 1
    assert store.get(wid)["advance_count"] == 0
    row = store.recent_probes(wid)[0]
    assert not row["deferred"] and not row["evidence_tied"] and row["stderr"] == "runner error"
