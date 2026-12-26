"""TEST_ONLY. An owner note that is damaged, moved, copied or contradicts itself is set aside alone.

Every other owner note stays usable on Telegram, the cockpit and the UI, new notes are saved, and each owner
frame gives the number left out. Fictional text, disposable notebooks and a loopback transport double. A notebook
is rewritten only inside the test's own temporary folder, with a valid chain. These tests show what a frame
offers. They do not show that Maez read, believed or used a note.
"""

import copy
import hashlib
import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from core.learning.gateway_ledger import digest
from core.memory.revision_ancestry import build
from tests import test_life_05_autonomous_wakes as wakes
from tests import test_life_05_wake_join as join
from tests import test_owner_notes_on_every_surface as every
from tests import test_revision_context_cold_recall as cold
from tests import test_sprint_isolation_planner as planner

notebook = wakes.notebook
FLAG, NOTE = cold.FLAG, every.NOTE
SURFACES = every.SURFACES
TELEGRAM, COCKPIT, UI = map(every._on, SURFACES)
VIEWS = [*((surface, "reply") for surface in SURFACES), ("telegram_surface", "planner")]
ODD = "The blue drawer is stuck."
MOVED_ON = "The copper kettle went to the sound crew for the winter concert."
OTHER, LATER_TIME = "c" * 64, "2031-01-01T00:00:00+00:00"
UNRESOLVED = [{"standing": "unresolved"}]


# --- stored rows ---

def _rows(oe, lane="owner"):
    return [row for row, _ in wakes._reopen(oe).read(lane)]


def _store(oe, rows, lane="owner"):
    """Write these rows with a valid chain. Returns the bytes left on disk."""
    head, lines = "0" * 64, []
    for seq, row in enumerate(rows):
        lines.append(oe.canonical(row | {"seq": seq, "previous": head}))
        head = hashlib.sha256(lines[-1]).hexdigest()
    path = oe.ROOT / (lane + ".jsonl")
    path.write_bytes(b"\n".join([*lines, b""]))
    wakes._reopen(oe)
    return path.read_bytes()


def _notes(oe, lane="owner"):
    return [row["payload"]["record"] for row in _rows(oe, lane) if row["kind"] == "record"]


def _row(rows, note):
    row, = [row for row in rows if row["payload"].get("record", {}).get("id") == note["id"]]
    return row


def _change(oe, note, change, lane="owner"):
    rows = _rows(oe, lane)
    change(_row(rows, note))
    return _store(oe, rows, lane)


def _unprovable(rows):
    """One more row in front. No note is changed, but no id can be recomputed any more."""
    return [{"kind": "nav", "payload": {"nav": {}, "surface": "UI", "wire_sha256": "e" * 64}}, *rows]


def _own_id(row):
    """What the writer computes for a new note: the request, the action and the place in the journal."""
    record = row["payload"]["record"]
    sources = [source["id"] for source in record["source_lineage"]]
    action = {"op": "retain", "sources": sources} if "candidate" in record else {"op": "observe", "source": sources[0]}
    if record["previous"]:
        action |= {"op": "revise", "target": record["previous"], "relation": record["revision_relation"]}
    if "relationship" in record:
        action["relationship"] = {key: record["relationship"][key] for key in ("when", "expect")}
    return digest({"frame": row["payload"]["wire_sha256"], "action": action | {"text": record["text"]},
                   "head": row["previous"]})


def _reword(row, words):
    """Other words in every place where the writer puts them."""
    record = row["payload"]["record"]
    record["text"] = words
    if "candidate" in record:
        record["candidate"].update(text=words, content_digest=digest({"candidate_id": record["id"], "text": words}))


def _relink(row, **changed):
    """Another link in every place, with the event digest its producer would give it."""
    record = row["payload"]["record"]
    event = {key: value for key, value in (record["revision"] | changed).items()
             if key not in ("revision_id", "target_resolved", "basis_resolved")}
    record["revision"] = build(**event, resolver=lambda ref: True).to_dict()


# --- what a frame offers ---

def _offer(oe, surface, stage="reply", said=wakes.LATER):
    lane, kind = ("ambient", "perception") if surface == "daemon_cycle" else ("owner", "interaction")
    scope = oe.Scope(wakes._reopen(oe), lane, surface, {kind: said}, stage=None if lane == "ambient" else stage)
    return scope.prepare([{"role": "user", "content": said}], 64)


def _body(offer):
    return json.loads(offer.packet.rsplit("\n", 1)[-1])


def _offers_exactly(oe, kept, *sealed, count=1):
    """Every owner frame holds exactly these notes, unchanged, gives the number, and shows nothing of the others."""
    for surface, stage in VIEWS:
        offer = _offer(oe, surface, stage)
        assert offer is not None, (surface, stage)
        packet = _body(offer)
        assert packet["notebooks_unavailable"] == [], (surface, stage)
        assert offer.records == {note["id"]: note for note in kept} and packet["records_total"] == len(kept)
        assert packet.get("records_unavailable") == (count or None)
        for note in sealed:
            assert note["text"] not in offer.packet and note["id"] not in offer.packet


def _writing_goes_on(oe, stored):
    """One new note from every surface, behind everything that was stored before."""
    new = [wakes._save(oe, f"A new remark from the {surface}.", kind="interaction", **every._on(surface))
           for surface in SURFACES]
    assert (oe.ROOT / "owner.jsonl").read_bytes().startswith(stored)
    return new


def _words(words):
    """Words that must not appear, without a second id to look for."""
    return {"id": OTHER, "text": words}


def _recalled(oe, note, surface="telegram_surface"):
    wakes._recall(oe, note["id"], **every._on(surface))
    ready, = wakes._packet(wakes._turn(oe, **every._on(surface))[0])["ready_record"]
    return ready


# --- made-up books ---

def _book(oe, kind="retain"):
    """A sound note, the one that gets damaged, and two sound notes behind it, from all three surfaces."""
    first = wakes._save(oe, "The piano tuner comes on Monday.", op="retain", kind="interaction", **TELEGRAM)
    if kind == "revise":
        odd = cold._revise(oe, first, ODD, route=TELEGRAM, relation="supersedes")
    elif kind in SPECIAL:
        odd = SPECIAL[kind](oe)
    else:
        odd = wakes._save(oe, ODD, op=kind, kind="interaction", **TELEGRAM)
    wakes._save(oe, "The garden gate squeaks.", kind="interaction", **UI)
    wakes._save(oe, NOTE, op="retain", kind="interaction", **COCKPIT)
    return odd, [note for note in _notes(oe) if note["id"] != odd["id"]]


