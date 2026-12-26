"""TEST_ONLY. An ambient note that would mislead or break its reader is left out alone, and the packet says so.

Fictional text, disposable notebooks and a loopback transport double. A notebook is rewritten only inside
the test's own temporary folder, with a valid chain, as an older writer could have left it.
"""

import hashlib
import json

import pytest

from core.learning.gateway_ledger import digest
from tests import test_life_05_autonomous_wakes as wakes
from tests import test_life_05_wake_join as join
from tests import test_revision_context_cold_recall as cold

notebook = wakes.notebook
FLAG = cold.FLAG
ROUTES = {"wake": cold.AMBIENT, "reply": cold.OWNER}
SEALED = "A sealed remark about the blue drawer."


def _rewrite(oe, note, change):
    """Change one stored row, then rebuild every later chain link. Returns the bytes left on disk."""
    path, head, lines = oe.ROOT / "ambient.jsonl", "0" * 64, []
    for seq, line in enumerate(path.read_bytes().splitlines()):
        row = json.loads(line)
        if row["kind"] == "record" and row["payload"]["record"]["id"] == note["id"]:
            change(row)
        lines.append(oe.canonical(row | {"seq": seq, "previous": head}))
        head = hashlib.sha256(lines[-1]).hexdigest()
    path.write_bytes(b"\n".join([*lines, b""]))
    wakes._reopen(oe)
    return path.read_bytes()


def _put(**fields):
    return lambda row: row["payload"]["record"].update(fields)


def _drop(key):
    return lambda row: row["payload"]["record"].pop(key)


def _older_attribution(row):
    """An outside source that its writer called a native report."""
    record = row["payload"]["record"]
    record["source_lineage"][0]["attribution"] = record["authorship"] = "native_report_current"
    record["kind"] = "observation"


def _retired_source(row):
    """A source kind that may no longer be kept, with labels that agree with each other."""
    _older_attribution(row)
    source, = row["payload"]["record"]["source_lineage"]
    source["kind"] = "cycle_github_context"
    source["id"] = digest({"kind": source["kind"], "content": source["source_sha256"]})


def _no_origin_surface(row):
    del row["payload"]["record"]["candidate"]["ancestry"]["evidence_surface"]


FIELDS = ("id", "kind", "text", "previous", "source_lineage", "acquired_at", "origin_lane", "authorship",
          "standing", "revision_relation", "still_current")
DAMAGE = {
    "older_attribution": _older_attribution,
    "retired_source": _retired_source,
    "other_standing": _put(standing="applied"),
    "claimed_current": _put(still_current="confirmed"),
    **{"no_" + key: _drop(key) for key in FIELDS},
    "id_is_a_list": _put(id=["x"]),
    "text_is_a_number": _put(text=7),
    "time_is_a_number": _put(acquired_at=20261127),
    "lane_is_null": _put(origin_lane=None),
    "no_sources": _put(source_lineage=[]),
    "sources_are_text": _put(source_lineage="x"),
    "source_is_null": _put(source_lineage=[None]),
    "note_is_null": lambda row: row["payload"].update(record=None),
    "note_is_missing": lambda row: row["payload"].pop("record"),
}
# Read only by the revision links. With that switch off these parts harm nobody.
LINK_DAMAGE = {
    "revision_is_null": _put(revision=None),
    "nomination_is_null": _put(candidate=None),
    "nomination_is_empty": _put(candidate={}),
    "nomination_has_no_surface": _no_origin_surface,
    "nomination_id_is_null": lambda row: row["payload"]["record"]["candidate"].update(candidate_id=None),
}
HARMLESS = {"previous_is_null": _put(previous=None), "relation_is_null": _put(revision_relation=None)}


