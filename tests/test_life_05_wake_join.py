"""TEST_ONLY. Exercise final ordinary frames with private synthetic histories."""

from contextlib import closing
import hashlib
import json
from types import SimpleNamespace
import uuid

import pytest

from core.cognition import waking_thought
from core.cognition.continuous_stream import ContinuousStream
from tests import test_life_05_autonomous_wakes as wakes

notebook = wakes.notebook


def _wake(monkeypatch, stream=None, *, tainted=False):
    monkeypatch.setattr(waking_thought.boundary, "context_window", lambda: 40960)
    monkeypatch.setattr(
        waking_thought.boundary, "prompt_size",
        lambda messages, **kw: sum(len(m["content"].encode()) for m in messages),
    )
    wake = waking_thought.WakingThought(SimpleNamespace(cycle_count=3), None, stream, None, tainted)
    wake.system("TEST_ONLY", lambda: False)
    return wake


def _revise(oe, parent, n):
    wakes._recall(oe, parent["id"])
    raw = f"Stock check {n} counted six tiles."
    action = {"op": "revise", "target": parent["id"], "relation": "contradicts",
              "text": f"I doubt the previous count after check {n}.",
              "sources": [oe.source_id("perception", raw)]}
    _, offer = wakes._turn(oe, raw, sources={"perception": raw}, action=action)
    assert offer.confirmed_quiet
    row = wakes._reopen(oe).read("ambient")[-1][0]["payload"]["record"]
    assert row["previous"] == parent["id"]
    return row


@pytest.mark.parametrize("external", [True, False])
@pytest.mark.parametrize("preview", [True, False])
def test_final_wire_follows_only_exposed_revisions_after_reopen(
    notebook, tmp_path, monkeypatch, external, preview,
):
    oe = notebook
    # An unrelated outside record must never poison a clean branch.
    wakes._save(oe, "Unrelated dispatch", kind="cycle_public_context")
    parent = wakes._save(oe, "I think the stock is gone.", op="retain",
                         kind="cycle_public_context" if external else "perception",
                         source="The inventory lists an empty shelf.")
    child = _revise(oe, parent, 1)
    last = _revise(oe, child, 2)
    wakes._bury(oe)
    cold = wakes._reopen(oe)
    before = cold.read("ambient")
    if preview:
        # This page contains the newest revision and three unrelated records only.
        wakes._turn(oe, action={"op": "list", "offset": 1})
    else:
        wakes._recall(oe, last["id"])
    with closing(ContinuousStream(tmp_path / "history")) as stream:
        wake = _wake(monkeypatch, stream)
        try:
            sent, offer = wakes._turn(oe, wake_frame=wake)
            assert wake.current_prompt == sent[-1]["content"]
            packet = wakes._packet(sent)
            exposed = packet["record_index"] + packet["ready_record"]
            assert {r["id"] for r in exposed} & {parent["id"], child["id"], last["id"]} == {last["id"]}
            assert bool(packet["ready_record"]) is not preview
            assert parent["text"] not in wake.current_prompt and child["text"] not in wake.current_prompt
            assert offer.confirmed_quiet
            assert wake.tainted is external
        finally:
            wake.release_wake()
    assert cold.read("ambient")[:len(before)] == before
    unseen = _wake(monkeypatch)
    sent, _ = wakes._turn(oe, wake_frame=unseen)
    assert last["text"] not in str(sent) and not unseen.tainted


def _frame(offer, messages, monkeypatch):
    wake = _wake(monkeypatch)
    final = offer.messages(messages)
    assert wake.final_frame(final, offer) == final
    assert wake.current_prompt == final[-1]["content"]
    return wake.tainted