def _explorer(oe):
    """The ordinary Telegram reply that may look up an earlier saved observation."""
    marker = oe.ROOT / "EXPLORATION_ENABLE.json"
    marker.write_text(json.dumps({"schema": oe.EXPLORATION_SCHEMA, "epoch": "e" * 64, "enabled": True}))
    marker.chmod(0o600)
    build_scope = oe.runtime_scope

    def focused(*args, **kwargs):
        scope = build_scope(*args, **kwargs)
        scope.bind_focused_history("telegram_surface", ())
        return scope

    return patch.object(oe, "runtime_scope", focused)


def _saved(note):
    return digest({"kind": "saved_observation", "record": note["id"]})


def _cite(oe, seen, words, target=None):
    """A view, or a correction, that rests on an earlier saved observation. Two ordinary calls: ask, then cite."""
    claim = {"op": "retain", "text": words, "sources": [_saved(seen)]}
    if target:
        claim |= {"op": "revise", "target": target["id"], "relation": "contradicts"}
    with _explorer(oe):
        if target:  # A recall that has no room keeps waiting while the earlier observation is looked up.
            sent, _ = wakes._turn(oe, action={"op": "recall", "target": target["id"]}, **TELEGRAM)
            wakes._reopen(oe)
            scope = oe.Scope(oe.Vault(oe.ROOT), **TELEGRAM, sources={})
            scope.exploration_epoch, scope.focused_history = "e" * 64, ()
            messages = [{"role": "user", "content": wakes.LATER}]
            offer = scope.prepare(messages, 64)
            offer.add_exploration(messages, 64, _body(offer), {"op": "explore", "target": _saved(seen)}, offer.records)
            offer.finish(oe.MARKER + json.dumps(claim), "stop", digest(offer.messages(messages)))
        else:
            wakes._turn(oe, action={"op": "explore", "target": _saved(seen)}, **TELEGRAM)
            _, offer = wakes._turn(oe, action=claim, **TELEGRAM)
    assert offer.confirmed_quiet
    note = cold._last(oe, "owner")
    assert note["text"] == words and note["source_lineage"][0]["prior_observation_id"] == seen["id"]
    return note


def _card(oe, second):
    """The optional rule card of a Telegram reply, for one measured cycle of this process."""
    kind, raw = join._sample(oe, second)
    scope = oe.RuntimeScope("owner", "telegram_surface", {kind: raw}, "reply")
    scope.relationships = True
    messages = [{"role": "user", "content": raw}]
    offer = scope.prepare(messages, 64)
    return messages, offer, _body(offer)["relationship_continuity"]["evaluation"]


def _rule(oe, second, previous=None):
    messages, offer, _ = _card(oe, second)
    action = {"op": "retain", "sources": list(offer.sources), "text": "I saw a confirmed terminal.", "relationship": {
        "when": [{"field": "measured_cycle", "op": "eq", "value": "previous"}],
        "expect": {"field": "terminal", "op": "eq", "value": "confirmed"}}}
    if previous:
        action |= {"op": "revise", "target": previous["id"], "relation": "narrows", "text": "I saw this one only."}
    offer.finish(oe.MARKER + json.dumps(action), "stop", digest(offer.messages(messages)))
    assert offer.confirmed_quiet
    return cold._last(oe, "owner")


def _status(state):
    from core.actions.runtime_observe import SCOPES

    seen = {"queried": True, "active_state": state, "sub_state": "running"}
    return json.dumps({"operation": "service_status", "target": "maez-replicate.service",
                       "observation_kind": "OBSERVED_TECHNICAL_METADATA", "scopes": dict.fromkeys(SCOPES, seen)})


def _service_reply(oe, state):
    """A Telegram reply beside one made-up service check. No service was asked."""
    from core.cognition.body_evidence import STATUS_EXECUTED, BodyEvent

    raw = _status(state)
    scope = oe.RuntimeScope("owner", "telegram_surface", {"body_action_result": raw}, "reply")
    scope.body_events = (BodyEvent("runtime_observe", STATUS_EXECUTED, observation=raw, authority_permitted=True,
                                   execution_started=True, execution_completed=True),)
    return _body(scope.prepare([{"role": "user", "content": raw}], 64))


def _service_plan(oe):
    """A view of the planner on one made-up service check that it can tie to its own call."""
    raw, kind = _status("active"), "action_result_0"
    scope = oe.Scope(oe.Vault(oe.ROOT), **TELEGRAM, sources={kind: raw}, stage="planner")
    scope.planner_delivery = (raw, {kind: ("runtime_observe", {"operation": "service_status",
        "target": "maez-replicate"}, raw, True, {"authority_decision": "permitted", "execution_started": True,
        "execution_completed": True, "result_status": "success", "execution_root_id": "f" * 32})})
    messages = [{"role": "user", "content": raw}]
    offer = scope.prepare(messages, 64)
    action = {"op": "retain", "text": "The maez-replicate service was up.", "sources": [oe.source_id(kind, raw)]}
    offer.finish(oe.MARKER + json.dumps(action), "stop", digest(offer.messages(messages)))
    assert offer.confirmed_quiet
    return cold._last(oe, "owner")


def _consulted(oe):
    """A view that cites an answer of the outside model. Nobody was asked, the answer is made up."""
    from core.dispatcher.frontier_investigation import SOURCE, Outcome

    messages = [{"role": "user", "content": wakes.LATER}]
    offer = _offer(oe, "telegram_surface")
    outcome = Outcome("spent", "returned_for_local_review", "TEST_ONLY", "It may be intermittent.",
                      (("frontier_source", SOURCE.value),))
    offer.add_frontier(messages, 64, [outcome])
    claim = {"op": "retain", "text": "It may come and go.", "sources": [outcome.evidence_id]}
    offer.finish(oe.MARKER + json.dumps(claim), "stop", digest(offer.messages(messages)))
    assert offer.confirmed_quiet
    return cold._last(oe, "owner")


# Views that rest on something else than an ordinary remark.
SPECIAL = {
    "service": _service_plan,
    "sample": lambda oe: cold._plan(oe, 1, {"op": "retain", "text": "The processor was idle."}),
    "earlier": lambda oe: _cite(oe, wakes._save(oe, "The drawer is stuck again.", kind="interaction", **TELEGRAM),
                                "The drawer needs wax."),
}


# --- one note, wrong in one place ---

def _envelope(**fields):
    return lambda row: row["payload"].update(fields)


def _put(**fields):
    return lambda row: row["payload"]["record"].update(fields)


def _nomination(**fields):
    return lambda row: row["payload"]["record"]["candidate"].update(fields)


def _ancestry(**fields):
    return lambda row: row["payload"]["record"]["candidate"]["ancestry"].update(fields)


def _link(**fields):
    return lambda row: row["payload"]["record"]["revision"].update(fields)


