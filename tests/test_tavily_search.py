"""Public-topic paid search. No provider, credentials or owner state required."""
from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from contextlib import nullcontext
from datetime import date
import json
import multiprocessing
import socket
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core.egress import external_fetch as rail
from core.infra import secrets
from core.search.searxng_client import SearchBackend
from skills import web_search as ws
from tests.test_deliberate_web_search import engine as engine
from tests.test_watchdog_standby_and_attention import (
    _Boundary, _assert_wake_credit, _call7, _reply7, live8 as live8, wake as wake,
)

KEY = "tvly-fixture-only"
ROW = {"title": "Ocean", "content": "Deep water", "url": "https://example.org/ocean",
       "score": 0.84, "published_date": "2026-12-04"}


@pytest.fixture
def http(monkeypatch, tmp_path):
    monkeypatch.setenv("MAEZ_CONFIG", str(tmp_path))
    monkeypatch.setenv("MAEZ_DATA", str(tmp_path))
    monkeypatch.setenv("MAEZ_SEARCH_BACKEND", "tavily")
    monkeypatch.setenv("MAEZ_EXTERNAL_FETCH_LOG", str(tmp_path / "diagnostics"))
    monkeypatch.delenv("MAEZ_SEARCH_AS_SENSE_ENABLED", raising=False)
    monkeypatch.setattr(secrets, "get_secret", lambda name: KEY if name == "TAVILY_API_KEY" else None)
    monkeypatch.setattr(ws, "_cache", {})
    monkeypatch.setattr("core.search.searxng_client.SearxngBackend._probe", Mock(side_effect=AssertionError("no probe")))
    monkeypatch.setattr(ws, "_last_search_status", None)
    monkeypatch.setattr(ws, "_TAVILY_BACKEND", None, raising=False)
    monkeypatch.setattr(ws, "_ddg_search", Mock(side_effect=AssertionError("no downgrade")))
    monkeypatch.setattr(rail, "_default_resolver", Mock(return_value=["93.184.216.34"]))
    from core.search.tavily_allowance import TavilyAllowance
    TavilyAllowance().provision()
    real_opener = rail._TAVILY_OPENER
    opener = Mock()
    monkeypatch.setattr(rail, "_TAVILY_OPENER", opener, raising=False)
    def reply(status=200, data=None):
        body = json.dumps(data if data is not None else {"results": [ROW]}).encode()
        opener.open.return_value = nullcontext(SimpleNamespace(
            status=status, read=lambda n: body[:n], headers={"Location": "https://elsewhere.test/"}
        ))
    reply()
    return SimpleNamespace(opener=real_opener, open=opener.open, reply=reply, dns=rail._default_resolver)


def test_authenticated_basic_search_and_private_diagnostics(http, tmp_path):
    assert hasattr(SearchBackend, "search_detailed")
    from core.search.tavily_client import TavilyBackend

    assert issubclass(TavilyBackend, SearchBackend)
    assert rail.build_fetch_registry().require_fetch_type("tavily_search").threat_model_class == "public_lookup"
    result = ws.search("submarine canyons", max_results=3, topic="news")
    http.open.assert_called_once()
    request = http.open.call_args.args[0]
    assert request.full_url == "https://api.tavily.com/search"
    assert request.get_method() == "POST"
    assert request.get_header("Authorization") == "Bearer " + KEY
    assert request.get_header("Content-type") == "application/json"
    assert KEY.encode() not in request.data
    payload = json.loads(request.data)
    assert payload["query"] == "submarine canyons" and payload["max_results"] == 3
    assert payload["topic"] == "news" and payload["include_answer"] is False
    assert payload["search_depth"] == "basic" and not payload.get("auto_parameters")
    organ = result["organ"]
    assert organ["schema"] == "search-organ-outcome-v1"
    assert organ["backend"] == result["source"] == "tavily"
    assert organ["outcome"] == "results" and organ["reason"] is None
    provider, = organ["providers"]
    assert provider["name"] == "tavily" and provider["status"] == "returned_results"
    assert provider["results"] == organ["result_count"] == 1 and provider["latency_ms"] >= 0
    assert result["results"][0]["published_date"] == ROW["published_date"]
    assert result["results"][0]["score"] == ROW["score"]
    assert result["results"][0]["snippet"] == ROW["content"]
    assert organ["budget"]["monthly_used"] == 1
    log = (tmp_path / "diagnostics").read_text()
    assert json.loads(log)["request_id"] == organ["diagnostic_id"]
    for value in (KEY, "submarine canyons", ROW["content"]):
        assert value not in log + str(organ["budget"])


