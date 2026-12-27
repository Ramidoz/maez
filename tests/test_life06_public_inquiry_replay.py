"""TEST_ONLY. Scripted nominations and local search doubles, no model or external IO."""
from __future__ import annotations

from contextlib import closing
import json
import sqlite3
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest

from core.cognition import capability_router, waking_thought
from core.cognition.continuous_stream import ContinuousStream
from core.evolution import drive_driven_curiosity as drive
from core.evolution.wondering_pursuit import decide_pursuit
from core.evolution.wonderings import Wonderings
from core.self_dev.autonomous_explore import run_autonomous_session
from skills import web_search
from tests.test_deliberate_web_search import engine as engine, provider as provider
from tests.test_life06_curiosity_retained_experience import GOALS, inquiry as inquiry

SOURCE = "https://kite.example.test/filter-log"
LATER = "What had the instrument log said about the optical setup?"
QUERY = "fictional quartz kite optical filter"


@pytest.fixture
def daemon(tmp_path, monkeypatch, engine):
    from daemon.maez_daemon import MaezDaemon

    instance = MaezDaemon.__new__(MaezDaemon)
    instance.actions = engine
    instance.cycle_count = 1
    monkeypatch.setattr(capability_router, "_LIVE_SINK", tmp_path / "nominations.jsonl")
    monkeypatch.setenv(capability_router.CAPABILITY_FLAG, "1")
    monkeypatch.setattr(waking_thought.boundary, "context_window", lambda: 16384)
    return instance


def nominate(daemon, call):
    return daemon._route_capability_nomination(
        call, SimpleNamespace(pass_id="ip_" + uuid4().hex[:16], _complete_cycle_output=True),
    )


def search_call(query, subject):
    return "TOOL_CALL: " + json.dumps({
        "action": "web_search", "params": {"query": query, "subject_kind": subject},
    })


def record_wake(daemon, directory, receipt, replies):
    """Exercise the daemon's receipt -> continuation -> private turn interfaces."""
    with closing(ContinuousStream(directory)) as stream:
        wake = waking_thought.WakingThought(daemon, None, stream, None, False)
        wake.receipt(receipt)
        script = iter(replies)

        def step(messages):
            response = SimpleNamespace(
                finish_reason="stop", message=SimpleNamespace(content=next(script))
            )
            wake.received(response)
            return response

        session = run_autonomous_session(
            system_prompt="fixture", seed_prompt="review the result",
            initial_tool_call=(receipt.capability, receipt.params,
                               receipt.executed and not receipt.failure_reason, receipt.result_text),
            llm_step=step, visible_control=wake.visible, allowed_actions={receipt.capability},
            execute_tool=lambda *_: pytest.fail("no second dispatch expected"),
        )
        wake.finish(session.final_text, tainted=session.saw_external_web)
        assert session.stop_reason == "done" and session.saw_external_web
        assert session.tool_total == 1


def stored_tools(directory):
    """The verbatim record remains inspectable outside the model prompt."""
    with closing(sqlite3.connect(directory / "continuous_stream.db")) as db:
        return [json.loads(tools)[0] for tools, in db.execute("SELECT tools FROM stream ORDER BY seq")]


def later_input(directory, *, budget=None):
    """Cold writer reopen. Inspect actual input to a fresh, history-blind quiet step."""
    with closing(ContinuousStream(directory)) as stream:
        frame = stream.window(
            messages=[{"role": "system", "content": "fixture"}, {"role": "user", "content": LATER}],
            n_ctx=16384, headroom=128, history_budget=budget,
            count_tokens=lambda msgs: sum(len(m["content"].encode()) for m in msgs),
        )
    step = Mock(return_value="HEARTBEAT_OK")
    later = run_autonomous_session(
        system_prompt="fixture", seed_prompt=LATER, prefix_messages=frame.messages[1:-1],
        initial_web_tainted=frame.web_tainted, llm_step=step, allowed_actions={"web_search"},
        execute_tool=lambda *_: pytest.fail("quiet must not dispatch"),
    )
    assert later.stop_reason == "heartbeat_ok" and later.tool_total == 0
    step.assert_called_once()
    sent, = step.call_args.args
    assert sent == frame.messages and later.saw_external_web == frame.web_tainted
    rows = [json.loads(m["content"].split("\n", 1)[1]) for m in sent[1:-1]]
    for row in rows:
        tool, = row["tools"]
        assert tool["web_tainted"] and set(tool) == {"action", "ok", "step", "web_tainted"}
    return rows


@pytest.mark.parametrize("claim", ["amber optic 71", "violet optic 42", "spare cable 19"])
def test_web_receipt_retained_but_only_metadata_replayed(inquiry, daemon, provider, tmp_path, claim):
    store, wid = inquiry
    decision = decide_pursuit(store.list_open(), goals=GOALS)
    assert decision is not None and decision.wondering_id == wid
    # Simulate a surface, never actual outreach. A separate scripted choice
    # supplies public terms. No production route from a wondering to a search.
    store.record_pursuit(wid, decision=decision.decision, score=decision.proactive_score,
                         components=decision.components)
    obj = drive.project_curiosity_object(Wonderings(store.db_path), wid)
    assert obj.advance_count == 0 and provider.searched == []
    # The same source twice in one return is one tool observation. Retain
    # the report verbatim without creating two advances or a resolution.
    item = {"url": SOURCE, "title": "Instrument notes", "content": claim}
    provider._results = [item, dict(item)]
    call = search_call(QUERY, obj.subject_kind.value)
    receipt = nominate(daemon, call)
    assert receipt.executed and receipt.query_text == QUERY
    assert (receipt.provenance_source, receipt.trust_tier) == ("external_web", "untrusted")
    assert claim in receipt.result_text and receipt.result_text.count(SOURCE) == 2
    assert obj.question not in receipt.result_text
    nomination, = (tmp_path / "nominations.jsonl").read_text().splitlines()
    assert json.loads(nomination) == receipt.to_dict()
    root = tmp_path / "wake"
    record_wake(daemon, root, receipt, [call, "DONE"])  # identical call suppressed
    assert later_input(tmp_path / "absent") == []
    assert later_input(root, budget=0) == []
    history, = later_input(root)
    tool, = history["tools"]
    assert history["web_tainted"] and tool["web_tainted"]
    stored, = stored_tools(root)
    assert stored["output"] == receipt.result_text and stored["params"] == receipt.params
    assert claim not in str(history) and QUERY not in str(history)
    assert tool["ok"] is True
    assert history["visible"] == "DONE"
    assert provider.searched == [QUERY]
    assert store.recent_probes(wid) == [] and store.get(wid)["status"] == "open"


