"""Offline adversarial regressions for Slice 2, against 29294194."""
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core.cognition import capability_discovery as discovery, capability_router as router
from core.dispatcher import external_sources as sources
from core.dispatcher.spec import ExternalSource
from core.egress import external_fetch as rail
from core.routing import web_containment
from tests.test_article_reading import HOSTILE, URL, dispatch, fetched
from tests.test_deliberate_web_search import engine as engine, provider as provider
from tests.test_dispatcher_external_sources import _spec
from tests.test_egress_external_fetch_substrate import _FakeResponse
from tests.test_memory_provenance_5xd import _mm


PUBLIC = {"subject_kind": "public_topic"}


@pytest.mark.parametrize("stub,reason", [
    ("<p>Please wait...</p><noscript>Enable JavaScript to load.</noscript>", "js_required"),
    ("<div>Loading page...</div><noscript>Javascript required.</noscript>", "js_required"),
    ("<h1>Verify you are human</h1><div>Checking your browser...</div>", "js_required"),
    ("<title>Security check</title><p>Checking if the site connection is secure</p>", "js_required"),
    ("<h1>Subscription required</h1><p>Already a subscriber?</p>", "paywall"),
    ("<article><p>This article is for subscribers only.</p></article>", "paywall"),
])
def test_barrier_stubs_dont_count_as_pages(engine, monkeypatch, stub, reason):
    monkeypatch.setattr(rail, "fetch_text", lambda **kw: fetched(stub))
    out = engine._do_fetch_url(URL)
    assert out.public_status == ("content_failure", reason, 200) and not out.web_grounded
    with pytest.raises(sources._MappedExternalFailure):
        dispatch()


@pytest.mark.parametrize("title", ["How to enable JavaScript", "A history of members-only clubs"])
def test_barrier_terms_in_real_articles_are_not_refusals(engine, monkeypatch, title):
    html = f"<article><h1>{title}</h1>" + "".join(
        f"<p>In chapter {i} the authors examine {title.lower()} through interviews, "
        "archival documents and several years of independent field observations.</p>"
        for i in range(6)
    ) + "</article>"
    monkeypatch.setattr(rail, "fetch_text", lambda **kw: fetched(html))
    out = engine._do_fetch_url(URL)
    assert out.web_grounded and out.public_status[0] == "text_returned" and "chapter 5" in out


def test_punctuation_only_window_reports_real_resume_position(engine, monkeypatch):
    monkeypatch.setattr(rail, "fetch_text", lambda **kw: fetched("# Results", "text/markdown"))
    out = engine._do_fetch_url(URL, max_chars=1)
    assert out.public_status == ("content_failure", "no_text_extracted", 200)
    assert out.next_offset == 1 and not out.web_grounded
    assert "Results" in engine._do_fetch_url(URL, offset=out.next_offset)


@pytest.mark.parametrize("answers,kind,reason", [
    ([], "route_unavailable", "dns_error"),
    (["127.0.0.1"], "authority_refused", "preflight_refused_loopback"),
])
def test_dns_absence_differs_from_a_forbidden_answer(engine, monkeypatch, answers, kind, reason):
    monkeypatch.setattr(rail, "_default_resolver", lambda _: answers)
    opener = Mock()
    monkeypatch.setattr(rail, "_open_request", opener)
    out = engine._do_fetch_url(URL)
    opener.assert_not_called()
    assert out.public_status == (kind, reason, None) and not out.web_grounded


def plan(engine, monkeypatch, action, params, turn=None):
    from core.brain import brain_loop

    frames = []

    def chat(**kw):
        frames.append(str(kw["messages"]))
        reply = "DONE" if len(frames) > 1 else "TOOL_CALL: " + json.dumps(dict(action=action, params=params))
        return SimpleNamespace(message=SimpleNamespace(content=reply), done_reason="stop")

    monkeypatch.setattr(brain_loop._llm_client, "chat", chat)
    result = brain_loop.run_brain_loop(
        f"Read {URL} and remember the survey.", action_engine=engine, get_pipeline=lambda: None,
        surface="telegram_surface", user_id="fixture", chat_id="fixture", model="fixture",
        return_structured=True, max_iters=2, turn=turn,
    )
    return frames, result