def _basis(**fields):
    return lambda row: row["payload"]["record"]["source_lineage"][0].update(fields)


def _outside_source_called_native(row):
    kind = "cycle_public_context"
    content = row["payload"]["record"]["source_lineage"][0]["source_sha256"]
    _basis(kind=kind, attribution="native_report_current", id=digest({"kind": kind, "content": content}))(row)


def _cites_a_list(row):
    """In every place, so that only the type of the value is wrong."""
    ref = digest({"kind": "saved_observation", "record": [OTHER]})
    _basis(prior_observation_id=[OTHER], id=ref)(row)
    _ancestry(evidence_delivered_ids=[ref])(row)


def _other_words_and_the_old_digest(row):
    record = row["payload"]["record"]
    record["text"] = record["candidate"]["text"] = "The blue drawer is open."


# One line per reason: the kind of note, and what is wrong with it.
CASES = {
    "journal_calls_it_a_request": ("observe", lambda row: row.update(kind="nav")),
    "row_is_empty": ("observe", lambda row: row["payload"].clear()),
    "moved_to_the_wakes": ("observe", _envelope(surface="daemon_cycle")),
    "request_is_no_hash": ("observe", _envelope(wire_sha256="?")),
    "id_is_no_id": ("observe", _put(id="b" * 63)),
    "half_a_character": ("observe", _put(text="\ud800")),
    "names_the_wakes_lane": ("observe", _put(origin_lane="ambient")),
    "time_without_a_zone": ("observe", _put(acquired_at="2026-12-01T10:00:00")),
    "said_to_be_current": ("observe", _put(still_current="confirmed")),
    "called_verified": ("observe", _put(standing="verified")),
    "written_by_the_owner": ("observe", _put(authorship="owner")),
    "called_an_observation": ("retain", _put(kind="observation")),
    "outside_source_called_native": ("observe", _outside_source_called_native),
    "excerpt_without_a_hash": ("observe", _basis(sha256=None)),
    "excerpt_without_a_place": ("observe", _basis(offset=None)),
    "cites_a_list": ("earlier", _cites_a_list),
    "service_tag_on_an_ordinary_source": ("observe", _basis(native_service_observation={
        "target": "maez.service", "execution_root_id": "f" * 32})),
    "service_tag_without_a_target": ("service", _basis(native_service_observation={
        "target": None, "execution_root_id": "f" * 32})),
    "service_tag_without_a_root": ("service", _basis(native_service_observation={
        "target": "maez-replicate.service", "execution_root_id": "?"})),
    "sample_tag_on_an_ordinary_source": ("observe", _basis(native_linux_sample={
        "target": "cpu", "execution_root_id": "f" * 32})),
    "sample_tag_without_a_target": ("sample", lambda row: row["payload"]["record"]["source_lineage"][0][
        "native_linux_sample"].update(target=None)),
    "nomination_has_another_id": ("retain", _nomination(candidate_id=OTHER)),
    "nomination_has_other_words": ("retain", _nomination(text="The blue drawer is open.")),
    "other_words_and_the_old_digest": ("retain", _other_words_and_the_old_digest),
    "another_time": ("retain", _put(acquired_at=LATER_TIME)),
    "nomination_verified": ("retain", _nomination(epistemic_state="verified")),
    "nomination_adopted": ("retain", _nomination(identity_state="adopted")),
    "moved_to_the_cockpit": ("retain", _envelope(surface="cockpit")),
    "another_request": ("retain", _envelope(wire_sha256="a" * 64)),
    "nomination_rests_on_another_source": ("retain", _ancestry(evidence_delivered_ids=[OTHER])),
    "nomination_names_a_target": ("retain", _nomination(derived_from=OTHER)),
    "has_a_relation": ("observe", _put(revision_relation="contradicts")),
    "carries_a_link": ("retain", _put(revision={})),
    "names_a_list_as_target": ("revise", _put(previous=[OTHER])),
    "link_names_another_target": ("revise", _link(target_artifact_id=OTHER)),
}


@pytest.mark.parametrize("links", ["0", "1"])
@pytest.mark.parametrize("case", CASES)
def test_one_note_is_set_aside_and_every_other_note_stays_usable(notebook, monkeypatch, case, links):
    oe = notebook
    monkeypatch.setenv(FLAG, links)
    kind, change = CASES[case]
    odd, others = _book(oe, kind)
    stored = _change(oe, odd, change)
    _offers_exactly(oe, others, odd)
    for surface in SURFACES:
        # Its neighbours still come by themselves, and it cannot be asked for.
        found = every._asked(oe, surface)
        assert found["ready_record"] == [oe.projection(others[-1])] and found["records_unavailable"] == 1
        wakes._turn(oe, action={"op": "recall", "target": odd["id"]}, **every._on(surface))
        assert wakes._reopen(oe).control("owner")["result"] == "held"
    assert _recalled(oe, others[1]) == oe.projection(others[1])
    _offers_exactly(oe, others + _writing_goes_on(oe, stored), odd)


def test_a_note_with_a_damaged_tag_does_not_stand_in_the_way(notebook, monkeypatch):
    """Recall by address, after a service check or a processor sample, reads the tags of every note."""
    oe = notebook
    monkeypatch.delenv(FLAG, raising=False)
    quiet = wakes._save(oe, "The maez-replicate service was quiet.", op="retain", kind="body_action_result",
                        source=_status("inactive"), **TELEGRAM)
    _change(oe, _service_plan(oe), _basis(native_service_observation={}))
    assert _service_reply(oe, "failed")["ready_record"] == [oe.projection(quiet)]
    idle = cold._plan(oe, 1, {"op": "retain", "text": "The processor was idle."})
    busy = cold._plan(oe, 2, {"op": "retain", "text": "The processor was busy."})
    _change(oe, busy, lambda row: row["payload"]["record"]["source_lineage"][0]["native_linux_sample"].update(status=5))
    assert cold._plan(oe, 3)[0]["ready_record"] == [oe.projection(idle)]


def test_a_wake_sees_and_learns_nothing(notebook, monkeypatch):
    oe = notebook
    wakes._save(oe, "The kiln was warm this morning.", op="retain")
    odd, _ = _book(oe)
    whole = _rows(oe)
    for links in "01":
        monkeypatch.setenv(FLAG, links)
        before = _offer(oe, "daemon_cycle").packet
        for case, change in [(case, change) for case, (kind, change) in CASES.items() if kind in ("observe", "retain")]:
            _store(oe, copy.deepcopy(whole))
            _change(oe, odd, change)
            assert _offer(oe, "daemon_cycle").packet == before, case
        assert ODD not in before and "records_unavailable" not in before
        _store(oe, whole)


