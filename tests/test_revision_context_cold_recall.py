"""TEST_ONLY. What a later process is told about a view that was recorded, sourced and disputed.

Fictional text, disposable notebooks and a loopback transport double. Everything asserted here is a
stored link or label in the submitted frame. None of it shows that Maez believed, used or learned
anything, and no relation or date decides between two views.
"""

from datetime import datetime, timedelta, timezone
import json
import uuid
from unittest.mock import Mock, patch

import pytest

from core.actions import execution_identity
from tests import test_life_05_autonomous_wakes as wakes

notebook = wakes.notebook
FLAG = "MAEZ_EXPERIENCE_REVISION_LINKS"
OWNER = {"lane": "owner", "surface": "telegram_surface"}
AMBIENT = {"lane": "ambient", "surface": "daemon_cycle"}
RELATIONS = ["qualifies", "narrows", "supersedes", "contradicts", "other"]
OUTSIDE = "external_or_tool_report_unverified"


def _last(oe, lane):
    return wakes._reopen(oe).read(lane)[-1][0]["payload"]["record"]


def _revise(oe, parent, text, *, route=AMBIENT, relation="contradicts", kind=None):
    kind = kind or ("interaction" if route["lane"] == "owner" else "perception")
    raw = f"Seen first: {text}"
    wakes._recall(oe, parent["id"], **route)
    _, offer = wakes._turn(oe, raw, sources={kind: raw}, **route, action={
        "op": "revise", "target": parent["id"], "relation": relation, "text": text,
        "sources": [oe.source_id(kind, raw)]})
    assert offer.confirmed_quiet
    row = _last(oe, route["lane"])
    assert row["previous"] == parent["id"] and row["revision"]["relation_to_target"] == relation
    return row


def _cold(oe, target, route=AMBIENT):
    """Bury the record, reopen with no process state, and read the frame actually submitted."""
    wakes._bury(oe)
    wakes._recall(oe, target["id"], **route)
    sent, offer = wakes._turn(oe, **route)
    ready, = wakes._packet(sent)["ready_record"]
    assert ready["id"] == target["id"] and offer.confirmed_quiet
    return ready, sent[-1]["content"]


@pytest.mark.parametrize("route", [OWNER, AMBIENT])
def test_a_recalled_dispute_says_when_it_was_recorded(notebook, monkeypatch, route):
    oe = notebook
    monkeypatch.setenv(FLAG, "1")
    first = wakes._save(oe, "I thought the loom had stopped.", op="retain")
    later = _revise(oe, first, "It was only a pause.", route=route)
    ready, frame = _cold(oe, first, route)
    link, = ready["later_revisions"]
    assert link["id"] == later["id"] and link["relation_to_target"] == "contradicts"
    assert later["text"] not in frame  # Still a pointer. The later view is not inserted.
    assert link.get("acquired_at") == later["acquired_at"] != first["acquired_at"]


@pytest.mark.parametrize("relation", RELATIONS)
def test_a_challenge_that_was_itself_revised_is_not_shown_as_the_last_word(notebook, monkeypatch, relation):
    oe = notebook
    monkeypatch.setenv(FLAG, "1")
    first = wakes._save(oe, "I thought the loom had stopped.", op="retain")
    second = _revise(oe, first, "It was only a pause.")
    link, = _cold(oe, first)[0]["later_revisions"]
    assert "has_later_revision" not in link
    third = _revise(oe, second, "The belt moved, not the loom.", relation=relation)
    ready, frame = _cold(oe, first)
    link, = ready["later_revisions"]
    assert link["id"] == second["id"] and link["relation_to_target"] == "contradicts"
    # Nothing about the third view leaves the notebook until it is asked for.
    assert third["id"] not in frame and third["text"] not in frame
    assert link.get("has_later_revision") is True


