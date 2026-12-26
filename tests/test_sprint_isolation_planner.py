"""TEST_ONLY. What crosses the first real planner request with empty chat history?"""

import hashlib
import json
import threading
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from tests import test_life_05_autonomous_wakes as wakes
from tests.test_llamacpp_stream_parser import _build_wire

notebook = wakes.notebook
ROUTE = {"lane": "owner", "surface": "telegram_surface"}
QUESTION = "What day was the island ferry planned for the silver camper?"
# The earlier account shares more query terms. Without the recorded link
# it wins the existing lexical comparison even after the later entry.
FIRST = "The borrowed silver camper was planned for the Friday island ferry."
REVISED = "I now think the silver camper was moved to the Sunday island ferry."


def _planner(oe, *, bound):
    from core import consequence_memory
    from core.brain import brain_loop
    from core.learning import information_flow
    from core.routing import llm_client

    # This starts downstream of authentication. No raw Telegram identity or
    # owner grant is simulated. Exercise the actual first-pass data binding.
    assert oe.runtime_scope(**ROUTE, sources={}, stage="planner") is None
    carrier = Mock()
    recent = information_flow.RecentOwnerFlow(threading.RLock())
    book = recent.open(carrier, 23, 17 if bound else "17")
    if bound:
        book._first_owner_interaction = oe.source_id("interaction", QUESTION)
    else:
        assert book is None

    def synthetic_scope(lane, surface, sources, *, stage, planner_delivery, **kwargs):
        assert (lane, surface, stage) == ("owner", "telegram_surface", "planner")
        assert planner_delivery is None
        return oe.RuntimeScope(lane, surface, sources, stage)

    wire = Mock()
    wire.recv.side_effect = [_build_wire(
        b'data: {"choices":[{"index":0,"delta":{"content":"DONE"},"finish_reason":"stop"}]}\n\n',
        b'data: [DONE]\n\n',
    )]
    streams = []
    settle = llm_client._settle_ordinary_experience

    def observe(call, reply):
        streams.append(call._raw_stream)
        return settle(call, reply)

    trace = Mock()
    with (
        patch.object(oe, "runtime_scope", side_effect=synthetic_scope),
        patch.object(llm_client._socket, "create_connection", return_value=wire),
        patch.object(llm_client, "_settle_ordinary_experience", side_effect=observe),
        patch.object(consequence_memory, "relevant", return_value=[]),
        patch.object(brain_loop, "_parse_tool_call", wraps=brain_loop._parse_tool_call) as parse,
    ):
        result = information_flow.invoke(
            book, "planner", brain_loop.run_brain_loop, QUESTION,
            user_id="TEST_ONLY", surface=ROUTE["surface"], experience_owner=True,
            action_engine=SimpleNamespace(_capability_registry=lambda: {}),
            get_pipeline=lambda: None, chat_history=[], model="TEST_ONLY",
            turn=trace, max_iters=1, return_structured=True,
        )
    parse.assert_called_once_with("DONE")
    assert result.tool_calls == [] and not result.transcript
    wire.sendall.assert_called_once()
    body = wire.sendall.call_args.args[0].split(b"\r\n\r\n", 1)[1]
    stream, = streams
    assert llm_client._ordinary_terminal(stream)
    assert stream.wire_input_sha256 == hashlib.sha256(body).hexdigest()
    messages = json.loads(body)["messages"]
    assert messages == stream.actual_messages and len(messages) == 2
    before, = [call.kwargs["input"] for call in trace.llm_call.call_args_list
               if call.kwargs["name"] == "planner_iter_0"]
    assert before[0] == messages[0]
    assert QUESTION in before[-1]["content"] and wakes.WRAPPER not in before[-1]["content"]
    assert messages[-1]["content"].split(wakes.WRAPPER)[0] == before[-1]["content"]
    packet = wakes._packet(messages)
    assert packet["stage"] == "planner"
    assert [r["id"] for r in packet["ready_record"]] == list(stream.ordinary_experience_offer.selected)
    return packet, messages