def test_the_number_counts_owner_and_wake_notes_once_each(notebook, monkeypatch):
    oe = notebook
    kiln = wakes._save(oe, "The kiln was warm this morning.", op="retain")
    glaze = wakes._save(oe, "The glaze tray is empty.")
    odd, others = _book(oe)
    for links in "01":
        monkeypatch.setenv(FLAG, links)
        _offers_exactly(oe, [glaze, kiln, *others, odd], count=0)
        _change(oe, kiln, _put(standing="applied"), "ambient")
        _change(oe, odd, _put(standing="applied"))
        _offers_exactly(oe, [glaze, *others], kiln, odd, count=2)
        assert _body(_offer(oe, "daemon_cycle"))["records_unavailable"] == 1
        for note, lane in ((kiln, "ambient"), (odd, "owner")):
            _change(oe, note, _put(standing="unadjudicated"), lane)


# --- a statement whose correction is set aside ---

@pytest.mark.parametrize("links", ["0", "1"])
def test_a_corrected_statement_stays_recallable_but_no_longer_comes_by_itself(notebook, monkeypatch, links):
    oe = notebook
    monkeypatch.setenv(FLAG, links)
    first = wakes._save(oe, NOTE, op="retain", kind="interaction", **TELEGRAM)
    later = cold._revise(oe, first, MOVED_ON, route=COCKPIT, relation="supersedes")
    assert every._asked(oe, "UI")["ready_record"] == [oe.projection(later)]
    _change(oe, later, _put(standing="verified"))
    _offers_exactly(oe, [first], later)
    for surface in SURFACES:
        packet = every._asked(oe, surface)
        assert packet["ready_record"] == [] and "contextual_recall" not in packet
        assert packet["record_index"] == [oe.catalog(first)]
        ready = _recalled(oe, first, surface)
        # With the links off there is no field for this, and the number is the only sign.
        assert ready.pop("later_revisions", None) == (UNRESOLVED if links == "1" else None)
        assert ready == oe.projection(first)
    # It can be corrected again. From then on that correction is what is found and named.
    again = cold._revise(oe, first, "The copper kettle came back before the winter concert.", route=UI,
                         relation="supersedes")
    for surface in SURFACES:
        assert every._asked(oe, surface)["ready_record"] == [oe.projection(again)]
    links_shown = _recalled(oe, first).get("later_revisions", [])
    assert [link["id"] for link in links_shown] == ([again["id"]] if links == "1" else [])


@pytest.mark.parametrize("links", ["0", "1"])
def test_a_damaged_correction_of_a_wakes_note_is_marked_only_for_the_owner(notebook, monkeypatch, links):
    oe = notebook
    monkeypatch.setenv(FLAG, links)
    first = wakes._save(oe, "I thought the loom had stopped.", op="retain")
    before = _offer(oe, "daemon_cycle").packet
    later = cold._revise(oe, first, "It was only a pause.", route=COCKPIT)
    _change(oe, later, _link(target_content_hash="a" * 64))
    _offers_exactly(oe, [first], later)
    assert _offer(oe, "daemon_cycle").packet == before
    ready = _recalled(oe, first)
    assert ready.pop("later_revisions", None) == (UNRESOLVED if links == "1" else None)
    assert ready == oe.projection(first)
    wakes._recall(oe, first["id"])
    assert wakes._packet(wakes._turn(oe)[0])["ready_record"] == [oe.projection(first)]


def test_the_telegram_planner_does_not_bring_a_corrected_statement_back(notebook, monkeypatch):
    """The real planner loop, serializer and settlement. Only the socket is a double."""
    oe = notebook
    monkeypatch.setenv("MAEZ_LLM_BACKEND", "llamacpp")
    monkeypatch.setenv("MAEZ_PROVENANCE_CLASS", "test")
    monkeypatch.delenv(FLAG, raising=False)
    first = wakes._save(oe, planner.FIRST, op="retain", kind="interaction", **TELEGRAM)
    later = cold._revise(oe, first, planner.REVISED, route=TELEGRAM, relation="supersedes")
    wakes._bury(oe)
    assert planner._planner(oe, bound=True)[0]["ready_record"] == [oe.projection(later)]
    _change(oe, later, _put(standing="verified"))
    packet, _ = planner._planner(oe, bound=True)
    assert packet["ready_record"] == [] and packet["records_unavailable"] == 1


def test_a_linux_sample_does_not_bring_a_corrected_statement_back(notebook, monkeypatch):
    oe = notebook
    for links in "01":
        monkeypatch.setenv(FLAG, links)
        first = cold._plan(oe, 1, {"op": "retain", "text": "The processor was idle."})
        assert cold._plan(oe, 2)[0]["ready_record"] == [oe.projection(first)]
        later = cold._plan(oe, 3, {"op": "revise", "target": first["id"], "relation": "supersedes",
                                   "text": "It was not idle."}, words="The fan was loud all afternoon.")
        _change(oe, later, _put(standing="verified"))
        packet, frame = cold._plan(oe, 4)
        assert packet["ready_record"] == [] and "contextual_recall" not in packet
        assert packet["records_unavailable"] == 1 and later["text"] not in frame
        (oe.ROOT / "owner.jsonl").unlink()  # This test's own temporary notebook.


def test_a_service_check_does_not_bring_a_corrected_statement_back(notebook, monkeypatch):
    oe = notebook
    monkeypatch.delenv(FLAG, raising=False)
    first = wakes._save(oe, "The maez-replicate service was quiet.", op="retain", kind="body_action_result",
                        source=_status("inactive"), **TELEGRAM)
    packet = _service_reply(oe, "active")
    assert packet["contextual_recall"]["selection"] == "service_reference_candidate"
    assert packet["ready_record"] == [oe.projection(first)]
    later = cold._revise(oe, first, "The drawer was quiet, not the service.", route=TELEGRAM, relation="supersedes")
    _change(oe, later, _put(standing="verified"))
    packet = _service_reply(oe, "failed")
    assert packet["ready_record"] == [] and packet["records_unavailable"] == 1


def test_a_corrected_rule_is_not_applied_again(notebook, monkeypatch):
    oe = notebook
    monkeypatch.delenv(FLAG, raising=False)
    first = _rule(oe, 1)
    later = _rule(oe, 2, first)
    assert _card(oe, 3)[2]["record"]["id"] == later["id"]
    _change(oe, later, _put(standing="verified"))
    evaluation = _card(oe, 4)[2]
    assert evaluation["status"] == "unknown" and "record" not in evaluation
    # Without any correction the first rule is the one that answers.
    _store(oe, [row for row in _rows(oe) if row["payload"].get("record", {}).get("id") != later["id"]])
    assert _card(oe, 5)[2]["record"]["id"] == first["id"]


