# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""TEST_ONLY. Carry a revision only alongside the frozen words it targets."""
from functools import partial
import hashlib
import json

import pytest

from core.cognition.delivery_seam import deliver_nominated, enabled_by_env
from core.cognition.nominated_snapshot import canonical_revision_lookup
from core.learning.formation_runtime import _receipt_row
from core.learning.pre_planner_recognition import PerceptCandidate, nominate_at_percept
from core.learning.self_nomination import SourceArtifact, nominate
from core.memory import revision_ancestry as revisions

TEXT = "I thought the café would open on Friday."
OTHER = "I thought the café would close on Friday."
FORMED = "2026-12-10T12:00:00Z"
LATER = "2026-12-11T12:00:00Z"


@pytest.fixture
def selected(tmp_path):
    assert not enabled_by_env({})
    row = _receipt_row(nominate(
        artifact=SourceArtifact("test-only-cafe-source", TEXT, "model_output",
                                finalized=True, finalized_at=FORMED),
        nominator=lambda text, _identity: text,
        nominator_identity="test-only-span",
        nominated_at="2026-12-10T12:01:00Z",
    ))
    aid = row["candidate_id"]
    receipt = nominate_at_percept(
        percept_text="When was the café opening?", percept_trace_id="test-only-later",
        cutoff="2026-12-12T12:00:00Z", enabled=True, sink_path=None,
        candidates=[PerceptCandidate(aid, row["nominated_at"], TEXT)],
        canonical_rows=[row], population_known=True,
    )
    snapshot = receipt["_selected_snapshot"]
    assert snapshot["text"] == TEXT
    assert snapshot["content_digest"] != hashlib.sha256(TEXT.encode()).hexdigest()
    revisions.write_genesis(sink_path=tmp_path / "history", armed_at=FORMED)
    return receipt


def _event(selected, text, relation="contradicts"):
    aid = selected["_selected_snapshot"]["artifact_id"]
    return revisions.build(
        target_artifact_id=aid, target_content_hash=hashlib.sha256(text.encode()).hexdigest(),
        relation_to_target=relation, revision_origin="self_retraction",
        actor="test-only", created_at=LATER, resolver={aid: text}.get,
    )


def _deliver(tmp_path, selected, lookup=None):
    sink = tmp_path / "receipts"
    out = deliver_nominated(
        receipt=selected, sink_path=sink,
        revision_lookup=lookup or partial(canonical_revision_lookup, sink_path=tmp_path / "history"),
    )
    raw = sink.read_text()
    assert json.loads(raw) == out["receipt"]  # only one receipt, no fallback
    logged = json.dumps(out["receipt"], ensure_ascii=False)
    assert TEXT not in logged and OTHER not in logged
    return out


@pytest.mark.parametrize("with_valid_sibling", [False, True])
def test_same_id_wrong_text_refuses_whole_packet(tmp_path, selected, with_valid_sibling):
    sink = tmp_path / "history"
    if with_valid_sibling:
        assert revisions.record(_event(selected, TEXT, "qualifies"), sink_path=sink)
    wrong = _event(selected, OTHER)
    assert revisions.record(wrong, sink_path=sink)
    rows = canonical_revision_lookup(wrong.target_artifact_id, FORMED, sink_path=sink)
    assert rows[-1] == wrong.to_dict()  # genuine revision, wrong referent
    out = _deliver(tmp_path, selected)
    assert out["packet"] == "", {
        "outcome": out["receipt"]["outcome"],
        "frozen_text_rendered": TEXT in out["packet"],
        "wrong_revision_rendered": wrong.revision_id in out["packet"],
    }
    assert out["receipt"]["outcome"] == "refused_revision_unknown"
    assert out["receipt"]["revision_standing"] == "unknown"


def test_matching_pins_preserve_disagreement_and_the_original_text(tmp_path, selected):
    events = [_event(selected, TEXT, rel) for rel in ("contradicts", "qualifies")]
    for event in events:
        assert revisions.record(event, sink_path=tmp_path / "history")
    out = _deliver(tmp_path, selected)
    receipt = out["receipt"]
    assert receipt["outcome"] == "delivered"
    assert receipt["revision_standing"] == "known_present" and receipt["revision_count"] == 2
    assert receipt["still_current"] == "unknown"
    assert not receipt["is_independently_grounded_evidence"]
    assert receipt["content_sha256"] == selected["_selected_snapshot"]["content_digest"]
    assert out["packet"].endswith("content: " + TEXT)
    assert out["packet"].index(f"revision: contradicts ({events[0].revision_id})") < (
        out["packet"].index(f"revision: qualifies ({events[1].revision_id})")
    )


@pytest.mark.parametrize(("field", "value"), [
    ("target_artifact_id", "ic-89abcdef0123"), ("target_artifact_id", None),
    ("target_content_hash", ""), ("target_content_hash", None),
])
def test_supplied_identity_must_match_even_for_an_injected_lookup(tmp_path, selected, field, value):
    row = _event(selected, TEXT).to_dict()
    row[field] = value
    out = _deliver(tmp_path, selected, lambda _aid, _formed: [row])
    assert out["packet"] == ""
    assert out["receipt"]["outcome"] == "refused_revision_unknown"


def test_historical_presence_without_a_content_pin_remains_a_visible_unknown(tmp_path, selected):
    row = {"target_artifact_id": selected["_selected_snapshot"]["artifact_id"],
           "revision_id": "test-only-old-challenge", "recorded_at": LATER}
    with (tmp_path / "history").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row) + "\n")
    out = _deliver(tmp_path, selected)
    assert out["receipt"]["revision_standing"] == "known_present"
    assert "revision: unknown (test-only-old-challenge)" in out["packet"]
    assert out["receipt"]["still_current"] == "unknown"
