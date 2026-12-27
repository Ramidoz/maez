"""Only a deliberate public query can cross the web search boundary."""
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core.search.searxng_client import FakeSearchBackend
from skills import web_search


@pytest.fixture
def provider(monkeypatch):
    backend = FakeSearchBackend(results=[
        {"title": "Accounting", "url": "https://example.test/stat", "content": "CPU counters"}
    ])
    detailed = backend.search_detailed

    def respond(query, max_results):
        return dict(detailed(query, max_results), backend="searxng")

    backend.search_detailed = respond
    monkeypatch.setattr(web_search, "sense_enabled", lambda: True)
    monkeypatch.setattr(web_search, "_sense_backend", lambda: backend)
    monkeypatch.setattr(web_search, "_cache", {})
    monkeypatch.setattr(web_search, "_last_search_status", None)
    monkeypatch.setattr(web_search, "_ddg_search", Mock(return_value={}))
    monkeypatch.setattr(web_search, "search_rss", Mock(return_value={}))
    return backend


@pytest.fixture
def engine(monkeypatch, tmp_path):
    from core.actions import action_engine as ae
    from core.learning import consequence_memory

    monkeypatch.setenv("MAEZ_EXECUTION_RECEIPTS_LOG", str(tmp_path / "receipts.jsonl"))
    monkeypatch.setenv("MAEZ_PROVENANCE_CLASS", "test")
    monkeypatch.setattr(consequence_memory, "DB_PATH", tmp_path / "consequences.db")
    monkeypatch.setattr(ae, "_quality_tracker", Mock())
    monkeypatch.setattr(ae, "_trust_tracker", Mock())
    monkeypatch.setattr(ae.action_logger, "handlers", [])
    monkeypatch.setattr(ae._covenant_logger, "handlers", [])
    return ae.ActionEngine()


@pytest.mark.parametrize("sense", [False, True])
@pytest.mark.parametrize("kind", ["unknown", "named_third_party", "owner_bond_relational"])
def test_nonpublic_subject_never_reaches_either_provider(provider, monkeypatch, sense, kind):
    monkeypatch.setattr(web_search, "sense_enabled", lambda: sense)
    result = web_search.search("private subject", subject_kind=kind)
    assert not provider.searched
    web_search._ddg_search.assert_not_called()
    assert result["refused"] == "subject_boundary"


@pytest.mark.parametrize("params", [
    {"query": {"text": "private message"}},
    {"query": ["private message"]},
    {"query": "private message", "subject_kind": "named_third_party"},
    {"query": "private message", "subject_kind": "unknown"},
])
def test_handler_does_not_coerce_data_or_discard_subject(provider, engine, params):
    engine._do_web_search(**params)
    assert not provider.searched


def test_ambient_nominations_keep_subject_and_provenance(engine, provider):
    from core.cognition.capability_router import route_nomination

    def nominate(**params):
        return route_nomination(
            nomination=SimpleNamespace(capability="web_search", params=params, producer_pass_id="fixture"),
            engine=engine, manifest_capabilities=("web_search",),
        )

    result = nominate(query="Linux CPU accounting", subject_kind="public_topic")
    assert provider.searched == ["Linux CPU accounting"]
    assert result.executed and result.trust_tier == "untrusted"
    assert result.provenance_source == "external_web"
    refused = nominate(query="private subject", subject_kind="named_third_party")
    assert not refused.executed and refused.failure_reason
    assert refused.authority_decision == "refused"
    assert not refused.result_text
    assert provider.searched == ["Linux CPU accounting"]


@pytest.mark.parametrize("query", [None, "Linux proc stat CPU accounting"])
def test_planner_chooses_query_or_done_and_can_retain_evidence(
    provider, engine, monkeypatch, tmp_path, query
):
    from core.brain import brain_loop
    from core.learning import ordinary_experience as oe
    from core.dispatcher.layer0 import Layer0Dispatcher
    from core.dispatcher.spec import ExternalSource
    from core.safety.action_receipts import planner_search_receipts
    from core.safety.self_claim_audit import check_action_narration_claims
    from tests.test_dispatcher_external_sources import _spec

    root = tmp_path / "notebook"
    root.mkdir(mode=0o700)
    monkeypatch.setenv("MAEZ_RECALL_TRIAD_ENABLED", "1")
    monkeypatch.setattr(brain_loop, "_dispatcher_index", lambda: None)
    monkeypatch.setattr(Layer0Dispatcher, "emit_spec", lambda *a, **kw: _spec(ExternalSource.WEB_SEARCH))
    monkeypatch.setattr(brain_loop, "_dispatcher_recall_adapters", lambda *a, **kw: {})
    fsm = Mock()
    fsm.apply_repair.side_effect = lambda **kw: kw["current_spec"]
    monkeypatch.setattr(brain_loop, "_dispatcher_repair_fsm", lambda: fsm)
    monkeypatch.setattr(oe, "runtime_scope", lambda lane, surface, sources, stage, **kw:
                        oe.Scope(oe.Vault(root), lane, surface, sources, stage=stage))
    frames = []

    def scripted_chat(**kwargs):
        frames.append((kwargs.get("experience"), kwargs["messages"]))
        text = "DONE"
        if len(frames) == 1 and query:
            text = "TOOL_CALL: " + json.dumps({"action": "web_search", "params": {"query": query}})
        return SimpleNamespace(message=SimpleNamespace(content=text), done_reason="stop")

    monkeypatch.setattr(brain_loop._llm_client, "chat", scripted_chat)
    result = brain_loop.run_brain_loop(
        "Look up the latest information if you need it.", action_engine=engine,
        get_pipeline=lambda: None, surface="telegram_surface", user_id="fixture",
        chat_id="fixture", model="fixture", return_structured=True, experience_owner=True,
        chat_history=[{"content": "owner: Could you keep this earlier question private?\nmaez: Yes."}],
    )
    assert provider.searched == ([query] if query else [])
    web_search.search_rss.assert_not_called()
    assert len(result.tool_calls) == int(bool(query))
    receipts = planner_search_receipts(result.tool_calls)
    flags = check_action_narration_claims(
        "I looked at the live web and here is what I found.",
        evidence_envelope={"tool_results": receipts},
    )
    assert bool(flags) == (query is None)
    assert "public_topic" in str(frames[0][1])
    assert "earlier question private" in str(frames[0][1])
    assert oe.Vault(root).read("owner") == []
    if query:
        receipt, = receipts
        assert receipt["status"] == "ok" and receipt["query"] == query
        assert receipt["tool_call_id"] == result.tool_calls[0]["call_id"]
        assert "CPU counters" not in str(receipt) and "https://" not in str(receipt)
        call, = result.tool_calls
        for invalid in ({"execution_completed": False}, {"authority_decision": "refused"},
                        {"execution_root_id": ""}, {"search_receipt": None}):
            assert not planner_search_receipts([dict(call, exec_state=dict(call["exec_state"], **invalid))])
        assert not planner_search_receipts([dict(call, call_id="different")])
        assert not planner_search_receipts([dict(call, name="fetch_url")])
        scope, messages = frames[-1]
        evidence = dict(scope.sources)["web_search_result_0"]
        assert "handler_receipt=recorded outcome=results" in evidence
        assert "claims=unverified" in evidence and "CPU counters" in evidence
        offer = scope.prepare(messages, max_tokens=16384)
        source_id = oe.source_id("web_search_result_0", evidence)
        assert offer.sources[source_id]["present"]
        assert offer.commit(
            {"op": "observe", "source": source_id, "text": "CPU counters"}, "a" * 64
        ) == "record_appended"
        records, _ = oe.read_view(oe.Vault(root).read("owner"))
        saved, = records.values()
        assert saved["kind"] == "external_claim_excerpt"
        assert saved["standing"] == "attributed_not_independently_verified"
        assert saved["source_lineage"][0]["kind"] == "web_search_result_0"
    else:
        assert receipts == []
        assert len(frames) == 1