@pytest.mark.parametrize("damage", ["copied", "damaged", "corrected", "filed_from_the_wakes",
                                    "filed_from_a_wakes_note_set_aside", "the_wakes_book_is_closed"])
def test_the_planners_receipt_rests_only_on_rules_that_the_card_would_use(notebook, monkeypatch, damage):
    """The second reader of saved rules. Its two switches are off by default."""
    from core.actions import execution_identity

    oe = notebook
    monkeypatch.setattr(oe, "_NATIVE_RELATIONSHIP_INSPECTION_BUILD_ADMITTED", True)
    monkeypatch.setattr(execution_identity, "provenance_class", lambda: "ordinary_life")
    monkeypatch.setenv("MAEZ_EXPERIENCE_RELATIONSHIPS", "1")
    monkeypatch.setenv("MAEZ_NATIVE_RELATIONSHIP_INSPECTION", "1")

    def compared(second):
        status, rule, head = oe.inspect_native_relationship(*join._sample(oe, second))
        assert head == wakes._reopen(oe).read("owner")[-1][1]
        return status, rule

    first = _rule(oe, 1)
    _change(oe, wakes._save(oe, ODD, kind="interaction", **TELEGRAM), _put(standing="verified"))
    sound = "observed_agreement", first["id"]
    assert compared(2) == sound  # A damaged remark beside it changes nothing.
    if damage == "copied":
        twin = copy.deepcopy(_row(_rows(oe), first))
        twin["payload"]["record"]["relationship"]["expect"]["value"] = "unconfirmed"
        _store(oe, [*_rows(oe), twin])
    elif damage == "damaged":
        _change(oe, first, _put(standing="verified"))
    elif damage == "corrected":
        _change(oe, _rule(oe, 3, first), _put(standing="verified"))
    elif damage == "the_wakes_book_is_closed":
        wakes._save(oe, "I thought the loom had stopped.", op="retain")
        path = oe.ROOT / "ambient.jsonl"
        path.write_bytes(path.read_bytes()[:-1])
    else:
        seen = join._write_claim(oe, join._sample(oe, 3))
        row = _rows(oe, "ambient")[-1]
        for change in (_envelope(surface="cockpit"), _ancestry(evidence_surface="cockpit"), _put(origin_lane="owner")):
            change(row)
        _store(oe, [row])
        if damage == "filed_from_a_wakes_note_set_aside":
            # With the links on, a frame sets this wake's note aside, and the filed rule is the only one left.
            monkeypatch.setenv(FLAG, "1")
            _change(oe, seen, _nomination(text=None), "ambient")
            sound = "observed_agreement", seen["id"]
    # Otherwise unknown. "No rule applies" would be a guess.
    expected = (None, None) if damage in ("damaged", "corrected", "filed_from_the_wakes") else sound
    assert compared(4) == expected
    assert _card(oe, 5)[2].get("record", {}).get("id") == expected[1]


# --- requests ---

@pytest.mark.parametrize("links", ["0", "1"])
@pytest.mark.parametrize("surface", SURFACES)
def test_a_request_for_a_set_aside_note_is_answered_and_used_up(notebook, monkeypatch, surface, links):
    oe, reader = notebook, every._on(surface)
    monkeypatch.setenv(FLAG, links)
    odd, others = _book(oe)
    wakes._recall(oe, odd["id"], **reader)
    stored = _change(oe, odd, _put(standing="verified"))
    raw = "The blue drawer is open."
    sent, _ = wakes._turn(oe, raw, sources={"interaction": raw}, **reader, action={
        "op": "revise", "target": odd["id"], "relation": "other", "text": "I doubt that remark.",
        "sources": [oe.source_id("interaction", raw)]})
    packet = wakes._packet(sent)
    assert packet["ready_record"] == [] and packet["requested_record_unavailable"] is True
    assert packet["records_unavailable"] == 1 and ODD not in sent[-1]["content"]
    assert wakes._reopen(oe).control("owner")["result"] == "held"  # Nor can it be corrected unseen.
    packet = wakes._packet(wakes._turn(oe, **reader)[0])
    assert packet["requested_record_unavailable"] is False
    _offers_exactly(oe, others + _writing_goes_on(oe, stored), odd)


@pytest.mark.parametrize("links", ["0", "1"])
@pytest.mark.parametrize("surface", SURFACES)
def test_a_request_for_the_note_that_a_wrong_link_names_is_delivered(notebook, monkeypatch, surface, links):
    oe, reader = notebook, every._on(surface)
    monkeypatch.setenv(FLAG, links)
    first = wakes._save(oe, NOTE, op="retain", kind="interaction", **TELEGRAM)
    later = cold._revise(oe, first, MOVED_ON, route=TELEGRAM, relation="supersedes")
    wakes._recall(oe, first["id"], **reader)
    _change(oe, later, lambda row: _relink(row, target_content_hash="a" * 64))
    ready, = wakes._packet(wakes._turn(oe, **reader)[0])["ready_record"]
    assert ready.pop("later_revisions", None) == (UNRESOLVED if links == "1" else None)
    assert ready == oe.projection(first)
    assert wakes._packet(wakes._turn(oe, **reader)[0])["ready_record"] == []
    _offers_exactly(oe, [first], later)


def test_a_set_aside_note_still_ends_the_request_before_it(notebook):
    oe = notebook
    first = wakes._save(oe, NOTE, op="retain", kind="interaction", **TELEGRAM)
    # This reply received the note, then corrected it.
    later = cold._revise(oe, first, MOVED_ON, route=TELEGRAM)
    whole = _rows(oe)
    for change in (_put(standing="verified"), lambda row: row.update(kind="memo"), _envelope(surface="cockpit"),
                   lambda row: row["payload"].pop("surface"), _ancestry(evidence_surface="cockpit")):
        _store(oe, copy.deepcopy(whole))
        _change(oe, later, change)
        packet = _body(_offer(oe, "telegram_surface"))
        assert packet["ready_record"] == [] and packet["records_unavailable"] == 1
    # The limit: a row that names no surface any more cannot say which request it ended. That one comes back once.
    _store(oe, copy.deepcopy(whole))
    _change(oe, later, lambda row: row["payload"].clear())
    for shown in ([oe.projection(first)], []):
        packet = wakes._packet(wakes._turn(oe, **TELEGRAM)[0])
        assert packet["ready_record"] == shown and packet["records_unavailable"] == 1


# --- evidence ---

