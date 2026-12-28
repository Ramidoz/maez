"""An owner URL reaches the planner before any page request."""
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core.dispatcher import external_sources, layer0
from core.dispatcher.layer1 import RecallBlock
from core.dispatcher.layer2 import Layer2RepairFSM
from core.dispatcher.spec import ExternalSource, InventoryWitness, SourceAvailability, SubstrateSource
from core.egress import external_fetch
from core.routing import web_containment
from core.safety.action_receipts import planner_fetch_grounded
from tests.test_article_reading import HOSTILE, assert_contained, fetched
from tests.test_deliberate_web_search import engine as engine
from tests.test_dispatcher_external_sources import _spec
from tests.test_dispatcher_layer0 import _FakeEncoder, _write_manifest


URL = "https://treg.to/llms.txt"
REQUEST = f"Take a look at {URL}"


@pytest.fixture(autouse=True)
def isolated_turn(tmp_path, monkeypatch):
    # ActionEngine opens trackers and log handlers at import, before the
    # engine fixture can replace them. Redirect both legacy and data roots.
    monkeypatch.setenv("MAEZ_HOME", str(tmp_path))
    monkeypatch.setenv("MAEZ_DATA", str(tmp_path))
    monkeypatch.setenv("MAEZ_ROUTING_OBSERVATION_DB_PATH", str(tmp_path / "routing.db"))
    monkeypatch.setenv("MAEZ_LEDGER_DB_PATH", str(tmp_path / "ledger.db"))
    from core.routing import attribution_render as attribution

    monkeypatch.setattr(attribution, "_TURN_EVIDENCE", {})
    monkeypatch.setattr(attribution, "_RECEIPTS", attribution.OrderedDict())


@pytest.mark.parametrize("page_read", ["0", "1"])
@pytest.mark.parametrize("text,open_page", [
    ("Here's what treg is (https://treg.to/call/<id>): a call service.", False),
    (REQUEST, False),
    (REQUEST, True),
    ("An example route is https://example.org/r/sample", False),
    ("Look at www.example.org/r/sample", False),
    ("route https://x.example/<my id>/r/foo here", False),
    ("localhost:8080/r/foo", False),
    ("Here is https://example.org/fetch/search as an example", False),
])
def test_planner_receives_url_and_recall_before_any_fetch(
    engine, monkeypatch, tmp_path, text, open_page, page_read
):
    from core.brain import brain_loop

    monkeypatch.setenv("MAEZ_PAGE_READ_ENABLED", page_read)
    monkeypatch.setenv("MAEZ_RECALL_TRIAD_ENABLED", "1")
    monkeypatch.setenv("MAEZ_FETCH_CONTAINMENT_ENABLED", "1")
    manifest = tmp_path / "archetypes.md"
    _write_manifest(manifest)
    encoder = _FakeEncoder()
    index = layer0.load_archetype_index(manifest_path=manifest, cache_path=None, encoder=encoder)
    monkeypatch.setattr(layer0, "get_encoder", lambda: encoder)
    monkeypatch.setattr(brain_loop, "_dispatcher_index", lambda: index)
    source = SubstrateSource.TELEGRAM_SEMANTIC
    monkeypatch.setattr(brain_loop, "_dispatcher_inventory_summary", lambda: dict(
        inventory_witness=InventoryWitness.PRESENT, availability_limitations=[],
        source_availability={s: SourceAvailability.EXECUTABLE_PRESENT for s in (source, *ExternalSource)},
    ))
    recall = RecallBlock(source, "Earlier local context", 10.0, "test", "fixture", 3)
    monkeypatch.setattr(brain_loop, "_dispatcher_recall_adapters",
                        lambda *a, **kw: {source: lambda _: [recall]})
    monkeypatch.setattr(brain_loop, "_dispatcher_repair_fsm", Layer2RepairFSM)

    frames, progress, receipts, requests = [], [], [], []
    monkeypatch.setattr(web_containment, "emit_receipt", receipts.append)

    def fetch(**kwargs):
        requests.append((len(frames), kwargs["caller"], kwargs["url"]))
        if not frames:
            return fetched(status=403)
        return fetched(HOSTILE, "text/markdown")

    def chat(**kwargs):
        frames.append("\n".join(m["content"] for m in kwargs["messages"]))
        reply = "DONE"
        if open_page and len(frames) == 1:
            reply = "TOOL_CALL: " + json.dumps(dict(action="fetch_url", params=dict(url=URL)))
        return SimpleNamespace(message=SimpleNamespace(content=reply), done_reason="stop")

    monkeypatch.setattr(external_fetch, "fetch_text", fetch)
    monkeypatch.setattr(brain_loop._llm_client, "chat", chat)
    result = brain_loop.run_brain_loop(
        text, action_engine=engine, get_pipeline=lambda: None, send_intermediate=progress.append,
        surface="telegram_surface", user_id="fixture", chat_id="fixture", model="fixture",
        return_structured=True, max_iters=2,
    )

    assert text in frames[0]
    assert "FETCH_URL:ERROR:" not in frames[0] + result.dispatcher_transcript
    assert "no fresh evidence available" not in frames[0] + result.dispatcher_transcript
    assert "Earlier local context" in frames[0]
    assert "reading the page..." not in progress
    if open_page:
        assert requests == [(1, "core.actions.action_engine.fetch_url", URL)]
        assert planner_fetch_grounded(result.tool_calls)
        assert_contained(frames[1], receipts[0], "fetch_url")
        assert_contained(result.transcript, receipts[1], "fetch_url")
    else:
        assert not requests and not result.tool_calls

    from core.routing.attribution_render import pop_turn_evidence

    evidence = pop_turn_evidence("fixture")
    admitted = open_page and page_read == "1"
    assert evidence["web_present"] is admitted
    assert evidence["sources"] == ([URL] if admitted else [])
    if admitted:
        assert evidence["observation"]["kind"] == "page_read"
        assert evidence["observation"]["url"] == URL
    else:
        assert evidence["observation"] is None