@pytest.mark.parametrize("status,data,reason", [
    (401, {}, "auth_failed"), (403, {}, "auth_failed"), (429, {}, "rate_limited"),
    (503, {}, "backend_unreachable"), (302, {}, "backend_redirect_refused"),
    (307, {}, "backend_redirect_refused"), (200, {}, "backend_invalid_response"),
    (200, {"results": [], "detail": "out of credits"}, "backend_invalid_response"),
    (200, {"results": [dict(ROW, content=" ")]}, "backend_invalid_response"),
    (200, {"results": [dict(ROW, score=float("nan"))]}, "backend_invalid_response"),
    (200, {"results": [None]}, "backend_invalid_response"),
    (200, {"results": [], "error": "down"}, "backend_invalid_response"),
    (200, {"results": [dict(ROW, content=KEY)]}, "backend_invalid_response"),
    (None, None, "backend_unreachable"),
])
def test_failure_never_becomes_empty_or_exposes_secret(http, status, data, reason, caplog, tmp_path):
    if status is None:
        http.open.side_effect = TimeoutError(KEY)
    else:
        http.reply(status, dict(data, detail=KEY) if status != 200 else data)
    out = ws.search("tides")
    assert not out["success"] and out["organ"]["outcome"] == "unavailable"
    assert out["organ"]["reason"] == reason
    text = ws.format_for_context(out)
    assert reason in text and "No results found" not in text
    assert KEY not in str(out) + text + caplog.text + (tmp_path / "diagnostics").read_text()
    http.open.assert_called_once()


def test_confirmed_zero_and_backend_specific_passive_health(http, monkeypatch):
    from core.cognition.capability_card import _web_sense_probe
    from core.infra.runtime_services import runtime_services_snapshot

    backend = ws._sense_backend()
    assert backend.health() != "healthy"
    assert "tavily" in _web_sense_probe()
    http.open.assert_not_called()
    http.reply(data={"results": []})
    result = ws.search("absent")
    assert result["organ"]["outcome"] == "zero_results"
    assert result["organ"]["providers"][0]["status"] == "responded_empty"
    assert "zero_results" in ws.format_for_context(result)
    assert backend.health() == "healthy"
    units, ports = Mock(return_value={"active_state": "active"}), Mock(return_value=True)
    snap = runtime_services_snapshot(unit_probe=units, port_probe=ports,
        http_json=Mock(return_value={"ok": True}), model_alias=lambda **kw: "fixture")
    assert snap["services"]["search_body"]["contract"]["backend"] == "tavily"
    assert "maez-searxng" not in str(units.call_args_list)
    assert "8888" not in str(ports.call_args_list)
    http.open.assert_called_once()
    monkeypatch.setattr(secrets, "get_secret", lambda name: None)
    assert backend.health() == "down"
    assert ws.search("absent")["organ"]["reason"] == "missing_credentials"
    http.open.assert_called_once()


def test_selector_cache_and_private_scope(http, monkeypatch):
    from core.search.searxng_client import FakeSearchBackend
    assert ws.search("tides", subject_kind="named_third_party")["refused"] == "subject_boundary"
    assert ws._sense_backend().search_detailed("x", subject_kind="unknown")["reason"] == "subject_boundary"
    http.dns.assert_not_called()
    assert ws.search("tides")["source"] == "tavily"
    monkeypatch.setenv("MAEZ_SEARCH_BACKEND", "bogus")
    assert ws.search("tides")["organ"]["reason"] == "invalid_backend"
    monkeypatch.setenv("MAEZ_SEARCH_BACKEND", "searxng")
    fake = FakeSearchBackend()
    monkeypatch.setattr(ws, "_sense_backend", lambda: fake)
    assert ws.search("tides")["source"] == "searxng"
    assert fake.searched == ["tides"]
    http.open.assert_called_once()


def _reserve(path):
    from core.search.tavily_allowance import TavilyAllowance
    return TavilyAllowance(path).reserve(autonomous=True)["reason"]