@pytest.mark.parametrize("links", ["0", "1"])
def test_a_set_aside_observation_is_never_offered_as_evidence(notebook, monkeypatch, links):
    oe = notebook
    monkeypatch.setenv(FLAG, links)
    odd = wakes._save(oe, ODD, kind="interaction", **TELEGRAM)
    sound = wakes._save(oe, "The garden gate squeaks.", kind="interaction", **TELEGRAM)
    _change(oe, odd, _put(standing="verified"))
    with _explorer(oe):
        sent, _ = wakes._turn(oe, action={"op": "explore", "target": _saved(odd)}, **TELEGRAM)
        assert [item["id"] for item in wakes._packet(sent)["earlier_exploration"]["index"]] == [_saved(sound)]
        assert ODD not in sent[-1]["content"] and wakes._packet(sent)["records_unavailable"] == 1
        assert wakes._reopen(oe).control("owner")["result"] == "held"
    note = _cite(oe, sound, "The gate needs oil.")
    _offers_exactly(oe, [sound, note], odd)


def test_a_lookup_in_progress_goes_on_beside_a_set_aside_note(notebook):
    """Its next step is bound to the last stored row, and that row can be the damaged one."""
    oe = notebook
    sound = wakes._save(oe, "The garden gate squeaks.", kind="interaction", **TELEGRAM)
    _change(oe, wakes._save(oe, ODD, kind="interaction", **TELEGRAM), _put(standing="verified"))
    scope = oe.Scope(wakes._reopen(oe), **TELEGRAM, sources={})
    step = oe.ExplorationStep(scope.vault.read("owner")[-1][1], _saved(sound), None)
    scope.exploration_epoch, scope.focused_history = "e" * 64, ()
    scope.investigation = SimpleNamespace(check=lambda: None, step=step, requested=set())
    packet = _body(scope.prepare([{"role": "user", "content": wakes.LATER}], 64))
    assert packet["earlier_exploration"]["result"]["text"] == sound["text"] and packet["records_unavailable"] == 1


# --- several notes with one id ---

@pytest.mark.parametrize("links", ["0", "1"])
@pytest.mark.parametrize("words", [NOTE, MOVED_ON])
def test_a_copy_never_replaces_the_genuine_note(notebook, monkeypatch, words, links):
    oe = notebook
    monkeypatch.setenv(FLAG, links)
    odd, others = _book(oe)
    rows = _rows(oe)
    twin = copy.deepcopy(rows[-1])
    _reword(twin, words)
    assert _own_id(rows[-1]) == rows[-1]["payload"]["record"]["id"]
    vault = wakes._reopen(oe)
    vault.append("owner", "record", twin["payload"], vault.read("owner")[-1][1])
    stored = (oe.ROOT / "owner.jsonl").read_bytes()
    _offers_exactly(oe, [odd, *others])
    for surface in SURFACES:
        assert every._asked(oe, surface)["ready_record"] == [oe.projection(others[-1])]
    _offers_exactly(oe, [odd, *others, *_writing_goes_on(oe, stored)])


@pytest.mark.parametrize("links", ["0", "1"])
def test_the_same_note_stored_twice_appears_once(notebook, monkeypatch, links):
    oe = notebook
    monkeypatch.setenv(FLAG, links)
    odd, others = _book(oe)
    rows = _rows(oe)
    stored = _store(oe, _unprovable([*rows, copy.deepcopy(rows[-1])]))
    assert all(_own_id(row) != row["payload"]["record"]["id"] for row in _rows(oe) if row["kind"] == "record")
    _offers_exactly(oe, [odd, *others])
    _offers_exactly(oe, [odd, *others, *_writing_goes_on(oe, stored)])


@pytest.mark.parametrize("links", ["0", "1"])
def test_different_notes_under_one_id_all_go_when_none_can_be_proved(notebook, monkeypatch, links):
    """Neither the first in the journal nor the more frequent one is right because of that."""
    oe = notebook
    monkeypatch.setenv(FLAG, links)
    odd, others = _book(oe)
    whole = _rows(oe)
    twins = [copy.deepcopy(whole[-1]) for _ in range(2)]
    _reword(twins[1], MOVED_ON)
    stored = _store(oe, _unprovable([*whole, *twins]))
    _offers_exactly(oe, [odd, *others[:-1]], others[-1], _words(MOVED_ON), count=3)
    _offers_exactly(oe, [odd, *others[:-1], *_writing_goes_on(oe, stored)], others[-1], count=3)
    # An earlier note that carries the id of a later one. Its own change makes the later id unprovable too.
    _store(oe, whole)
    _change(oe, others[1], _put(id=others[-1]["id"]))
    _offers_exactly(oe, [odd, others[0]], others[1], others[-1], count=2)


@pytest.mark.parametrize("links", ["0", "1"])
def test_a_wakes_note_filed_as_an_owner_note_never_replaces_the_wakes_words(notebook, monkeypatch, links):
    oe = notebook
    monkeypatch.setenv(FLAG, links)
    kiln = wakes._save(oe, "The kiln was warm this morning.", op="retain")
    odd, others = _book(oe)
    genuine, = _rows(oe, "ambient")
    for relabelled in (False, True):
        twin = copy.deepcopy(genuine)
        if relabelled:  # In every place, so that this row alone looks sound.
            _reword(twin, "The kiln was cold this morning.")
            _envelope(surface="cockpit")(twin)
            _ancestry(evidence_surface="cockpit")(twin)
            _put(origin_lane="owner")(twin)
        whole = _rows(oe)
        _store(oe, [*whole, twin])
        _offers_exactly(oe, [kiln, odd, *others], _words("The kiln was cold this morning."))
        _store(oe, whole)


@pytest.mark.parametrize("links", ["0", "1"])
@pytest.mark.parametrize("which", cold.PARTITIONS)
def test_a_private_telegram_note_filed_in_the_common_book_stays_private(notebook, monkeypatch, which, links):
    oe = notebook
    monkeypatch.setenv(FLAG, links)
    lane, _, private, _ = cold._private_note(oe, which, disputed=False)
    odd, others = _book(oe)
    _store(oe, [*_rows(oe), _rows(oe, lane)[-1]])
    _offers_exactly(oe, [odd, *others], private)


def test_an_owner_note_is_not_pushed_out_by_a_copy_in_the_wakes_book(notebook, monkeypatch):
    oe = notebook
    monkeypatch.setenv(FLAG, "0")
    wakes._save(oe, "The kiln was warm this morning.", op="retain")
    odd, others = _book(oe)
    twin = copy.deepcopy(_rows(oe)[-1])
    twin["payload"]["surface"], twin["payload"]["record"]["origin_lane"] = "daemon_cycle", "ambient"
    _reword(twin, MOVED_ON)
    _store(oe, [*_rows(oe, "ambient"), twin], "ambient")
    offer = _offer(oe, "UI")
    assert offer.records[others[-1]["id"]] == others[-1] and "records_unavailable" not in _body(offer)


