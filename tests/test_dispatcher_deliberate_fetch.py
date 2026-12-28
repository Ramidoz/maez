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


@pytest.mark.parametrize("page_read", ["0", "1"])
@pytest.mark.parametrize("text,open_page", [
    ("Here's what treg is (https://treg.to/call/<id>): a call service.", False),
    (REQUEST, False),
    (REQUEST, True),
    ("An example route is https://example.org/r/sample", False),
    ("Look at www.example.org/r/sample", False),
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


def test_reddit_fanout_uses_only_the_subreddit_outside_a_url(monkeypatch):
    fetch = Mock(return_value=fetched(status=403))
    monkeypatch.setattr(external_fetch, "fetch_text", fetch)
    external_sources.ExternalFanout().run(
        _spec(ExternalSource.LIVE_REDDIT),
        utterance="Compare https://example.org/r/sample with r/LocalLLaMA",
        conversation_state={}, fanout_generation_id="fixture",
    )
    fetch.assert_called_once()
    assert fetch.call_args.kwargs["url"] == "https://www.reddit.com/r/LocalLLaMA/hot.json?limit=5"