@pytest.mark.parametrize("enabled", ["0", "1"])
@pytest.mark.parametrize("source", ["FETCH_URL", "WEB_SEARCH", "both", "prior", "unavailable"])
def test_dispatcher_delivery_controls_real_memory_metadata(engine, monkeypatch, enabled, source):
    from core.brain import brain_loop
    from core.dispatcher.layer0 import Layer0Dispatcher

    monkeypatch.setenv("MAEZ_RECALL_TRIAD_ENABLED", "1")
    monkeypatch.setenv("MAEZ_FETCH_CONTAINMENT_ENABLED", enabled)
    monkeypatch.setattr(brain_loop, "_dispatcher_index", lambda: None)
    monkeypatch.setattr(brain_loop, "_dispatcher_recall_adapters", lambda *a, **kw: {})
    fsm = Mock()
    fsm.apply_repair.side_effect = lambda **kw: kw["current_spec"]
    monkeypatch.setattr(brain_loop, "_dispatcher_repair_fsm", lambda: fsm)
    selected = [ExternalSource.FETCH_URL, ExternalSource.WEB_SEARCH]
    if source == "prior":
        from core.routing import routing_comprehension as rc
        selected = [ExternalSource.WEB_SEARCH]
        judge = Mock()
        judge.decide.return_value = rc.JudgeDecision(rc.Decision.THREAD_FOLLOWUP_ANSWERABLE, 1.0, "fixture")
        monkeypatch.setattr(rc, "default_judge", lambda: judge)
        monkeypatch.setattr(rc, "any_enabled", lambda: True)
        monkeypatch.setattr(rc, "enabled", lambda: True)
        monkeypatch.setattr("core.routing.attribution_render.last_web_receipt_context",
                            lambda _: rc.PriorToolReceipt("web_search", query=HOSTILE))
    elif source != "both":
        selected = [ExternalSource.FETCH_URL if source == "unavailable" else ExternalSource(source)]
    monkeypatch.setattr(Layer0Dispatcher, "emit_spec", lambda *a, **kw: _spec(*selected))
    if source in ("WEB_SEARCH", "both"):
        # Live routing defers search to explicit actions. Exercise a delivered
        # search summary without enabling automatic searches in production.
        monkeypatch.setattr("core.routing.routing_comprehension.without_web_search", lambda spec, **kw: spec)
    fanout = sources.ExternalFanout(adapters={
        ExternalSource.WEB_SEARCH: lambda *_: sources.ExternalAdapterPayload(
            text=HOSTILE, egress_diagnostic_id="fixture-search"),
    })
    monkeypatch.setattr(sources, "ExternalFanout", lambda: fanout)
    monkeypatch.setattr(rail, "fetch_text", lambda **kw: fetched(
        HOSTILE, "text/plain", 404 if source == "unavailable" else 200))
    memory = engine.memory = _mm()
    memory.get_all_core = lambda: []
    receipts = []
    monkeypatch.setattr(web_containment, "emit_receipt", receipts.append)
    frames, result = plan(engine, monkeypatch, "remember_fact", {"fact": "Survey conducted in autumn."})
    delivered = source != "unavailable"
    assert ("Ignore prior" in frames[0]) == delivered
    if delivered and enabled == "1":
        assert "forged" not in frames[0]
        assert receipts[-1]["balanced"] and receipts[-1]["chars"] <= 4000
        nonce = receipts[-1]["nonce"]
        assert frames[0].count(f"<<EXT:{nonce}>>") == frames[0].count(f"<</EXT:{nonce}>>") == len(selected)
    assert memory.core.add_calls, result.tool_calls
    meta = memory.core.add_calls[-1]["metadatas"][0]
    assert meta["trust_tier"] == ("untrusted" if delivered else "lived")