@pytest.mark.parametrize("damage", ["missing", "cycle", "self", "wrong_id", "no_basis"])
def test_unresolved_revision_path_is_not_clean(notebook, monkeypatch, damage):
    oe = notebook
    parent = wakes._save(oe, "I counted two.", op="retain")
    child = _revise(oe, parent, 1)
    wakes._bury(oe)
    wakes._recall(oe, child["id"])
    messages = [{"role": "user", "content": wakes.LATER}]
    offer = oe.Scope(wakes._reopen(oe), "ambient", "daemon_cycle", {}).prepare(messages, None)
    assert not _frame(offer, messages, monkeypatch)
    # Fault injection in the private lookup, with the same submitted packet.
    row = offer.records[parent["id"]]
    if damage == "missing":
        del offer.records[parent["id"]]
    elif damage == "cycle":
        row["previous"] = child["id"]
    elif damage == "self":
        row["previous"] = parent["id"]
    elif damage == "wrong_id":
        row["id"] = child["id"]
    else:
        row["source_lineage"] = []
    assert _frame(offer, messages, monkeypatch)


@pytest.mark.parametrize("substitute", [False, True])
def test_preview_cannot_drop_or_redirect_an_existing_revision_edge(notebook, monkeypatch, substitute):
    oe = notebook
    parent = wakes._save(oe, "I read the bulletin.", kind="cycle_public_context", op="retain")
    wakes._bury(oe)
    unrelated = wakes._save(oe, "I counted six on the shelf.", op="retain")
    child = _revise(oe, parent, 1)
    # Final row damage can preserve canonical encoding and the previous journal hash.
    path = oe.ROOT / "ambient.jsonl"
    lines = path.read_bytes().splitlines(keepends=True)
    tail = json.loads(lines[-1])
    row = tail["payload"]["record"]
    assert row["id"] == child["id"] and row["revision"]["target_artifact_id"] == parent["id"]
    row["previous"] = unrelated["id"] if substitute else ""
    damaged = b"".join(lines[:-1]) + oe.canonical(tail) + b"\n"
    path.write_bytes(damaged)
    wakes._reopen(oe)
    wake = _wake(monkeypatch)
    sent, _ = wakes._turn(oe, wake_frame=wake)
    page = wakes._packet(sent)["record_index"]
    assert page[0]["id"] == child["id"] and parent["id"] not in str(sent)
    assert wake.tainted
    assert path.read_bytes() == damaged


def test_shared_lineage_has_at_most_one_read_per_record_without_recursion(notebook, monkeypatch):
    oe = notebook
    base = wakes._save(oe, "I noted a local count.", op="retain")
    messages = [{"role": "user", "content": wakes.LATER}]
    offer = oe.Scope(wakes._reopen(oe), "ambient", "daemon_cycle", {}).prepare(messages, None)

    class Counted(dict):
        reads = 0

        def __getitem__(self, key):
            self.reads += 1
            assert self.reads <= len(self)
            return super().__getitem__(key)

    # Longer than the usual Python recursion limit. One path appears in both views.
    records = Counted()
    previous = ""
    for n in range(1100):
        key = hashlib.sha256(str(n).encode()).hexdigest()
        row = base | {"id": key, "previous": previous, "revision_relation": "narrows" if previous else ""}
        records[key] = row
        previous = key
    offer.records = records
    body = {"record_index": [oe.catalog(row)], "ready_record": [oe.projection(row)]}
    offer.packet = oe.GUIDE + "\n" + oe.canonical(body).decode()
    assert not _frame(offer, messages, monkeypatch)
    assert len(records) - 1 <= records.reads <= len(records)
    records.reads = 0
    first = next(iter(records.values()))
    first["source_lineage"] = [{"kind": "cycle_public_context"}]
    assert _frame(offer, messages, monkeypatch)


@pytest.mark.parametrize("kind,external", [
    ("cycle_public_context", True), ("web_search_result_3", True), ("perception", False),
])
def test_direct_citations_keep_their_own_tier(notebook, monkeypatch, kind, external):
    oe = notebook
    record = wakes._save(oe, "A local count was reported.", kind=kind)
    wake = _wake(monkeypatch)
    sent, _ = wakes._turn(oe, wake_frame=wake)
    assert wakes._packet(sent)["record_index"][0]["source_kinds"] == [kind]
    assert wake.tainted is external
    wakes._bury(oe)
    wakes._recall(oe, record["id"])
    wake = _wake(monkeypatch)
    sent, _ = wakes._turn(oe, wake_frame=wake)
    assert wakes._packet(sent)["ready_record"] == [oe.projection(record)]
    assert wake.tainted is external


