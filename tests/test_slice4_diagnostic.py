import json
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from core.infra.bounded_text import PLANNER_EVIDENCE_BUDGET
from tests.test_deliberate_web_search import engine as engine, provider as provider

NOW = datetime(2026, 12, 27, tzinfo=UTC)


def report(**facts):
    from core.self_dev.diagnostic_report import build_report
    return build_report(facts, now=NOW)


def useful():
    return dict(
        frontier_consult=dict(provider="codex", model="gpt-5.4", status="results", receipt_id="a" * 32),
        search=dict(backend="tavily", outcome="results", result_count=3, useful_results=3,
                    providers=["returned_results"]),
        page_reader=dict(tokens=200, web_grounded=True),
        attention_controller=dict(settled=True, external_event_count=8, reward=0.2, timestamp=NOW.timestamp()),
        watchdog=dict(watchdog_state="observing", completed_cycle=True),
        memory=dict(outcome_class="answered_grounded"),
        capability_acquisition=dict(intent_queued=True),
        self_maintenance=dict(witness_verified=True),
        body=dict(state="live", observable_channels=4),
    )


def test_utility_and_unknown_are_distinct():
    complete = report(**useful())
    assert complete == report(**useful())
    assert complete["overall"] == "healthy" and complete["proposals"] == []
    assert complete["generated_by"] == "maez" and complete["reviewer"] == "rohit"
    assert all(row["status"] == "ok" for row in complete["components"].values())
    missing = report(search={"success": True})
    assert missing["components"]["search"]["status"] == "unknown"
    assert missing["components"]["memory"]["status"] == "not_probed"
    assert missing["overall"] != "healthy" and missing["turn_context"]["skipped"]


@pytest.mark.parametrize("change,reason", [
    (dict(tokens=2), "no_text_extracted"), (dict(truncated=True), "truncated_window"),
    (dict(failure_reason="paywall"), "paywall"),
    (dict(failure_reason="SECRET"), "no_text_extracted"),
])
def test_non_useful_page_always_loud(change, reason):
    facts = useful()
    facts["page_reader"].update(change)
    result = report(**facts)
    row = result["components"]["page_reader"]
    assert row["status"] in ("degraded", "failed") and row["degraded_reason"] == reason
    assert result["warnings"] and result["load_bearing"] == "page_reader"
    assert "SECRET" not in json.dumps(result)


def test_degradations_authority_and_no_echo():
    facts = useful()
    facts["search"].update(query="SECRET", providers=["timed_out", "throttled", "returned_results"])
    facts["watchdog"].update(watchdog_state="safe_standby", halt_summary={"text": "SECRET"})
    facts["attention_controller"].update(external_event_count=0, reward=0.8)
    facts["ledger"] = {"web_search": dict(capability_exists_in_this_body=True,
                                           authority_permitted_execution=False, route_unavailable=False),
                       "fetch_url": dict(capability_exists_in_this_body=True,
                                         authority_permitted_execution=None, route_unavailable=True),
                       "SECRET": {}}
    result = report(**facts)
    assert result["overall"] == "unhealthy" and result["load_bearing"] == "watchdog"
    rows = result["components"]
    assert rows["search"]["status"] == "degraded" and rows["search"]["evidence"]["engines_failed"] == 2
    assert rows["attention_controller"]["degraded_reason"] == "ANOMALY"
    assert rows["attention_controller"]["evidence"]["reward"] == 0.8
    assert result["ledger"]["fetch_url"] == facts["ledger"]["fetch_url"]
    assert result["ledger"]["web_search"] == facts["ledger"]["web_search"]
    assert "SECRET" not in json.dumps(result)
    assert len(result["warnings"]) >= 3 and result["proposals"]
    for entry in result["proposals"]:
        assert entry["status"] == "proposed" and entry["owner_action_needed"]
        assert {"what", "why", "confidence", "risk"} <= entry.keys()


