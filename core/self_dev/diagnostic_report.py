"""Maez's v0 utility report. Project numeric facts and closed labels, never request text.

One recent receipt per organ, scoped to this engine. No replay, probes, ledger
construction or approval writes. The verdict covers observed utility only.
"""
from __future__ import annotations

from datetime import UTC, datetime
import json
import math
import re
import time

from core.infra.bounded_text import PLANNER_EVIDENCE_BUDGET
from core.infra.capability_gap_matcher import _content_tokens
from core.search.page_extract import _ACCESS_CUE
from core.search.searxng_client import FAILED, OUTCOMES, PROVIDER_STATUSES, UNAVAILABLE_REASONS

# Safety / service interruptions lead ties within the same severity.
COMPONENTS = ("watchdog", "body", "attention_controller", "memory", "search", "page_reader",
              "capability_acquisition", "self_maintenance", "frontier_consult")
ACTIONS = {"consult_frontier": "frontier_consult", "web_search": "search", "fetch_url": "page_reader",
           "capability.acquire": "capability_acquisition", "self_dev.propose_tests": "self_maintenance"}
_COLUMNS = ("capability_exists_in_this_body", "authority_permitted_execution", "route_unavailable")
_PAGE_REASONS = ("html_strip_only", "no_text_extracted", "truncated_window", "encoding_error",
                 "paywall", "timeout", "js_required", "http_error", "network_unreachable", "dns_error",
                 "transport_error", "non_html_or_binary", "error_page", "missing_http_status", "redirect_refused", "offset_past_end", "incomplete_response")
MAX_AGE_S = 300
MIN_PAGE_TOKENS = 16
_NOTICE = re.compile(
    r"\b(?:accept|allow|enable|manage|reject)(?:\s+\w+){0,3}\s+cookies?\b"
    r"|\b(?:sign|log)[ -]?in\b(?:\s+(?:to|for|with|or|page)\b|$)"
    r"|\b(?:join|subscribe|sign[ -]?up)(?:\s+\w+){0,5}\s+newsletters?\b"
)


def _count(value):
    return value if type(value) is int and 0 <= value <= 2**53 else None


def _number(value):
    return value if type(value) in (int, float) and abs(value) <= 2**53 and math.isfinite(value) else None


def _row(status, reason=None, **evidence):
    return dict(status=status, evidence=evidence, degraded_reason=reason)


def _search(f):
    providers = f.get("providers", [])
    statuses = [s for s in providers[:64] if s in PROVIDER_STATUSES] if type(providers) is list else []
    failures = [s for s in statuses if s in FAILED]
    backend = f.get("backend")
    count, useful = _count(f.get("result_count")), _count(f.get("useful_results"))
    evidence = dict(enabled=True, backend=backend if backend in ("tavily", "searxng", "ddg") else "unknown",
                    engines_total=len(statuses), engines_failed=len(failures),
                    engines_responded=sum(s in ("returned_results", "responded_empty") for s in statuses),
                    failure_reasons={reason: failures.count(reason) for reason in sorted(set(failures))}, raw_hits=count, useful_results=useful, cache_hit=f.get("cache_hit") is True,
                    cache_age_s=_number(f.get("cache_age_s")))
    outcome, reason = f.get("outcome"), f.get("reason")
    if outcome == "unavailable" or reason in UNAVAILABLE_REASONS:
        return _row("failed", reason if reason in UNAVAILABLE_REASONS else "unavailable", **evidence)
    if failures or outcome in ("partial_results", "zero_results_incomplete", "zero_results_unconfirmed"):
        return _row("degraded", "provider_failure" if failures else "partial_results", **evidence)
    if f.get("incomplete"):
        return _row("unknown", "incomplete_backend_receipt", **evidence)
    if outcome == "zero_results" or count == 0 or useful == 0:
        return _row("degraded", "zero_useful_results", **evidence)
    if outcome != "results" or count is None or useful is None or useful > count:
        return _row("unknown", "utility_unobserved", **evidence)
    if evidence["cache_hit"]:
        return _row("degraded", "cached_backend_unconfirmed", **evidence)
    if useful * 2 < min(count, 3) or f.get("thin") is True:
        return _row("degraded", "thin_results", **evidence)
    return _row("ok", **evidence)