def test_daily_and_monthly_concurrency_and_rollover(tmp_path):
    from core.search.tavily_allowance import TavilyAllowance
    path = tmp_path / "allowance.db"
    ledger = TavilyAllowance(path)
    ledger.provision()
    with ThreadPoolExecutor(12) as pool:
        reasons = list(pool.map(_reserve, [path] * 60))
    assert reasons.count(None) == 50
    assert reasons.count("daily_budget_exhausted") == 10
    assert path.stat().st_mode & 0o777 == 0o600
    for _ in range(2448):
        assert ledger.reserve(autonomous=False)["reason"] is None
    # Foreground can still race for the final two credits across processes.
    with ProcessPoolExecutor(3, mp_context=multiprocessing.get_context("spawn")) as pool:
        calls = [pool.submit(ledger.reserve, autonomous=False) for _ in range(6)]
        assert sum(c.result()["reason"] is None for c in calls) == 2
    assert ledger.reserve(autonomous=False)["reason"] == "monthly_budget_exhausted"
    assert ledger.status(autonomous=False)["monthly_used"] * 8 == 20_000
    assert TavilyAllowance(path, today=lambda: date(2099, 1, 1)).status(autonomous=True)["monthly_used"] == 0


def test_revoke_persists_across_instances_before_dns_even_on_cache_hit(http):
    from core.search.tavily_allowance import TavilyAllowance
    assert ws.search("tides")["success"]
    TavilyAllowance().revoke()
    http.dns.reset_mock()
    assert ws._sense_backend().health() == "down"
    for q in ("tides", "another"):
        result = ws.search(q)
        assert result["organ"]["reason"] == "allowance_revoked"
        assert "allowance_revoked" in ws.format_for_context(result)
    http.dns.assert_not_called()
    http.open.assert_called_once()


def test_accounting_releases_unsent_but_keeps_ambiguous_request(http):
    from core.search.tavily_allowance import TavilyAllowance
    http.dns.return_value = ["127.0.0.1"]
    assert ws.search("private endpoint")["organ"]["outcome"] == "unavailable"
    http.open.assert_not_called()
    assert TavilyAllowance().status(autonomous=True)["monthly_used"] == 0
    http.dns.return_value = ["93.184.216.34"]
    http.open.side_effect = TimeoutError(KEY)
    assert ws.search("lost response")["organ"]["reason"] == "backend_unreachable"
    assert TavilyAllowance().status(autonomous=True)["monthly_used"] == 1


@pytest.mark.parametrize("surface", ["telegram_surface", "cockpit"])
def test_owner_planner_but_no_tool_argument_can_bypass_daily_limit(http, engine, monkeypatch, surface):
    from core.brain import brain_loop
    from core.search.tavily_allowance import TavilyAllowance
    ledger = TavilyAllowance()
    for _ in range(50):
        ledger.reserve(autonomous=True)
    output = engine._do_web_search("same", autonomous=False, foreground=True, owner=True)
    assert "daily_budget_exhausted" in output
    http.dns.assert_not_called()
    replies = iter(['TOOL_CALL: {"action":"web_search","params":{"query":"owner topic"}}', "DONE"])
    monkeypatch.setattr(brain_loop._llm_client, "chat", lambda **kw:
                        SimpleNamespace(message=SimpleNamespace(content=next(replies)), done_reason="stop"))
    brain_loop.run_brain_loop("Check the tides", action_engine=engine, get_pipeline=lambda: None,
        surface=surface, user_id="fixture", chat_id="fixture", model="fixture",
        experience_owner=True, return_structured=True)
    http.open.assert_called_once()
    assert ledger.status(autonomous=False)["monthly_used"] == 51
    assert "daily_budget_exhausted" in engine._do_web_search("new")


@pytest.mark.parametrize("case", ["results", "zero_results", "auth_failed", "backend_unreachable",
                                   "daily_budget_exhausted", "monthly_budget_exhausted",
                                   "allowance_revoked", "missing_credentials", "backend_invalid_response", "refused"])
def test_tavily_real_wake_credit_requires_returned_evidence(http, engine, wake, monkeypatch, case):
    from core.cognition import capability_router as cr
    from core.search.tavily_allowance import TavilyAllowance
    d, chat, *_ = wake
    params = {"query": "ocean", "subject_kind": "public_topic"}
    if case == "refused":
        params["subject_kind"] = "unknown"
    elif case == "missing_credentials":
        monkeypatch.setattr(secrets, "get_secret", lambda name: None)
    elif case == "allowance_revoked":
        TavilyAllowance().revoke()
    elif case.endswith("budget_exhausted"):
        ledger = TavilyAllowance()
        daily = case.startswith("daily")
        for _ in range(50 if daily else 2500):
            ledger.reserve(autonomous=daily)
    elif case == "auth_failed":
        http.reply(401)
    elif case == "backend_unreachable":
        http.open.side_effect = TimeoutError()
    elif case == "backend_invalid_response":
        http.reply(data={"success": False, "results": [ROW]})
    elif case == "zero_results":
        http.reply(data={"results": []})
    receipt = cr.route_nomination(
        nomination=SimpleNamespace(capability="web_search", params=params, producer_pass_id="test"),
        engine=engine, manifest_capabilities=["web_search"])
    if case != "refused":
        assert receipt.public_status == (case if case in ("results", "zero_results") else "unavailable", False, 0)
        assert case in receipt.result_text
    assert cr.nomination_ok(receipt) == (case == "results")
    d._route_capability_nomination.return_value = receipt
    chat.side_effect = [_reply7(_call7("web_search", **params)), _reply7("<final>Done.\nHEARTBEAT_OK</final>")]
    with pytest.raises(_Boundary):
        d._loop()
    _assert_wake_credit(wake, observed=case == "results")


