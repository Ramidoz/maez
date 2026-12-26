"""TEST_ONLY. Fictional wakes, disposable notebooks and a loopback transport double."""

import hashlib
import json

import pytest

from core.cognition import capability_card


def test_tracked_ordinary_route_is_installed_independently_of_enablement():
    """Exercise the real fail-closed probe without calling any other capability."""
    card = capability_card._build_capability_envelope(
        [("ordinary experience", capability_card._ordinary_experience_probe)]
    )
    data, _ = json.JSONDecoder().raw_decode(card.split("\n", 1)[1])
    entry, = data["entries"]
    assert entry["status"] == "installed"
    assert entry["enablement"] == "not_assessed_in_card"


def test_private_vault_reopens_beyond_gateway_caps_and_refuses_damaged_chains(tmp_path):
    from core.learning import gateway_ledger, ordinary_experience as oe

    root = tmp_path / "notebook"
    root.mkdir(mode=0o700)
    path = root / "ambient.jsonl"
    head = "0" * 64
    data = bytearray()
    for seq in range(gateway_ledger.ROW_CAP + 1):
        row = {"seq": seq, "previous": head, "kind": "nav", "payload": {
            "wire_sha256": "a" * 64, "surface": "daemon_cycle",
            "nav": {"op": "list", "offset": seq, "stage": "cycle"},
        }}
        line = json.dumps(row, sort_keys=True, separators=(",", ":")).encode()
        data.extend(line + b"\n")
        head = hashlib.sha256(line).hexdigest()
    assert gateway_ledger.BYTE_CAP < len(data) < oe.LIMIT
    path.write_bytes(data)
    path.chmod(0o600)
    oe.Vault(root).append("ambient", "nav", row["payload"], head)
    rows = oe.Vault(root).read("ambient")
    assert len(rows) == gateway_ledger.ROW_CAP + 2
    assert rows[-1][0]["previous"] == head
    for bad in (data[:-1], data.replace(b"\n", b"\r\n"), data.replace(b'"offset":0', b'"offset":1', 1),
                data.replace(b'"seq":0', b'"seq":false', 1), data + b"{}\n", b""):
        path.write_bytes(bad)
        with pytest.raises(ValueError):
            oe.Vault(root).read("ambient")
        assert path.read_bytes() == bad


@pytest.fixture
def notebook(tmp_path, monkeypatch):
    from core.learning import ordinary_experience as oe

    root = tmp_path / "private"
    root.mkdir(mode=0o700)
    marker = root / "ENABLE.json"
    marker.write_text(json.dumps({"schema": oe.V1, "enabled": True}))
    marker.chmod(0o600)
    monkeypatch.setattr(oe, "ROOT", root)
    monkeypatch.setattr(oe, "_LAST_CONTROL", {})
    monkeypatch.setattr(oe, "_OWN", {})
    monkeypatch.setenv("MAEZ_LLAMACPP_URL", "http://127.0.0.1:8080/v1")
    return oe


LATER = "The next tile batch is queued. What happened on the earlier pass?"
WRAPPER = "\n\n[Private ordinary experience]\n"


def _turn(oe, prompt=LATER, *, sources=None, action=None, lane="ambient", surface="daemon_cycle",
          system="TEST_ONLY", enabled=True, terminal="stop", wake_frame=None, max_tokens=None):
    """Simulate an eligible call and endpoint. Real serialization, SSE parser and settlement."""
    from unittest.mock import Mock, patch

    from core.actions import execution_identity
    from core.routing import llm_client
    from core.routing.cancellable_brain_call import CancellableBrainCall
    from daemon.maez_daemon import _history_message_pair

    _, messages = _history_message_pair(system, prompt, prompt)
    # Confine simulated ordinary eligibility to creation of the disposable scope.
    with patch.object(execution_identity, "provenance_class", return_value="ordinary_life"):
        scope = oe.runtime_scope(lane, surface, sources or {}) if enabled else None
    assert (scope is not None) == enabled
    sock = Mock()
    with patch.object(llm_client, "_connect_llamacpp_socket", return_value=sock) as connect:
        stream = llm_client._start_llamacpp_stream(
            model="TEST_ONLY", messages=messages, temperature=0.7, max_tokens=max_tokens,
            extra_body={}, experience=scope, wake_frame=wake_frame,
        )
    connect.assert_called_once()
    wire = connect.call_args.args[1]
    assert hashlib.sha256(wire).hexdigest() == stream.wire_input_sha256
    sent = json.loads(wire)["messages"]
    assert sent == stream.actual_messages
    if callable(action):
        action = action(_packet(sent))
    reply = oe.MARKER + json.dumps(action) if action else " "
    delta = {"index": 0, "delta": {"content": reply}, "finish_reason": terminal}
    sse = b"data: " + json.dumps({"choices": [delta]}).encode() + b"\n\ndata: [DONE]\n\n"
    sock.recv.side_effect = [b"HTTP/1.1 200 OK\r\n\r\n" + b"%x\r\n" % len(sse) + sse + b"\r\n"]
    call = CancellableBrainCall(raw_stream=stream)
    clean, settled = llm_client._settle_ordinary_experience(call, call.collect())
    offer = getattr(stream, "ordinary_experience_offer", None)
    assert settled == (offer is not None)
    if offer:
        assert not clean.strip()
        assert sent[-1]["content"] == prompt + WRAPPER + offer.packet
    return sent, offer


