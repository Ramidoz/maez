"""TEST_ONLY integration of ordinary recall, revision ancestry and the waking frame."""

import hashlib
import json

import pytest

from tests import test_life_05_autonomous_wakes as wakes
from tests import test_one_unreadable_owner_note as one_note

notebook = wakes.notebook
FLAG = "MAEZ_EXPERIENCE_REVISION_LINKS"
OWNER = {"lane": "owner", "surface": "telegram_surface"}
AMBIENT = {"lane": "ambient", "surface": "daemon_cycle"}


def _dispute(oe, route, *, outside=False):
    original = wakes._save(oe, "I thought the loom had stopped.", op="retain")
    wakes._recall(oe, original["id"], **route)
    kind = "cycle_public_context" if outside else "interaction" if route == OWNER else "perception"
    update = "The shuttle was still moving."
    sent, offer = wakes._turn(
        oe, update, sources={kind: update}, **route,
        action={"op": "revise", "target": original["id"], "relation": "contradicts",
                "text": "I could have mistaken a pause for a stop.",
                "sources": [oe.source_id(kind, update)]},
    )
    assert wakes._packet(sent)["ready_record"] == [oe.projection(original)]
    assert offer.confirmed_quiet
    child = wakes._reopen(oe).read(route["lane"])[-1][0]["payload"]["record"]
    assert child["revision"]["target_content_hash"] == hashlib.sha256(original["text"].encode()).hexdigest()
    assert child["candidate"]["identity_state"] == "unadopted"
    return original, child


@pytest.mark.parametrize("route", [OWNER, AMBIENT])
def test_off_page_disagreement_survives_explicit_recall(notebook, monkeypatch, route):
    oe = notebook
    monkeypatch.setenv(FLAG, "1")
    original, child = _dispute(oe, route)
    wakes._bury(oe)
    wakes._recall(oe, original["id"], **route)
    before = wakes._reopen(oe).read(route["lane"])
    sent, offer = wakes._turn(oe, **route)
    packet = wakes._packet(sent)
    assert child["id"] not in {item["id"] for item in packet["record_index"]}
    assert child["text"] not in offer.packet
    assert set(offer.selected) == {original["id"]}
    ready, = packet["ready_record"]
    links = ready.pop("later_revisions", [])
    assert ready == oe.projection(original)
    assert [(ref["id"], ref["relation_to_target"]) for ref in links] == [(child["id"], "contradicts")]
    assert links[0]["origin_lane"] == route["lane"]
    assert links[0]["standing"] == "unadjudicated"
    assert links[0]["authorship"] == "Maez"
    assert wakes._reopen(oe).read(route["lane"])[:len(before)] == before


def test_owner_revision_is_private_even_when_its_target_is_ambient(notebook, monkeypatch):
    oe = notebook
    monkeypatch.setenv(FLAG, "1")
    original, child = _dispute(oe, OWNER)
    wakes._recall(oe, original["id"], **AMBIENT)
    sent, offer = wakes._turn(oe, **AMBIENT)
    assert child["id"] not in offer.packet and child["text"] not in offer.packet
    assert wakes._packet(sent)["ready_record"] == [oe.projection(original)]
    cockpit = dict(OWNER, surface="cockpit")  # The owner's other surface is told, as Telegram is.
    wakes._recall(oe, original["id"], **cockpit)
    ready, = wakes._packet(wakes._turn(oe, **cockpit)[0])["ready_record"]
    assert [link["id"] for link in ready.pop("later_revisions")] == [child["id"]]
    assert ready == oe.projection(original)