@pytest.mark.parametrize("sense", ["0", "1"])
def test_telegram_does_not_offer_a_search_from_chat_or_probe_health(monkeypatch, sense):
    import asyncio
    from skills.surface.maez_adapter import MaezMessageHandler
    from core.brain.conversation_controller import ConversationController

    monkeypatch.setenv("MAEZ_SEARCH_COMMITMENT_ENABLED", "1")
    monkeypatch.setenv("MAEZ_SEARCH_AS_SENSE_ENABLED", sense)
    controller = ConversationController(memory=None, pipeline=None, daemon=None)
    handler = MaezMessageHandler.__new__(MaezMessageHandler)
    handler._search_commitment_controller = lambda: controller
    backend = Mock()
    backend.health.return_value = "healthy"
    handler._search_commitment_backend = lambda: backend
    message = asyncio.run(handler._try_search_commitment_intent(
        text="I love hearing the latest news about your day.", chat_id="fixture"
    ))
    assert message is None
    assert controller.get_search_offer("telegram_text", "fixture") is None
    backend.health.assert_not_called()
    backend.search.assert_not_called()


@pytest.mark.parametrize("script", ["cli.py", "gui.py"])
def test_desktop_action_dispatch_preserves_nonpublic_scope(script, engine, provider):
    # Load just the dispatch function. Importing the scripts reads owner configuration.
    import ast
    from pathlib import Path

    tree = ast.parse(Path(script).read_text())
    execute = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "_execute")
    namespace = {}
    exec(compile(ast.Module([execute], type_ignores=[]), script, "exec"), namespace)
    dispatch = namespace["_execute"]
    dispatch(engine, "web_search", {"query": "private", "subject_kind": "named_third_party"})
    dispatch(engine, "web_search", {"query": "Linux cpu"})
    assert provider.searched == ["Linux cpu"]


def test_public_results_are_distinct_from_a_successful_handler_with_no_data(provider, engine):
    for query, rows, status in (("real", [{"title": "page"}], "ok"), ("empty", [], "empty")):
        provider._results = rows
        result = engine.web_search(query, reasoning="fixture")
        assert result.success
        assert result.exec_state()["search_receipt"]["status"] == status
    provider._raises = RuntimeError("unavailable")
    failed = engine.web_search("down", reasoning="fixture")
    assert failed.exec_state()["search_receipt"]["status"] == "failed"
    refused = engine.web_search("private", reasoning="fixture", subject_kind="unknown")
    assert "search_receipt" not in refused.exec_state()


@pytest.mark.parametrize("extra", [
    {"subject_kind": "named_third_party"},
    {"arguments": {"subject_kind": "unknown"}},
])
def test_ambiguous_scope_cannot_be_dropped_during_parsing(extra):
    from core.brain.brain_loop import _parse_tool_call
    from core.cognition.capability_nomination import NominationRefused, parse_nomination

    blob = json.dumps({"action": "web_search", "params": {"query": "private"}, **extra})
    assert _parse_tool_call("TOOL_CALL: " + blob) is None
    assert _parse_tool_call(blob) is None
    with pytest.raises(NominationRefused):
        parse_nomination("TOOL_CALL: " + blob, manifest_capabilities=("web_search",),
                         producer_pass_id="ip_" + "1" * 16)


def test_public_search_status_comes_only_from_real_calls(provider, monkeypatch):
    from core.cognition import capability_card
    assert "unknown" in capability_card._web_sense_probe()
    assert not provider.searched
    web_search.search("CPU time")
    assert "healthy" in capability_card._web_sense_probe()
    observed, status = web_search._last_search_status
    monkeypatch.setattr(web_search, "_last_search_status", (observed - 31, status))
    assert "unknown" in capability_card._web_sense_probe()
    assert provider.searched == ["CPU time"]


def test_legacy_telegram_preserves_plain_transcript_and_carries_search_receipts(monkeypatch, provider, engine):
    from core import brain_loop
    from skills.telegram_voice import TelegramVoice

    bot = TelegramVoice.__new__(TelegramVoice)
    bot.actions = engine
    bot.authorized_user = 1
    monkeypatch.setenv("MAEZ_RECALL_TRIAD_ENABLED", "0")
    monkeypatch.setattr(bot, "_get_pipeline", lambda: None)
    answers = iter(['TOOL_CALL: {"action":"web_search","params":{"query":"CPU time"}}', "DONE"])
    monkeypatch.setattr(brain_loop._llm_client, "chat", lambda **kw: SimpleNamespace(
        message=SimpleNamespace(content=next(answers)), done_reason="stop"))
    receipts = []
    reply = bot._run_jarvis_loop("How is CPU accounting defined?", search_receipts=receipts)
    assert isinstance(reply, str) and "CPU counters" in reply
    assert provider.searched == ["CPU time"]
    assert len(receipts) == 1 and receipts[0]["status"] == "ok" and receipts[0]["tool_call_id"]


@pytest.mark.parametrize("surface", ["telegram_legacy", "gui"])
@pytest.mark.parametrize("status", ["ok", "empty", "failed"])
def test_surface_storage_respects_results_and_preserves_owner_words(monkeypatch, status, surface):
    from core.memory.turn_storage import store_surface_turn

    monkeypatch.setenv("MAEZ_SELF_CLAIM_HYGIENE_ENABLED", "1")
    memory = Mock()
    store_surface_turn(memory, source=surface, text="owner words", reply="reply",
                       chat_id="fixture", search_receipts=[{"status": status}])
    calls = memory.store_telegram.call_args_list
    assert calls[0].kwargs["provenance_source"] == "user_utterance"
    assert calls[0].kwargs["trust_tier"] == "lived"
    if status == "ok":
        assert len(calls) == 2
        assert "reply" not in calls[0].args[0]
        assert calls[1].kwargs["trust_tier"] == "untrusted"
        assert calls[1].kwargs["provenance_source"] == "self_web_claim"
        assert calls[0].kwargs["turn_link_id"] == calls[1].kwargs["turn_link_id"]
    else:
        assert len(calls) == 1
        assert calls[0].args[0] == "the owner asked: owner words\nMaez replied: reply"