@pytest.mark.parametrize("outcome,reason,status", [
    ("zero_results", None, "degraded"), ("results", None, "degraded"),
    ("unavailable", "monthly_budget_exhausted", "failed"),
])
def test_empty_or_junk_and_budget_are_loud(outcome, reason, status):
    result = report(search=dict(outcome=outcome, reason=reason, result_count=3, useful_results=0))
    assert result["components"]["search"]["status"] == status
    assert result["warnings"] and (not reason or reason in json.dumps(result))


def test_direct_diagnostic_reads_real_action_receipts_without_reprobing(engine, monkeypatch):
    from skills import web_search
    from core.egress import external_fetch
    from core.infra import presence

    def reply(query, **kwargs):
        return dict(query=query, source="tavily", results=[], result_count=0,
                    organ=dict(schema="search-organ-outcome-v1", backend="tavily", query=query,
                               outcome="unavailable", providers=[], reason="monthly_budget_exhausted"))

    monkeypatch.setattr(web_search, "search", reply)
    monkeypatch.setattr(external_fetch, "fetch_text", lambda **kw: (_ for _ in ()).throw(TimeoutError()))
    monkeypatch.setattr(presence, "read_presence", lambda **kw: dict(state="live", sensory={"observable_channels": 4}))
    engine.daemon = SimpleNamespace(_watchdog_health=lambda: {"watchdog_state": "safe_standby"})
    assert engine.web_search("ocean winds", "SECRET").success
    assert engine.fetch_url("https://example.org/SECRET", "inspect").success
    monkeypatch.setattr(web_search, "search", lambda *a, **k: pytest.fail("live search"))
    monkeypatch.setattr(external_fetch, "fetch_text", lambda **kw: pytest.fail("live fetch"))
    for component, expected in [("", "safe_standby"), ("search", "monthly_budget_exhausted"),
                                ("page_reader", "timeout"), ("body", "observable_channels")]:
        result = engine._execute_action("self_diagnostic", {"component": component}, "inspect", tier=0)
        assert result.success and len(result.output) <= PLANNER_EVIDENCE_BUDGET
        assert expected in result.output and "SECRET" not in result.output and "ocean" not in result.output
        view = json.loads(result.output)
        if component == "search":
            row = view["ledger"]["web_search"]
            assert row["capability_exists_in_this_body"] and row["authority_permitted_execution"]
    assert not engine._execute_action("self_diagnostic", {"facts": useful()}, "", tier=0).success


def test_diagnostic_does_not_log_rejected_text(engine, caplog):
    from core.actions import action_engine
    with caplog.at_level("DEBUG"):
        result = engine._execute_action("self_diagnostic", {"detail": "PRIVATE_SENTINEL"}, "PRIVATE_SENTINEL", tier=0)
    assert not result.success and "detail" in result.error
    assert "PRIVATE_SENTINEL" not in result.error + caplog.text + str(
        action_engine._quality_tracker.record_proposed.call_args)


def test_route_unavailable_before_dispatch_is_not_declined(engine):
    from core.cognition import capability_discovery as discovery
    with pytest.raises(discovery.SelectionRefused):
        discovery.dispatch_selected(engine, "capability.acquire", {}, mode="ambient")
    view = json.loads(engine._do_self_diagnostic("capability_acquisition"))
    assert view["ledger"]["capability.acquire"] == {
        "capability_exists_in_this_body": True, "authority_permitted_execution": None, "route_unavailable": True
    }


def test_visible_only_search_utility_and_cache():
    from core.self_dev.diagnostic_report import search_facts
    rows = [{"snippet": str(n) + "x" * 201 + "reef"} for n in range(3)]
    result = dict(query="reef", results=rows, organ={"cache": {"hit": True, "age_s": 15}})
    facts = search_facts(result, dict(backend="tavily", result_count=3, outcome="results"))
    assert facts["useful_results"] == 0
    row = report(search=facts)["components"]["search"]
    assert row["status"] == "degraded" and row["evidence"]["cache_hit"]