@pytest.mark.parametrize("changed", ["surface", "moved_away", "frame", "duplicate", "target_frame"])
def test_disputed_link_must_have_one_matching_source_envelope(notebook, monkeypatch, changed):
    oe = notebook
    monkeypatch.setenv(FLAG, "0")
    original, child = _dispute(oe, OWNER)
    route = dict(OWNER)
    path = oe.ROOT / ("ambient.jsonl" if changed == "target_frame" else "owner.jsonl")
    lines = path.read_bytes().splitlines()
    row = json.loads(lines[-1])
    if changed == "surface":
        # The independent candidate still says Telegram. Move only the envelope.
        route["surface"] = row["payload"]["surface"] = "cockpit"
    elif changed == "moved_away":
        # The original surface must not present a disputed record as unchallenged.
        row["payload"]["surface"] = "cockpit"
    elif changed in ("frame", "target_frame"):
        row["payload"]["wire_sha256"] = "a" * 64
    else:
        # A second copy would normally replace the first in the keyed view.
        vault = wakes._reopen(oe)
        vault.append("owner", "record", row["payload"], vault.read("owner")[-1][1])
    if changed != "duplicate":
        path.write_bytes(b"\n".join([*lines[:-1], oe.canonical(row), b""]))
    others = [wakes._save(oe, f"The bobbin number was {n}.", kind="interaction", **route) for n in range(oe.PAGE)]
    wakes._recall(oe, original["id"], **route)
    vault = wakes._reopen(oe)
    scope = oe.Scope(vault, **route, sources={})
    messages = [{"role": "user", "content": wakes.LATER}]
    offer = scope.prepare(messages, 64)
    assert offer.selected == {original["id"]: original} and child["id"] not in offer.packet
    monkeypatch.setenv(FLAG, "1")
    disputed = scope.prepare(messages, 64)
    if changed == "target_frame":  # A wake's note that contradicts itself still closes the book.
        assert disputed is None and vault.control("owner")["result"] == "navigation_requested"
        return
    # Only the row without a matching envelope is set aside. The request is answered and says so.
    ready, = json.loads(disputed.packet.splitlines()[-1])["ready_record"]
    links = ready.pop("later_revisions")
    assert ready == oe.projection(original)
    if changed == "duplicate":
        assert [link["id"] for link in links] == [child["id"]]
        kept, gone = [original, child, *others], []
    else:
        assert links == one_note.UNRESOLVED
        kept, gone = [original, *others], [child]
    one_note._offers_exactly(oe, kept, *gone)
    one_note._offers_exactly(oe, kept + one_note._writing_goes_on(oe, path.read_bytes()), *gone)


@pytest.mark.parametrize("exposure", ["preview", "explicit", "ancestor", "unseen"])
@pytest.mark.parametrize("case", ["local", "outside", "copied"])
def test_relabelled_external_revision_never_clears_wake_provenance(
    notebook, monkeypatch, exposure, case,
):
    from tests.test_life_05_wake_join import _revise, _wake

    oe = notebook
    monkeypatch.setenv(FLAG, "0")
    original, child = _dispute(oe, AMBIENT, outside=case != "local")
    path = oe.ROOT / "ambient.jsonl"
    if case == "copied":
        lines = path.read_bytes().splitlines()
        row = json.loads(lines[-1])
        row["payload"]["record"]["source_lineage"] = original["source_lineage"]
        path.write_bytes(b"\n".join([*lines[:-1], oe.canonical(row), b""]))
    chosen = _revise(oe, child, 7) if exposure == "ancestor" else child
    if exposure != "preview":
        wakes._bury(oe)
        if exposure != "unseen":
            wakes._recall(oe, chosen["id"])
    wake = _wake(monkeypatch)
    try:
        sent, offer = wakes._turn(oe, wake_frame=wake)
        packet = wakes._packet(sent)
        assert wake.current_prompt == sent[-1]["content"] and offer.confirmed_quiet
        exposed = {r["id"] for r in packet["record_index"] + packet["ready_record"]}
        assert (chosen["id"] in exposed) is (exposure != "unseen")
        assert (child["id"] in exposed) is (exposure in ("preview", "explicit"))
        assert wake.tainted is (case != "local" and exposure != "unseen")
    finally:
        wake.release_wake()


@pytest.mark.parametrize("direct", [False, True])
def test_relabelled_revision_cannot_reappear_as_preview_or_single_record(notebook, monkeypatch, direct):
    oe = notebook
    original, child = _dispute(oe, OWNER)
    other = dict(OWNER, surface="cockpit")
    monkeypatch.setenv(FLAG, "0")
    if direct:
        wakes._recall(oe, child["id"], **other)
    before = one_note._change(oe, child, one_note._envelope(surface=other["surface"]))
    for links in ("0", "1"):
        monkeypatch.setenv(FLAG, links)
        one_note._offers_exactly(oe, [original], child)
        checked = oe.Scope(wakes._reopen(oe), **other, sources={}).prepare(
            [{"role": "user", "content": wakes.LATER}], 64)
        assert not checked.selected
        assert json.loads(checked.packet.splitlines()[-1])["requested_record_unavailable"] is direct
    assert (oe.ROOT / "owner.jsonl").read_bytes() == before
    one_note._offers_exactly(oe, [original, *one_note._writing_goes_on(oe, before)], child)