def test_autonomous_cycle_executes_only_its_own_well_formed_nomination(engine, provider, monkeypatch, tmp_path):
    from core.cognition import capability_router as router
    from daemon.maez_daemon import MaezDaemon

    daemon = MaezDaemon.__new__(MaezDaemon)
    daemon.cycle_count = 5
    daemon.actions = engine
    response = SimpleNamespace(pass_id="ip_0123456789abcdef")
    path = tmp_path / "ambient.jsonl"
    monkeypatch.setattr(router, "_LIVE_SINK", path)
    monkeypatch.setenv(router.CAPABILITY_FLAG, "1")

    def route(text):
        return daemon._route_capability_nomination(text, response)

    assert route("I wonder what the latest news is. I might look it up.") is None
    assert not provider.searched
    chosen = route('TOOL_CALL: {"action":"web_search","params":{"query":"Linux CPU time","subject_kind":"public_topic"}}')
    assert chosen.executed and chosen.nominating_pass_id == response.pass_id
    assert "external_web" in daemon._capability_result_context and "CPU counters" in daemon._capability_result_context
    assert route('TOOL_CALL: {"action":"web_search","subject_kind":"unknown","params":{"query":"private"}}') is None
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    assert len(rows) == 2 and rows[-1]["authority_decision"] == "not_reached"
    assert provider.searched == ["Linux CPU time"]


@pytest.mark.parametrize("payload", [
    'TOOL_CALL: {"action":"web_search","subject_kind":"named_third_party","params":{"query":"private"}}',
    'TOOL_CALL: {"capability":"web_search","subject_kind":"unknown","params":{"query":"private"}}',
    'TOOL_CALL: {"name":"web_search","params":{"query":"private"},"arguments":{"subject_kind":"unknown"}}',
    'TOOL_CALL: {"action":"web_search","arguments":{"query":"private","subject_kind":"unknown"}}',
])
def test_autonomous_explore_rejects_ambiguous_search_scope(payload):
    from core.self_dev.autonomous_explore import parse_tool_call

    call, err = parse_tool_call(payload)
    assert call is None
    assert err == "ambiguous_search_call"


@pytest.mark.parametrize("text", [
    '<tool_call>web_search {"query":"private","params":{"subject_kind":"unknown"}}</tool_call>',
    'web_search({"query":"private","arguments":{"subject_kind":"named_third_party"}})',
])
def test_form2_and_form3_parsers_reject_nested_search_subject_kind(text):
    from core.brain.brain_loop import _parse_tool_call
    from core.cognition.capability_nomination import NominationRefused, parse_nomination

    assert _parse_tool_call(text) is None
    if "<tool_call>" in text:
        with pytest.raises(NominationRefused):
            parse_nomination(
                text,
                manifest_capabilities=("web_search",),
                producer_pass_id="ip_" + "2" * 16,
            )


def test_planner_web_search_writes_world_observation_and_feeds_thin_evidence_state(
    engine, provider, monkeypatch
):
    from core import llm_client
    from core.intake_bus import world_observation_lane
    from daemon import maez_daemon
    from tests.test_memory_integrity_invariant import DaemonHandleMessageContract

    provider._results = [{"title": "Short", "url": "https://example.test/short", "content": "Brief."}]
    res = engine.web_search("Linux proc stat", reasoning="fixture")
    assert res.success
    tool_call = {
        "name": "web_search",
        "params": {"query": "Linux proc stat"},
        "status": "ok",
        "call_id": res.execution_root_id,
        "output_summary": res.output,
        "exec_state": res.exec_state(),
    }

    helper = DaemonHandleMessageContract("test_handle_message_source_uses_audited_output")
    daemon = helper._build_daemon_for_handle_message()
    daemon.actions = engine

    captured = {}
    obs_calls = []

    def fake_chat(**kw):
        captured["messages"] = kw.get("messages") or []
        return SimpleNamespace(
            message=SimpleNamespace(content="The short page gives limited details about proc stat."),
            done_reason="stop",
        )

    monkeypatch.setenv("MAEZ_SEARCH_AS_SENSE_ENABLED", "1")
    monkeypatch.setenv("MAEZ_THIN_EVIDENCE_HONESTY_ENABLED", "1")
    monkeypatch.setenv("MAEZ_SELF_CLAIM_HYGIENE_ENABLED", "1")
    monkeypatch.setenv("MAEZ_EVIDENCE_PRECEDENCE_ENABLED", "1")
    monkeypatch.setenv("MAEZ_FOCUSED_COGNITION_ENABLED", "0")
    monkeypatch.setattr(llm_client, "chat", fake_chat)
    monkeypatch.setattr(
        world_observation_lane,
        "write_world_observation",
        lambda mem, **kw: obs_calls.append(kw) or "admitted",
    )

    with helper._handle_message_mock_stack(
        maez_daemon, captured, audit_side_effect=lambda text, **kw: text
    ):
        reply = daemon.handle_message(
            "What does Linux proc stat report?",
            source="telegram_surface",
            chat_id="c-obs",
            transcript="[JARVIS TRANSCRIPT]\n✓ web_search({})\n  → " + res.output,
            tool_calls=[tool_call],
        )
    assert reply
    assert len(obs_calls) == 1
    assert obs_calls[0]["query"] == "Linux proc stat"
    assert obs_calls[0]["diagnostic_id"] == f"exec_root:{res.execution_root_id}"
    assert any("Short" in t for t in obs_calls[0]["evidence_texts"])
    system_blob = "\n".join(
        m["content"] for m in captured["messages"] if m.get("role") == "system"
    )
    assert "EVIDENCE PRESENT THIS TURN." in system_blob
    assert "THIN" in system_blob


def test_combined_mode_local_memory_prevents_honest_empty_preemption(engine, provider, monkeypatch):
    from core import llm_client
    from core.routing import focused_cognition
    from daemon import maez_daemon
    from tests.test_memory_integrity_invariant import DaemonHandleMessageContract

    provider._results = []
    res = engine.web_search("unlikely zero hit query", reasoning="fixture")
    assert res.success
    exec_state = res.exec_state()
    exec_state["search_receipt"]["outcome"] = "zero_results"
    tool_call = {
        "name": "web_search",
        "params": {"query": "unlikely zero hit query"},
        "status": "ok",
        "call_id": res.execution_root_id,
        "output_summary": res.output,
        "exec_state": exec_state,
    }

    helper = DaemonHandleMessageContract("test_handle_message_source_uses_audited_output")
    daemon = helper._build_daemon_for_handle_message()
    daemon.actions = engine

    captured = {}
    honest_empty_called = []
    monkeypatch.setenv("MAEZ_FOCUSED_COGNITION_ENABLED", "0")
    monkeypatch.setattr(
        focused_cognition,
        "build_honest_empty_reply",
        lambda **kw: honest_empty_called.append(kw)
        or SimpleNamespace(reply="honest empty fallback", mode="deterministic_fallback", result=None, working_set=None, verdict=None),
    )
    monkeypatch.setattr(
        llm_client,
        "chat",
        lambda **kw: SimpleNamespace(
            message=SimpleNamespace(content="From our conversation, you drove to Las Vegas."),
            done_reason="stop",
        ),
    )

    with helper._handle_message_mock_stack(
        maez_daemon, captured, audit_side_effect=lambda text, **kw: text
    ):
        reply = daemon.handle_message(
            "Where did I say I drove?",
            source="telegram_surface",
            chat_id="c-comb",
            transcript="[JARVIS TRANSCRIPT]\n✓ web_search({})\n  → " + res.output,
            dispatcher_transcript="[memory evidence] Rohit drove to Las Vegas last night.",
            combined_mode=True,
            tool_calls=[tool_call],
        )
    assert reply and reply != "honest empty fallback"
    assert not honest_empty_called