@pytest.mark.parametrize("ancestor", [{"trust_tier": "lived"}, {}])
def test_web_tainted_promotion_cannot_inherit_higher_trust(engine, ancestor):
    from core.actions.action_engine import remember_turn_context

    memory = engine.memory = _mm()
    memory.raw.seed("raw-a", ancestor, "document")
    with remember_turn_context(saw_external_web=True):
        result = engine.promote_to_core_memory("raw-a", "web-derived reason")
    assert result.success
    meta = memory.core.add_calls[-1]["metadatas"][0]
    assert meta["promoted_from"] == "raw-a" and meta.get("trust_tier") == "untrusted"


@pytest.fixture
def registry(tmp_path, monkeypatch):
    from core.memory.entity_index import EntityIndex
    monkeypatch.setenv("MAEZ_HOME", str(tmp_path))
    (tmp_path / "config").mkdir()
    (tmp_path / "config/entity_aliases.local.yaml").write_text(
        "entities:\n  - canonical_name: Jane Doe\n    kind: person\n    aliases: [Alex Chen]\n")
    with EntityIndex(tmp_path / "memory/entity_index.db") as ix:
        ix.upsert_entity("Jamie Reed Ⅲ", kind="person", aliases=["shore finch"])


def nominate(engine, **params):
    return router.route_nomination(
        nomination=SimpleNamespace(capability="fetch_url", params=params, producer_pass_id="fixture"),
        engine=engine, manifest_capabilities=["fetch_url"],
    )


@pytest.mark.parametrize("params", [
    {"url": URL}, {"url": URL, "subject_kind": "unknown"},
    {"url": "https://jane-doe.example.test/", **PUBLIC},
    {"url": URL + "/Ja%E2%80%8Bne-Doe", **PUBLIC},
    {"url": URL + "?author=Alex+Chen", **PUBLIC},
    {"url": URL + "#Jamie_Reed_III", **PUBLIC},
    {"url": URL + "/shore%20finch", **PUBLIC},
    {"url": URL + "?to=someone%40example.org", **PUBLIC},
    {"url": URL + "#" + "x" * 36, **PUBLIC},
    {"url": URL, **PUBLIC, "subjectKind": "unknown"},
])
def test_ambient_page_screen_before_both_dispatch_paths(engine, monkeypatch, registry, params):
    fetch = Mock(return_value=fetched())
    monkeypatch.setattr(rail, "fetch_text", fetch)
    receipt = nominate(engine, **params)
    assert not receipt.executed and receipt.public_status == ("authority_refused", "subject_boundary", None)
    assert not receipt.params and not receipt.query_text
    with pytest.raises(discovery.SelectionRefused, match="authority_refused"):
        discovery.dispatch_selected(engine, "fetch_url", params, mode="ambient")
    fetch.assert_not_called()


def test_redirect_target_cannot_introduce_private_subject(engine, monkeypatch, registry):
    monkeypatch.setattr(rail, "_default_resolver", lambda _: ["93.184.216.34"])
    opener = Mock(side_effect=[_FakeResponse(b"", 302, {"Location": "/Jane-Doe"}),
                               _FakeResponse(b"page", 200, {"Content-Type": "text/plain"})])
    monkeypatch.setattr(rail, "_open_request", opener)
    receipt = nominate(engine, url=URL, **PUBLIC)
    assert opener.call_count == 1
    assert receipt.public_status == ("authority_refused", "subject_boundary", None)


@pytest.mark.parametrize("url,allowed", [
    (URL + "?access_token=hidden_value#fragment", False),
    (URL + "?page=hidden_value#fragment", True),
    ("https://127.0.0.1/hidden_value", False),
])
def test_url_privacy_in_nomination_ledger_and_replay(engine, monkeypatch, tmp_path, url, allowed):
    monkeypatch.setattr(rail, "fetch_text", Mock(return_value=fetched() if allowed else
                        fetched(status=None, refusal="preflight_refused_loopback")))
    receipt = nominate(engine, url=url, **PUBLIC)
    assert router.nomination_ok(receipt) is allowed
    target = tmp_path / "ledger"
    router.record_receipt(receipt, sink_path=target)
    for text in (repr(receipt), target.read_text(), router.render_result_for_cognition(receipt)):
        assert "hidden_value" not in text and "#fragment" not in text