def _assess(name, f):
    if not f or f.get("enabled") is False:
        return _row("not_probed", "disabled" if f else "no_recent_receipt", enabled=False if f else None)
    if f.get("selection_unavailable") is True:
        return _row("not_probed", "route_unavailable")
    if name == "frontier_consult" and f.get("receipt_id"):
        evidence = dict(provider=f["provider"], receipt_id=f["receipt_id"], last_receipt=f["status"])
        if f["status"] == "results":
            return _row("ok", model=f["model"], **evidence)
        return _row("unknown" if f.get("refused") else "failed", f["reason"], **evidence)
    if f.get("refused") is True:
        return _row("unknown", "authority_refused")
    if f.get("execution_failed") is True:
        return _row("failed", "execution_failed")
    if name == "search":
        return _search(f)
    if name == "page_reader":
        tokens = _count(f.get("tokens"))
        error = f.get("failure_reason")
        reason = error if error in _PAGE_REASONS else "no_text_extracted" if error else None
        failed = f.get("transport_failure") is True
        if failed and not reason:
            reason = "transport_error"
        if not reason and (tokens is None or f.get("web_grounded") is not True):
            return _row("unknown", "utility_unobserved")
        if not reason and (tokens < MIN_PAGE_TOKENS or f.get("truncated") is True):
            reason = "no_text_extracted" if tokens < MIN_PAGE_TOKENS else "truncated_window"
        return _row("failed" if failed else "degraded" if reason else "ok", reason,
                    enabled=True, pages_fetched=int(not failed), pages_parsed_usefully=int(not reason),
                    meaningful_tokens=tokens)
    if name == "watchdog":
        if f.get("watchdog_state") == "safe_standby" or f.get("operator_resume_required") is True:
            evidence = {"halt_classification": "unknown"}
            try:
                evidence["halted_at"] = datetime.fromisoformat(f["halted_at"]).astimezone(UTC).isoformat()
            except (KeyError, TypeError, ValueError, OverflowError):
                pass
            return _row("failed", "safe_standby", **evidence)
        if f.get("watchdog_state") == "observing" and f.get("completed_cycle") is True:
            return _row("ok", completed_cycle=True)
    if name == "attention_controller":
        credit = _number(f.get("reward"))
        events = _count(f.get("external_event_count"))
        evidence = dict(reward=credit, external_event_count=events, timestamp=_number(f.get("timestamp")))
        if f.get("recorded") is False:
            return _row("degraded", "settlement_not_recorded", **evidence)
        if credit is not None and (not -1 <= credit <= 1.5 or
                                   (credit > 0 and events is not None and events < 4)):
            return _row("degraded", "ANOMALY", **evidence)
        if credit is not None and f.get("settled") is True and events is not None and events >= 4:
            return _row("ok", **evidence)
        return _row("unknown", "credit_unconfirmed", **evidence)
    if name == "body":
        channels = _count(f.get("observable_channels"))
        if f.get("state") == "live":
            return (_row("ok", observable_channels=channels) if channels
                    else _row("degraded", "no_observable_channels"))
        if f.get("state") in ("stale", "offline"):
            return _row("degraded", "presence_unavailable")
    if name == "memory":
        outcome = f.get("outcome_class")
        if outcome == "answered_grounded":
            return _row("ok", grounded_recall=True)
        if outcome in ("declined_unavailable", "declined_failed", "declined_transport"):
            return _row("failed", outcome)
        if outcome in ("answered_ungrounded", "answered_mixed_support", "answered_unverifiable"):
            return _row("degraded", outcome)
    if name == "capability_acquisition":
        if f.get("intent_queued") is True:
            return _row("ok", stage="intent_queued")
        if f.get("intent_queued") is False:
            return _row("degraded", "intent_not_queued")
    if name == "self_maintenance":
        if f.get("witness_verified") is True:
            return _row("ok", stage="witness_verified")
        if f.get("witness_verified") is False:
            return _row("degraded", "witness_unverified")
        # Source inspection does not run the maintenance sandbox.
        return _row("not_probed", "no_run_recorded", scope_inspected=f.get("scope_inspected") is True)
    return _row("unknown", "utility_unobserved")