def test_explicit_fetch_preserves_local_substrate_recall_when_search_deferred():
    from core.dispatcher.spec import (
        CompositionHint,
        CompositionSpec,
        ExternalSource,
        InventoryWitness,
        ProvenanceFraming,
        SourceAvailability,
        SubstrateSource,
    )
    from core.routing.routing_comprehension import without_web_search

    fresh_only = CompositionSpec(
        substrate_sources=[],
        external_sources=[ExternalSource.WEB_SEARCH],
        composition_hint=CompositionHint.FRESH_ONLY,
        provenance_framing=ProvenanceFraming.FRESH_ONLY,
        inventory_witness=InventoryWitness.PRESENT,
        source_availability={
            ExternalSource.WEB_SEARCH: SourceAvailability.EXECUTABLE_PRESENT,
            SubstrateSource.TELEGRAM_SEMANTIC: SourceAvailability.EXECUTABLE_PRESENT,
            SubstrateSource.LIVED_EPISODES: SourceAvailability.EXECUTABLE_PRESENT,
        },
        availability_limitations=[],
        freshness_window={"requested": "live"},
        trust_scope_union=None,
    )
    assert list(fresh_only.substrate_sources) == []
    deferred = without_web_search(
        fresh_only,
        fallback_substrates=(SubstrateSource.TELEGRAM_SEMANTIC, SubstrateSource.LIVED_EPISODES),
    )
    assert ExternalSource.WEB_SEARCH not in deferred.external_sources
    assert deferred.composition_hint is CompositionHint.SUBSTRATE_ONLY
    assert list(deferred.substrate_sources) == [
        SubstrateSource.TELEGRAM_SEMANTIC,
        SubstrateSource.LIVED_EPISODES,
    ]


def test_planner_fetch_url_marks_turn_web_grounded_without_spoofing_web_search(
    engine, monkeypatch
):
    from core.egress import external_fetch
    from core.memory.turn_storage import store_surface_turn
    from core.safety.action_receipts import (
        build_fetch_tool_result,
        has_action_receipt,
        planner_fetch_grounded,
    )

    fetched_ok = SimpleNamespace(
        ok=True, status_code=200,
        text="<html><body>External Linux docs content</body></html>",
        reason_codes=("public_lookup_allowed",),
    )
    monkeypatch.setattr(external_fetch, "fetch_text", lambda **kw: fetched_ok)
    res = engine.fetch_url("https://example.test/docs", reasoning="fixture")
    assert res.success
    assert res.exec_state().get("web_grounded") is True

    call_dict = {
        "name": "fetch_url",
        "params": {"url": "https://example.test/docs"},
        "status": "ok",
        "call_id": res.execution_root_id,
        "output_summary": res.output,
        "exec_state": res.exec_state(),
    }
    assert planner_fetch_grounded([call_dict]) is True

    fetch_receipt = build_fetch_tool_result(url="https://example.test/docs", ok=True, has_text=True, source="planner_fetch_url")
    assert has_action_receipt({"tool_results": [fetch_receipt]}, "web_search") is False
    assert has_action_receipt({"tool_results": [fetch_receipt]}, "fetch_url") is True

    monkeypatch.setenv("MAEZ_SELF_CLAIM_HYGIENE_ENABLED", "1")
    memory = Mock()
    store_surface_turn(
        memory,
        source="gui",
        text="check docs",
        reply="Docs say X",
        chat_id="gui",
        search_receipts=[fetch_receipt],
    )
    assert len(memory.store_telegram.call_args_list) == 2
    assert memory.store_telegram.call_args_list[1].kwargs["provenance_source"] == "self_web_claim"

    # Malformed receipt dict without 'status' must not raise KeyError
    memory2 = Mock()
    store_surface_turn(
        memory2,
        source="gui",
        text="hi",
        reply="hello",
        chat_id="gui",
        search_receipts=[{}],
    )
    assert len(memory2.store_telegram.call_args_list) == 1


def test_real_layer0_fresh_only_spec_preserves_substrates_on_defer_and_veto():
    from core.dispatcher.inventory import InventorySummary
    from core.dispatcher.layer0 import (
        Archetype,
        ArchetypeIndex,
        Layer0Dispatcher,
        _available_substrates,
        _source_anchor_candidates,
        _substrate_candidates,
    )
    from core.dispatcher.spec import (
        CompositionHint,
        ExternalSource,
        InventoryWitness,
        SourceAvailability,
        SubstrateSource,
    )
    from core.routing.routing_comprehension import (
        Decision,
        JudgeDecision,
        apply_web_search_veto,
        without_web_search,
    )

    class _ZeroEncoder:
        def encode(self, text):
            return [0.0, 0.0, 0.0]

    index = ArchetypeIndex(
        manifest_path="fixture",
        manifest_hash="h",
        encoder_model="zero",
        encoder_dimension=3,
        archetypes=[Archetype("A_EXPLICIT_SUBSTRATE_RECALL:000", "A_EXPLICIT_SUBSTRATE_RECALL", "a")],
        embeddings=[[0.0, 0.0, 0.0]],
    )
    inventory = InventorySummary(
        generated_at=0.0,
        inventory_witness=InventoryWitness.PRESENT,
        source_availability={
            ExternalSource.WEB_SEARCH: SourceAvailability.EXECUTABLE_PRESENT,
            SubstrateSource.TELEGRAM_SEMANTIC: SourceAvailability.EXECUTABLE_PRESENT,
            SubstrateSource.LIVED_EPISODES: SourceAvailability.EXECUTABLE_PRESENT,
        },
        availability_limitations=[],
    )
    spec = Layer0Dispatcher(index=index, encoder=_ZeroEncoder()).emit_spec(
        "search for the latest kernel notes",
        surface="telegram_surface",
        inventory=inventory,
    )
    assert spec.composition_hint is CompositionHint.FRESH_ONLY
    assert list(spec.substrate_sources) == []
    assert ExternalSource.WEB_SEARCH in spec.external_sources
    # Real Layer0 FRESH_ONLY specs contain ONLY WEB_SEARCH in source_availability.
    assert SubstrateSource.TELEGRAM_SEMANTIC not in spec.source_availability

    fallback = _available_substrates(
        inventory,
        _substrate_candidates(_source_anchor_candidates("search for the latest kernel notes")),
    )
    deferred = without_web_search(
        spec,
        fallback_substrates=fallback,
        fallback_availability=inventory.source_availability,
    )
    assert ExternalSource.WEB_SEARCH not in deferred.external_sources
    assert SubstrateSource.TELEGRAM_SEMANTIC in deferred.substrate_sources
    assert SubstrateSource.LIVED_EPISODES in deferred.substrate_sources

    veto = JudgeDecision(
        decision=Decision.THREAD_FOLLOWUP_ANSWERABLE,
        confidence=0.95,
        reason_code="fixture",
    )
    vetoed = apply_web_search_veto(
        spec,
        veto,
        fallback_substrates=fallback,
        fallback_availability=inventory.source_availability,
    )
    assert ExternalSource.WEB_SEARCH not in vetoed.external_sources
    assert SubstrateSource.TELEGRAM_SEMANTIC in vetoed.substrate_sources


