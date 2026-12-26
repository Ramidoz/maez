"""TEST_ONLY. Compare how the same note and challenge reach different callers."""

import json

import pytest

from tests import test_life03_temporal_note_grounding as notes
from tests import test_life13_delivery_referent as delivery

isolated = notes.isolated
selected = delivery.selected


@pytest.mark.parametrize("fault", ["future", "self_link", "unattributed", "valid"])
def test_note_list_and_recall_agree_on_unknowns(monkeypatch, fault):
    with notes.conversation() as engine:
        row = notes.remember(engine, notes.PLAN)
        meta = row["metadata"]
        if fault == "future":
            meta["timestamp"] = "9999-01-01T00:00:00Z"
        elif fault == "self_link":
            meta["supersedes"] = row["id"]
        elif fault == "unattributed":
            meta.pop("provenance_source")
        before = json.dumps(row, sort_keys=True)
        monkeypatch.setattr(engine.memory, "get_all_core", lambda: [row])
        block, receipt = engine.memory.format_for_prompt_with_receipt({"core": [row]})
        listed = engine.remember_fact(action="list")
        assert listed.success and receipt["delivered_ids"] == [row["id"]]
        assert notes.PLAN in block and notes.PLAN in listed.output
        assert ('recorded_at="unknown"' in block) is (fault == "future")
        assert ("recorded_at=unknown" in listed.output) is (fault == "future")
        assert ('author="maez_self_note"' in block) is (fault != "unattributed")
        assert ("[self-note]" in listed.output) is (fault != "unattributed")
        assert "supersedes=" not in block and "supersedes=" not in listed.output
        assert json.dumps(row, sort_keys=True) == before


@pytest.mark.parametrize("duplicate", [False, True])
def test_a_disputed_artifact_id_cannot_be_lost_in_the_last_json_field(tmp_path, selected, duplicate):
    aid = selected["_selected_snapshot"]["artifact_id"]
    legacy = {"target_artifact_id": aid, "revision_id": "test-only-earlier", "recorded_at": delivery.LATER}
    row = json.dumps(legacy)
    if duplicate:
        row = row[:-1] + ', "target_artifact_id": "' + "b" * 64 + '"}'
    history = tmp_path / "history"
    with history.open("a", encoding="utf-8") as handle:
        handle.write(row + "\n")
    initial = history.read_bytes()
    out = delivery._deliver(tmp_path, selected)
    if duplicate:
        assert out["packet"] == "" and out["receipt"]["outcome"] == "refused_revision_unknown"
        assert out["receipt"]["revision_standing"] == "unknown"
    else:
        assert out["receipt"]["revision_standing"] == "known_present"
        assert "revision: unknown (test-only-earlier)" in out["packet"]
    assert history.read_bytes() == initial