def _three_notes(oe, damage):
    """A sound note, the damaged one, and another sound note."""
    first = wakes._save(oe, "The kiln was warm this morning.", op="retain")
    sealed = wakes._save(oe, SEALED, kind="cycle_public_context", op="retain" if damage in LINK_DAMAGE else "observe")
    last = wakes._save(oe, "The glaze tray is empty.")
    return first, sealed, last, _rewrite(oe, sealed, (DAMAGE | LINK_DAMAGE | HARMLESS)[damage])


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("damage,links", [*((d, n) for d in DAMAGE for n in "01"), *((d, "1") for d in LINK_DAMAGE)])
def test_one_note_is_left_out_and_every_other_note_stays_usable(notebook, monkeypatch, damage, links, route):
    oe, reader = notebook, ROUTES[route]
    monkeypatch.setenv(FLAG, links)
    first, sealed, last, stored = _three_notes(oe, damage)

    sent, offer = wakes._turn(oe, **reader)
    packet, frame = wakes._packet(sent), sent[-1]["content"]
    assert packet["notebooks_unavailable"] == [] and packet["records_unavailable"] == 1
    assert [row["id"] for row in packet["record_index"]] == [last["id"], first["id"]]
    assert packet["records_total"] == 2 and set(offer.records) == {first["id"], last["id"]}
    assert SEALED not in frame and sealed["id"] not in frame

    # Left out also means it cannot be asked for, while its neighbours can.
    wakes._turn(oe, action={"op": "recall", "target": sealed["id"]}, **reader)
    assert wakes._reopen(oe).control(reader["lane"])["result"] == "held"
    wakes._recall(oe, first["id"], **reader)
    sent, _ = wakes._turn(oe, **reader)
    assert wakes._packet(sent)["ready_record"] == [oe.projection(first)]

    # A new ambient note is saved behind it, and not one stored byte changes.
    new = wakes._save(oe, "A new remark about the green shelf.")
    assert (oe.ROOT / "ambient.jsonl").read_bytes().startswith(stored)
    sent, _ = wakes._turn(oe, **reader)
    packet = wakes._packet(sent)
    assert packet["record_index"][0]["id"] == new["id"] and packet["records_unavailable"] == 1


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("damage,links", [*((d, n) for d in HARMLESS for n in "01"), *((d, "0") for d in LINK_DAMAGE)])
def test_an_oddity_that_harms_nobody_stays_visible(notebook, monkeypatch, damage, links, route):
    """An early writer may have stored a note this way. Do not hide what can be read."""
    oe, reader = notebook, ROUTES[route]
    monkeypatch.setenv(FLAG, links)
    first, odd, last, _ = _three_notes(oe, damage)
    packet = wakes._packet(wakes._turn(oe, **reader)[0])
    assert [row["id"] for row in packet["record_index"]] == [last["id"], odd["id"], first["id"]]
    assert packet["notebooks_unavailable"] == [] and "records_unavailable" not in packet
    for note in (odd, first):
        wakes._recall(oe, note["id"], **reader)
        ready, = wakes._packet(wakes._turn(oe, **reader)[0])["ready_record"]
        assert ready["id"] == note["id"] and ready["text"] == note["text"]


@pytest.mark.parametrize("links", ["0", "1"])
def test_what_the_notes_beside_a_left_out_note_show(notebook, monkeypatch, links):
    oe = notebook
    monkeypatch.setenv(FLAG, links)
    first = wakes._save(oe, "The kiln was warm this morning.", op="retain")
    sealed = join._revise(oe, first, 1)
    last = join._revise(oe, sealed, 2)
    _rewrite(oe, sealed, _put(standing="applied"))
    wake = join._wake(monkeypatch)
    try:
        sent, _ = wakes._turn(oe, wake_frame=wake)
        packet = wakes._packet(sent)
        # The later note keeps the number it was saved with. Nothing else of the left-out note appears.
        assert [(row["id"], row["previous"]) for row in packet["record_index"]] == [
            (last["id"], sealed["id"]), (first["id"], "")]
        assert packet["records_unavailable"] == 1 and sealed["text"] not in wake.current_prompt
        # A wake that cannot follow a note to its origin does not call it local.
        assert wake.tainted
    finally:
        wake.release_wake()
    wakes._recall(oe, last["id"])
    sent, _ = wakes._turn(oe)
    ready, = wakes._packet(sent)["ready_record"]
    assert ready.pop("previous_attributions", None) == (["unresolved"] if links == "1" else None)
    assert ready == oe.projection(last) and sealed["text"] not in sent[-1]["content"]
    # The earlier note no longer shows this correction. The number is the only sign, and a new correction is saved.
    wakes._recall(oe, first["id"])
    sent, _ = wakes._turn(oe)
    assert wakes._packet(sent)["ready_record"] == [oe.projection(first)]
    assert wakes._packet(sent)["records_unavailable"] == 1
    again = cold._revise(oe, first, "The kiln had been cold all along.")
    assert again["previous"] == first["id"]