def test_reddit_fanout_uses_only_the_subreddit_outside_a_url(monkeypatch):
    fetch = Mock(return_value=fetched(status=403))
    monkeypatch.setattr(external_fetch, "fetch_text", fetch)
    external_sources.ExternalFanout().run(
        _spec(ExternalSource.LIVE_REDDIT),
        utterance="Compare https://example.org/r/sample and localhost:8080/r/foo with r/LocalLLaMA",
        conversation_state={}, fanout_generation_id="fixture",
    )
    fetch.assert_called_once()
    assert fetch.call_args.kwargs["url"] == "https://www.reddit.com/r/LocalLLaMA/hot.json?limit=5"


@pytest.mark.parametrize("case", [
    "done", "read", "owner_query", "planner_chosen", "no_diagnostic", "http_error", "barrier", "empty", "sensitive", "wrong_root",
])
def test_daemon_drains_only_verified_page_reads(engine, monkeypatch, case):
    from core.brain import brain_loop
    from core.routing import attribution_render as attribution
    from daemon import maez_daemon
    from tests.test_memory_integrity_invariant import DaemonHandleMessageContract
    from tests.test_memory_provenance_5xd import _mm

    monkeypatch.setenv("MAEZ_RECALL_TRIAD_ENABLED", "0")
    monkeypatch.setenv("MAEZ_PAGE_READ_ENABLED", "1")
    monkeypatch.setenv("MAEZ_SEARCH_AS_SENSE_ENABLED", "0")
    monkeypatch.setenv("MAEZ_SELF_CLAIM_HYGIENE_ENABLED", "1")
    monkeypatch.setenv("MAEZ_FOCUSED_COGNITION_ENABLED", "0")
    chat_id = "page-test"
    url = URL
    text = REQUEST
    if case == "owner_query":
        url += "?page=private_suffix#fragment"
        text = f"Compare https://example.org/intro with {url}"
    if case == "planner_chosen":
        url = "https://example.test/" + "survey/" * 33 + "report?page=private_suffix#fragment"
    if case == "sensitive":
        url += "?token=secret_value"
    response = {
        "http_error": fetched(status=403),
        "empty": fetched("", "text/plain"),
        "barrier": fetched("<h1>Subscription required</h1><p>Already a subscriber?</p>"),
    }.get(case, fetched("The reef survey. See https://wrong.example/body?token=leaked", "text/plain"))
    if case == "no_diagnostic":
        from dataclasses import replace
        response = replace(response, request_id="")
    fetch = Mock(return_value=response)
    monkeypatch.setattr(external_fetch, "fetch_text", fetch)
    replies = ["DONE"]
    if case != "done":
        replies.insert(0, "TOOL_CALL: " + json.dumps(dict(action="fetch_url", params=dict(url=url))))

    def chat(**kwargs):
        return SimpleNamespace(message=SimpleNamespace(content=replies.pop(0)), done_reason="stop")

    monkeypatch.setattr(brain_loop._llm_client, "chat", chat)
    result = brain_loop.run_brain_loop(
        text, action_engine=engine, get_pipeline=lambda: None, surface="telegram_surface",
        user_id="fixture", chat_id=chat_id, model="fixture", return_structured=True, max_iters=2,
    )
    if case in ("done", "sensitive"):
        fetch.assert_not_called()
    else:
        fetch.assert_called_once()
    if case == "wrong_root":
        result.tool_calls[0]["call_id"] = "different-turn"

    helper = DaemonHandleMessageContract("test_handle_message_source_uses_audited_output")
    daemon = helper._build_daemon_for_handle_message()
    daemon.actions = engine
    memory = _mm()
    daemon.memory.body_row_id_by_source_ref = lambda *a, **kw: None
    daemon.memory.store = memory.store
    with helper._handle_message_mock_stack(maez_daemon, {}):
        reply = daemon.handle_message(
            text, source="telegram_surface", chat_id=chat_id,
            transcript=result.transcript, tool_calls=result.tool_calls,
        )

    admitted = case in ("read", "owner_query", "planner_chosen", "no_diagnostic")
    receipt = attribution.last_receipt(chat_id)
    public_url = url.partition("?")[0]
    assert receipt["sources"] == ([public_url] if admitted else [])
    assert ("/receipts" in reply) is admitted
    assert "secret_value" not in repr(receipt) and "private_suffix" not in repr(receipt)
    if not admitted:
        assert receipt["observation"] is None and not memory.raw.add_calls
        return
    assert public_url in attribution.receipts_reply(chat_id)
    diagnostic = response.request_id or "exec_root:" + result.tool_calls[0]["call_id"]
    assert receipt["observation"] == {"kind": "page_read", "diagnostic_id": diagnostic}
    row, = memory.raw.add_calls
    meta, = row["metadatas"]
    assert meta["kind"] == "page_read"
    assert meta["source_ref"].startswith(f"page_read:{diagnostic}:")
    assert meta["owner_supplied_url"] == ("false" if case == "planner_chosen" else "true")
    assert meta["provenance_source"] == "external_web" and meta["trust_tier"] == "untrusted"
    assert public_url in row["documents"][0] and "The reef survey" in row["documents"][0]
    assert "private_suffix" not in repr(row) and "leaked" not in repr(row)