@pytest.mark.parametrize("kind", ["prior_saved_observation", "frontier_answer"])
@pytest.mark.parametrize("changed", [False, True])
def test_special_citation_keeps_its_own_identity_rule(notebook, monkeypatch, kind, changed):
    oe = notebook
    original = wakes._save(oe, "I thought the loom had stopped.", op="retain")
    seen = wakes._save(oe, "The shuttle moved again.", kind="interaction", **OWNER)
    wakes._recall(oe, original["id"], **OWNER)
    scope = oe.Scope(wakes._reopen(oe), **OWNER, sources={})
    messages = [{"role": "user", "content": wakes.LATER}]
    offer = scope.prepare(messages, 64)
    if kind == "prior_saved_observation":
        monkeypatch.setattr(oe, "_exploration_epoch", lambda root: "fictional")
        scope.exploration_epoch, scope.focused_history = "fictional", ()
        ref = oe.digest({"kind": "saved_observation", "record": seen["id"]})
        payload = json.loads(offer.packet.splitlines()[-1])
        offer.add_exploration(messages, 64, payload, {"op": "explore", "target": ref}, offer.records)
        binding = "prior_observation_id"
    else:
        from core.dispatcher.frontier_investigation import SOURCE, Outcome

        outcome = Outcome("spent", "returned_for_local_review", "TEST_ONLY", "It may be intermittent.",
                          (("frontier_source", SOURCE.value),))
        offer.add_frontier(messages, 64, [outcome])
        ref = outcome.evidence_id
        binding = "frontier_card"
    assert offer.sources[ref]["kind"] == kind and ref in offer.packet
    claim = {"op": "revise", "target": original["id"], "relation": "qualifies",
             "text": "I may have seen a temporary pause.", "sources": [ref]}
    frame = hashlib.sha256(oe.canonical(offer.messages(messages))).hexdigest()
    offer.finish(oe.MARKER + json.dumps(claim), "stop", frame)
    assert offer.confirmed_quiet
    if changed:
        path = oe.ROOT / "owner.jsonl"
        lines = path.read_bytes().splitlines()
        disputed = json.loads(lines[-1])
        disputed["payload"]["record"]["source_lineage"][0][binding] = "f" * 64
        path.write_bytes(b"\n".join([*lines[:-1], oe.canonical(disputed), b""]))
    wakes._recall(oe, original["id"], **OWNER)
    monkeypatch.setenv(FLAG, "1")
    later = oe.Scope(wakes._reopen(oe), **OWNER, sources={}).prepare(messages, 64)
    ready, = json.loads(later.packet.splitlines()[-1])["ready_record"]
    link, = ready["later_revisions"]
    if changed:
        assert [link] == one_note.UNRESOLVED
        one_note._offers_exactly(oe, [original, seen], disputed["payload"]["record"])
        new = one_note._writing_goes_on(oe, path.read_bytes())
        one_note._offers_exactly(oe, [original, seen, *new], disputed["payload"]["record"])
    else:
        assert link["source_kinds"] == [kind]


@pytest.mark.parametrize("changed", ["", "kind", "attribution", "source_sha256"])
def test_owner_challenge_cannot_relabel_an_outside_source(notebook, monkeypatch, changed):
    oe = notebook
    original, child = _dispute(oe, OWNER, outside=True)
    path, kept = oe.ROOT / "owner.jsonl", [original]
    if changed:
        lines = path.read_bytes().splitlines()
        disputed = json.loads(lines[-1])
        source = disputed["payload"]["record"]["source_lineage"][0]
        source[changed] = {
            "kind": "interaction", "attribution": "native_report_current", "source_sha256": "b" * 64,
        }[changed]
        path.write_bytes(b"\n".join([*lines[:-1], oe.canonical(disputed), b""]))
    kept += [wakes._save(oe, f"Archive spool {n} completed a rotation.") for n in range(oe.PAGE)]
    wakes._recall(oe, original["id"], **OWNER)
    monkeypatch.setenv(FLAG, "1")
    vault = wakes._reopen(oe)
    scope = oe.Scope(vault, **OWNER, sources={})
    offer = scope.prepare([{"role": "user", "content": wakes.LATER}], 64)
    ready, = json.loads(offer.packet.splitlines()[-1])["ready_record"]
    link, = ready["later_revisions"]
    if changed:
        assert [link] == one_note.UNRESOLVED
        one_note._offers_exactly(oe, kept, child)
        one_note._offers_exactly(oe, kept + one_note._writing_goes_on(oe, path.read_bytes()), child)
    else:
        assert link["id"] == child["id"] and link["source_kinds"] == ["cycle_public_context"]