def test_source_operation_boundaries():
    from core.governance import operator_user_boundary as s7
    def classify(source, operation, subject="public_topic"):
        return s7.derive_work_class(action="source.consume_metered",
            params={"source": source, "operation": operation, "subject_kind": subject})
    assert classify("TAVILY_SEARCH", "public_topic_search") == "metered_external_resource_use"
    for args in [("TAVILY_SEARCH", "self_dev.propose_tests"),
                 ("TAVILY_SEARCH", "frontier_investigate"),
                 ("FRONTIER_CONSULT", "public_topic_search"),
                 ("TAVILY_SEARCH", "public_topic_search", "owner_self"),
                 ("TAVILY_SEARCH", "install"), ("TAVILY_SEARCH", "write")]:
        assert classify(*args) == "undeterminable_work_class"


def test_search_credential_is_private_to_daemon(tmp_path, monkeypatch):
    monkeypatch.setattr(secrets, "_LAST_REPORT", secrets._LAST_REPORT)
    local = tmp_path / "secrets.local.env"
    local.write_text("TAVILY_API_KEY=" + KEY)
    env = {}
    report = secrets.load_secrets_for_process(required=set(), optional=set(secrets.DAEMON_SECRET_NAMES),
        fallback_file=local, populate_environ=True, environ=env)
    assert secrets.get_secret("TAVILY_API_KEY") == KEY
    assert "TAVILY_API_KEY" not in env and KEY not in repr(report)
    assert "TAVILY_API_KEY" not in secrets.SECRET_NAMES


def test_revocation_during_preflight_cancels_request(http):
    from core.search.tavily_allowance import TavilyAllowance
    def revoke(host):
        TavilyAllowance().revoke()
        return ["93.184.216.34"]
    http.dns.side_effect = revoke
    assert ws.search("tides")["organ"]["reason"] == "allowance_revoked"
    http.open.assert_not_called()


def test_typed_unavailability_dominates_contradictory_observation():
    from core.cognition.capability_router import observation_ok
    assert not observation_ok("web_search", "looks successful", web_observed=True,
                              public_status=("unavailable", False, 0))


def test_unset_backend_and_sense_preserve_legacy_cache(monkeypatch):
    monkeypatch.delenv("MAEZ_SEARCH_BACKEND", raising=False)
    monkeypatch.delenv("MAEZ_SEARCH_AS_SENSE_ENABLED", raising=False)
    monkeypatch.setattr(ws, "_cache", {})
    fetch = Mock(return_value=SimpleNamespace(ok=True, text='{"Abstract":"local fixture"}'))
    monkeypatch.setattr(rail, "fetch_text", fetch)
    assert ws.search("ocean") == ws.search("ocean")
    fetch.assert_called_once()


def test_missing_ledger_never_authorizes_or_resets_revocation(http, monkeypatch, tmp_path):
    from core.search.tavily_allowance import TavilyAllowance
    monkeypatch.setenv("MAEZ_DATA", str(tmp_path / "new-location"))
    ledger = TavilyAllowance()
    assert ws._sense_backend().health() == "down"
    assert ws.search("ocean")["organ"]["reason"] == "allowance_unavailable"
    assert not ledger.path.exists()
    ledger.provision()
    ledger.revoke()
    with pytest.raises(FileExistsError):
        ledger.provision()
    assert ws.search("tides")["organ"]["reason"] == "allowance_revoked"
    http.dns.assert_not_called()
    http.open.assert_not_called()


def test_passive_readiness_is_distinct_from_recent_success_and_dns_failure(http):
    assert ws.recent_search_status(30) == "unknown"
    assert ws.search("ocean")["success"]
    assert ws.recent_search_status(0) == "unknown"
    assert ws.recent_search_status(30) == "healthy"
    http.dns.return_value = []
    assert ws.search("tides")["organ"]["reason"] == "backend_unreachable"
    assert ws.recent_search_status(30) == "degraded"
    http.open.assert_called_once()