def build_report(facts, *, now: datetime):
    """Deterministic over the selected pass. Inputs are host observations only."""
    rows = {name: _assess(name, facts.get(name)) for name in COMPONENTS}
    issues = [name for status in ("failed", "degraded") for name in COMPONENTS
              if rows[name]["status"] == status]
    skipped = {n: r["degraded_reason"] for n, r in rows.items()
               if r["status"] == "not_probed" or r["degraded_reason"] == "authority_refused"}
    healthy = not issues and any(r["status"] == "ok" for r in rows.values())
    failed = any(r["status"] == "failed" for r in rows.values())
    ledger = {}
    for action in ACTIONS:
        source = facts.get("ledger", {}).get(action)
        if type(source) is dict:
            ledger[action] = {k: source[k] if type(source.get(k)) is bool else None for k in _COLUMNS}
    return dict(generated_at=now.astimezone(UTC).isoformat(), generated_by="maez", reviewer="rohit",
                turn_context=dict(probed=[n for n in COMPONENTS if n not in skipped], skipped=skipped),
                components=rows, ledger=ledger, warnings=issues,
                proposals=[dict(status="proposed", what=f"Review {n} evidence",
                                why=rows[n]["degraded_reason"], confidence="observed",
                                risk="read_only", owner_action_needed=True) for n in issues],
                overall="unhealthy" if failed else "healthy" if healthy else "degraded",
                load_bearing=issues[0] if issues else None)


def search_facts(result, receipt):
    """A lexical match is a conservative proxy for topicality. Retain no terms."""
    organ = result.get("organ") if type(result.get("organ")) is dict else {}
    providers = organ.get("providers", [])
    rows = result.get("results", [])
    if type(rows) is not list or type(providers) is not list:
        return dict(incomplete=True)
    statuses = [p["status"] for p in providers[:64] if type(p) is dict and p.get("status") in PROVIDER_STATUSES]
    query = re.findall(r"\w+", str(result.get("query", ""))[:512].casefold())
    terms = _content_tokens(query) - {"can", "may", "shall", "will"}
    # A whole phrase can identify an all-stopword title. A lone article cannot.
    phrase = f" {' '.join(query)} " if not terms and len(query) > 1 else None
    useful = set()
    for row in rows[:3]:
        if type(row) is not dict:
            continue
        text = str(row.get("snippet", ""))[:200].strip().casefold()
        # A notice can contain the topic itself. Only match independent prose.
        for sentence in re.split(r"[.!?\n]+", text):
            if _ACCESS_CUE.search(sentence) or _NOTICE.search(sentence):
                continue
            words = re.findall(r"\w+", sentence)
            if len(set(words)) < 2:
                continue
            if terms.intersection(words) or (
                phrase and len(words) > len(query) and phrase in f" {' '.join(words)} "
            ):
                useful.add(text)
                break
    cache = organ.get("cache") if type(organ.get("cache")) is dict else {}
    return dict(outcome=receipt.get("outcome") if receipt.get("outcome") in OUTCOMES else None,
                backend=receipt.get("backend") if receipt.get("backend") in ("tavily", "searxng") else None,
                cache_hit=cache.get("hit") is True, cache_age_s=_number(cache.get("age_s")),
                reason=organ.get("reason") if organ.get("reason") in UNAVAILABLE_REASONS else None,
                result_count=_count(receipt.get("result_count")), useful_results=len(useful),
                thin=receipt.get("quality") == "thin",
                providers=statuses, incomplete=len(statuses) != len(providers))


def note_selection(engine, action, *, refused=False):
    """A selection miss has no authority decision. A preflight refusal does."""
    receipts = getattr(engine, "_utility_receipts", None)
    if type(receipts) is dict and action in ACTIONS:
        facts = dict(selection_unavailable=not refused, refused=refused)
        receipts[action] = (time.monotonic(), facts, False if refused else None)