def test_revision_links_are_optional_and_share_the_target_budget(notebook, monkeypatch):
    oe = notebook
    monkeypatch.delenv(FLAG, raising=False)
    original, child = _dispute(oe, AMBIENT)
    wakes._bury(oe)
    wakes._recall(oe, original["id"])
    vault = wakes._reopen(oe)
    scope = oe.Scope(vault, "ambient", "daemon_cycle", {})
    messages = [{"role": "user", "content": "Did you see the loom?"}]
    prior = scope.prepare(messages, 64)
    assert child["id"] not in prior.packet
    assert json.loads(prior.packet.splitlines()[-1])["ready_record"] == [oe.projection(original)]
    # With no preview space the old record alone fits. Never drop its challenge to fit.
    payload = json.loads(prior.packet.splitlines()[-1])
    payload.update(record_index=[], record_next=0)
    limit = len(oe.GUIDE.encode()) + 1 + len(oe.canonical(payload))
    monkeypatch.setattr(oe, "PROMPT_BYTES_CAP", limit)
    assert scope.prepare(messages, 64) is not None
    monkeypatch.setenv(FLAG, "1")
    assert scope.prepare(messages, 64) is None
    assert vault.control("ambient")["result"] == "navigation_requested"


@pytest.mark.parametrize("external", [True, False])
def test_off_page_challenge_keeps_its_tier_in_the_waking_frame(notebook, monkeypatch, external):
    from tests.test_life_05_wake_join import _wake

    monkeypatch.setenv(FLAG, "1")
    original, child = _dispute(notebook, AMBIENT, outside=external)
    wakes._bury(notebook)
    wakes._recall(notebook, original["id"])
    wake = _wake(monkeypatch)
    try:
        sent, offer = wakes._turn(notebook, wake_frame=wake)
        assert wake.current_prompt == sent[-1]["content"]
        assert child["id"] not in {item["id"] for item in wakes._packet(sent)["record_index"]}
        assert child["id"] in wake.current_prompt and child["text"] not in wake.current_prompt
        assert offer.confirmed_quiet
        assert wake.tainted is external
    finally:
        wake.release_wake()


@pytest.mark.parametrize("field", [
    "target_content_hash", "target_artifact_id", "relation_to_target", "relation_pair",
    "copied_lineage", "candidate_ancestry", "basis_content", "time_pair",
])
def test_mismatched_dispute_cannot_be_attached_or_silently_omitted(notebook, monkeypatch, field):
    oe = notebook
    original, _ = _dispute(oe, AMBIENT, outside=True)
    path = oe.ROOT / "ambient.jsonl"
    lines = path.read_bytes().splitlines()
    disputed = json.loads(lines[-1])
    record = disputed["payload"]["record"]
    if field == "copied_lineage":
        record["source_lineage"] = original["source_lineage"]
    elif field == "candidate_ancestry":
        record["candidate"]["ancestry"]["evidence_delivered_ids"] = []
    elif field == "basis_content":
        record["source_lineage"][0]["sha256"] = "b" * 64
    elif field == "time_pair":
        record["acquired_at"] = record["revision"]["created_at"] = original["acquired_at"]
    elif field == "relation_pair":
        record["revision_relation"] = record["revision"]["relation_to_target"] = "supersedes"
    else:
        record["revision"][field] = "supersedes" if field == "relation_to_target" else "a" * 64
    path.write_bytes(b"\n".join([*lines[:-1], oe.canonical(disputed), b""]))
    # The final row has no successor to expose a divergent payload via its previous hash.
    wakes._bury(oe)
    wakes._recall(oe, original["id"])
    monkeypatch.setenv(FLAG, "1")
    vault = wakes._reopen(oe)
    scope = oe.Scope(vault, "ambient", "daemon_cycle", {})
    assert scope.prepare([{"role": "user", "content": wakes.LATER}], 64) is None
    assert vault.control("ambient")["result"] == "navigation_requested"