def test_telemetry_failure_preserves_dispatched_request(http, monkeypatch):
    monkeypatch.setattr(rail, "_write_diagnostic", Mock(side_effect=OSError(KEY)))
    report = ws.search("ocean")["organ"]
    assert report["reason"] == "diagnostic_unavailable"
    assert report["diagnostic_id"] and report["budget"]["monthly_used"] == 1
    assert report["providers"][0]["status"] == "error"
    assert KEY not in str(report)
    http.open.assert_called_once()


def test_real_opener_never_follows_redirect(http, monkeypatch):
    from io import BytesIO
    from urllib.request import HTTPSHandler
    from urllib.response import addinfourl

    seen = []
    def respond(self, request):
        seen.append(request.full_url)
        return addinfourl(BytesIO(), {"Location": "https://elsewhere.test/"}, request.full_url, 302)
    monkeypatch.setattr(rail, "_TAVILY_OPENER", http.opener)
    monkeypatch.setattr(HTTPSHandler, "https_open", respond)
    assert ws.search("ocean")["organ"]["reason"] == "backend_redirect_refused"
    assert seen == ["https://api.tavily.com/search"]


def test_paid_inventory_does_not_respond_to_foreign_grant(http):
    from core.dispatcher.inventory import InventoryRegistry, SourceAvailability
    from core.dispatcher.spec import ExternalSource
    source = ExternalSource.TAVILY_SEARCH
    def availability(context):
        return InventoryRegistry().summarize([source], paid_context=context).source_availability[source]
    assert availability("frontier-card") == SourceAvailability.AUTHORIZATION_REQUIRED
    assert availability("public_topic_search") == SourceAvailability.EXECUTABLE_PRESENT
    http.dns.assert_not_called()


def test_news_topic_reaches_provider_from_action(http, engine):
    assert "Published: 2026-12-04" in engine._do_web_search("ocean", topic="news")
    assert json.loads(http.open.call_args.args[0].data)["topic"] == "news"


def test_paid_diagnostic_error_is_part_of_closed_vocabulary():
    from core.search.searxng_client import UNAVAILABLE_REASONS
    assert "diagnostic_unavailable" in UNAVAILABLE_REASONS


def test_nomination_keeps_news_and_result_limit_but_cannot_set_authority(http, engine):
    from core.cognition.capability_router import route_nomination
    params = {"query": "ocean", "subject_kind": "public_topic", "topic": "news", "max_results": 2, "foreground": True}
    route_nomination(nomination=SimpleNamespace(capability="web_search", params=params, producer_pass_id="test"),
                     engine=engine, manifest_capabilities=["web_search"])
    payload = json.loads(http.open.call_args.args[0].data)
    assert payload["topic"] == "news" and payload["max_results"] == 2
    from core.search.tavily_allowance import TavilyAllowance
    assert TavilyAllowance().status(autonomous=True)["daily_autonomous_used"] == 1


def test_paid_get_or_generic_post_cannot_use_search_authority(http):
    opener = Mock()
    for kind, method in (("tavily_search", "GET"), ("web_search", "POST")):
        result = rail.fetch_text(fetch_type=kind, method=method, caller="fixture",
                                 url="https://api.tavily.com/search", opener=opener)
        assert not result.ok and result.reason_codes == ("method_not_allowed",)
    opener.assert_not_called()
    http.dns.assert_not_called()


@pytest.mark.parametrize("topic", [[], "other"])
def test_invalid_topic_fails_before_cache_or_budget(http, topic):
    assert ws.search("ocean", topic=topic)["organ"]["reason"] == "invalid_query"
    http.dns.assert_not_called()


@pytest.mark.parametrize("surface", ["nomination", "continuation"])
@pytest.mark.parametrize("subject", [{}, {"subject_kind": "named_third_party"}])
def test_ambient_search_requires_explicit_public_kind(http, engine, surface, subject):
    from core.cognition import capability_discovery as discovery, capability_router as router
    params = {"query": "ocean currents", **subject}
    if surface == "nomination":
        receipt = router.route_nomination(
            nomination=SimpleNamespace(capability="web_search", params=params, producer_pass_id="fixture"),
            engine=engine, manifest_capabilities=["web_search"])
        assert not receipt.executed and not router.nomination_ok(receipt)
        assert receipt.failure_reason and receipt.authority_decision == "refused"
    else:
        with pytest.raises(discovery.SelectionRefused):
            discovery.dispatch_selected(engine, "web_search", params, mode="ambient")
    http.dns.assert_not_called()
    http.open.assert_not_called()