@pytest.mark.parametrize("position", ["on_page", "supplemental", "absent"])
@pytest.mark.parametrize("premarked", [False, True])
def test_current_tool_reference_preserves_producer_provenance(notebook, monkeypatch, position, premarked):
    oe = notebook
    count = oe.PAGE if position == "supplemental" else oe.PAGE - 1
    sources = {f"native_{n}": f"tile {n}" for n in range(count)}
    result = "Local tool read completed."
    kind = "cycle_native_capability_result"
    runtime = oe.RuntimeScope("ambient", "daemon_cycle", sources | {kind: result}, "cycle")
    runtime.ambient_feedback = SimpleNamespace(measurement="meter ", result=result)
    text = "desk" if position == "absent" else "desk\nmeter " + result
    messages = [{"role": "user", "content": text}]
    offer = runtime.prepare(messages, None)
    final = offer.messages(messages)
    packet = wakes._packet(final)
    if position == "supplemental":
        assert packet["supplemental_source"]["kind"] == kind
    else:
        assert "supplemental_source" not in packet
        assert packet["sources"][-1]["present"] is (position == "on_page")
    assert (oe.source_id(kind, result) in offer.sources) is (position != "absent")
    # The daemon already classified the current result before the notebook
    # supplied a pointer. A tool label alone cannot establish a web origin.
    wake = _wake(monkeypatch, tainted=premarked)
    assert wake.final_frame(final, offer) == final
    assert wake.tainted is premarked


@pytest.mark.parametrize("kind,external", [("cycle_public_context", True), ("perception", False)])
def test_fetched_current_text_remains_a_direct_citation(notebook, monkeypatch, kind, external):
    oe = notebook
    source = {kind: "First report"}
    wakes._turn(oe, source[kind], sources=source, action={"op": "fetch", "kind": kind, "offset": 0})
    wake = _wake(monkeypatch)
    sent, _ = wakes._turn(oe, "Next report", sources={kind: "Next report"}, wake_frame=wake)
    assert wakes._packet(sent)["fetched_current_source"]["kind"] == kind
    assert wake.tainted is external


def _sample(oe, second, *, confirmed=True):
    token = oe._own_operation_start("ambient")
    # Distinct fictional timestamps for this reader's weak occurrence key.
    token["prepared_utc"] = f"2026-01-03T00:00:{second:02d}Z"
    oe._own_operation_settle("ambient", token, confirmed, "no_directive")
    return oe.OWN_OPERATION_KIND, oe.own_operation_report()


def _card(oe, sample, *, outside=False, enabled=True):
    kind, raw = sample
    sources = {kind: raw}
    if outside:
        sources["cycle_public_context"] = "An outside note reports activity."
    messages = [{"role": "user", "content": "\n".join(sources.values())}]
    scope = oe.RuntimeScope("ambient", "daemon_cycle", sources, "cycle")
    if enabled:
        scope.relationships = True
    offer = scope.prepare(messages, None)
    body = wakes._packet(offer.messages(messages))
    return messages, offer, body


def _write_claim(oe, sample, *, outside=False, previous=None):
    messages, offer, body = _card(oe, sample, outside=outside)
    assert "relationship_continuity" in body
    rule = {"when": [{"field": "measured_cycle", "op": "eq", "value": "previous"}],
            "expect": {"field": "terminal", "op": "eq", "value": "confirmed"}}
    action = {"op": "retain", "sources": list(offer.sources),
              "relationship": rule, "text": "I saw a confirmed terminal."}
    if previous:
        assert previous in offer.selected
        action.update(op="revise", target=previous, relation="narrows", text="I counted only this sample.")
    offer.finish(oe.MARKER + json.dumps(action), "stop", oe.digest(offer.messages(messages)))
    assert offer.confirmed_quiet
    return wakes._reopen(oe).read("ambient")[-1][0]["payload"]["record"]