def _withheld(messages, record):
    # Exact short ASCII fixture texts only. Look at both final messages,
    # including the notebook wrapper added after the planner trace.
    assert 0 < len(record["text"]) < 120 and record["text"].isascii()
    return all(record["text"] not in m["content"] and record["id"] not in m["content"]
               for m in messages)


@pytest.fixture
def earlier(notebook, monkeypatch):
    monkeypatch.setenv("MAEZ_LLM_BACKEND", "llamacpp")
    monkeypatch.setenv("MAEZ_PROVENANCE_CLASS", "test")
    monkeypatch.delenv("MAEZ_EXPERIENCE_REVISION_LINKS", raising=False)
    return wakes._save(notebook, FIRST, op="retain", kind="interaction", **ROUTE)


def test_unselected_is_not_proof_of_withholding(notebook, earlier):
    wakes._reopen(notebook)
    packet, messages = _planner(notebook, bound=False)
    assert not packet["ready_record"]
    assert packet["record_index"] == [notebook.catalog(earlier)]
    assert FIRST in messages[-1]["content"] and not _withheld(messages, earlier)
    wakes._bury(notebook)
    wakes._reopen(notebook)
    packet, withheld = _planner(notebook, bound=False)
    assert not packet["ready_record"] and packet["records_total"] == notebook.PAGE + 1
    assert _withheld(withheld, earlier)
    packet, selected = _planner(notebook, bound=True)
    assert packet["ready_record"] == [notebook.projection(earlier)]
    assert not _withheld(selected, earlier)
    assert messages[0] == selected[0] == withheld[0]


@pytest.mark.parametrize("linked", [True, False])
def test_a_later_contradiction_changes_available_evidence_not_the_blind_reply(notebook, earlier, monkeypatch, linked):
    oe = notebook
    wakes._bury(oe)
    before, _ = _planner(oe, bound=True)
    assert before["ready_record"] == [oe.projection(earlier)]
    wakes._recall(oe, earlier["id"], **ROUTE)
    report = "Our ferry crossing was rescheduled for Sunday."
    action = {"op": "retain", "text": REVISED, "sources": [oe.source_id("interaction", report)]}
    if linked:
        action.update(op="revise", target=earlier["id"], relation="contradicts")
    _, saved = wakes._turn(oe, report, sources={"interaction": report}, action=action, **ROUTE)
    assert saved.confirmed_quiet
    rows = wakes._reopen(oe).read("owner")
    revision = rows[-1][0]["payload"]["record"]
    assert rows[0][0]["payload"]["record"] == earlier
    assert revision["previous"] == (earlier["id"] if linked else "")
    assert revision["standing"] == "unadjudicated"
    wakes._bury(oe)
    wakes._reopen(oe)
    after, messages = _planner(oe, bound=True)
    if not linked:
        assert after["ready_record"] == [oe.projection(earlier)]
        assert FIRST in messages[-1]["content"] and _withheld(messages, revision)
        return
    assert after["ready_record"] == [oe.projection(revision)]
    assert REVISED in messages[-1]["content"] and FIRST not in json.dumps(messages)
    assert report not in json.dumps(messages)
    unselected, absent = _planner(oe, bound=False)
    assert unselected["ready_record"] == [] and _withheld(absent, earlier) and _withheld(absent, revision)
    # Explicit historical inspection is a separate path. Opting in exposes
    # the challenge ID without silently inserting the later interpretation.
    monkeypatch.setenv("MAEZ_EXPERIENCE_REVISION_LINKS", "1")
    wakes._turn(oe, action={"op": "recall", "target": earlier["id"], "stage": "planner"}, **ROUTE)
    recalled, messages = _planner(oe, bound=False)
    original, = recalled["ready_record"]
    link, = original.pop("later_revisions")
    assert original == oe.projection(earlier)
    assert link["id"] == revision["id"] and link["relation_to_target"] == "contradicts"
    assert FIRST in messages[-1]["content"] and REVISED not in json.dumps(messages)