@pytest.mark.parametrize("query", [
    "where does Jane Doe live", "JANE_DOE home address", "about Alex Chen",
    "where does Jo\u200bhn Smith live", "where does shore finch live",
    "look up someone@example.org", "call +1 (202) 555-0123", "someone%40example.org",
    "memory_id_42", "notes in /home/owner/private", "key " + "a" * 36,
])
def test_false_public_label_refused_at_cache_and_paid_rail(http, tmp_path, query):
    from core.memory.entity_index import EntityIndex

    (tmp_path / "entity_aliases.local.yaml").write_text(
        "entities:\n  - canonical_name: Jane Doe\n    kind: person\n    aliases: [Alex Chen]\n")
    with EntityIndex(tmp_path / "memory" / "entity_index.db") as ix:
        ix.upsert_entity("John Smith", kind="person", aliases=["shore finch"])
    _assert_private_before_cache_and_egress(http, query)


@pytest.mark.parametrize("source", ["yaml", "sqlite"])
@pytest.mark.parametrize("field", ["canonical", "alias"])
@pytest.mark.parametrize("stored,query", [
    ("Jamie Reed Ⅲ", "Jamie Reed Ⅲ"), ("Jamie Reed Ⅲ", "Jamie Reed III"),
    ("Ｋｅｉ Ｓａｔｏ", "Ｋｅｉ Ｓａｔｏ"), ("Ｋｅｉ Ｓａｔｏ", "Kei Sato"),
    ("Ｋｅｉ＿Ｓａｔｏ", "Kei Sato"),
    ("Ja\u200bmie Reed Ⅲ", "Jamie_Reed_III"), ("Ｋｅｉ Ｓａｔｏ", "Kei\u200b_Sato"),
])
def test_unicode_person_refused_before_cache_and_egress(http, tmp_path, source, field, stored, query):
    from core.memory.entity_index import EntityIndex

    name, aliases = (stored, []) if field == "canonical" else ("Fixture Person", [stored])
    if source == "yaml":
        (tmp_path / "entity_aliases.local.yaml").write_text(
            f"entities:\n  - canonical_name: {name}\n    kind: person\n    aliases: {json.dumps(aliases)}\n")
    else:
        with EntityIndex(tmp_path / "memory" / "entity_index.db") as ix:
            ix.upsert_entity(name, kind="person", aliases=aliases)
    _assert_private_before_cache_and_egress(http, f"where does {query} live")


def _assert_private_before_cache_and_egress(http, query):
    from core.search.tavily_allowance import TavilyAllowance

    ws._cache[("tavily", query.lower(), 5, "general")] = {
        "result": {"success": True}, "timestamp": ws.time.time(),
    }
    result = ws.search(query, subject_kind="public_topic")
    paid, _ = rail.post_tavily_search(query=query, subject_kind="public_topic", max_results=5, topic="news")
    assert result.get("refused") == "subject_boundary"
    assert not paid.ok and paid.reason_codes == ("subject_boundary",)
    assert TavilyAllowance().status(autonomous=True)["monthly_used"] == 0
    http.dns.assert_not_called()
    http.open.assert_not_called()


def test_public_label_cannot_override_person_alias(http, tmp_path, monkeypatch):
    from core.memory.entity_index import EntityIndex
    monkeypatch.setenv("MAEZ_CONFIG", str(tmp_path))
    (tmp_path / "entity_aliases.local.yaml").write_text(
        "entities:\n  - canonical_name: Qwertina\n    kind: person\n    aliases: [zylx]\n")
    with EntityIndex(tmp_path / "memory" / "entity_index.db") as ix:
        ix.upsert_entity("Lorin", kind="person", aliases=["shore finch"])
        ix.upsert_entity("Linux", kind="project")
    for q in ("about ZYLX", "qwertina", "about SHORE finch", "lorin"):
        assert ws.search(q, subject_kind="public_topic").get("refused") == "subject_boundary"
    http.open.assert_not_called()
    assert ws.search("Linux CPU accounting", subject_kind="public_topic")["success"]


