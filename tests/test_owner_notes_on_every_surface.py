"""TEST_ONLY. Notes from conversations with the owner are one book on Telegram, the cockpit and the UI.

Fictional text, disposable notebooks and a loopback transport double. These tests show what a frame
offers. They do not show that Maez read, believed or used a note.
"""

import json

import pytest

from tests import test_life_05_autonomous_wakes as wakes
from tests import test_revision_context_cold_recall as cold
from tests import test_sprint_isolation_planner as planner

notebook = wakes.notebook
FLAG = cold.FLAG
SURFACES = ["telegram_surface", "cockpit", "UI"]
NOTE = "The copper kettle is with the choir director for the winter concert."
ASK = "Who has the copper kettle for the winter concert?"


def _on(surface):
    return {"lane": "owner", "surface": surface}


def _asked(oe, surface):
    sent, _ = wakes._turn(oe, ASK, sources={"interaction": ASK}, **_on(surface))
    return wakes._packet(sent)


def _bells(oe):
    """One Maez-authored note from each surface."""
    return [wakes._save(oe, f"I heard a bell from the {surface}.", op="retain", kind="interaction", **_on(surface))
            for surface in SURFACES]


@pytest.mark.parametrize("links", ["0", "1"])
@pytest.mark.parametrize("read", SURFACES)
@pytest.mark.parametrize("saved", SURFACES)
def test_an_owner_note_is_listed_found_and_recalled_on_every_surface(notebook, monkeypatch, saved, read, links):
    oe = notebook
    monkeypatch.setenv(FLAG, links)
    note = wakes._save(oe, NOTE, op="retain", kind="interaction", **_on(saved))
    wakes._reopen(oe)
    listed, _ = wakes._turn(oe, **_on(read))
    assert wakes._packet(listed)["record_index"] == [oe.catalog(note)]
    found = _asked(oe, read)
    assert found["ready_record"] == [oe.projection(note)]
    assert found["contextual_recall"]["selection"] == "lexical_overlap_candidate"
    wakes._recall(oe, note["id"], **_on(read))
    recalled, _ = wakes._turn(oe, **_on(read))
    assert wakes._packet(recalled)["ready_record"] == [oe.projection(note)]


def test_a_correction_made_on_one_surface_is_the_view_found_on_all(notebook):
    oe = notebook
    first = wakes._save(oe, NOTE, op="retain", kind="interaction", **_on("telegram_surface"))
    later = cold._revise(oe, first, "The copper kettle went to the sound crew for the winter concert.",
                         route=_on("cockpit"), relation="supersedes")
    for surface in SURFACES:
        assert _asked(oe, surface)["ready_record"] == [oe.projection(later)]
    # One linked successor per note, wherever it was written. The earlier note itself stays recallable.
    wakes._recall(oe, first["id"], **_on("UI"))
    raw = "Someone moved the kettle again."
    sent, _ = wakes._turn(oe, raw, sources={"interaction": raw}, **_on("UI"), action={
        "op": "revise", "target": first["id"], "relation": "other", "text": "I am unsure about the kettle.",
        "sources": [oe.source_id("interaction", raw)]})
    assert wakes._packet(sent)["ready_record"] == [oe.projection(first)]
    assert wakes._reopen(oe).control("owner")["result"] == "held"


@pytest.mark.parametrize("saved", ["telegram_surface", "cockpit"])
def test_a_request_is_answered_only_on_the_surface_that_made_it(notebook, saved):
    oe = notebook
    note = wakes._save(oe, NOTE, op="retain", kind="interaction", **_on(saved))
    wakes._recall(oe, note["id"], **_on("telegram_surface"))
    for surface in ("cockpit", "UI"):
        sent, offer = wakes._turn(oe, **_on(surface))
        assert wakes._packet(sent)["ready_record"] == [] and not offer.pending_navigation
        # Writing a note there does not use the request up either.
        wakes._save(oe, f"I heard a bell from the {surface}.", kind="interaction", **_on(surface))
    arrived, _ = wakes._turn(oe, **_on("telegram_surface"))
    assert wakes._packet(arrived)["ready_record"] == [oe.projection(note)]
    after, _ = wakes._turn(oe, **_on("telegram_surface"))
    assert wakes._packet(after)["ready_record"] == []