@pytest.mark.parametrize("params_obj", [
    {"query": "private", "arguments": {"subject_kind": "named_third_party"}},
    {"query": "private", "params": {"params": {"subject_kind": "unknown"}}},
    {"query": "private", "meta": {"subject_kind": "owner_bond_relational"}},
    {"query": "private", "items": [{"subject_kind": "unknown"}]},
])
def test_recursive_nested_subject_kind_rejected_across_all_parsers_and_covenant_gate(
    engine, provider, params_obj
):
    import ast
    from pathlib import Path
    from core.actions.action_engine import ForbiddenActionError
    from core.brain.brain_loop import _parse_tool_call
    from core.cognition.capability_nomination import NominationRefused, parse_nomination
    from core.self_dev.autonomous_explore import parse_tool_call as explore_parse
    from skills.telegram_voice import _parse_tool_call as legacy_tg_parse

    form1 = "TOOL_CALL: " + json.dumps({"action": "web_search", "params": params_obj})
    form4 = "Thinking: " + json.dumps({"action": "web_search", "params": params_obj})
    form2 = f"<tool_call>web_search {json.dumps(params_obj)}</tool_call>"

    assert _parse_tool_call(form1) is None
    assert _parse_tool_call(form4) is None
    assert _parse_tool_call(form2) is None
    assert legacy_tg_parse(form1) is None
    assert explore_parse(form1)[0] is None
    with pytest.raises(NominationRefused):
        parse_nomination(form1, manifest_capabilities=("web_search",), producer_pass_id="ip_" + "3" * 16)
    with pytest.raises(NominationRefused):
        parse_nomination(form2, manifest_capabilities=("web_search",), producer_pass_id="ip_" + "3" * 16)

    for script in ("cli.py", "gui.py"):
        tree = ast.parse(Path(script).read_text())
        nodes = [
            n
            for n in tree.body
            if (isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "_TC_RE" for t in n.targets))
            or (isinstance(n, ast.FunctionDef) and n.name == "_parse_tool_call")
        ]
        ns = {"json": json, "re": __import__("re")}
        exec(compile(ast.Module(nodes, type_ignores=[]), script, "exec"), ns)
        assert ns["_parse_tool_call"](form1) is None

    # Defense in depth: covenant gate rejects nested subject_kind AND non-dict params.
    with pytest.raises(ForbiddenActionError):
        engine._covenant_gate("web_search", params_obj)
    with pytest.raises(ForbiddenActionError):
        engine._covenant_gate("web_search", ["not", "a", "dict"])
    assert not provider.searched


def test_planner_web_search_quality_handles_brackets_and_multi_search_aggregation(
    engine, provider, monkeypatch
):
    from core import llm_client
    from core.intake_bus import world_observation_lane
    from core.routing import attribution_render
    from daemon import maez_daemon
    from tests.test_memory_integrity_invariant import DaemonHandleMessageContract

    # 1. Query containing ']' must still trigger thin_evidence detection!
    provider._results = [{"title": "List", "url": "https://example.test/list", "content": "Short."}]
    res_bracket = engine.web_search("python list[int]", reasoning="fixture")
    assert res_bracket.success
    tc_bracket = {
        "name": "web_search",
        "params": {"query": "python list[int]"},
        "status": "ok",
        "call_id": res_bracket.execution_root_id,
        "output_summary": res_bracket.output,
        "exec_state": res_bracket.exec_state(),
    }

    helper = DaemonHandleMessageContract("test_handle_message_source_uses_audited_output")
    daemon = helper._build_daemon_for_handle_message()
    daemon.actions = engine
    captured = {}

    monkeypatch.setenv("MAEZ_SEARCH_AS_SENSE_ENABLED", "1")
    monkeypatch.setenv("MAEZ_THIN_EVIDENCE_HONESTY_ENABLED", "1")
    monkeypatch.setenv("MAEZ_EVIDENCE_PRECEDENCE_ENABLED", "1")
    monkeypatch.setenv("MAEZ_FOCUSED_COGNITION_ENABLED", "0")
    monkeypatch.setattr(world_observation_lane, "write_world_observation", lambda *a, **kw: "admitted")

    def fake_chat(**kw):
        captured["messages"] = kw.get("messages") or []
        return SimpleNamespace(message=SimpleNamespace(content="Short details."), done_reason="stop")

    monkeypatch.setattr(llm_client, "chat", fake_chat)
    with helper._handle_message_mock_stack(
        maez_daemon, captured, audit_side_effect=lambda text, **kw: text
    ):
        daemon.handle_message(
            "What is python list[int]?",
            source="telegram_surface",
            chat_id="c-bracket",
            transcript="[JARVIS TRANSCRIPT]\n✓ web_search({})\n  → " + res_bracket.output,
            tool_calls=[tc_bracket],
        )
    sys_blob = "\n".join(m["content"] for m in captured["messages"] if m.get("role") == "system")
    assert "THIN" in sys_blob

    # 2. Multi-search turn: thin search #1 + adequate search #2 -> turn is ADEQUATE (not THIN)
    #    and retain_receipt keeps an observation!
    provider._results = [
        {"title": "Doc 1", "url": "https://example.test/1", "content": "Detailed explanation of Linux proc stat user nice system idle iowait fields " * 4},
        {"title": "Doc 2", "url": "https://example.test/2", "content": "Complete kernel documentation covering context switches and ticks in procfs " * 4},
        {"title": "Doc 3", "url": "https://example.test/3", "content": "Kernel accounting internals for interrupt time, steal time, and guest ticks " * 4},
    ]
    res_rich = engine.web_search("linux procfs kernel docs", reasoning="fixture")
    assert res_rich.success
    tc_rich = {
        "name": "web_search",
        "params": {"query": "linux procfs kernel docs"},
        "status": "ok",
        "call_id": res_rich.execution_root_id,
        "output_summary": res_rich.output,
        "exec_state": res_rich.exec_state(),
    }
    captured2 = {}
    retained = []
    monkeypatch.setattr(attribution_render, "retain_receipt", lambda cid, **kw: retained.append(kw))
    with helper._handle_message_mock_stack(
        maez_daemon, captured2, audit_side_effect=lambda text, **kw: text
    ):
        daemon.handle_message(
            "Compare both",
            source="telegram_surface",
            chat_id="c-multi",
            transcript="[JARVIS TRANSCRIPT]\n✓ web_search({})\n  → " + res_bracket.output + "\n✓ web_search({})\n  → " + res_rich.output,
            tool_calls=[tc_bracket, tc_rich],
        )
    sys_blob2 = "\n".join(m["content"] for m in captured2["messages"] if m.get("role") == "system")
    assert "EVIDENCE PRESENT THIS TURN." in sys_blob2
    assert "THIN" not in sys_blob2
    assert retained and retained[-1]["observation"] is not None