@pytest.mark.parametrize("query", [
    "Quantum Mechanics", "Climate Change", "Python Documentation", "World News", "Black Holes",
    "Solar Eclipse", "IPv6 address", "memory address in C", "how to address climate change",
    "ocean circulation research", "Python asyncio docs", "New York weather", "Python Software Foundation",
    "IPv6 address format", "email security best practices", "NASA Mars mission news", "Linux CPU accounting",
    # Complete the original 38 public controls, preserving case variants.
    "climate change", "quantum mechanics", "Great Lakes", "Python Docs", "New York", "United Nations",
    "James Webb Space Telescope discoveries", "latest lunar eclipse news", "SQLite transaction isolation documentation",
    "how does IP address allocation work", "what is a MAC address", "email address validation in Python",
    "mobile phone recycling programs", "contact tracing research", "mobile network coverage maps",
    "phone number formatting in JavaScript", "current news about global supply chains",
    "electric vehicles market news", "neutron star collisions", "C++ smart pointer documentation",
    "Python 3.14 release notes",
    "OAuth token standard", "API key best practices", "NASA Mars mission",
    "RFC 6750 bearer token", "What is a bearer token?", "bearer bonds explained",
    "password: token glossary", "Authorization: header syntax", "Set-Cookie: header syntax",
    "What is a secret: explained", "api key: best practices", "private key: how to generate",
    "SyntaxError: Unexpected token: punc (.)",
    "OAuth error invalid_token: The access token expired",
    "HTTP cookie: SameSite explained",
    "OAuth access_token: what is it",
    "ssh passphrase: how to change it",
    "CSRF token: OWASP cheat-sheet guide",
    "password: NIST SP 800-63B guidelines",
    "vault: permission denied reading secret: kv v2",
    "cookie: SameSite=Lax meaning",
    "access_token: JWT or opaque",
    "print_token: C++ example",
    "http cookie: explained",
    "The Secret: Dare to Dream film", "Victoria's Secret: company history",
    '"The Secret": Dare to Dream film',
    "what is a token: NLP tokenization explained", "password: best practices",
    "https://en.wikipedia.org/wiki/The_Secret:_Dare_to_Dream",
])
def test_public_topic_control_reaches_provider(http, query):
    from core.search.query import public_search_allowed

    assert public_search_allowed(query, "public_topic")
    assert ws.search(query, subject_kind="public_topic")["success"]
    http.open.assert_called_once()
    assert json.loads(http.open.call_args.args[0].data)["query"] == query


@pytest.mark.parametrize("query", [
    "AWS_SECRET_ACCESS_KEY=wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
    "aws_secret_access_key: short", "private_key=8f14e45fceea167a",
    "passphrase: correct-horse", "client_secret: abc",
    "eyJabcdefgh.eyJabcdefgh.signature", "tvly-fakevalue", "glpat-fakevalue",
    "pwd=short", "access_key: short",
    "access_token: short", "invalid_token: abc123 expired",
    "access_token: bearer short", "print_token: abCdEf example",
    "cookie: session=abc meaning", "cookie: SameSite=private meaning",
    "cookie: SameSite=Lax meaning client_secret: abc",
    "passphrase: correct-horse battery staple", "ssh passphrase: fixtureSecret42",
    "passphrase: correct horse battery staple", "ssh passphrase: correct horse battery staple",
    "password: code 123456", "Authorization: Example 123456",
    "secret: kv v2\npassword: short", "password: NIST SP fixture123",
    "OAuth access_token%3A%20abc123",
    "api_key=fixtureSecret42", "password=fixtureSecret42", "secret=word", "token=x",
    "Authorization: Bearer abc123", "Authorization: bEaReR short",
    "secret: x9k2m7p4", "bearer tok98765", "password: abc123",
    '{"password": "short"}', '"The Secret": x9k2m7p4',
    "secret: deadbeefcafeface", "Bearer dGVzdA==", "Bearer token vs bearer tok98765",
    "secret: Bearer tok98765", "auth_token%253DfixtureSecret42",
])
def test_credential_values_refused_before_cache_and_paid_rail(http, query):
    _assert_private_before_cache_and_egress(http, query)


@pytest.mark.parametrize("url", [
    "https://en.wikipedia.org/wiki/The_Secret:_Dare_to_Dream",
    "https://example.org/caf%E9",
])
def test_public_url_screening_preserves_wire_spelling(http, url):
    from tests.test_egress_external_fetch_substrate import _FakeResponse

    opener = Mock(return_value=_FakeResponse(b"public article"))
    result = rail.fetch_text(fetch_type="fetch_url", url=url, caller="fixture",
                             resolver=http.dns, opener=opener)
    assert result.ok
    opener.assert_called_once()
    assert opener.call_args.args[0].full_url == url