def test_failure_retry_cache_and_changed_report_remain_distinct(daemon, provider, tmp_path, monkeypatch):
    root = tmp_path / "wake"
    call = search_call(QUERY, "public_topic")
    clock = [1000]
    monkeypatch.setattr(web_search, "time", SimpleNamespace(
        time=lambda: clock[0], strftime=lambda *_: "fixture", monotonic=lambda: clock[0],
    ))
    provider._raises = OSError("fixture unavailable")
    first = nominate(daemon, call)
    assert "outcome=unavailable" in first.result_text and SOURCE not in first.result_text
    record_wake(daemon, root, first, ["DONE"])
    assert provider.searched == [QUERY]
    provider._raises = None
    provider._results = [{"url": SOURCE, "title": "Instrument notes", "content": "amber optic 71"}]
    # Only an explicit new nomination can retry. An unexpired cached answer
    # still describes the earlier report even if the provider has changed.
    for delta, expected in [(1, "amber optic 71"), (10, "amber optic 71"),
                            (web_search._cache_ttl, "violet optic 42")]:
        clock[0] += delta
        daemon.cycle_count += 1
        result = nominate(daemon, call)
        assert expected in result.result_text
        record_wake(daemon, root, result, ["DONE"])
        provider._results[0]["content"] = "violet optic 42"
    assert provider.searched == [QUERY] * 3
    failed, original, cached, revised = stored_tools(root)
    assert failed["output"] == first.result_text
    assert "amber optic 71" in original["output"]
    assert "cache=hit age_s=10" in cached["output"]
    assert "violet optic 42" in revised["output"]
    rows = later_input(root)
    assert len(rows) == 4 and all(row["web_tainted"] for row in rows)
    assert "optic" not in str(rows)


@pytest.mark.parametrize("kind", ["owner_bond_relational", "named_third_party", "unknown"])
def test_no_nomination_and_nonpublic_subjects_never_reach_the_provider(daemon, provider, kind):
    assert decide_pursuit([], goals=GOALS) is None
    assert nominate(daemon, "HEARTBEAT_OK") is None
    refused = nominate(daemon, search_call("synthetic subject", kind))
    assert not refused.executed and refused.authority_decision == "refused"
    assert not refused.result_text and not provider.searched
    web_search._ddg_search.assert_not_called()


def test_abstention_with_an_open_but_ineligible_question(inquiry, daemon, provider):
    from core.memory.working_self import GoalHierarchy

    store, wid = inquiry
    assert store.list_open()
    assert decide_pursuit(store.list_open(), goals=GoalHierarchy()) is None
    assert nominate(daemon, "HEARTBEAT_OK") is None
    assert not store.recent_pursuits(wid) and not store.recent_probes(wid)
    assert provider.searched == []


def test_failed_page_fetch_does_not_supply_a_page_or_a_probe(
    inquiry, daemon, provider, tmp_path, monkeypatch,
):
    from core.egress import external_fetch
    from core.safety.action_receipts import planner_fetch_grounded

    store, wid = inquiry
    fetch = Mock(return_value=external_fetch.ExternalFetchResult(
        ok=False, reason_codes=("fixture_failure",),
    ))
    monkeypatch.setattr(external_fetch, "fetch_text", fetch)
    handler = daemon.actions.fetch_url
    results = []

    def capture(*args, **kwargs):
        results.append(handler(*args, **kwargs))
        return results[-1]

    monkeypatch.setattr(daemon.actions, "fetch_url", capture)
    receipt = nominate(daemon, 'TOOL_CALL: ' + json.dumps({
        "action": "fetch_url", "params": {"url": SOURCE, "subject_kind": "public_topic"},
    }))
    result, = results
    # The handler completed. This does not mean that any page was returned.
    assert receipt.executed and result.execution_root_id == receipt.execution_root_id
    assert not planner_fetch_grounded([{
        "name": "fetch_url", "status": "ok", "exec_state": result.exec_state(),
        "call_id": result.execution_root_id,
    }])
    assert "fixture_failure" in receipt.result_text
    record_wake(daemon, tmp_path / "wake", receipt, ["DONE"])
    row, = later_input(tmp_path / "wake")
    assert row["tools"][0]["ok"] is True  # handler completed, no page evidence
    stored, = stored_tools(tmp_path / "wake")
    assert stored["output"] == receipt.result_text and row["web_tainted"]
    assert "fixture_failure" not in str(row)
    assert store.get(wid)["advance_count"] == 0 and not provider.searched
    fetch.assert_called_once()