def test_mixed_tool_date_addressed_turn_does_not_hit_dated_honesty_denial(
    engine, provider, monkeypatch
):
    from core.routing import focused_cognition
    from daemon import maez_daemon
    from tests.test_memory_integrity_invariant import DaemonHandleMessageContract

    provider._results = [
        {"title": "Release", "url": "https://example.test/rel", "content": "Detailed notes on December 14 release " * 5},
        {"title": "Docs", "url": "https://example.test/docs", "content": "More release details for December 14 " * 5},
    ]
    res = engine.web_search("december 14 release notes", reasoning="fixture")
    assert res.success
    tc_search = {
        "name": "web_search",
        "params": {"query": "december 14 release notes"},
        "status": "ok",
        "call_id": res.execution_root_id,
        "output_summary": res.output,
        "exec_state": res.exec_state(),
    }
    tc_read = {
        "name": "read_file",
        "params": {"path": "/home/rohit/notes.txt"},
        "status": "ok",
        "call_id": "a" * 32,
        "output_summary": "local notes",
        "exec_state": {
            "execution_root_id": "a" * 32,
            "authority_decision": "permitted",
            "execution_started": True,
            "execution_completed": True,
            "result_status": "success",
        },
    }

    helper = DaemonHandleMessageContract("test_handle_message_source_uses_audited_output")
    daemon = helper._build_daemon_for_handle_message()
    daemon.actions = engine
    captured = {}

    monkeypatch.setenv("MAEZ_RECALL_TRIAD_ENABLED", "1")
    monkeypatch.setenv("MAEZ_FOCUSED_COGNITION_ENABLED", "1")
    monkeypatch.setenv("MAEZ_EVIDENCE_PRECEDENCE_ENABLED", "1")
    focused_called = []
    monkeypatch.setattr(
        focused_cognition,
        "focused_synthesize",
        lambda ws, **kw: focused_called.append(ws)
        or SimpleNamespace(
            reply="On December 14 the release notes show X [E2].",
            finish_reason="stop",
            delivered_felt_chars=0,
            cited_ids=["E2"],
            rendered_reply="On December 14 the release notes show X.",
            receipt_reason="ok",
        ),
    )
    with helper._handle_message_mock_stack(
        maez_daemon, captured, audit_side_effect=lambda text, **kw: text
    ):
        reply = daemon.handle_message(
            "What happened on December 14, 2026?",
            source="telegram_surface",
            chat_id="c-dated",
            transcript="[JARVIS TRANSCRIPT]\n✓ web_search({})\n  → " + res.output,
            tool_calls=[tc_search, tc_read],
        )
    assert focused_called, "date-addressed mixed-tool turn must use focused synthesis instead of dated denial"
    assert "December 14" in reply