@pytest.mark.parametrize("path", [
    "caf%E9/Kei%2520Sato", "caf%E9/password%253Dshort", "Andr%E9", "caf%E9/Andr%C3%A9",
])
def test_non_utf8_bytes_do_not_mask_private_url_terms(http, tmp_path, path):
    (tmp_path / "entity_aliases.local.yaml").write_text(
        "entities:\n  - canonical_name: Kei Sato\n    kind: person\n    aliases: [André]\n")
    opener = Mock()
    result = rail.fetch_text(fetch_type="fetch_url", url="https://example.org/" + path,
                             caller="fixture", resolver=http.dns, opener=opener)
    assert result.reason_codes == ("subject_boundary",)
    http.dns.assert_not_called()
    opener.assert_not_called()


@pytest.mark.parametrize("bad", [
    {"success": "false"}, {"status": 503}, {"status": "failure"},
    {"success": False}, {"status": "failed"}, {"status": "ERROR"}, {"error": "failed"},
    {"url": "https://example.org:not-a-port"}, {"url": "https://example.org:0"},
    {"url": "https://example.org:65536"}, {"url": "https://example.org:"},
    {"url": "https://bad host/x"}, {"url": "https://bad..host"},
    {"url": "https://-bad.example"}, {"url": "https://bad_host.test"},
    {"url": "https://exam\nple.org"}, {"url": "https://user@host.test"},
])
def test_contradictory_or_malformed_success_cannot_earn_wake_credit(http, engine, bad):
    from core.cognition import capability_router as router
    payload = ({"results": [dict(ROW, **bad)]} if "url" in bad else {"results": [ROW], **bad})
    http.reply(data=payload)
    params = {"query": "ocean", "subject_kind": "public_topic"}
    receipt = router.route_nomination(
        nomination=SimpleNamespace(capability="web_search", params=params, producer_pass_id="fixture"),
        engine=engine, manifest_capabilities=["web_search"])
    assert not router.nomination_ok(receipt)
    assert receipt.public_status == ("unavailable", False, 0)
    assert "backend_invalid_response" in receipt.result_text


@pytest.mark.parametrize("error", [ConnectionRefusedError, socket.gaierror])
@pytest.mark.parametrize("wrapped", [False, True])
def test_proven_connect_failures_release_both_counters(http, error, wrapped):
    from urllib.error import URLError
    from core.search.tavily_allowance import TavilyAllowance
    http.open.side_effect = URLError(error(KEY)) if wrapped else error(KEY)
    result = ws.search("ocean")
    assert result["organ"]["reason"] == "backend_unreachable"
    assert result["organ"]["budget"]["monthly_used"] == 0
    assert TavilyAllowance().status(autonomous=True)["daily_autonomous_used"] == 0
    assert KEY not in str(result)


@pytest.mark.parametrize("error", [TimeoutError, ConnectionResetError, ConnectionRefusedError])
def test_post_connect_read_failure_keeps_debit(http, error):
    from core.search.tavily_allowance import TavilyAllowance
    http.open.return_value = nullcontext(SimpleNamespace(status=200, read=Mock(side_effect=error(KEY))))
    assert ws.search("tides")["organ"]["reason"] == "backend_unreachable"
    assert TavilyAllowance().status(autonomous=True)["monthly_used"] == 1


def test_unconfigured_selector_reports_actual_legacy_route(monkeypatch):
    monkeypatch.delenv("MAEZ_SEARCH_BACKEND", raising=False)
    monkeypatch.delenv("MAEZ_SEARCH_AS_SENSE_ENABLED", raising=False)
    assert ws.selected_backend() == "ddg"
    monkeypatch.setenv("MAEZ_SEARCH_AS_SENSE_ENABLED", "1")
    assert ws.selected_backend() == "searxng"


@pytest.mark.parametrize("stage,expected", [("connect", 0), ("response_headers", 1)])
def test_post_connect_opener_failure_is_distinguished_from_connect(http, monkeypatch, stage, expected):
    from http.client import HTTPSConnection
    from core.search.tavily_allowance import TavilyAllowance

    def connect(conn):
        if stage == "connect":
            raise ConnectionRefusedError(KEY)
        conn.sock = Mock()

    headers = Mock(side_effect=ConnectionRefusedError(KEY))
    monkeypatch.setattr(HTTPSConnection, "connect", connect)
    monkeypatch.setattr(HTTPSConnection, "getresponse", headers)
    monkeypatch.setattr(rail, "_TAVILY_OPENER", http.opener)
    assert ws.search("tides")["organ"]["reason"] == "backend_unreachable"
    assert headers.call_count == expected
    budget = TavilyAllowance().status(autonomous=True)
    assert budget["monthly_used"] == budget["daily_autonomous_used"] == expected
