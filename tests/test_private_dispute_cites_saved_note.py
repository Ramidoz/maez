"""TEST_ONLY. A private note can be disputed with evidence from an earlier saved note.

That earlier note lives in the ordinary book, not in the private one. Fictional text, disposable
notebooks and a loopback transport double. These check what is delivered. They do not show that Maez
believed, used or learned anything.
"""

import json
from unittest.mock import patch

import pytest

from tests import test_life_05_autonomous_wakes as wakes
from tests import test_revision_context_cold_recall as cold

notebook = cold.notebook


def _dispute_citing_a_saved_note(oe, which):
    """Ordinary calls only. A recall that had no room keeps waiting while an earlier note is looked up."""
    marker = oe.ROOT / "EXPLORATION_ENABLE.json"
    marker.write_text(json.dumps({"schema": oe.EXPLORATION_SCHEMA, "epoch": "e" * 64, "enabled": True}))
    marker.chmod(0o600)
    build = oe.runtime_scope

    def focused_reply(*args, **kwargs):
        scope = build(*args, **kwargs)
        scope.bind_focused_history("telegram_surface", ())
        return scope

    saved = wakes._save(oe, "The belt slipped twice.", kind="interaction", **cold.OWNER)
    lane, key, note, _ = cold._private_note(oe, which, disputed=False)
    with patch.object(oe, "runtime_scope", focused_reply):
        sent, _ = cold._reply(oe, action={"op": "recall", "target": note["id"], "stage": "reply"})
        # A long reply allowance leaves about 300 bytes, too few for the note.
        used = sum(len(message["content"].encode()) for message in sent)
        sent, _ = cold._reply(oe, max_tokens=40960 - 1024 - used - 300, action=lambda page: {
            "op": "explore", "target": page["earlier_exploration"]["index"][0]["id"]})
        assert not wakes._packet(sent).get(key)
        _, offer = cold._reply(oe, action=lambda page: {
            "op": "revise", "target": page[key][0]["id"], "relation": "contradicts",
            "text": "It was the belt, not the limit.",
            "sources": [page["earlier_exploration"]["result"]["id"]]})
    assert offer.confirmed_quiet
    dispute = cold._last(oe, lane)
    basis, = dispute["source_lineage"]
    assert dispute["previous"] == note["id"] and basis["prior_observation_id"] == saved["id"]
    wakes._bury(oe)
    return lane, key, note, dispute, saved


@pytest.mark.parametrize("which", cold.PARTITIONS)
def test_the_note_arrives_with_its_dispute_and_stops_waiting(notebook, monkeypatch, which):
    oe = notebook
    monkeypatch.setenv(cold.FLAG, "1")
    _, key, note, dispute, saved = _dispute_citing_a_saved_note(oe, which)
    cold._ask(oe, note)
    sent, _ = cold._reply(oe)
    ready = (wakes._packet(sent).get(key) or [{}])[0]
    links = ready.pop("later_revisions", [])
    assert ready == oe.projection(note)
    assert [(link["id"], link["relation_to_target"], link["standing"], link["source_kinds"]) for link in links] == [
        (dispute["id"], "contradicts", "unadjudicated", ["prior_saved_observation"])]
    # A pointer only. Neither the later view nor the saved note it cites is inserted.
    assert dispute["text"] not in sent[-1]["content"] and saved["text"] not in sent[-1]["content"]
    assert not wakes._packet(cold._reply(oe)[0]).get(key)


@pytest.mark.parametrize("which", cold.PARTITIONS)
def test_an_intact_dispute_is_not_labelled_unresolved(notebook, monkeypatch, which):
    oe = notebook
    monkeypatch.setenv(cold.FLAG, "1")
    _, key, _, dispute, _ = _dispute_citing_a_saved_note(oe, which)
    cold._ask(oe, dispute)
    assert wakes._packet(cold._reply(oe)[0]).get(key) == [oe.projection(dispute)]


@pytest.mark.parametrize("which", cold.PARTITIONS)
def test_a_citation_that_does_not_match_the_saved_note_still_holds_the_note_back(notebook, monkeypatch, which):
    oe = notebook
    monkeypatch.setenv(cold.FLAG, "1")
    lane, key, note, _, _ = _dispute_citing_a_saved_note(oe, which)
    path = oe.ROOT / (lane + ".jsonl")
    lines = path.read_bytes().splitlines()
    row = json.loads(lines[-1])
    row["payload"]["record"]["source_lineage"][0]["prior_acquired_at"] = "2026-01-01T00:00:00+00:00"
    path.write_bytes(b"\n".join([*lines[:-1], oe.canonical(row), b""]))
    cold._ask(oe, note)
    sent, _ = cold._reply(oe)
    assert key not in wakes._packet(sent) and note["text"] not in sent[-1]["content"]