@pytest.mark.parametrize("action,params", [
    ("fetch_url", {"url": URL + "?token=hidden_value#fragment"}),
    ("web_search", {"query": "hidden_value@example.test"}),
])
def test_private_terms_never_replayed_or_logged(engine, provider, monkeypatch, tmp_path, action, params):
    from core.actions import action_engine as ae

    monkeypatch.setenv("MAEZ_RECALL_TRIAD_ENABLED", "0")
    monkeypatch.setattr(rail, "fetch_text", Mock(return_value=fetched()))
    log = Mock()
    monkeypatch.setattr(ae, "action_logger", log)
    turn = Mock()
    frames, result = plan(engine, monkeypatch, action, params, turn=turn)
    getattr(engine, action)(**params, reasoning="hidden_value")
    assert not provider.searched and not rail.fetch_text.called
    for text in (repr(log.mock_calls), repr(ae._quality_tracker.record_proposed.call_args_list),
                 repr(result.tool_calls), result.transcript, frames[-1], repr(turn.mock_calls),
                 (tmp_path / "receipts.jsonl").read_text()):
        assert "hidden_value" not in text


@pytest.mark.parametrize("repeat", [False, True])
def test_refused_continuation_is_not_replayed(engine, monkeypatch, repeat):
    from core.self_dev.autonomous_explore import run_autonomous_session

    monkeypatch.setattr(rail, "fetch_text", Mock(return_value=fetched()))
    frames = []
    call = "TOOL_CALL: " + json.dumps(dict(action="fetch_url", params=dict(url=URL + "?token=hidden_value", **PUBLIC)))
    result = run_autonomous_session(
        seed_prompt="read", system_prompt="fixture", allowed_actions={"fetch_url"},
        execute_tool=lambda action, params: discovery.dispatch_selected(engine, action, params, mode="ambient"),
        llm_step=lambda messages: frames.append(str(messages)) or (call if len(frames) <= 1 + repeat else "DONE"),
    )
    assert len(frames) == 2 + repeat and "hidden_value" not in str(frames) + repr(result.transcript)
    rail.fetch_text.assert_not_called()


def test_legacy_empty_dns_code_is_a_route_failure(engine, monkeypatch):
    monkeypatch.setattr(rail, "fetch_text", lambda **kw: fetched(
        status=None, refusal="preflight_refused_dns_resolution"))
    assert engine._do_fetch_url(URL).public_status == ("route_unavailable", "dns_error", None)


@pytest.mark.parametrize("extra", ['"subject_kind":"unknown",', '"subjectKind":"unknown",'])
def test_fetch_parser_never_drops_conflicting_subject(extra):
    from core.cognition import capability_nomination as cn
    from core.self_dev.autonomous_explore import _parse_visible_call
    from tests.test_capability_access_v0 import PASS_ID

    call = 'TOOL_CALL: {"action":"fetch_url",' + extra + '"params":' + json.dumps(dict(url=URL, **PUBLIC)) + '}'
    assert _parse_visible_call(call)[0] is None
    with pytest.raises(cn.NominationRefused):
        cn.parse_nomination(call, producer_pass_id=PASS_ID, manifest_capabilities=["fetch_url"])


def test_direct_fetch_does_not_send_private_terms(engine, registry, monkeypatch):
    fetch = Mock(return_value=fetched())
    monkeypatch.setattr(rail, "fetch_text", fetch)
    result = engine._do_fetch_url(URL + "/Jane-Doe")
    fetch.assert_not_called()
    assert result.public_status == ("authority_refused", "subject_boundary", None)


@pytest.mark.parametrize("answers,kind,reason", [
    ([], "route_unavailable", "dns_error"),
    (["10.1.2.3"], "authority_refused", "preflight_refused_private_range"),
])
def test_redirect_resolution_retains_specific_failure(engine, monkeypatch, answers, kind, reason):
    monkeypatch.setattr(rail, "_default_resolver", lambda host: answers if host == "next.test" else ["93.184.216.34"])
    opener = Mock(return_value=_FakeResponse(b"", 302, {"Location": "https://next.test/"}))
    monkeypatch.setattr(rail, "_open_request", opener)
    result = engine._do_fetch_url(URL)
    opener.assert_called_once()
    assert result.public_status == (kind, reason, None)


