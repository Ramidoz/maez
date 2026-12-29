"""Native Tier 0 dispatch with isolated plastic state."""
import json
from unittest.mock import Mock

import pytest

from core.cognition import capability_discovery as discovery, capability_router as router
from tests.test_deliberate_web_search import engine as engine

ACTION = "organ_forge"
SPEC = dict(operation="propose", name="context_switches", path="/proc/stat",
            parser="key_value", pattern="ctxt", scale=1.0, reason="timing residual")


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    for var in ("MAEZ_HOME", "MAEZ_DATA", "MAEZ_CONFIG", "MAEZ_CACHE"):
        monkeypatch.setenv(var, str(tmp_path))
    from core.plastic import bridge

    monkeypatch.setattr(bridge, "get_live_plastic_organ", Mock(side_effect=AssertionError))


@pytest.fixture
def organ(tmp_path, monkeypatch):
    from core.plastic import bridge

    live = bridge.LivePlasticOrgan(state_dir=tmp_path, start_worker=False)
    monkeypatch.setattr(bridge, "_LIVE_ORGAN", live)
    monkeypatch.setattr(bridge, "get_live_plastic_organ", lambda: live)
    return live


def dispatch(engine, **params):
    return discovery.dispatch_selected(engine, ACTION, params, mode="ambient")


def test_status_and_real_proposal(engine, organ, monkeypatch):
    from core.governance.operator_user_boundary import _NON_GUARDED_DIRECT_ACTIONS

    assert ACTION in _NON_GUARDED_DIRECT_ACTIONS
    assert ACTION in discovery.selectable_names(engine, mode="owner")
    assert discovery.registry(engine)[ACTION]["tier"] == 0
    result = dispatch(engine, operation="status")
    assert router.observation_ok(ACTION, result.output)
    before = json.loads(result.output)
    assert before["active_slots"] == {} and before["dormant"] == [] and not before["recent_trials"]
    assert before["stubborn_gap"] is None
    from core.plastic import organ_forge

    score = Mock(wraps=organ_forge._ridge_heldout_rmse)
    monkeypatch.setattr(organ_forge, "_ridge_heldout_rmse", score)
    result = dispatch(engine, **SPEC)
    assert score.call_count == 3 + 19  # incumbent, time baseline, candidate, then placebos
    row = json.loads(organ.organ_forge.trials_path.read_text())
    assert row["spec"]["key"] == "ctxt" and row["spec"]["mode"] == "value"
    assert 1 <= row["placebo_rank"] <= 20
    assert result.success == row["kept"]
    assert router.observation_ok(ACTION, result.output) == row["kept"]
    assert json.loads(result.output or result.error)["candidate_rmse"] == row["candidate_rmse"]
    after = json.loads(dispatch(engine, operation="status").output)
    assert after["recent_trials"][-1]["status"] == row["status"]


def test_status_reports_current_gap_and_dormancy(engine, organ, monkeypatch):
    organ.organ_forge.registry_path.write_text(json.dumps({"organs": {
        "aa": dict(name="aa", status="active", slot=2),
        "bb": dict(name="bb", status="dormant", slot=4),
    }}))
    ph = organ.brain
    monkeypatch.setattr(ph, "total_updates", 50)
    monkeypatch.setattr(ph, "total_consolidations", 3)
    monkeypatch.setattr(organ, "_sustained_surprise", lambda b: 2 if b is organ.brain else 0)
    data = json.loads(dispatch(engine, operation="status").output)
    assert data["stubborn_gap"]["organ_target"] == "motor"
    assert data["active_slots"] == {"aa": 2} and data["dormant"] == ["bb"]


@pytest.mark.parametrize("invalid", [
    {"path": "/etc/passwd"}, {"path": "/home/rohit/maez/config/secrets.local.env"},
    {"path": "/proc/self/environ"}, {"private": "SECRET"}, {"parser": "SECRET"},
    {"operation": "status", "path": "SECRET"}, {"field_index": True}, {"scale": 0},
    {"pattern": None}, {"name": "not valid"}, {"operation": "SECRET"}, {"reason": []},
])
def test_invalid_before_live_access(engine, invalid, tmp_path, caplog):
    from core.plastic import bridge

    result = dispatch(engine, **{**SPEC, **invalid})
    assert not result.success and result.result_status == "input_error"
    assert result.error
    recorded = str(result) + caplog.text + (tmp_path / "receipts.jsonl").read_text()
    assert all(term not in recorded for term in ("SECRET", "secrets.local", "/etc/passwd", "environ"))
    bridge.get_live_plastic_organ.assert_not_called()


def test_symlink_in_allowed_path_rejected_before_probe(tmp_path, engine, monkeypatch):
    from core.plastic import organ_forge as forge

    (tmp_path / "link").symlink_to(tmp_path / "real")
    path = str(tmp_path / "link" / "stat")
    monkeypatch.setattr(forge, "_EXACT_ALLOWED_PATHS", {path})
    result = dispatch(engine, **{**SPEC, "path": path})
    assert result.result_status == "input_error" and "symlink" in result.error


def test_manual():
    from core.capability_manual import load_manual

    manual = load_manual()
    assert not manual.errors and not manual.warnings
    assert manual.find_by_id("organ-forge")


@pytest.mark.parametrize("raw", ["{", '{"organs":{"aa":{"name":"aa","status":"active","slot":"SECRET"}}}'])
def test_damaged_registry_is_not_an_empty_forge(engine, organ, raw):
    path = organ.organ_forge.registry_path
    path.write_text(raw)
    status = dispatch(engine, operation="status")
    assert not status.success and "SECRET" not in str(status)
    proposal = dispatch(engine, **SPEC)
    assert not proposal.success and path.read_text() == raw
    assert "SECRET" not in str(proposal)


def test_rejected_resubmission_cannot_free_a_dormant_slot(engine, organ):
    path = organ.organ_forge.registry_path
    previous = {"name": SPEC["name"], "status": "dormant", "slot": 1}
    path.write_text(json.dumps({"organs": {SPEC["name"]: previous}}))
    organ.organ_forge.max_compute_ms = 0
    assert not dispatch(engine, **SPEC).success
    assert json.loads(path.read_text())["organs"][SPEC["name"]] == previous
    assert json.loads(organ.organ_forge.trials_path.read_text())["status"] == "rejected"


def test_inactive_status_is_distinct_from_no_detected_gap(tmp_path, engine, monkeypatch):
    from core.plastic import bridge

    monkeypatch.setattr(bridge, "_LIVE_ORGAN", None)
    monkeypatch.setattr(bridge, "DEFAULT_STATE_DIR", tmp_path / "cold")
    data = json.loads(dispatch(engine, operation="status").output)
    assert data["gap_available"] is False and data["stubborn_gap"] is None
    assert not (tmp_path / "cold").exists()
    bridge.get_live_plastic_organ.assert_not_called()
