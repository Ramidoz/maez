"""TEST_ONLY wire-to-journal checks with a private notebook and the actual SSE parser."""

from contextlib import closing
import hashlib
import json
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from tests import test_life_05_autonomous_wakes as wakes
from tests.test_llamacpp_stream_parser import _build_wire, _feed_in_slices

notebook = wakes.notebook


@pytest.mark.parametrize("variant", [
    "complete", "single_event", "no_done", "after_stop", "cancelled",
    "wrong_choice", "mixed_choices", "boolean_index", "missing_index",
    "same_reply", "different_reply", "partial_reply_id", "duplicate_index", "duplicate_reply_id",
])
def test_only_a_complete_reply_can_append_an_ordinary_observation(notebook, variant):
    from core.routing import llm_client

    oe = notebook
    value = "The blank tile was on the tray."
    messages = [{"role": "user", "content": value}]
    offer = oe.Scope(oe.Vault(oe.ROOT), "ambient", "daemon_cycle", {"perception": value}).prepare(
        messages, 256,
    )
    frame = hashlib.sha256(oe.canonical(offer.messages(messages))).hexdigest()
    directive = oe.MARKER + json.dumps({
        "op": "observe", "source": oe.source_id("perception", value), "text": value,
    })

    def chunk(*choices):
        return b"data: " + json.dumps({"choices": choices}).encode() + b"\n\n"

    content = {"index": 0, "delta": {"content": directive}, "finish_reason": None}
    stop = {"index": 0, "delta": {}, "finish_reason": "stop"}
    if variant in {"wrong_choice", "mixed_choices"}:
        content["index"] = 1
    if variant == "boolean_index":
        content["index"] = False
    if variant == "missing_index":
        del content["index"]
    events = [chunk(content), chunk(stop)]
    if variant in ("same_reply", "different_reply", "partial_reply_id", "duplicate_reply_id"):
        events[0] = events[0].replace(b'data: {', b'data: {"id":"A",', 1)
        if variant != "partial_reply_id":
            prefix = b'data: {"id":"B",' if variant == "different_reply" else b'data: {"id":"A",'
            events[1] = events[1].replace(b'data: {', prefix, 1)
        if variant == "duplicate_reply_id":
            events[0] = events[0].replace(b'data: {', b'data: {"id":"B",', 1)
    if variant == "duplicate_index":
        events[0] = events[0].replace(b'"index": 0', b'"index":1,"index":0', 1)
    if variant == "single_event":
        events = [chunk(content | {"finish_reason": "stop"})]
    if variant == "mixed_choices":
        events = [chunk(content, stop)]
    if variant == "after_stop":
        events.reverse()
    if variant != "no_done":
        events.append(b"data: [DONE]\n\n")
    parser = llm_client._LlamaCppStreamParser()
    reply = _feed_in_slices(parser, _build_wire(*events), 7)
    assert reply == directive
    assert parser.content_after_finish is (variant == "after_stop")
    if variant == "cancelled":
        parser.cancelled = True
    stream = SimpleNamespace(_parser=parser, ordinary_experience_offer=offer, wire_input_sha256=frame)
    cleaned, settled = llm_client._settle_ordinary_experience(SimpleNamespace(_raw_stream=stream), reply)
    assert settled and not cleaned.strip()
    rows = wakes._reopen(oe).read("ambient")
    verified = variant in {"complete", "single_event", "same_reply"}
    assert len(rows) == int(verified)
    assert offer.confirmed_quiet is verified
    if rows:
        assert rows[0][0]["payload"]["record"]["text"] == value
        assert rows[0][0]["payload"]["wire_sha256"] == frame