def test_unknown_diagnostic_does_not_earn_observation_credit():
    from core.cognition.capability_router import observation_ok
    assert not observation_ok("self_diagnostic", '{"components":{"search":["unknown",null]}}')
    assert observation_ok("self_diagnostic", '{"components":{"search":["degraded","zero_useful_results"]}}')


def test_malformed_backend_metadata_cannot_break_or_certify_search():
    from core.self_dev.diagnostic_report import search_facts
    result = dict(query="reef", results=[{"snippet": "reef fish"}], organ={"providers": [None]})
    facts = search_facts(result, dict(backend="tavily", result_count=1, outcome="results"))
    assert report(search=facts)["components"]["search"]["status"] == "unknown"


def test_page_transport_failure_has_a_reason_even_if_the_provider_omits_it():
    page = report(page_reader=dict(transport_failure=True))["components"]["page_reader"]
    assert page["status"] == "failed" and page["degraded_reason"] == "transport_error"
    assert page["evidence"]["pages_parsed_usefully"] == 0


def test_missing_approval_route_is_not_authority_refusal(engine):
    from core.cognition import capability_discovery as discovery
    with pytest.raises(discovery.SelectionRefused, match="approval_pipeline_unavailable"):
        discovery.dispatch_selected(engine, "capability.acquire", {}, mode="owner", pipeline=None)
    row = json.loads(engine._do_self_diagnostic("capability_acquisition"))["ledger"]["capability.acquire"]
    assert row["route_unavailable"] is True and row["authority_permitted_execution"] is None


def test_ambient_diagnostic_receipt_never_echoes_rejected_parameters(engine):
    from core.cognition import capability_router as router
    nomination = SimpleNamespace(capability="self_diagnostic", params={"component": "PRIVATE_SENTINEL"},
                                 producer_pass_id="ip_0123456789abcdef")
    receipt = router.route_nomination(nomination=nomination, engine=engine,
                                      manifest_capabilities=("self_diagnostic",))
    assert not receipt.executed
    assert "PRIVATE_SENTINEL" not in json.dumps(receipt.to_dict())


def test_permitted_page_timeout_marks_unavailable_route_separately(engine, monkeypatch):
    from core.egress import external_fetch

    def timeout(**kwargs):
        raise TimeoutError

    monkeypatch.setattr(external_fetch, "fetch_text", timeout)
    assert engine.fetch_url("https://example.org/article", "inspect").success
    view = json.loads(engine._do_self_diagnostic("page_reader"))
    assert view["status"] == "failed" and view["degraded_reason"] == "timeout"
    assert view["ledger"]["fetch_url"] == dict(capability_exists_in_this_body=True,
                                               authority_permitted_execution=True, route_unavailable=True)


def test_overview_distinguishes_skipped_from_probed_components(engine):
    from core.self_dev.diagnostic_report import note_selection
    note_selection(engine, "web_search", refused=True)
    view = json.loads(engine._do_self_diagnostic())
    context = view["turn_context"]
    assert "search" not in context["probed"] and context["skipped"]["search"] == "authority_refused"
    assert context["skipped"]["page_reader"] == "no_recent_receipt"