def test_a_waiting_request_for_a_left_out_note_is_answered_as_unavailable(notebook):
    oe = notebook
    sealed = wakes._save(oe, SEALED, op="retain")
    wakes._recall(oe, sealed["id"])
    stored = _rewrite(oe, sealed, _put(standing="applied"))
    raw = "The blue drawer is open."
    sent, _ = wakes._turn(oe, raw, sources={"perception": raw}, action={
        "op": "revise", "target": sealed["id"], "relation": "other", "text": "I doubt that remark.",
        "sources": [oe.source_id("perception", raw)]})
    packet = wakes._packet(sent)
    assert packet["ready_record"] == [] and packet["requested_record_unavailable"] is True
    assert packet["records_unavailable"] == 1 and SEALED not in sent[-1]["content"]
    # Nor can it be revised unseen.
    assert wakes._reopen(oe).control("ambient")["result"] == "held"
    assert (oe.ROOT / "ambient.jsonl").read_bytes().startswith(stored)
    assert [row["kind"] for row, _ in oe.Vault(oe.ROOT).read("ambient")].count("record") == 1


def test_a_left_out_note_still_ends_the_request_before_it(notebook):
    oe = notebook
    first = wakes._save(oe, "The kiln was warm this morning.", op="retain")
    wakes._recall(oe, first["id"])
    sealed = wakes._save(oe, SEALED)  # This wake received the requested note and then wrote its own.
    _rewrite(oe, sealed, _drop("id"))
    sent, _ = wakes._turn(oe)
    packet = wakes._packet(sent)
    assert [row["id"] for row in packet["record_index"]] == [first["id"]]
    assert packet["ready_record"] == [] and packet["records_unavailable"] == 1


CLOSING = {
    "another_lane": _put(origin_lane="owner"),
    "another_lane_and_label": _put(origin_lane="owner", standing="applied"),
    "another_surface": lambda row: row["payload"].update(surface="telegram_surface"),
    "no_request_hash": lambda row: row["payload"].update(wire_sha256="?"),
    "unknown_row_type": lambda row: row.update(kind="unknown"),
}


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("case", [*CLOSING, "broken_chain"])
def test_a_damaged_or_misfiled_notebook_still_closes(notebook, case, route):
    oe = notebook
    first = wakes._save(oe, "The kiln was warm this morning.", op="retain")
    second = wakes._save(oe, SEALED)
    path = oe.ROOT / "ambient.jsonl"
    if case == "broken_chain":
        path.write_bytes(path.read_bytes().replace(b"warm", b"cold", 1))
    else:
        _rewrite(oe, second, CLOSING[case])
    stored = path.read_bytes()
    sent, offer = wakes._turn(oe, **ROUTES[route])
    packet, frame = wakes._packet(sent), sent[-1]["content"]
    assert packet["notebooks_unavailable"] == ["ambient"] and "records_unavailable" not in packet
    assert not offer.records and first["id"] not in frame and SEALED not in frame
    raw = "A new remark about the green shelf."
    wakes._turn(oe, raw, sources={"perception": raw},
                action={"op": "observe", "source": oe.source_id("perception", raw), "text": raw})
    assert oe.Vault(oe.ROOT).control("ambient")["result"] == "held" and path.read_bytes() == stored


@pytest.mark.parametrize("route", ROUTES)
def test_a_sound_notebook_gets_no_extra_field(notebook, route):
    oe = notebook
    wakes._save(oe, "The kiln was warm this morning.", op="retain")
    sent, _ = wakes._turn(oe, **ROUTES[route])
    assert wakes._packet(sent)["records_total"] == 1 and "records_unavailable" not in wakes._packet(sent)