@pytest.mark.parametrize("named,usage_id,position,match", [
    (True, "A", "trailer", True),
    (True, "B", "trailer", False),
    (True, "B", "header", False),
    (True, None, "trailer", False),
    (True, "B", "before_valid", True),
    (False, None, "trailer", True),
    (False, "", "trailer", False),
    (False, "B", "trailer", False),
])
def test_usage_only_events_cannot_supply_a_foreign_operations_metadata(named, usage_id, position, match):
    from core.routing import llm_client

    def event(response_id, choices, **fields):
        if response_id is not None:
            fields["id"] = response_id
        return b"data: " + json.dumps(dict(choices=choices, **fields)).encode() + b"\n\n"

    def usage(response_id, model, amount):
        return event(response_id, [], model=model, usage=dict(prompt_tokens=amount, completion_tokens=7),
                     timings=dict(prompt_n=amount, predicted_n=7, prompt_ms=31))

    reply_id = "A" if named else None
    events = [
        event(reply_id, [dict(index=0, delta={"content": "kept"}, finish_reason=None)]),
        event(reply_id, [dict(index=0, delta={}, finish_reason="stop")]),
    ]
    events.insert(0 if position == "header" else 2, usage(usage_id, "other" if usage_id == "B" else "served", 101))
    if position == "before_valid":
        events.append(usage("A", "served", 96))
    parser = llm_client._LlamaCppStreamParser()
    reply = _feed_in_slices(parser, _build_wire(*events, b"data: [DONE]\n\n"), 7)
    assert reply == "kept"
    receipt = llm_client._settlement_observation(
        SimpleNamespace(_raw_stream=SimpleNamespace(_parser=parser)),
        started_wall=1, ended_wall=2, collected=reply, reply=reply,
    )
    assert receipt["finish"] == "stop"
    expected = 96 if position == "before_valid" else 101
    assert receipt["reported_usage_prompt_tokens"] == (expected if match else None)
    assert receipt["reported_prompt_tokens"] == (expected if match else None)
    assert receipt["reported_usage_completion_tokens"] == (7 if match else None)
    assert receipt["reported_generated_tokens"] == (7 if match else None)
    assert receipt["model_reported"] == ("served" if match else None)
    assert parser.server_prompt_ms == (31 if match else None)


@pytest.mark.parametrize("ending", ["stop", "length"])
@pytest.mark.parametrize("index", [0, 1])
def test_wake_cannot_inherit_another_choices_terminal(tmp_path, monkeypatch, index, ending):
    from core.cognition import waking_thought
    from core.cognition.continuous_stream import ContinuousStream
    from core.routing import generation_boundary, llm_client
    from tests.test_body_delivery_join_04 import Wire
    from tests.test_life_05_wake_join import _wake
    from tests.test_llamacpp_socket_stream import _FakeSocket, _slices, _wire

    def frame(choice, text, reason):
        item = dict(index=choice, delta={"content": text}, finish_reason=reason)
        return b"data: " + json.dumps({"choices": [item]}).encode() + b"\n\n"

    text = "I saw six empty shelves."
    events = (frame(index, text, None), frame(0, "", ending), b"data: [DONE]\n\n")
    wire = Wire(monkeypatch)
    sock = _FakeSocket(_slices(_wire(*events)))
    sock.settimeout = lambda _: None
    wire.queue.append((sock, None))
    monkeypatch.setattr(generation_boundary, "thinking_prefilled", lambda *a, **kw: False)
    messages = [{"role": "system", "content": "TEST_ONLY"}, {"role": "user", "content": "Stock?"}]
    path = tmp_path / "stream"
    with closing(ContinuousStream(path)) as stream:
        wake = _wake(monkeypatch, stream)
        wake.policy = Mock()
        wake.daemon._regulation_organ = SimpleNamespace(presence_vitals=lambda: {"gpu_temp_c": 40})
        wake.efforts.append(waking_thought._Effort(object(), time.monotonic(), 39))
        wake.history_tokens = 40
        try:
            response = wire.chat(model="TEST_ONLY", messages=messages, think=False, wake_frame=wake)
        except llm_client.BackendError as exc:
            assert index == 1 and ending == "stop" and "incomplete background" in str(exc)
            wake.finish("", tainted=False, interrupted=True)
        else:
            wake.received(response)
            wake.finish(wake.visible(response.message.content, False), tainted=False)
        assert wire.sent() == messages
        if ending == "length":
            assert wake.limited and wake.history_budget == 20
        assert wake.policy.observe.call_count == int(index == 0 and ending == "length")
    with closing(ContinuousStream(path)) as cold:
        replay = cold.window(messages=[], n_ctx=4096, headroom=1, count_tokens=lambda m: len(str(m)))
        assert (text in str(replay.messages)) is (index == 0 and ending == "stop")