def note_result(engine, action, output, decision, completed):
    """Retain only a projected receipt. No queries, paths, personal IDs, URLs or exception messages."""
    facts = {}
    permitted = {"permitted": True, "refused": False}.get(decision)
    if action == "consult_frontier" and getattr(output, "frontier_receipt", None):
        facts = dict(output.frontier_receipt)
        facts["transport_failure"] = facts["status"] == "route_unavailable"
    elif completed:
        if action == "web_search":
            facts = getattr(output, "search_facts", {})
            if getattr(output, "public_status", None) == ("refused", None, None):
                permitted = False
        elif action == "fetch_url":
            error = output.failure_reason
            facts = dict(tokens=len(re.findall(r"\w+", output.partition("\n")[2])),
                         web_grounded=output.web_grounded, truncated=getattr(output, "truncated", False),
                         failure_reason=error if error in _PAGE_REASONS else "no_text_extracted" if error else None,
                         transport_failure=output.failure_class == "route_unavailable")
            if output.failure_class == "authority_refused":
                permitted = False
        elif action == "capability.acquire":
            facts = dict(intent_queued=bool(getattr(output, "acquisition_queue_id", None)))
        else:
            facts = dict(scope_inspected=True)
    if permitted is False:
        facts["refused"] = True
    elif not completed:
        facts["execution_failed"] = True
    engine._utility_receipts[action] = (time.monotonic(), facts, permitted)


def diagnostic_view(engine, component):
    from core.cognition.capability_discovery import registry
    from core.infra.presence import read_presence

    if component != "" and component not in COMPONENTS:
        raise ValueError("unknown diagnostic component")
    now = datetime.now(UTC)
    tick = time.monotonic()
    presence = read_presence(now=now.timestamp())
    facts = dict(body=dict(state=presence.get("state"),
                           observable_channels=presence.get("sensory", {}).get("observable_channels")))
    daemon = getattr(engine, "daemon", None)
    if callable(getattr(daemon, "_watchdog_health", None)):
        facts["watchdog"] = dict(daemon._watchdog_health(),
                                 completed_cycle=presence.get("state") == "live" and
                                 bool(_count(presence.get("cycle_count"))))
    for name, (when, receipt) in getattr(daemon, "_utility_receipts", {}).copy().items():
        if 0 <= tick - when <= MAX_AGE_S:
            facts[name] = receipt
    facts["ledger"] = {}
    bindings = registry(engine)
    for action, name in ACTIONS.items():
        row = bindings.get(action, {})
        permitted = unavailable = None
        receipt = getattr(engine, "_utility_receipts", {}).get(action)
        if receipt and 0 <= tick - receipt[0] <= MAX_AGE_S:
            _, facts[name], permitted = receipt
            # A permitted page request can still return PageFailure("route_unavailable").
            unavailable = (facts[name].get("selection_unavailable") is True or
                           facts[name].get("transport_failure") is True)
        facts["ledger"][action] = dict(capability_exists_in_this_body=bool(row.get("handler_bound")),
                                       authority_permitted_execution=permitted, route_unavailable=unavailable)

    report = build_report(facts, now=now)
    if component:
        view = dict(component=component, **report["components"][component],
                    ledger={a: r for a, r in report["ledger"].items() if ACTIONS[a] == component},
                    proposals=[p for p in report["proposals"] if component in p["what"]])
        if component == "frontier_consult":
            from core.self_dev.frontier_allowance import DEFAULT_CAPS, FrontierAllowance
            import os
            import sqlite3

            view["evidence"]["enabled"] = os.getenv("MAEZ_FRONTIER_CONSULT_ENABLED") == "1"
            allowance = view["evidence"]["allowance"] = {}
            for provider in DEFAULT_CAPS:
                try:
                    allowance[provider] = FrontierAllowance().status(provider)
                except (OSError, sqlite3.Error):
                    allowance[provider] = {"reason": "ledger_unavailable"}
    else:
        view = {k: report[k] for k in ("generated_at", "generated_by", "reviewer", "turn_context", "overall",
                                       "load_bearing", "warnings")}
        view["components"] = {n: [r["status"], r["degraded_reason"]] for n, r in report["components"].items()}
        view["detail"] = "Pass component for evidence, authority and proposed actions"
    view["max_receipt_age_s"] = MAX_AGE_S
    text = json.dumps(view, separators=(",", ":"), allow_nan=False)
    if len(text) > PLANNER_EVIDENCE_BUDGET:
        raise ValueError("diagnostic exceeds planner budget")
    return text