@pytest.mark.parametrize("links", ["0", "1"])
def test_a_note_with_a_rule_can_be_proved_too(notebook, monkeypatch, links):
    oe = notebook
    monkeypatch.setenv(FLAG, links)
    note = _rule(oe, 1)
    row = _rows(oe)[-1]
    assert _own_id(row) == note["id"]
    twin = copy.deepcopy(row)
    _reword(twin, "I saw no terminal at all.")
    _store(oe, [*_rows(oe), twin])
    _offers_exactly(oe, [note], _words("I saw no terminal at all."))


# --- two sound-looking notes that contradict each other ---

DISPUTES = {
    "words_of_the_corrected_note": lambda row: _relink(row, target_content_hash="a" * 64),
    "words_of_the_cited_note": _basis(sha256="a" * 64),
    "time_of_the_cited_note": _basis(prior_acquired_at=LATER_TIME),
}


@pytest.mark.parametrize("links", ["0", "1"])
@pytest.mark.parametrize("provable", ["both", "only_the_earlier", "neither"])
@pytest.mark.parametrize("dispute", DISPUTES)
def test_who_goes_when_two_sound_looking_notes_contradict_each_other(notebook, monkeypatch, dispute, provable, links):
    oe = notebook
    monkeypatch.setenv(FLAG, links)
    if dispute == "words_of_the_corrected_note":
        earlier = wakes._save(oe, NOTE, op="retain", kind="interaction", **TELEGRAM)
    else:
        earlier = wakes._save(oe, NOTE, kind="interaction", **TELEGRAM)
    between = wakes._save(oe, "The garden gate squeaks.", kind="interaction", **UI)
    later = (cold._revise(oe, earlier, MOVED_ON, route=TELEGRAM) if dispute == "words_of_the_corrected_note"
             else _cite(oe, earlier, "The kettle is lent out."))
    _offers_exactly(oe, [earlier, between, later], count=0)
    rows = _rows(oe)
    if provable == "neither":
        rows = _unprovable(rows)
    elif provable == "only_the_earlier":
        rows.insert(1, _unprovable([])[0])
    DISPUTES[dispute](_row(rows, later))
    stored = _store(oe, rows)
    fits = {note["id"]: _own_id(_row(_rows(oe), note)) == note["id"] for note in (earlier, later)}
    assert fits == {earlier["id"]: provable != "neither", later["id"]: provable == "both"}
    # The id of a note covers its words, never its time. Without proof neither side is believed.
    both = provable == "neither" or provable == "only_the_earlier" and dispute == "time_of_the_cited_note"
    kept = [between] if both else [earlier, between]
    _offers_exactly(oe, kept, later, *([earlier] if both else []), count=2 if both else 1)
    _offers_exactly(oe, kept + _writing_goes_on(oe, stored), later, count=2 if both else 1)


@pytest.mark.parametrize("links", ["0", "1"])
def test_all_parties_go_when_nobody_can_tell_in_whatever_order_they_stand(notebook, monkeypatch, links):
    """The price of not guessing: one changed time can take a sound note and every note that cites it."""
    oe = notebook
    monkeypatch.setenv(FLAG, links)
    seen = wakes._save(oe, ODD, kind="interaction", **TELEGRAM)
    views = [_cite(oe, seen, "The drawer needs wax."), _cite(oe, seen, "The drawer is old.")]
    sound = wakes._save(oe, "The garden gate squeaks.", kind="interaction", **UI)
    _change(oe, seen, _put(acquired_at="2026-12-01T10:00:00+00:00"))
    _offers_exactly(oe, [sound], seen, *views, count=3)


@pytest.mark.parametrize("links", ["0", "1"])
@pytest.mark.parametrize("words", ["I thought the loom had started.", "I thought the loom had stopped \ud800", None],
                         ids=["other_words", "half_a_character", "only_the_owners_is_wrong"])
def test_only_the_owner_note_goes_when_it_contradicts_a_wakes_note(notebook, monkeypatch, words, links):
    oe = notebook
    monkeypatch.setenv(FLAG, links)
    first = wakes._save(oe, "I thought the loom had stopped.", op="retain")
    later = cold._revise(oe, first, "It was only a pause.", route=TELEGRAM)
    if words:  # Neither id fits any more.
        _store(oe, _unprovable(_rows(oe)))
        _change(oe, first, lambda row: _reword(row, words), "ambient")
    else:  # Both ids fit.
        _change(oe, later, lambda row: _relink(row, target_content_hash="a" * 64))
    wake = _offer(oe, "daemon_cycle").packet
    kept = _rows(oe, "ambient")[0]["payload"]["record"]
    _offers_exactly(oe, [kept], later)
    assert "records_unavailable" not in wake and later["id"] not in wake


# One place with the links on is missing on purpose. Then the wake's note contradicts itself,
# and that closes the book as before.
@pytest.mark.parametrize("links, places", [("0", "one"), ("0", "every"), ("1", "every")])
def test_a_sound_owner_note_outlives_an_altered_wakes_note(notebook, monkeypatch, links, places):
    """The owner's book is untouched and its note can be proved. The id of the wake's note no longer fits."""
    oe = notebook
    monkeypatch.setenv(FLAG, links)
    first = wakes._save(oe, "I thought the loom had stopped.", op="retain")
    later = cold._revise(oe, first, "It was only a pause.", route=TELEGRAM)
    words = "I thought the loom had started."
    _change(oe, first, _put(text=words) if places == "one" else lambda row: _reword(row, words), "ambient")
    altered, = _notes(oe, "ambient")
    _offers_exactly(oe, [altered, later], count=0)
    for surface in SURFACES:
        ready = _recalled(oe, later, surface)
        assert ready.pop("previous_attributions", None) == (["unresolved"] if links == "1" else None)
        assert ready == oe.projection(later)
        ready = _recalled(oe, altered, surface)
        assert ready.pop("later_revisions", None) == (UNRESOLVED if links == "1" else None)
        assert ready == oe.projection(altered)


@pytest.mark.parametrize("links", ["0", "1"])
@pytest.mark.parametrize("partner", ["gone", "set_aside"])
def test_a_sound_note_outlives_the_note_it_names(notebook, monkeypatch, partner, links):
    oe = notebook
    monkeypatch.setenv(FLAG, links)
    first = wakes._save(oe, "The piano tuner comes on Monday.", op="retain", kind="interaction", **TELEGRAM)
    later = cold._revise(oe, first, NOTE, route=TELEGRAM)
    seen = wakes._save(oe, ODD, kind="interaction", **TELEGRAM)
    view = _cite(oe, seen, "The drawer needs wax.")
    if partner == "gone":
        ids = {first["id"], seen["id"]}
        _store(oe, [row for row in _rows(oe) if row["payload"].get("record", {}).get("id") not in ids])
    else:
        for note in (first, seen):
            _change(oe, note, _put(standing="verified"))
    _offers_exactly(oe, [later, view], count=0 if partner == "gone" else 2)
    for surface in SURFACES:
        ready, = every._asked(oe, surface)["ready_record"]
        assert ready.pop("previous_attributions", None) == (["unresolved"] if links == "1" else None)
        assert ready == oe.projection(later)
        assert _recalled(oe, view, surface) == oe.projection(view)