def _packet(sent):
    return json.loads(sent[-1]["content"].split(WRAPPER)[-1].rsplit("\n", 1)[-1])


def _save(oe, text, *, kind="perception", source=None, op="observe", **kwargs):
    source = source or text
    ref = oe.source_id(kind, source)
    action = {"op": op, "text": text}
    action.update({"source": ref} if op == "observe" else {"sources": [ref]})
    sent, offer = _turn(oe, source, sources={kind: source}, action=action, **kwargs)
    assert offer.confirmed_quiet
    lane = offer.scope.lane
    row = oe.Vault(oe.ROOT).read(lane)[-1][0]
    assert row["kind"] == "record"
    assert row["payload"]["record"]["text"] == text
    assert _packet(sent)["sources"][0]["id"] == ref
    return row["payload"]["record"]


def _reopen(oe):
    # No open handle, prior prompt, object cache, status cache or in-process timing.
    oe._LAST_CONTROL.clear()
    oe._OWN.clear()
    return oe.Vault(oe.ROOT)


def _bury(oe):
    for n in range(oe.PAGE):
        _save(oe, f"Archive spool {n} completed a rotation.")


def _recall(oe, target, **kwargs):
    sent, _ = _turn(oe, action={"op": "recall", "target": target}, **kwargs)
    assert not _packet(sent)["ready_record"]
    assert _reopen(oe).control(kwargs.get("lane", "ambient"))["result"] == "navigation_requested"


@pytest.mark.parametrize("detail", ["ceramic plate split", "cobalt glaze pooled"])
def test_delayed_autonomous_event_reaches_only_the_requested_later_frame(notebook, tmp_path, detail):
    import sqlite3
    import time
    import uuid

    from core.decision.recent_action_context import recent_failures

    oe = notebook
    db = tmp_path / "cards.db"
    with sqlite3.connect(db) as con:
        con.execute("CREATE TABLE pending_cards(request_id,executed_at,execution_success,"
                    "execution_output,execution_error,params_json)")
        con.execute("INSERT INTO pending_cards VALUES(?,?,0,'',?,'{}')",
                    (uuid.uuid4().hex, time.time(), detail))
    con.close()
    event = recent_failures(_db_path_override=db)
    assert detail in event
    record = _save(oe, detail, kind="cycle_recent_action_outcomes", source=event)
    _bury(oe)
    before = _reopen(oe).read("ambient")
    assert len(before) == oe.PAGE + 1
    browse, _ = _turn(oe, action=lambda data: {"op": "list", "offset": data["record_next"]})
    assert detail not in str(browse)
    assert _packet(browse)["ready_record"] == []
    _reopen(oe)
    indexed, _ = _turn(oe, action=lambda data: {"op": "recall", "target": data["record_index"][0]["id"]})
    page = _packet(indexed)
    assert page["record_index"][0]["id"] == record["id"]
    assert page["ready_record"] == []
    _reopen(oe)
    withheld, offer = _turn(oe, enabled=False)
    assert detail not in str(withheld) and offer is None
    assert _reopen(oe).control("ambient")["result"] == "navigation_requested"
    delivered, offer = _turn(oe)
    assert delivered[-1]["content"].startswith(LATER + WRAPPER)
    arrived, = _packet(delivered)["ready_record"]
    assert arrived == oe.projection(record)
    assert arrived["standing"] == "attributed_not_independently_verified"
    assert arrived["still_current"] == "unknown"
    assert arrived["source_lineage"][0]["source_sha256"] == hashlib.sha256(event.encode()).hexdigest()
    assert offer.confirmed_quiet and list(offer.selected) == [record["id"]]
    assert _reopen(oe).read("ambient")[:len(before)] == before
    after, _ = _turn(oe)
    assert detail not in str(after)
    assert _packet(after)["ready_record"] == []