@pytest.mark.parametrize("links", ["0", "1"])
@pytest.mark.parametrize("read", SURFACES)
@pytest.mark.parametrize("change", ["moved", "copied"])
def test_every_surface_refuses_a_moved_or_copied_note(notebook, monkeypatch, change, read, links):
    oe = notebook
    monkeypatch.setenv(FLAG, links)
    bells = _bells(oe)
    scope = oe.Scope(wakes._reopen(oe), **_on(read), sources={})
    messages = [{"role": "user", "content": wakes.LATER}]
    sound = scope.prepare(messages, 64)
    assert json.loads(sound.packet.splitlines()[-1])["records_total"] == len(SURFACES)
    path = oe.ROOT / "owner.jsonl"
    lines = path.read_bytes().splitlines()
    row = json.loads(lines[-1])
    assert row["payload"]["surface"] == "UI"
    if change == "moved":
        # The nomination inside the note still says UI. Only the envelope moves.
        row["payload"]["surface"] = "cockpit"
        path.write_bytes(b"\n".join([*lines[:-1], oe.canonical(row), b""]))
    else:
        scope.vault.append("owner", "record", row["payload"], scope.vault.read("owner")[-1][1])
    # Only that row is set aside. The book stays open, and the number says that something is missing.
    stored, kept = path.read_bytes(), bells[:-1] if change == "moved" else bells
    left = scope.prepare(messages, 64)
    packet = json.loads(left.packet.splitlines()[-1])
    assert left.records == {note["id"]: note for note in kept} and packet["records_total"] == len(kept)
    assert packet["notebooks_unavailable"] == [] and packet["records_unavailable"] == 1
    new = wakes._save(oe, "A new remark.", kind="interaction", **_on(read))
    assert path.read_bytes().startswith(stored)
    left = oe.Scope(scope.vault, **_on(read), sources={}).prepare(messages, 64)
    assert left.records == {note["id"]: note for note in [*kept, new]}
    assert json.loads(left.packet.splitlines()[-1])["records_unavailable"] == 1
    # The ambient book never reads owner rows, so a wake keeps its own offer.
    assert oe.Scope(scope.vault, **cold.AMBIENT, sources={}).prepare(messages, 64) is not None


def test_wakes_and_the_private_telegram_lanes_keep_their_walls(notebook):
    oe = notebook
    notes = _bells(oe)
    sent, offer = wakes._turn(oe)
    assert not offer.records
    assert not any(note["id"] in str(sent) or note["text"] in str(sent) for note in notes)
    _, _, private, _ = cold._private_note(oe, "work", disputed=False)
    for surface in ("cockpit", "UI"):
        sent, offer = wakes._turn(oe, **_on(surface))
        assert not any(name.startswith("work_checkpoint") for name in wakes._packet(sent))
        assert private["id"] not in offer.records and private["text"] not in str(sent)
    assert wakes._packet(cold._reply(oe)[0])["work_checkpoint_available"] is True


@pytest.mark.parametrize("saved", ["cockpit", "UI"])
def test_the_telegram_planner_finds_a_note_saved_elsewhere(notebook, monkeypatch, saved):
    """The real planner loop, serializer and settlement. Only the socket is a double."""
    monkeypatch.setenv("MAEZ_LLM_BACKEND", "llamacpp")
    monkeypatch.setenv("MAEZ_PROVENANCE_CLASS", "test")
    monkeypatch.delenv(FLAG, raising=False)
    note = wakes._save(notebook, planner.FIRST, op="retain", kind="interaction", **_on(saved))
    wakes._bury(notebook)
    packet, _ = planner._planner(notebook, bound=True)
    assert packet["ready_record"] == [notebook.projection(note)]