@pytest.mark.parametrize("links", ["0", "1"])
def test_a_correction_whose_cited_note_is_set_aside_is_named_as_unresolved(notebook, monkeypatch, links):
    oe = notebook
    monkeypatch.setenv(FLAG, links)
    first = wakes._save(oe, "The piano tuner comes on Monday.", op="retain", kind="interaction", **TELEGRAM)
    seen = wakes._save(oe, ODD, kind="interaction", **TELEGRAM)
    later = _cite(oe, seen, "It is the drawer, not the piano.", first)
    link, = _recalled(oe, first).get("later_revisions", [{"id": later["id"]}])
    assert link["id"] == later["id"]
    _change(oe, seen, _put(standing="verified"))
    for surface in SURFACES:
        ready = _recalled(oe, first, surface)
        assert ready.pop("later_revisions", None) == (UNRESOLVED if links == "1" else None)
        assert ready == oe.projection(first)
    _offers_exactly(oe, [first, later])


# --- controls and limits ---

@pytest.mark.parametrize("links", ["0", "1"])
def test_sound_notes_of_every_kind_are_all_kept(notebook, monkeypatch, links):
    oe = notebook
    monkeypatch.setenv(FLAG, links)
    seen = wakes._save(oe, ODD, kind="interaction", **TELEGRAM)
    first = wakes._save(oe, NOTE, op="retain", kind="interaction", **COCKPIT)
    middle = _cite(oe, seen, "It is the drawer, not the kettle.", first)
    cold._revise(oe, middle, MOVED_ON, route=UI, relation="supersedes")
    _cite(oe, seen, "The drawer needs wax.")
    kiln = wakes._save(oe, "The kiln was warm this morning.", op="retain")
    cold._revise(oe, kiln, "The kiln had been cold.", route=UI)
    for kind in ("cycle_public_context", "web_search_result_0", "capability_contracts", "body_action_result"):
        wakes._save(oe, f"A note on {kind}.", kind=kind, **TELEGRAM)
        wakes._save(oe, f"A view on {kind}.", kind=kind, op="retain", **UI)
    _rule(oe, 2, _rule(oe, 1))
    cold._plan(oe, 1, {"op": "retain", "text": "The processor was idle."})
    _service_plan(oe)
    _consulted(oe)
    # A later part of a long text that is not in the frame itself, beside the remark of this turn.
    both = {"body_time": "It is late. " * 90, "interaction": wakes.LATER}
    wakes._turn(oe, sources=both, action={"op": "fetch", "kind": "body_time", "offset": 800}, **TELEGRAM)
    _, offer = wakes._turn(oe, sources=both, **TELEGRAM, action={
        "op": "retain", "text": "It was late.", "sources": [oe.source_id(*item) for item in both.items()]})
    assert offer.confirmed_quiet and [source["offset"] for source in _notes(oe)[-1]["source_lineage"]] == [800, 0]
    rows, notes = [row for row in _rows(oe) if row["kind"] == "record"], _notes(oe)
    assert {source["kind"] for note in notes for source in note["source_lineage"]} >= {
        "interaction", "prior_saved_observation", "frontier_answer", "cycle_public_context", "web_search_result_0",
        "capability_contracts", "body_action_result", oe.OWN_OPERATION_KIND, "action_result_0"}
    assert {tag for note in notes for source in note["source_lineage"] for tag in source if tag[:7] == "native_"} == {
        "native_service_observation", "native_linux_sample"}
    assert [_own_id(row) for row in rows] == [note["id"] for note in notes]
    wake_notes = _notes(oe, "ambient")
    _offers_exactly(oe, wake_notes + notes, count=0)
    # An id that no longer fits is no reason by itself. Nobody contradicts these notes.
    _store(oe, _unprovable(_rows(oe)))
    _offers_exactly(oe, wake_notes + notes, count=0)


def _no_row(**fields):
    """The chain is right, but the last line is no journal row."""
    return lambda oe, data: _store(oe, [*_rows(oe)[:-1], _rows(oe)[-1] | fields])


STORAGE = {
    "broken_chain": lambda oe, data: data.replace(b"piano", b"grand", 1),
    "torn_last_line": lambda oe, data: data[:-20],
    "another_format": lambda oe, data: data.replace(b'"kind":"record"', b'"kind": "record"', 1),
    "label_is_no_text": _no_row(kind=7),
    "content_is_no_object": _no_row(payload=None),
    "over_the_size_limit": lambda oe, data: data,
}


@pytest.mark.parametrize("damage", STORAGE)
def test_damaged_storage_cannot_be_split_into_notes_and_still_closes_the_whole_book(notebook, monkeypatch, damage):
    oe = notebook
    _book(oe)
    path = oe.ROOT / "owner.jsonl"
    path.write_bytes(STORAGE[damage](oe, path.read_bytes()))
    stored = path.read_bytes()
    if damage == "over_the_size_limit":
        monkeypatch.setattr(oe, "LIMIT", len(stored) - 1)
    for surface in SURFACES:
        raw = "A new remark about the green shelf."
        sent, offer = wakes._turn(oe, raw, sources={"interaction": raw}, **every._on(surface), action={
            "op": "observe", "source": oe.source_id("interaction", raw), "text": raw})
        assert wakes._packet(sent)["notebooks_unavailable"] == ["owner"] and not offer.records
        assert oe.Vault(oe.ROOT).control("owner")["result"] == "held" and path.read_bytes() == stored


@pytest.mark.parametrize("change", [_envelope(surface="telephone"), _envelope(wire_sha256="?"),
                                    lambda row: row["payload"].pop("nav"), lambda row: row.update(kind="memo")])
def test_a_damaged_request_is_no_note_and_still_closes_the_book(notebook, change):
    """Not part of this repair. A request holds no note, so there is nothing to set aside and count."""
    oe = notebook
    _, others = _book(oe)
    wakes._recall(oe, others[0]["id"], **TELEGRAM)
    rows = _rows(oe)
    assert rows[-1]["kind"] == "nav"
    change(rows[-1])
    _store(oe, rows)
    for surface in SURFACES:
        assert _body(_offer(oe, surface))["notebooks_unavailable"] == ["owner"]