def test_exact_wrapped_byte_limit_and_dropped_refit_preserve_pending_request(notebook, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock

    from core.cognition import waking_thought

    oe = notebook
    record = _save(oe, "Dépôt inspection — yellow tray 17")
    _recall(oe, record["id"])
    requested = _reopen(oe).read("ambient")
    # A plan can fit the notebook but fail the final waking frame's refit.
    monkeypatch.setattr(waking_thought.boundary, "context_window", lambda: 4096)
    history = Mock(spec=["window"])
    history.window.side_effect = ValueError("synthetic over-limit final frame")
    wake = waking_thought.WakingThought(SimpleNamespace(), None, history, None, False)
    wake.system("TEST_ONLY", lambda: False)
    sent, dropped = _turn(oe, wake_frame=wake)
    planned = history.window.call_args.kwargs["messages"]
    assert _packet(planned)["ready_record"][0]["id"] == record["id"]
    assert WRAPPER not in sent[-1]["content"] and dropped is None
    assert _reopen(oe).read("ambient") == requested

    # Measure the smallest real offer: no optional capability or index previews.
    body = _packet(planned) | {"record_index": [], "record_next": 0}
    minimum = oe.GUIDE + "\n" + oe.canonical(body).decode()
    remaining = 40960 - 1024 - 1 - len(("TEST_ONLY" + WRAPPER + minimum).encode())
    exact = "é" + "x" * (remaining - 2)
    over, offer = _turn(oe, exact + "x")
    assert record["text"] not in str(over) and offer is None
    assert _reopen(oe).read("ambient") == requested
    sent, offer = _turn(oe, exact)
    assert offer.packet == minimum
    assert sum(len(m["content"].encode()) for m in sent) + 1 + 1024 == 40960
    assert _packet(sent)["ready_record"] == [oe.projection(record)]


def test_missing_and_disabled_marker_never_open_history(notebook, monkeypatch):
    oe = notebook
    _save(oe, "brass tile stock")
    root = oe.ROOT
    monkeypatch.setattr(oe.Vault, "read", lambda *a: pytest.fail("read while off"))
    (root / "ENABLE.json").write_text(json.dumps({"schema": oe.V1, "enabled": False}))
    for private in (root, root / "absent"):
        monkeypatch.setattr(oe, "ROOT", private)
        sent, offer = _turn(oe)
        assert offer is None and "brass tile stock" not in str(sent)
    assert not (root / "absent").exists()


def test_ambient_scope_rejects_owner_surfaces_and_nonordinary_calls(notebook, monkeypatch):
    oe = notebook
    monkeypatch.setenv("MAEZ_PROVENANCE_CLASS", "test")
    assert oe.runtime_scope("ambient", "daemon_cycle", {}) is None
    monkeypatch.setenv("MAEZ_PROVENANCE_CLASS", "ordinary_life")
    for lane, surface in [("owner", "daemon_cycle"), ("ambient", "telegram_surface"),
                          ("ambient", "cockpit"), ("ambient", "public"), ("operator", "daemon_cycle")]:
        assert oe.runtime_scope(lane, surface, {}) is None
    assert oe.runtime_scope("ambient", "daemon_cycle", {}, stage="reply") is None
    assert oe.runtime_scope("ambient", "daemon_cycle", {}) is not None


def test_replay_rejects_owner_notebook_misfiled_as_ambient_before_preview(notebook):
    oe = notebook
    text = "owner-only blue folio correction"
    owner = _save(oe, text, kind="interaction", lane="owner", surface="telegram_surface")
    _recall(oe, owner["id"], lane="owner", surface="telegram_surface")
    sent, _ = _turn(oe)
    assert text not in str(sent)
    private = (oe.ROOT / "owner.jsonl").read_bytes()
    misplaced = oe.ROOT / "ambient.jsonl"
    misplaced.write_bytes(private)
    misplaced.chmod(0o600)
    sent, offer = _turn(oe)
    assert text not in str(sent)
    assert offer.unavailable and not offer.selected
    assert misplaced.read_bytes() == private


def test_explicit_request_does_not_cross_owner_surfaces_or_get_consumed_there(notebook):
    oe = notebook
    event = _save(oe, "marigold wheel is cracked")
    _bury(oe)
    _recall(oe, event["id"], lane="owner", surface="telegram_surface")
    sent, offer = _turn(oe, lane="owner", surface="cockpit")
    assert event["text"] not in str(sent)
    assert not offer.pending_navigation
    _reopen(oe)
    arrived, _ = _turn(oe, lane="owner", surface="telegram_surface")
    assert _packet(arrived)["ready_record"] == [oe.projection(event)]


@pytest.mark.parametrize("kind,terminal,delivered,expected", [
    ("cycle_github_context", "stop", True, "held"),
    ("perception", "length", True, "transport_unconfirmed"),
    ("perception", "stop", False, "held"),
])
def test_uncitable_or_unconfirmed_events_do_not_reappear(notebook, kind, terminal, delivered, expected):
    oe = notebook
    detail = "separate cobalt pigment on the west shelf"
    source = oe.source_id(kind, detail)
    action = {"op": "observe", "source": source, "text": detail}
    # A system quotation is not a current observation on the final cycle.
    _turn(oe, detail if delivered else "new cycle", system="fixture" if delivered else detail,
          sources={kind: detail}, action=action, terminal=terminal)
    cold = _reopen(oe)
    assert cold.control("ambient")["result"] == expected
    assert cold.read("ambient") == []
    later, _ = _turn(oe)
    assert detail not in str(later)


def test_owner_surface_records_are_not_ambient_or_another_surface_previews(notebook):
    oe = notebook
    record = _save(oe, "exact correction on the chart", kind="interaction",
                   lane="owner", surface="telegram_surface")
    sent, offer = _turn(oe, lane="ambient", surface="daemon_cycle")
    assert record["id"] not in offer.records
    assert record["text"] not in str(sent)
    for surface in ("telegram_surface", "cockpit"):  # One Maez, one book on every owner surface.
        sent, _ = _turn(oe, lane="owner", surface=surface)
        assert _packet(sent)["record_index"][0]["id"] == record["id"]


@pytest.mark.parametrize("conflict", ["source", "preview", "standing", "authorship", "current"])
def test_disputed_ambient_attribution_does_not_become_native_on_cold_replay(notebook, conflict):
    oe = notebook
    record = _save(oe, "disputed kiln temperature", kind="cycle_public_context")
    sent, _ = _turn(oe)
    assert _packet(sent)["record_index"][0]["kind"] == "external_claim_excerpt"
    # A structurally complete final row has no following chain link to catch the conflict.
    path = oe.ROOT / "ambient.jsonl"
    row = json.loads(path.read_bytes())
    altered = row["payload"]["record"]
    if conflict == "source":
        altered["source_lineage"][0]["attribution"] = "native_report_current"
    elif conflict == "preview":
        altered.update(kind="observation", authorship="native_report_current")
    elif conflict == "standing":
        altered["standing"] = "applied"
    elif conflict == "authorship":
        altered["authorship"] = "Maez"
    else:
        altered["still_current"] = "confirmed"
    path.write_bytes(oe.canonical(row) + b"\n")
    for lane, surface in (("owner", "telegram_surface"), ("ambient", "daemon_cycle")):
        sent, offer = _turn(oe, lane=lane, surface=surface)
        assert record["text"] not in sent[-1]["content"]
        assert _packet(sent)["notebooks_unavailable"] == [] and _packet(sent)["records_unavailable"] == 1
        assert not offer.records and not offer.selected


@pytest.mark.parametrize("history", ["absent", "unrelated", "relevant_no_request"])
def test_no_use_is_available_on_the_same_later_input(notebook, history):
    oe = notebook
    if history != "absent":
        detail = "Archive spool rotates" if history == "unrelated" else "ceramic plate split"
        _save(oe, detail, kind="cycle_recent_action_outcomes")
        _bury(oe)
    before = _reopen(oe).read("ambient")
    sent, offer = _turn(oe)
    assert sent[-1]["content"].startswith(LATER + WRAPPER)
    assert not _packet(sent)["ready_record"]
    assert "ceramic plate split" not in sent[-1]["content"]
    assert offer.confirmed_quiet and _reopen(oe).read("ambient") == before


def test_pending_dream_is_an_unverified_thread_and_cannot_supply_an_observation(notebook, tmp_path):
    import time

    from core.evolution.dream_state import DreamState
    from core.plastic.attention_controller import (
        OpenThreadsSnapshot, _read_pending_dreams, format_open_threads_block,
    )

    oe = notebook
    db = tmp_path / "proposals.db"
    claim = "I changed the glaze process."
    proposal_id = DreamState(None, None, None, str(db)).store_section_edit_proposal(
        claim, "TEST_ONLY", "untested proposal", "fixture diff"
    )
    pending = _read_pending_dreams(db, now=time.time())
    desk = format_open_threads_block(OpenThreadsSnapshot(threads=tuple(pending)))
    assert "unverified self-note" in desk and claim in desk
    # The daemon includes open_threads on the desk but does not register it
    # as current sensory evidence. A surface label or matching prose cannot do that.
    prompt = "Kiln is offline.\n" + desk
    forged = {"op": "observe", "source": oe.source_id("perception", claim), "text": claim}
    sent, _ = _turn(oe, prompt, sources={"perception": "Kiln is offline."}, action=forged)
    assert claim in sent[-1]["content"] and not _reopen(oe).read("ambient")
    row = DreamState(None, None, None, str(db)).get_proposal(proposal_id)
    assert row["status"] == "pending" and row["applied_at"] is None
    later, _ = _turn(oe)
    assert claim not in str(later)


def test_disagreement_needs_exposure_and_preserves_both_interpretations(notebook):
    from core.cognition.waking_thought import _packet_taint

    oe = notebook
    past = _save(oe, "I think the kiln is empty.", op="retain",
                 kind="cycle_public_context", source="Workshop notice claims the oven was unloaded.")
    prior = _reopen(oe).read("ambient")
    _bury(oe)
    contrary = "A batch is still inside."
    action = {"op": "revise", "target": past["id"], "relation": "contradicts",
              "text": "I may have misunderstood the notice.", "sources": [oe.source_id("perception", contrary)]}
    sources = {"perception": contrary}
    _turn(oe, contrary, sources=sources, action=action)
    assert _reopen(oe).control("ambient")["result"] == "held"
    _recall(oe, past["id"])
    sent, offer = _turn(oe, contrary, sources=sources, action=action)
    assert _packet_taint(offer) and _packet(sent)["ready_record"] == [oe.projection(past)]
    assert offer.confirmed_quiet
    rows = _reopen(oe).read("ambient")
    assert rows[:1] == prior
    new = rows[-1][0]["payload"]["record"]
    assert new["previous"] == past["id"]
    assert new["revision"]["target_content_hash"] == hashlib.sha256(past["text"].encode()).hexdigest()
    for row in (new, past):
        assert row["authorship"] == "Maez" and row["standing"] == "unadjudicated"
        assert row["candidate"]["identity_state"] == "unadopted" and row["still_current"] == "unknown"
    _recall(oe, new["id"])
    later, _ = _turn(oe)
    assert _packet(later)["ready_record"][0]["revision_relation"] == "contradicts"
    assert _packet(later)["ready_record"][0]["previous"] == past["id"]


@pytest.mark.parametrize("present", [False, True])
def test_fetch_checks_the_later_ambient_frame_not_the_prebudget_inventory(notebook, present):
    oe = notebook
    earlier = "Previously available"
    _turn(oe, earlier, sources={"perception": earlier}, action={"op": "fetch", "kind": "perception", "offset": 0})
    later = "Visible only when admitted by the later focused selection"
    sent, _ = _turn(oe, later if present else LATER, sources={"perception": later})
    packet = _packet(sent)
    if present:
        assert packet["fetched_current_source"]["text"] == later
    else:
        assert later not in sent[-1]["content"]
        assert packet["fetched_current_source"] is None
    assert packet["requested_source_unavailable"] is not present