@pytest.mark.parametrize("query,snippets,expected", [
    ("what is the capital of France", (
        "Accept the cookies to continue.", "This is a login page.", "Enable JavaScript to view the site.",
    ), 0),
    ("how to repair a bicycle chain", (
        "Sign in to continue.", "Subscribe to our newsletter for bicycle repair tips.",
        "Log in to view the chain repair guide.",
    ), 0),
    ("what is the capital of France", (
        "The tide is rising.", "What is growing in the garden?", "A description of the solar system.",
    ), 0),
    ("the", (
        "The tide is rising.", "The forecast calls for rain.", "An atlas of the solar system.",
    ), 0),
    ("what is the capital of France", (
        "Paris is the capital of France. The city sits on the Seine in the north of the country. "
        "It is the seat of the French government and the centre of the Île-de-France region.",
        "France has its capital in Paris. The National Assembly meets at the Palais Bourbon, "
        "on the left bank of the Seine opposite the Place de la Concorde in Paris.",
        "The French capital, Paris, is home to the Louvre and the Eiffel Tower. "
        "The city has served as the political centre of France for much of its recorded history.",
    ), 3),
], ids=["access-notices", "newsletter-with-topic", "only-function-words-overlap", "single-stopword", "paris"])
def test_search_utility_through_real_actions(engine, provider, monkeypatch, query, snippets, expected):
    monkeypatch.setenv("MAEZ_SEARCH_BACKEND", "searxng")
    # Keep even the junk long enough to pass the independent snippet-volume check.
    provider._results = [dict(content=s if len(s) >= 150 else (s + " ") * 10) for s in snippets]
    result = engine.web_search(query, "inspect")
    assert result.success and result.search_receipt["quality"] == "adequate"

    def diagnostic(component=""):
        answer = engine._execute_action("self_diagnostic", {"component": component}, "inspect", tier=0)
        assert answer.success and query not in answer.output
        return json.loads(answer.output)

    detail = diagnostic("search")
    overview = diagnostic()
    assert provider.searched == [query]
    assert detail["evidence"]["raw_hits"] == 3
    assert detail["evidence"]["useful_results"] == expected
    if expected:
        assert detail["status"] == "ok" and "search" not in overview["warnings"]
        assert not detail["proposals"]
    else:
        assert detail["status"] == "degraded" and detail["degraded_reason"] == "zero_useful_results"
        assert "search" in overview["warnings"]
        assert [p["status"] for p in detail["proposals"]] == ["proposed"]


def test_stopword_only_query_requires_the_whole_phrase_and_independent_prose():
    from core.self_dev.diagnostic_report import search_facts
    snippets = ["To be or not to be opens a soliloquy in Hamlet.", "A guide to hiking.",
                "Sign in to continue."]
    facts = search_facts(dict(query="to be or not to be", results=[dict(snippet=s) for s in snippets]), {})
    assert facts["useful_results"] == 1


def test_notice_cannot_supply_the_topic_but_an_independent_sentence_can():
    from core.self_dev.diagnostic_report import search_facts
    snippets = ["Accept cookies to view this guide.", "This is a login page.",
                "Enable JavaScript to continue. Cookies expire when the browser session ends."]
    facts = search_facts(dict(query="cookies login javascript", results=[dict(snippet=s) for s in snippets]), {})
    assert facts["useful_results"] == 1


@pytest.mark.parametrize("maintenance", [None, {"scope_inspected": True}])
def test_idle_maintenance_is_skipped_even_after_source_inspection(maintenance):
    facts = useful()
    facts["self_maintenance"] = maintenance
    result = report(**facts)
    assert result["components"]["self_maintenance"]["status"] == "not_probed"
    assert "self_maintenance" in result["turn_context"]["skipped"]
    assert result["overall"] == "healthy" and not result["warnings"]


def test_one_useful_organ_suffices_only_without_degradation_or_failure():
    facts = dict(body=useful()["body"], search={"success": True})
    result = report(**facts)
    assert result["components"]["search"]["status"] == "unknown"
    assert result["overall"] == "healthy"
    assert report()["overall"] != "healthy"
    assert report(**facts, page_reader=dict(tokens=1, web_grounded=True))["overall"] == "degraded"
    assert report(**facts, self_maintenance=dict(execution_failed=True))["overall"] == "unhealthy"


def test_explicitly_unverified_maintenance_is_not_idle():
    facts = useful()
    facts["self_maintenance"] = dict(witness_verified=False)
    result = report(**facts)
    assert result["overall"] == "degraded" and result["warnings"] == ["self_maintenance"]


def test_idle_frontier_does_not_degrade_healthy_report():
    facts = useful()
    del facts["frontier_consult"]
    result = report(**facts)
    assert result["components"]["frontier_consult"]["status"] == "not_probed"
    assert result["overall"] == "healthy" and not result["warnings"]