def test_opus_m1_sibling_alias_and_duplicate_subject_kind_fail_closed(engine, provider):
    import ast
    from pathlib import Path
    from core.actions.action_engine import ForbiddenActionError
    from core.brain.brain_loop import _parse_tool_call
    from core.cognition.capability_nomination import NominationRefused, parse_nomination
    from core.self_dev.autonomous_explore import parse_tool_call as explore_parse

    sibling_form1 = (
        'TOOL_CALL: {"action":"web_search","params":{"query":"Jane Doe address"},'
        '"meta":{"subject_kind":"named_third_party"}}'
    )
    alias_form1 = 'TOOL_CALL: {"action":"web_search","params":{"query":"Jane Doe","subjectKind":"named_third_party"}}'
    alias_form2 = '<tool_call>web_search {"query":"Jane Doe","subject-kind":"named_third_party"}</tool_call>'
    dup_form1 = (
        'TOOL_CALL: {"action":"web_search","params":{"query":"Jane Doe",'
        '"subject_kind":"named_third_party","subject_kind":"public_topic"}}'
    )
    dup_form2 = (
        '<tool_call>web_search {"query":"Jane Doe",'
        '"subject_kind":"named_third_party","subject_kind":"public_topic"}</tool_call>'
    )

    for raw in (sibling_form1, alias_form1, alias_form2, dup_form1, dup_form2):
        assert _parse_tool_call(raw) is None, f"brain_loop accepted: {raw}"
        with pytest.raises(NominationRefused):
            parse_nomination(raw, manifest_capabilities=("web_search",), producer_pass_id="ip_" + "4" * 16)

    for raw in (sibling_form1, alias_form1, dup_form1):
        assert explore_parse(raw)[0] is None, f"autonomous_explore accepted: {raw}"

    # Minor #4: unambiguous flat form with explicit public_topic IS accepted in autonomous_explore.
    flat_ok, flat_err = explore_parse(
        'TOOL_CALL: {"action":"web_search","query":"Linux procfs","subject_kind":"public_topic"}'
    )
    assert flat_err is None
    assert flat_ok == {"action": "web_search", "params": {"query": "Linux procfs", "subject_kind": "public_topic"}}

    # CLI and GUI reject sibling, alias, and duplicate keys too.
    for script in ("cli.py", "gui.py"):
        tree = ast.parse(Path(script).read_text())
        nodes = [
            n
            for n in tree.body
            if (isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "_TC_RE" for t in n.targets))
            or (isinstance(n, ast.FunctionDef) and n.name == "_parse_tool_call")
        ]
        ns = {"json": json, "re": __import__("re")}
        exec(compile(ast.Module(nodes, type_ignores=[]), script, "exec"), ns)
        for raw in (sibling_form1, alias_form1, dup_form1):
            assert ns["_parse_tool_call"](raw) is None, f"{script} accepted: {raw}"

    # Defense in depth: covenant gate rejects alias keys like subjectKind.
    with pytest.raises(ForbiddenActionError):
        engine._covenant_gate("web_search", {"query": "Jane Doe", "subjectKind": "named_third_party"})
    # Fullwidth Unicode alias key (NFKC) must also fail closed everywhere.
    fullwidth_key = "\uff53\uff55\uff42\uff4a\uff45\uff43\uff54_\uff4b\uff49\uff4e\uff44"
    fullwidth_form1 = (
        'TOOL_CALL: {"action":"web_search","params":{"query":"Jane Doe","'
        + fullwidth_key
        + '":"named_third_party"}}'
    )
    assert _parse_tool_call(fullwidth_form1) is None
    assert explore_parse(fullwidth_form1)[0] is None
    with pytest.raises(NominationRefused):
        parse_nomination(fullwidth_form1, manifest_capabilities=("web_search",), producer_pass_id="ip_" + "4" * 16)
    with pytest.raises(ForbiddenActionError):
        engine._covenant_gate("web_search", {"query": "Jane Doe", fullwidth_key: "named_third_party"})

    # Wrapper object shapes (Opus re-verify #1): outer subject_kind must never be stripped by Form 4 fallback.
    wrapper_form1 = (
        'TOOL_CALL: {"subject_kind":"third_party_person",'
        '"call":{"action":"web_search","params":{"query":"Jane Doe address"}}}'
    )
    wrapper_bare = (
        '{"subject_kind":"third_party_person",'
        '"call":{"action":"web_search","params":{"query":"Jane Doe address"}}}'
    )
    wrapper_unclosed = (
        '{"subject_kind":"third_party_person",'
        '"call":{"action":"web_search","params":{"query":"Jane Doe address"}}'
    )
    assert _parse_tool_call(wrapper_form1) is None
    assert _parse_tool_call(wrapper_bare) is None
    assert _parse_tool_call(wrapper_unclosed) is None
    assert explore_parse(wrapper_form1)[0] is None
    assert parse_nomination(wrapper_form1, manifest_capabilities=("web_search",), producer_pass_id="ip_" + "4" * 16) is None

    # Trailing object / declaration inside <tool_call> tag and after TOOL_CALL (Opus re-verify #2).
    trailing_tag = '<tool_call>web_search {"query":"Jane"} {"subject_kind":"third_party_person"}</tool_call>'
    trailing_tag_escaped = '<tool_call>web_search {"query":"Jane"} {"\\u0073ubject_kind":"third_party_person"}</tool_call>'
    trailing_tag_kv = '<tool_call>web_search {"query":"Jane"} subject_kind=third_party_person</tool_call>'
    trailing_form1 = 'TOOL_CALL: {"action":"web_search","params":{"query":"Jane"}} {"subject_kind":"third_party_person"}'
    trailing_quoted_kv = 'TOOL_CALL: {"action":"web_search","params":{"query":"Jane Doe address"}}, "subject_kind": "third_party_person"'
    trailing_squote_kv = "TOOL_CALL: {\"action\":\"web_search\",\"params\":{\"query\":\"Jane Doe address\"}}, 'subject_kind': 'third_party_person'"
    leading_prose_kv = 'subject_kind: third_party_person\nTOOL_CALL: {"action":"web_search","params":{"query":"Jane Doe address"}}'
    leading_array_form1 = 'TOOL_CALL: [{"subject_kind":"third_party_person"}, {"action":"web_search","params":{"query":"Jane Doe address"}}]'
    leading_array_bare = '[{"subject_kind":"third_party_person"}, {"action":"web_search","params":{"query":"Jane Doe address"}}]'
    leading_obj_bare = '{"subject_kind":"third_party_person"} {"action":"web_search","params":{"query":"Jane Doe address"}}'
    for raw in (trailing_tag, trailing_tag_escaped, trailing_tag_kv, trailing_form1, trailing_quoted_kv, trailing_squote_kv, leading_prose_kv):
        assert _parse_tool_call(raw) is None, f"brain_loop accepted declaration: {raw}"
        with pytest.raises(NominationRefused):
            parse_nomination(raw, manifest_capabilities=("web_search",), producer_pass_id="ip_" + "4" * 16)
    for raw in (leading_array_form1, leading_array_bare, leading_obj_bare):
        assert _parse_tool_call(raw) is None, f"brain_loop accepted leading declaration: {raw}"
    for raw in (trailing_form1, trailing_quoted_kv, trailing_squote_kv, leading_prose_kv):
        assert explore_parse(raw)[0] is None, f"autonomous_explore accepted declaration: {raw}"
    for script in ("cli.py", "gui.py"):
        tree = ast.parse(Path(script).read_text())
        nodes = [
            n
            for n in tree.body
            if (isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "_TC_RE" for t in n.targets))
            or (isinstance(n, ast.FunctionDef) and n.name == "_parse_tool_call")
        ]
        ns = {"json": json, "re": __import__("re")}
        exec(compile(ast.Module(nodes, type_ignores=[]), script, "exec"), ns)
        for raw in (fullwidth_form1, wrapper_form1, trailing_form1, trailing_quoted_kv, trailing_squote_kv, leading_prose_kv):
            assert ns["_parse_tool_call"](raw) is None, f"{script} accepted: {raw}"

    # Positive controls: clean prose after TOOL_CALL, prior completed JSON in Form 4,
    # and wrapped non-search calls still parse unchanged.
    clean_prose = 'TOOL_CALL: {"action":"web_search","params":{"query":"Linux kernel 6.14"}}\nChecking release notes.'
    assert _parse_tool_call(clean_prose) == {"action": "web_search", "params": {"query": "Linux kernel 6.14"}}
    assert explore_parse(clean_prose)[0] == {"action": "web_search", "params": {"query": "Linux kernel 6.14"}}
    clean_bare_after_obj = 'Earlier we saw {"x": 1}. Now: {"action":"web_search","params":{"query":"Linux kernel 6.14"}}'
    assert _parse_tool_call(clean_bare_after_obj) == {"action": "web_search", "params": {"query": "Linux kernel 6.14"}}
    wrapped_non_search = 'TOOL_CALL: {"tool":{"action":"read_file","params":{"path":"notes.txt"}}}'
    assert _parse_tool_call(wrapped_non_search) == {"action": "read_file", "params": {"path": "notes.txt"}}
    assert not provider.searched