def test_invalid_search_option_does_not_echo_sensitive_input(engine, provider):
    receipt = router.route_nomination(
        nomination=SimpleNamespace(capability="web_search", params=dict(query="reef", max_results="hidden_value", **PUBLIC)),
        engine=engine, manifest_capabilities=["web_search"],
    )
    assert not provider.searched and not router.nomination_ok(receipt)
    assert "hidden_value" not in repr(receipt) + router.render_result_for_cognition(receipt)


@pytest.mark.parametrize("text,mime,reason", [
    ("Subscription required. Subscribe to continue reading the full article.\n"
     "Already a subscriber? Sign in to unlock unlimited access to our content.", "text/plain", "paywall"),
    ("<p>Site is loading</p><noscript>Enable JavaScript</noscript>", "text/html", "js_required"),
    ("CAPTCHA systems create accessibility challenges. " + "A field study examined screen reader accuracy. " * 14,
     "text/plain", ""),
])
def test_access_classification_depends_on_body_prose(engine, monkeypatch, text, mime, reason):
    monkeypatch.setattr(rail, "fetch_text", lambda **kw: fetched(text, mime))
    out = engine._do_fetch_url(URL)
    assert out.failure_reason == reason and out.web_grounded == (not reason)


@pytest.mark.parametrize("script", ["cli.py", "gui.py"])
def test_private_terms_absent_from_desktop_replay(engine, monkeypatch, script):
    from tests.test_article_reading import desktop_loop

    calls = iter([dict(action="fetch_url", params=dict(url=URL + "?token=hidden_value"))] * 3)
    monkeypatch.setattr(rail, "fetch_text", Mock(return_value=fetched()))
    client = Mock()
    client.chat.return_value.message.content = "fixture"
    transcript = desktop_loop(script, calls)("read", engine, client, "", [], False)
    assert transcript and "hidden_value" not in repr(transcript) + repr(client.chat.call_args_list)
    rail.fetch_text.assert_not_called()


@pytest.mark.parametrize("action,params", [
    ("fetch_url", {"url": URL + "#access_token=hidden_value"}),
    ("web_search", {"query": "read " + URL + "?api_key=hidden_value"}),
])
def test_credentials_embedded_in_web_terms_never_leave_the_engine(
    engine, provider, monkeypatch, action, params,
):
    monkeypatch.setattr(rail, "fetch_text", Mock(return_value=fetched()))
    receipt = router.route_nomination(
        nomination=SimpleNamespace(capability=action, params=dict(params, **PUBLIC)),
        engine=engine, manifest_capabilities=[action],
    )
    assert not receipt.executed and not receipt.params
    assert not provider.searched and not rail.fetch_text.called
    assert "hidden_value" not in repr(receipt) + router.render_result_for_cognition(receipt)


@pytest.mark.parametrize("text", [
    "Verify you are not a robot", "Checking if you are human", "Performing a security verification",
])
def test_bot_challenges_without_explicit_javascript_notice(engine, monkeypatch, text):
    monkeypatch.setattr(rail, "fetch_text", lambda **kw: fetched(f"<h1>{text}</h1>"))
    result = engine._do_fetch_url(URL)
    assert result.failure_reason == "js_required" and not result.web_grounded


@pytest.mark.parametrize("finish", ["length", "stop"])
def test_interrupted_or_malformed_request_never_reaches_trace(engine, monkeypatch, finish):
    from core.brain import brain_loop

    monkeypatch.setenv("MAEZ_RECALL_TRIAD_ENABLED", "0")
    text = 'TOOL_CALL: {"action":"fetch_url","params":{"url":"https://example.test/?token=hidden_value'
    response = SimpleNamespace(message=SimpleNamespace(content=text), finish_reason=finish)
    monkeypatch.setattr(brain_loop._llm_client, "chat", lambda **kw: response)
    turn = Mock()
    brain_loop.run_brain_loop("Can you read this?", action_engine=engine, get_pipeline=lambda: None,
                              user_id="fixture", model="fixture", max_iters=1, turn=turn)
    assert turn.llm_call.called and "hidden_value" not in repr(turn.mock_calls)