def test_a_private_revision_of_a_challenge_is_not_hinted_to_a_wake(notebook, monkeypatch):
    oe = notebook
    monkeypatch.setenv(FLAG, "1")
    first = wakes._save(oe, "I thought the loom had stopped.", op="retain")
    second = _revise(oe, first, "It was only a pause.")
    _revise(oe, second, "The belt moved, not the loom.", route=OWNER)
    link, = _cold(oe, first)[0]["later_revisions"]
    assert link["id"] == second["id"] and "has_later_revision" not in link
    link, = _cold(oe, first, OWNER)[0]["later_revisions"]
    assert link["id"] == second["id"] and link.get("has_later_revision") is True


# --- the other explicit recalls: work, reasoning-failure and reply-outcome notes ---

def _now(minutes=0):
    return (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat()


def _report(oe, which):
    if which == "reasoning":
        return oe._REASONING_LANE, "rejection", "reasoning_failure_ready", oe._reasoning_observation, {
            "status": 400, "type": "exceed_context_size_error", "prompt_tokens": 9000, "context_tokens": 8192,
            "observed_at": _now(), "producer": "daemon.legacy_synthesis", "turn_root": None,
            "origin": oe._REASONING_ORIGIN, "surface": "telegram_surface",
            "completion": "http_rejected_before_completion"}
    if which == "work":
        from core.actions.runtime_observe import KNOWN_SERVICES, SCOPES

        return oe._WORK_LANE, oe._WORK_KIND, "work_checkpoint_ready", oe._work_observation, {
            "owner_teaching": {"author": "owner", "text": "The loom check is done."},
            "findings": [{"target": next(n for n in sorted(KNOWN_SERVICES) if n.endswith(".service")),
                          "execution_root_id": uuid.uuid4().hex, "author": "native_service_status",
                          "execution": "completed_result",
                          "scopes": {s: {"active_state": "active", "sub_state": "running"} for s in SCOPES}}],
            "turn_root": uuid.uuid4().hex, "captured_at": _now()}
    return oe._OUTCOME_LANE, oe._OUTCOME_KIND, "operation_outcome_ready", oe._operation_outcome, (
        dict.fromkeys(oe._OUTCOME_COUNTS) | {
            "schema": oe._OUTCOME_SCHEMA, "origin": oe._OUTCOME_ORIGIN, "producer": "daemon.legacy_synthesis",
            "surface": "telegram_surface", "stage": "reply", "turn_root": uuid.uuid4().hex,
            "request_sha256": "a" * 64, "observed_window_start": _now(-3), "observed_window_end": _now(-2),
            "admitted_at": _now(-1), "finish": "stop", "stream_done": True, "client_cancelled": False,
            "model_requested": "TEST_ONLY", "model_reported": "TEST_ONLY", "effective_backend_limit": None,
            "server_cessation": "unknown", "collected_reply_bytes": 9, "visible_reply_bytes": 9})


def _reply(oe, prompt=wakes.LATER, **kwargs):
    """One owner reply inside a fresh fictional native turn, which these partitions require."""
    from core.routing import brain_gateway

    with (patch.object(execution_identity, "provenance_class", return_value="ordinary_life"),
          execution_identity.bind_turn_root(uuid.uuid4().hex),
          brain_gateway.with_purpose("owner_reply", producer="daemon.legacy_synthesis")):
        return wakes._turn(oe, prompt, **OWNER, **kwargs)


def _ask(oe, target):
    _reply(oe, action={"op": "recall", "target": target["id"], "stage": "reply"})
    wakes._reopen(oe)


def _private_note(oe, which, *, disputed=True):
    lane, kind, key, decode, facts = _report(oe, which)
    oe.Vault(oe.ROOT).append(lane, kind, facts, "0" * 64)
    report = decode(facts)
    _ask(oe, report)
    sent, offer = _reply(oe, action={"op": "retain", "text": "I took the prompt to be too long.",
                                     "sources": [report["id"]]})
    assert wakes._packet(sent)[key] == [oe.projection(report)] and offer.confirmed_quiet
    note = _last(oe, lane)
    if not disputed:
        return lane, key, note, None
    _ask(oe, note)
    raw = "The limit had been lowered that day."
    _, offer = _reply(oe, raw, sources={"interaction": raw}, action={
        "op": "revise", "target": note["id"], "relation": "contradicts",
        "text": "The limit changed, not the prompt.", "sources": [oe.source_id("interaction", raw)]})
    assert offer.confirmed_quiet
    dispute = _last(oe, lane)
    assert dispute["previous"] == note["id"]
    return lane, key, note, dispute


PARTITIONS = ["reasoning", "work", "outcome"]


@pytest.mark.parametrize("which", PARTITIONS)
def test_an_explicit_recall_never_returns_a_disputed_private_note_bare(notebook, monkeypatch, which):
    oe = notebook
    monkeypatch.setenv(FLAG, "1")
    lane, key, note, dispute = _private_note(oe, which)
    _ask(oe, note)
    before = oe.Vault(oe.ROOT).read(lane)
    sent, offer = _reply(oe)
    ready, = wakes._packet(sent)[key]
    assert offer.restricted_delivery == lane and dispute["text"] not in sent[-1]["content"]
    links = ready.pop("later_revisions", [])
    assert ready == oe.projection(note)
    assert [(link["id"], link["relation_to_target"], link["standing"]) for link in links] == [
        (dispute["id"], "contradicts", "unadjudicated")]
    assert oe.Vault(oe.ROOT).read(lane)[:len(before)] == before


@pytest.mark.parametrize("which", PARTITIONS)
def test_private_notes_are_unchanged_without_a_dispute_or_without_the_opt_in(notebook, monkeypatch, which):
    oe = notebook
    monkeypatch.setenv(FLAG, "1")
    _, key, note, _ = _private_note(oe, which, disputed=False)
    _ask(oe, note)
    assert wakes._packet(_reply(oe)[0])[key] == [oe.projection(note)]
    (oe.ROOT / (_report(oe, which)[0] + ".jsonl")).unlink()  # This test's own temporary notebook.
    monkeypatch.delenv(FLAG)
    _, key, note, _ = _private_note(oe, which)
    _ask(oe, note)
    assert wakes._packet(_reply(oe)[0])[key] == [oe.projection(note)]


@pytest.mark.parametrize("problem", ["mismatched_link", "no_room"])
@pytest.mark.parametrize("which", PARTITIONS)
def test_a_private_dispute_that_cannot_be_shown_withholds_the_note_and_keeps_the_request(
    notebook, monkeypatch, which, problem,
):
    oe = notebook
    monkeypatch.delenv(FLAG, raising=False)
    lane, key, note, dispute = _private_note(oe, which)
    path = oe.ROOT / (lane + ".jsonl")
    if problem == "mismatched_link":
        lines = path.read_bytes().splitlines()
        row = json.loads(lines[-1])
        row["payload"]["record"]["revision"]["target_content_hash"] = "a" * 64
        path.write_bytes(b"\n".join([*lines[:-1], oe.canonical(row), b""]))
    _ask(oe, note)
    asked = path.read_bytes()
    _, bare = _reply(oe)
    assert note["text"] in bare.packet
    path.write_bytes(asked)
    if problem == "no_room":
        monkeypatch.setattr(oe, "PROMPT_BYTES_CAP", len(bare.packet.encode()))
    monkeypatch.setenv(FLAG, "1")
    sent, offer = _reply(oe)
    # The ordinary offer still stands. Only the disputed note is held back, and its request survives.
    assert offer is not None and wakes._packet(sent)["stage"] == "reply"
    assert key not in wakes._packet(sent) and note["text"] not in sent[-1]["content"]
    assert offer.restricted_delivery is None and path.read_bytes() == asked


# --- an automatic offer beside a current Linux sample ---

def _sample(n):
    from core.actions import linux_observation as linux

    root = uuid.uuid4().hex
    # Fictional counters. The project's own encoder and admission check decide whether this is a sample.
    raw = linux.encode({
        "schema": linux.SCHEMA, "origin": linux.ORIGIN, "target": "cpu", "standing": "local_sample_at_capture",
        "path": "/proc/stat", "boot_sha256": "a" * 64, "status": "observed", "coverage": "selected_fields",
        "utc_end": datetime.now(timezone.utc).isoformat(timespec="milliseconds"), "monotonic_ns": [n, n + 1],
        "values": {"ticks": [41, 0, 7, 1500 + n, 0, 0, 0, 0], "context_switches": 422, "runnable": 1, "blocked": 0},
        "tick_order": ["user", "nice", "system", "idle", "iowait", "irq", "softirq", "steal"]})
    item = ("runtime_observe", {"operation": linux.OPERATION, "target": "cpu"}, raw, True, {
        "authority_decision": "permitted", "execution_started": True, "execution_completed": True,
        "result_status": "success", "execution_root_id": root})
    assert linux.delivered_observation(item)
    return "linux_kernel_sample_" + root, item


def _plan(oe, n, action=None, words=None):
    """The planner's own scope and final wire. No tool ran and no owner was authenticated."""
    from core.learning import information_flow
    from core.routing import llm_client

    kind, item = _sample(n)
    frame = "\n".join(["plan", item[2], *([words] if words else [])])
    scope = oe.RuntimeScope("owner", "telegram_surface",
                            {kind: item[2]} | ({"interaction": words} if words else {}), "planner")
    scope.planner_delivery = (frame, {kind: item})
    with patch.object(llm_client, "_connect_llamacpp_socket", return_value=Mock()) as connect:
        stream = llm_client._start_llamacpp_stream(
            model="TEST_ONLY", messages=[{"role": "user", "content": frame}], temperature=0.0,
            max_tokens=64, extra_body={}, experience=scope)
    sent = json.loads(connect.call_args.args[1])["messages"]
    if action:
        reply = oe.MARKER + json.dumps(action | {"sources": [
            oe.source_id("interaction", words) if words else oe.source_id(kind, item[2])]})
        # Only this fixture's write skips the sample's transport receipt. Reading is unmodified.
        with patch.object(information_flow, "notebook_ready", return_value=True):
            stream.ordinary_experience_offer.finish(reply, "stop", stream.wire_input_sha256)
        assert stream.ordinary_experience_offer.confirmed_quiet
        return _last(oe, "owner")
    return wakes._packet(sent), sent[-1]["content"]


def test_a_sample_offer_keeps_a_dispute_that_rests_on_other_evidence(notebook, monkeypatch):
    oe = notebook
    monkeypatch.setenv(FLAG, "1")
    first = _plan(oe, 1, {"op": "retain", "text": "The processor was idle."})
    packet, _ = _plan(oe, 2)
    assert packet["contextual_recall"]["selection"] == "linux_sample_target_candidate"
    assert packet["ready_record"] == [oe.projection(first)]
    later = _plan(oe, 3, {"op": "revise", "target": first["id"], "relation": "contradicts",
                          "text": "It was not idle."}, words="The fan was loud all afternoon.")
    assert later["previous"] == first["id"]
    wakes._bury(oe)
    packet, frame = _plan(oe, 4)
    # The same record is offered as before. What was recorded against it now travels with it.
    ready, = packet["ready_record"]
    assert packet["contextual_recall"]["unresolved_interpretations"] == [] and later["text"] not in frame
    links = ready.pop("later_revisions", [])
    assert ready == oe.projection(first)
    assert [(link["id"], link["relation_to_target"]) for link in links] == [(later["id"], "contradicts")]
    monkeypatch.delenv(FLAG)
    assert _plan(oe, 5)[0]["ready_record"] == [oe.projection(first)]


def test_a_sample_offer_with_an_unverifiable_dispute_leaves_the_ordinary_offer(notebook, monkeypatch):
    oe = notebook
    monkeypatch.delenv(FLAG, raising=False)
    first = _plan(oe, 1, {"op": "retain", "text": "The processor was idle."})
    wakes._reopen(oe)
    _plan(oe, 2)
    _plan(oe, 3, {"op": "revise", "target": first["id"], "relation": "contradicts",
                  "text": "It was not idle."}, words="The fan was loud all afternoon.")
    path = oe.ROOT / "owner.jsonl"
    lines = path.read_bytes().splitlines()
    row = json.loads(lines[-1])
    row["payload"]["record"]["revision"]["target_content_hash"] = "a" * 64
    path.write_bytes(b"\n".join([*lines[:-1], oe.canonical(row), b""]))
    stored = path.read_bytes()
    for n, links in enumerate("01", 4):
        monkeypatch.setenv(FLAG, links)
        packet, _ = _plan(oe, n)
        # The dispute is set aside, so the note it disputes no longer comes by itself. It stays listed.
        assert packet["ready_record"] == [] and "contextual_recall" not in packet
        assert packet["record_index"] == [oe.catalog(first)] and packet["records_unavailable"] == 1
    new = _plan(oe, 6, {"op": "retain", "text": "The processor was idle again."})
    assert path.read_bytes().startswith(stored)
    packet, _ = _plan(oe, 7)
    assert packet["ready_record"] == [oe.projection(new)] and packet["records_unavailable"] == 1


def test_two_views_on_the_same_samples_stay_side_by_side(notebook, monkeypatch):
    oe = notebook
    monkeypatch.setenv(FLAG, "1")
    first = _plan(oe, 1, {"op": "retain", "text": "The processor was idle."})
    _plan(oe, 2)
    later = _plan(oe, 3, {"op": "revise", "target": first["id"], "relation": "contradicts", "text": "It was not idle."})
    packet, _ = _plan(oe, 4)
    assert packet["ready_record"] == []
    assert packet["contextual_recall"]["unresolved_interpretations"] == sorted([first["id"], later["id"]])


# --- an outside origin behind a later local revision ---

@pytest.mark.parametrize("route", [OWNER, AMBIENT])
@pytest.mark.parametrize("hops", [1, 2])
def test_an_outside_origin_is_still_stated_after_local_revisions(notebook, monkeypatch, route, hops):
    oe = notebook
    monkeypatch.setenv(FLAG, "1")
    row = wakes._save(oe, "I think the ferry is cancelled.", op="retain", kind="cycle_public_context",
                      source="A public notice says the ferry is cancelled.")
    for n in range(hops):
        row = _revise(oe, row, f"The ferry may only be delayed, check {n}.", route=route, relation="qualifies")
    ready, _ = _cold(oe, row, route)
    # The revision's own citation is local, so on its own it reads as locally sourced.
    assert {source["attribution"] for source in ready["source_lineage"]} == {"native_report_current"}
    assert ready.get("previous_attributions") == [OUTSIDE]


def test_the_automatic_planner_offer_also_states_the_outside_origin(notebook, monkeypatch):
    from tests import test_sprint_isolation_planner as planner

    oe = notebook
    monkeypatch.setenv("MAEZ_LLM_BACKEND", "llamacpp")
    monkeypatch.setenv("MAEZ_PROVENANCE_CLASS", "test")
    monkeypatch.delenv(FLAG, raising=False)
    first = wakes._save(oe, planner.FIRST, op="retain", kind="cycle_public_context")
    later = _revise(oe, first, planner.REVISED, route=OWNER, relation="qualifies")
    wakes._bury(oe)
    before, _ = planner._planner(oe, bound=True)
    assert before["ready_record"] == [oe.projection(later)]
    monkeypatch.setenv(FLAG, "1")
    ready, = planner._planner(oe, bound=True)[0]["ready_record"]
    assert ready.pop("previous_attributions", None) == [OUTSIDE]
    assert ready == oe.projection(later)


def test_the_automatic_reply_offer_also_states_the_outside_origin(notebook, monkeypatch):
    oe = notebook
    monkeypatch.delenv(FLAG, raising=False)
    first = wakes._save(oe, "I think the island ferry is cancelled.", op="retain", kind="cycle_public_context")
    later = _revise(oe, first, "The island ferry may only be delayed.", route=OWNER, relation="qualifies")
    wakes._bury(oe)
    question = "Was the island ferry delayed?"

    def reply():
        packet = wakes._packet(wakes._turn(oe, question, sources={"interaction": question}, **OWNER)[0])
        assert packet["contextual_recall"]["selection"] == "lexical_overlap_candidate"
        ready, = packet["ready_record"]
        return ready

    assert reply() == oe.projection(later)
    monkeypatch.setenv(FLAG, "1")
    ready = reply()
    assert ready.pop("previous_attributions", None) == [OUTSIDE]
    assert ready == oe.projection(later)


@pytest.mark.parametrize("case", ["local_chain", "already_stated", "unreadable_origin"])
def test_origin_label_appears_only_when_the_record_would_hide_it(notebook, monkeypatch, case):
    oe = notebook
    monkeypatch.setenv(FLAG, "1")
    outside = "perception" if case == "local_chain" else "cycle_public_context"
    first = wakes._save(oe, "I think the ferry is cancelled.", op="retain", kind=outside)
    later = _revise(oe, first, "It may only be delayed.", route=OWNER, relation="qualifies",
                    kind="cycle_public_context" if case == "already_stated" else None)
    if case == "unreadable_origin":
        wakes._recall(oe, later["id"], **OWNER)
        path = oe.ROOT / "ambient.jsonl"
        path.write_bytes(path.read_bytes()[:-1])
        sent, _ = wakes._turn(oe, **OWNER)
        assert wakes._packet(sent)["notebooks_unavailable"] == ["ambient"]
        ready, = wakes._packet(sent)["ready_record"]
        # Unknown is said, never guessed and never left out.
        assert ready.pop("previous_attributions", None) == ["unresolved"]
        assert ready == oe.projection(later)
    else:
        assert _cold(oe, later, OWNER)[0] == oe.projection(later)


@pytest.mark.parametrize("damage", ["target_hash", "edge_removed", "copied_basis"])
def test_broken_previous_evidence_cannot_supply_an_attribution(notebook, monkeypatch, damage):
    oe = notebook
    monkeypatch.setenv(FLAG, "1")
    first = wakes._save(oe, "I thought the ferry was cancelled.", op="retain", kind="cycle_public_context")
    other = wakes._save(oe, "I heard a bell.", op="retain")
    middle = _revise(oe, first, "It may be delayed.")
    later = _revise(oe, middle, "It may still depart.", route=OWNER)
    path = oe.ROOT / "ambient.jsonl"
    lines = path.read_bytes().splitlines()
    row = json.loads(lines[-1])
    record = row["payload"]["record"]
    assert record["id"] == middle["id"]
    if damage == "target_hash":
        record["revision"]["target_content_hash"] = "f" * 64
    elif damage == "edge_removed":
        record["previous"] = ""
    else:
        record["source_lineage"] = other["source_lineage"]
    path.write_bytes(b"\n".join([*lines[:-1], oe.canonical(row), b""]))
    ready, frame = _cold(oe, later, OWNER)
    assert first["text"] not in frame and middle["text"] not in frame
    assert ready.pop("previous_attributions", None) == ["unresolved"]
    assert ready == oe.projection(later)


def test_two_visible_revisions_preserve_both_links_without_crossing_surfaces(notebook, monkeypatch):
    oe = notebook
    monkeypatch.setenv(FLAG, "1")
    first = wakes._save(oe, "The loom might be stuck.", op="retain")
    private = _revise(oe, first, "I heard it run.", route=OWNER)
    public = _revise(oe, first, "The belt may be loose.", relation="qualifies")
    for route in (OWNER, dict(OWNER, surface="cockpit")):  # Both owner surfaces show both.
        ready, _ = _cold(oe, first, route)
        assert {(link["id"], link["acquired_at"]) for link in ready["later_revisions"]} == {
            (row["id"], row["acquired_at"]) for row in (private, public)}
    ready, frame = _cold(oe, first, AMBIENT)
    assert [link["id"] for link in ready["later_revisions"]] == [public["id"]]
    assert private["id"] not in frame and private["text"] not in frame


def test_a_private_link_must_match_its_nomination_surface(notebook, monkeypatch):
    oe = notebook
    monkeypatch.setenv(FLAG, "1")
    lane, key, note, _ = _private_note(oe, "work")
    path = oe.ROOT / (lane + ".jsonl")
    lines = path.read_bytes().splitlines()
    row = json.loads(lines[-1])
    row["payload"]["record"]["candidate"]["ancestry"]["evidence_surface"] = "cockpit"
    path.write_bytes(b"\n".join([*lines[:-1], oe.canonical(row), b""]))
    _ask(oe, note)
    asked = path.read_bytes()
    sent, offer = _reply(oe)
    assert key not in wakes._packet(sent) and note["text"] not in offer.packet
    assert path.read_bytes() == asked


@pytest.mark.parametrize("which", PARTITIONS)
def test_a_private_kind_cannot_erase_an_outside_warning(notebook, monkeypatch, which):
    oe = notebook
    monkeypatch.setenv(FLAG, "1")
    from tests import test_one_unreadable_owner_note as one_note

    first = wakes._save(oe, "The ferry may be late.", op="retain", kind="web_search_result_0", **OWNER)
    later = _revise(oe, first, "It might leave on time.", route=OWNER)
    _, _, _, decode, facts = _report(oe, which)
    one_note._change(oe, first, lambda row: row["payload"]["record"]["source_lineage"][0].update(
        kind=decode(facts)["kind"]))
    one_note._offers_exactly(oe, [later])  # The relabelled note is set aside. The one that names it stays.
    ready, _ = _cold(oe, later, OWNER)
    assert ready.pop("previous_attributions", None) == ["unresolved"]
    assert ready == oe.projection(later)


@pytest.mark.parametrize("which", PARTITIONS)
def test_a_genuine_private_report_keeps_its_own_attribution(notebook, monkeypatch, which):
    oe = notebook
    monkeypatch.setenv(FLAG, "1")
    _, key, note, dispute = _private_note(oe, which)
    _ask(oe, dispute)
    sent, _ = _reply(oe)
    assert wakes._packet(sent)[key] == [oe.projection(dispute)]
    assert note["text"] not in sent[-1]["content"]


def test_damaged_followup_does_not_erase_a_valid_direct_dispute(notebook, monkeypatch):
    oe = notebook
    monkeypatch.setenv(FLAG, "1")
    first = wakes._save(oe, "The loom has stopped.", op="retain")
    second = _revise(oe, first, "It may be a pause.")
    _revise(oe, second, "The belt slipped.")
    path = oe.ROOT / "ambient.jsonl"
    lines = path.read_bytes().splitlines()
    row = json.loads(lines[-1])
    row["payload"]["record"]["revision"]["target_content_hash"] = "f" * 64
    path.write_bytes(b"\n".join([*lines[:-1], oe.canonical(row), b""]))
    ready, _ = _cold(oe, first)
    link, = ready["later_revisions"]
    assert link["id"] == second["id"] and "has_later_revision" not in link


def test_a_private_observation_is_not_a_planner_note_or_a_reason_to_drop_one(notebook, monkeypatch):
    oe = notebook
    monkeypatch.setenv(FLAG, "1")
    lane, key, note, dispute = _private_note(oe, "work")
    _ask(oe, note)
    raw = "I heard the loom."
    _, saved = _reply(oe, raw, sources={"interaction": raw}, action={
        "op": "observe", "source": oe.source_id("interaction", raw), "text": raw})
    assert saved.confirmed_quiet and _last(oe, lane)["kind"] == "observation"
    _reply(oe, action={"op": "recall", "target": note["id"], "stage": "planner"})
    messages = [{"role": "user", "content": wakes.LATER}]
    with execution_identity.bind_turn_root(uuid.uuid4().hex):
        offered = oe.RuntimeScope(**OWNER, sources={}, stage="planner").prepare(messages, 64)
    packet = wakes._packet(offered.messages(messages))
    assert raw not in offered.packet
    ready, = packet[key]
    link, = ready.pop("later_revisions")
    assert ready == oe.projection(note) and link["id"] == dispute["id"]