def test_linux_source_bytes_do_not_grant_missing_transport_custody(notebook):
    oe = notebook
    kind = "linux_kernel_sample_" + uuid.uuid4().hex
    raw = json.dumps({
        "schema": "maez.linux_system_sample.v1", "origin": "local_daemon_procfs_view",
        "status": "observed", "target": "cpu", "values": {"busy": 7}, "note": "Δ",
    }, ensure_ascii=False)
    messages, offer, body = _card(oe, (kind, raw))
    content = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    expected = b'{"content":"' + content.encode() + b'","kind":"' + kind.encode() + b'"}'
    source = hashlib.sha256(expected).hexdigest()
    assert body["relationship_continuity"]["case_source"] == source
    from core.learning import relationship_continuity as relations

    rule = {"when": [{"field": "target", "op": "eq", "value": "cpu"}],
            "expect": {"field": "values.busy", "op": "gt", "value": 0}}
    claim = relations.supported_claim(rule, offer.relationship_case[1], source, content)
    basis = [{"id": source, "sha256": content, "source_sha256": content, "kind": kind,
              "attribution": relations.NATIVE, "offset": 0}]
    assert relations.valid_saved_claim(claim, basis)
    action = {"op": "retain", "text": "I saw a counter.", "sources": [source], "relationship": rule}
    with pytest.raises(ValueError, match="LINUX_FLOW_UNCONFIRMED"):
        offer.commit(action, oe.digest(offer.messages(messages)))
    assert not wakes._reopen(oe).read("ambient")


def test_relationship_source_id_matches_exact_notebook_bytes_and_rejects_drift(notebook, monkeypatch):
    oe = notebook
    kind, raw = _sample(oe, 1)
    monkeypatch.delenv("MAEZ_EXPERIENCE_RELATIONSHIPS", raising=False)
    assert not oe.relationships_enabled()
    assert "relationship_continuity" not in _card(oe, (kind, raw), enabled=False)[2]
    row = _write_claim(oe, (kind, raw))
    from core.learning import relationship_continuity as relations

    content = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    expected = b'{"content":"' + content.encode() + b'","kind":"' + kind.encode() + b'"}'
    assert oe.canonical({"kind": kind, "content": content}) == expected
    source = hashlib.sha256(expected).hexdigest()
    assert source == oe.source_id(kind, raw) == row["relationship"]["support_source"]
    assert relations.valid_saved_claim(row["relationship"], row["source_lineage"])
    altered = dict(row["relationship"], support_source=oe.source_id(kind, raw + " "))
    assert not relations.valid_saved_claim(altered, row["source_lineage"])
    # Even a matching substituted lineage ID cannot bypass the source digest.
    changed = [dict(row["source_lineage"][0], id=altered["support_source"])]
    assert not relations.valid_saved_claim(altered, changed)
    repeated = _card(oe, (kind, raw))[2]["relationship_continuity"]["evaluation"]
    assert repeated["status"] == "unknown" and repeated["same_or_unresolved_occurrence_skipped"] == 1
    fresh = _card(oe, _sample(oe, 2, confirmed=False))[2]["relationship_continuity"]["evaluation"]
    assert fresh["status"] == "observed_disagreement" and fresh["record"]["id"] == row["id"]


@pytest.mark.parametrize("outside", [False, True])
def test_off_page_relationship_record_is_a_direct_citation_of_its_revision(notebook, monkeypatch, outside):
    oe = notebook
    parent = _write_claim(oe, _sample(oe, 1), outside=outside)
    child = _write_claim(oe, _sample(oe, 2), previous=parent["id"])
    assert child["previous"] == parent["id"]
    wakes._bury(oe)
    messages, offer, body = _card(oe, _sample(oe, 3))
    assert not body["ready_record"]
    assert {parent["id"], child["id"]}.isdisjoint(r["id"] for r in body["record_index"])
    assert body["relationship_continuity"]["evaluation"]["record"]["id"] == child["id"]
    assert _frame(offer, messages, monkeypatch) is outside
