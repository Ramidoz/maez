"""TEST_ONLY. Historical fixtures own their file observations and their test state."""

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest


def test_action_fixture_teardown_restores_both_subprocess_aliases():
    """A subsequent cold-start probe must reach its own runner, never a stale fake."""
    import subprocess

    from core import action_engine
    from tests.safe_action_engine import SandboxedActionEngine, SandboxViolation

    neighbor = Mock(side_effect=AssertionError("escaped the inner fixture"))
    with patch.object(subprocess, "run", neighbor):
        fixture = SandboxedActionEngine()
        try:
            fixture._patch_subprocess()
            for client in (subprocess, action_engine.subprocess):
                assert client.run is not neighbor
                with pytest.raises(SandboxViolation):
                    client.run(["/home/rohit/maez/TEST_ONLY"])
        finally:
            fixture.__exit__(None, None, None)
        neighbor.assert_not_called()
        assert subprocess.run is neighbor
        assert action_engine.subprocess.run is neighbor


def test_action_fixture_teardown_restores_the_previous_method_without_invoking_it():
    from core.action_engine import ActionEngine
    from tests.safe_action_engine import SandboxedActionEngine

    neighbor = Mock(side_effect=AssertionError("unexpected action"))
    with patch.object(ActionEngine, "_do_write_any_file", neighbor):
        fixture = SandboxedActionEngine()
        try:
            fixture._wrap_write_methods()
            assert ActionEngine._do_write_any_file is not neighbor
        finally:
            fixture.__exit__(None, None, None)
        neighbor.assert_not_called()
        assert ActionEngine._do_write_any_file is neighbor


def test_ordinary_dispatch_fixture_does_not_inherit_a_body_opt_in(monkeypatch):
    from core.plastic import bridge, senses
    from tests.test_ordinary_technical_experience import OrdinaryTechnicalTests

    sense = Mock(side_effect=AssertionError("fixture entered body observation"))
    organ = Mock(side_effect=AssertionError("fixture requested body organ"))
    monkeypatch.setattr(senses, "sense_body", sense)
    monkeypatch.setattr(bridge, "get_live_plastic_organ", organ)
    monkeypatch.setenv("MAEZ_PLASTIC_BODY_ENABLED", "1")
    assert bridge.live_plastic_active()
    case = OrdinaryTechnicalTests()
    try:
        case.setUp()
        case.test_native_forecast_after_gates_before_action_outcome_after_persistence()
    finally:
        case.doCleanups()
    sense.assert_not_called()
    organ.assert_not_called()
    assert bridge.live_plastic_active()


def test_ordinary_dispatch_cleanup_preserves_a_neighboring_stub():
    from tests.test_ordinary_technical_experience import OrdinaryTechnicalTests

    neighbor = SimpleNamespace(tag="original")
    outer = patch.object(neighbor, "tag", "neighbor")
    outer.start()
    try:
        case = OrdinaryTechnicalTests()
        try:
            case.setUp()
        finally:
            case.doCleanups()
        assert neighbor.tag == "neighbor"
    finally:
        outer.stop()


def test_historical_replay_withholds_a_nominal_receipt_with_a_test_envelope(tmp_path, monkeypatch):
    from core.actions.execution_identity import provenance_class
    from core.transitions import hooks, projection, store
    from scripts.experiments import e1_real_transition_replay as replay
    from tests.test_e1_lane08_audit import receipt

    origin = provenance_class()
    row = receipt(201, as_written=True)
    root = row["execution_root_id"]
    assert row["provenance_class"] == "ordinary_life"
    db = tmp_path / "mixed.db"
    native = hooks._envelope

    def test_envelope(root, turn_root):
        return native(root, turn_root) | {"provenance_class": "test"}

    monkeypatch.setattr(hooks, "_sink", lambda: db)
    monkeypatch.setattr(hooks, "_envelope", test_envelope)
    monkeypatch.setattr(hooks, "_clock_domain", lambda: "mono:test")
    monkeypatch.setattr(hooks, "LOSSES", {})
    try:
        hooks.frame_before_action(execution_root_id=root, action=row["action"], tier=0, params={})
        hooks.outcome_from_receipt(row, persisted=True)
    finally:
        store._drop_writer(db)
    before = db.read_bytes()
    assert replay._load_real_transitions(db) == []
    assert db.read_bytes() == before
    atoms = store.read_atoms(db)
    assert len(atoms) == 2
    assert projection.project(atoms)[root]["status"] == "CONFLICT"
    assert provenance_class() == origin


@pytest.mark.parametrize("lane", ["08", "10"])
def test_historical_replay_cannot_claim_a_second_write_from_a_cached_result(
    tmp_path, monkeypatch, lane,
):
    from core.actions.os_witness import FileTransitionWitness
    from scripts.experiments import e1_test_only, transfer_history

    seen = []
    actual_mint = FileTransitionWitness.mint

    def repeat(**kw):
        if not seen:
            seen.append(actual_mint(**kw))
        return seen[0]

    monkeypatch.setattr(FileTransitionWitness, "mint", staticmethod(repeat))
    first, second = tmp_path / "first", tmp_path / "second"
    first.mkdir()
    second.mkdir()
    if lane == "08":
        def run(folder):
            return e1_test_only._act(folder, folder / "receipts.jsonl", 0, e1_test_only.START)
    else:
        def run(folder):
            return transfer_history.observe(folder, "tile", "press_1", "press_2").receipt()
    initial = run(first)
    assert initial["state_transition"]["pre_sha256"] != initial["state_transition"]["post_sha256"]
    with pytest.raises(ValueError, match="witness"):
        run(second)
    assert not (second / "receipts.jsonl").exists()


def test_history_reads_are_reusable_but_cannot_be_relabelled_as_new_receipts(tmp_path):
    from scripts.experiments import transfer_history

    stroke = transfer_history.observe(tmp_path, "earlier", "press_2", "press_2")
    changed = stroke.receipt()
    changed["state_transition"]["target_path"] = "substitute"
    assert stroke.receipt()["state_transition"]["target_path"] == "earlier"
    assert stroke.outcome() == "WITNESSED_NO_CHANGE"
    with pytest.raises(ValueError, match="witness"):
        replace(stroke, root="other").receipt()