def test_opus_m2_combined_mode_drops_contradictory_no_fresh_source_line_when_planner_searched(
    engine, provider, monkeypatch
):
    from core import llm_client
    from core.intake_bus import world_observation_lane
    from daemon import maez_daemon
    from tests.test_memory_integrity_invariant import DaemonHandleMessageContract

    res = engine.web_search("Linux kernel 6.14", reasoning="fixture")
    assert res.success
    tc = {
        "name": "web_search",
        "params": {"query": "Linux kernel 6.14"},
        "status": "ok",
        "call_id": res.execution_root_id,
        "output_summary": res.output,
        "exec_state": res.exec_state(),
    }
    disp = (
        "[memory evidence] Rohit mentioned kernel 6.14 earlier.\n"
        "[fresh validation] No fresh source was used for this answer; "
        "the substrate is not being framed as unreliable."
    )
    helper = DaemonHandleMessageContract("test_handle_message_source_uses_audited_output")
    daemon = helper._build_daemon_for_handle_message()
    daemon.actions = engine
    monkeypatch.setenv("MAEZ_FOCUSED_COGNITION_ENABLED", "0")
    monkeypatch.setattr(world_observation_lane, "write_world_observation", lambda *a, **kw: "admitted")

    # 1. Planner searched -> contradictory "No fresh source was used" line MUST be stripped.
    captured_searched = {}
    monkeypatch.setattr(
        llm_client,
        "chat",
        lambda **kw: captured_searched.setdefault("messages", kw.get("messages") or [])
        and SimpleNamespace(message=SimpleNamespace(content="Answered."), done_reason="stop"),
    )
    with helper._handle_message_mock_stack(
        maez_daemon, captured_searched, audit_side_effect=lambda text, **kw: text
    ):
        daemon.handle_message(
            "Any updates on kernel 6.14?",
            source="telegram_surface",
            chat_id="c-m2-search",
            transcript="[JARVIS TRANSCRIPT]\n✓ web_search({})\n  → " + res.output,
            dispatcher_transcript=disp,
            combined_mode=True,
            tool_calls=[tc],
        )
    sys_searched = "\n".join(m["content"] for m in captured_searched["messages"] if m.get("role") == "system")
    assert "No fresh source was used for this answer" not in sys_searched
    assert "Rohit mentioned kernel 6.14 earlier." in sys_searched

    # 2. Planner did NOT search -> "No fresh source was used" line MUST be kept.
    captured_quiet = {}
    with helper._handle_message_mock_stack(
        maez_daemon, captured_quiet, audit_side_effect=lambda text, **kw: text
    ):
        daemon.handle_message(
            "Any updates on kernel 6.14?",
            source="telegram_surface",
            chat_id="c-m2-quiet",
            transcript="",
            dispatcher_transcript=disp,
            combined_mode=True,
            tool_calls=[],
        )
    sys_quiet = "\n".join(m["content"] for m in captured_quiet["messages"] if m.get("role") == "system")
    assert "No fresh source was used for this answer" in sys_quiet

    # 3. Planner only called fetch_url (grounded) -> contradictory line MUST also be stripped.
    tc_fetch = {
        "name": "fetch_url",
        "params": {"url": "https://example.test/kernel"},
        "status": "ok",
        "call_id": "f" * 32,
        "output_summary": "Linux kernel 6.14 release notes text",
        "exec_state": {
            "execution_root_id": "f" * 32,
            "authority_decision": "permitted",
            "execution_started": True,
            "execution_completed": True,
            "result_status": "success",
            "web_grounded": True,
        },
    }
    captured_fetch = {}
    with helper._handle_message_mock_stack(
        maez_daemon, captured_fetch, audit_side_effect=lambda text, **kw: text
    ):
        daemon.handle_message(
            "Any updates on kernel 6.14?",
            source="telegram_surface",
            chat_id="c-m2-fetch",
            transcript="[JARVIS TRANSCRIPT]\n✓ fetch_url({})\n  → Linux kernel 6.14 release notes text",
            dispatcher_transcript=disp,
            combined_mode=True,
            tool_calls=[tc_fetch],
        )
    sys_fetch = "\n".join(m["content"] for m in captured_fetch["messages"] if m.get("role") == "system")
    assert "No fresh source was used for this answer" not in sys_fetch
    assert "Rohit mentioned kernel 6.14 earlier." in sys_fetch


def test_opus_m4_world_observation_uses_egress_diagnostic_id_or_namespaced_exec_root(
    engine, provider, monkeypatch
):
    from core.intake_bus import world_observation_lane
    from core.routing import attribution_render
    from core.safety.action_receipts import build_search_tool_result
    from core.search import searxng_client
    from core.search.searxng_client import SearxngBackend
    from daemon import maez_daemon
    from tests.test_memory_integrity_invariant import DaemonHandleMessageContract

    # 0. Real SearxngBackend carries external_fetch.request_id into organ["diagnostic_id"] and receipt.
    def fake_fetch_text(**kw):
        url = str(kw.get("url") or "")
        if "/config?" in url:
            body = json.dumps({"engines": [{"name": "duckduckgo", "enabled": True, "categories": ["general"]}]})
        else:
            body = json.dumps({"results": [{"title": "Procfs", "url": "https://example.test/proc", "content": "Docs"}], "unresponsive_engines": []})
        return SimpleNamespace(
            ok=True,
            text=body,
            status_code=200,
            reason_codes=[],
            server_timing="",
            request_id="egress-req-777",
        )

    monkeypatch.setattr(searxng_client.external_fetch, "fetch_text", fake_fetch_text)
    backend = SearxngBackend(base_url="http://127.0.0.1:8888", sleep=lambda _s: None)
    organ_rec = backend.search_detailed("Linux procfs", max_results=3)
    rows = organ_rec.get("results") or []
    assert len(rows) == 1
    assert organ_rec["diagnostic_id"] == "egress-req-777"
    rec_from_backend = build_search_tool_result(
        query="Linux procfs",
        result={
            "success": True,
            "result_count": len(rows),
            "results": rows,
            "source": "searxng",
            "organ": organ_rec,
        },
        source="planner_web_search",
    )
    assert rec_from_backend["diagnostic_id"] == "egress-req-777"

    # 1. When organ carries egress diagnostic_id, receipt preserves it verbatim.
    rec_with_diag = build_search_tool_result(
        query="Linux procfs",
        result={
            "success": True,
            "result_count": 1,
            "results": [{"title": "T", "snippet": "S"}],
            "source": "searxng",
            "organ": {"outcome": "results", "diagnostic_id": "egress-diag-999"},
        },
        source="planner_web_search",
    )
    assert rec_with_diag["diagnostic_id"] == "egress-diag-999"

    # 2. When backend has no egress diagnostic_id (fake/cache), daemon prefixes exec_root:
    #    so execution_root_id is never silently conflated with an egress diagnostic id.
    res = engine.web_search("Linux procfs", reasoning="fixture")
    tc = {
        "name": "web_search",
        "params": {"query": "Linux procfs"},
        "status": "ok",
        "call_id": res.execution_root_id,
        "output_summary": res.output,
        "exec_state": res.exec_state(),
    }
    helper = DaemonHandleMessageContract("test_handle_message_source_uses_audited_output")
    daemon = helper._build_daemon_for_handle_message()
    daemon.actions = engine
    obs_calls = []
    retained = []
    monkeypatch.setenv("MAEZ_SEARCH_AS_SENSE_ENABLED", "1")
    monkeypatch.setenv("MAEZ_FOCUSED_COGNITION_ENABLED", "0")
    monkeypatch.setattr(world_observation_lane, "write_world_observation", lambda mem, **kw: obs_calls.append(kw) or "admitted")
    monkeypatch.setattr(attribution_render, "retain_receipt", lambda cid, **kw: retained.append(kw))
    captured = {}
    with helper._handle_message_mock_stack(
        maez_daemon, captured, audit_side_effect=lambda text, **kw: text
    ):
        daemon.handle_message(
            "Explain procfs",
            source="telegram_surface",
            chat_id="c-m4",
            transcript="[JARVIS TRANSCRIPT]\n✓ web_search({})\n  → " + res.output,
            tool_calls=[tc],
        )
    assert obs_calls[-1]["diagnostic_id"] == f"exec_root:{res.execution_root_id}"
    assert retained[-1]["observation"]["diagnostic_id"] == f"exec_root:{res.execution_root_id}"
