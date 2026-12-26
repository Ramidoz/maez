"""04 join. Real request writer and parser against memory-only HTTP sockets."""

from copy import deepcopy
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from tests import test_body_inquiry as original
from tests.test_llamacpp_socket_stream import _FakeSocket, _slices, _wire

isolated, bi = original.isolated, original.bi
FLAG = "MAEZ_BODY_INTERVAL_COVERAGE"


class Wire:
    """Replace the socket, never the client, stream, completion or terminal flags."""

    def __init__(self, monkeypatch):
        from core.routing import brain_gateway, llm_client

        self.send = llm_client.chat
        self.connections = []
        self.queue = []
        self.replies = []
        self.gateway = brain_gateway.BrainGateway()
        monkeypatch.setattr(brain_gateway, "GATEWAY", self.gateway)
        monkeypatch.setattr(llm_client._socket, "create_connection", self.connect)
        monkeypatch.setattr(llm_client, "_llamacpp_base_url", lambda: "http://127.0.0.1:18080/v1")
        monkeypatch.setenv("MAEZ_LLM_BACKEND", "llamacpp")
        monkeypatch.setenv("MAEZ_COGNITIVE_ANCESTRY", "0")

    def plan(self, text="fixture", *, ending="stop", change=None):
        def event(content, terminal=None):
            choice = dict(index=0, delta={"content": content}, finish_reason=terminal)
            return b"data: " + json.dumps(dict(choices=[choice])).encode() + b"\n\n"

        chunks = [event(text), event("", "stop" if ending != "length" else "length")]
        if ending == "after":
            chunks.append(event("extra"))
        if ending != "missing":
            chunks.append(b"data: [DONE]\n\n")
        sock = _FakeSocket(_slices(_wire(*chunks)))
        sock.settimeout = lambda _: None
        if ending == "cancel":

            def cancel(_):
                self.gateway._in_flight.call.cancel()
                return b""

            sock.recv = cancel
        if ending == "error":
            sock.sendall = Mock(side_effect=OSError("fixture send error"))
        self.queue.append((sock, change))

    def connect(self, addr, **kwargs):
        assert addr == ("127.0.0.1", 18080)
        sock, _ = self.queue.pop(0)
        self.connections.append(sock)
        return sock

    def sent(self, index=-1):
        head, body = self.connections[index].sent.split(b"\r\n\r\n", 1)
        assert f"Content-Length: {len(body)}".encode() in head
        return json.loads(body)["messages"]

    def chat(self, **call):
        """Apply an optional final payload edit after the native sanitizer."""
        original_messages = deepcopy(call["messages"])
        _, change = self.queue[0]
        if change:

            def before_wire(body, url):
                payload = json.loads(body)
                change(payload["messages"])
                return json.dumps(payload).encode()

            assert "history_ticket" not in call
            call["history_ticket"] = SimpleNamespace(
                prepare_messages=lambda m, sanitizer: m,
                before_wire=before_wire,
                after_wire=lambda: None,
            )
        try:
            response = self.send(**call)
            self.replies.append(response)
            return response
        finally:
            assert call["messages"] == original_messages


@pytest.fixture
def wire(monkeypatch, bi):
    from core.routing import prompt_budget
    from core.routing import generation_boundary

    monkeypatch.setattr(generation_boundary, "thinking_prefilled", lambda *a, **kw: False)

    monkeypatch.setenv(FLAG, "1")
    monkeypatch.setattr(
        prompt_budget,
        "evaluate",
        lambda *a, **kw: prompt_budget.BudgetVerdict(100, 40960, 4096, 512, "fixture"),
    )
    body = original.FakeBody(4)
    monkeypatch.setattr(bi, "LIVE", body)
    monkeypatch.setattr(bi, "time", SimpleNamespace(monotonic_ns=lambda: body.now_ns))
    return Wire(monkeypatch)


def measurement(send, block, system="fixture"):
    from core.routing.focused_cognition import _measurement_chat

    return _measurement_chat(
        send,
        "fixture",
        system=system,
        owner_text="How was the night?",
        measurements=block,
        num_predict=10,
    )


@pytest.mark.parametrize("active", [None, "0", "1"])
@pytest.mark.parametrize("strip", [True, False])
def test_copied_control_token_and_unchanged_measurement(wire, bi, monkeypatch, active, strip):
    if active is None:
        monkeypatch.delenv(FLAG)
    else:
        monkeypatch.setenv(FLAG, active)
    look = bi.prepare_look()
    system = "fixture <|" if strip else "fixture"
    block = look.line + ("\n|>" if strip else "")
    wire.plan()
    answer, count, end = measurement(wire.chat, block, system)
    assert (answer, end) == ("fixture", "stop")
    sent = wire.sent()
    assert sent[0]["role"] == "system"
    assert sent[0]["content"] == (
        "fixture " if strip else f"fixture\n\n[OWN PROGRAM MEASUREMENTS]\n{block}"
    )
    assert sent[1] == {"role": "user", "content": "How was the night?"}
    retained = active != "1" or not strip
    assert count == (len(block) if retained else 0)
    assert bi.mark_look_delivered([look], block[:count]) is retained
    assert (bi.prepare_look() is None) is retained


@pytest.mark.parametrize("ending", ["missing", "after", "length", "stop"])
def test_count_requires_terminal_even_when_finish_says_stop(wire, bi, ending):
    block = bi.prepare_look().line
    wire.plan(ending=ending)
    reply, count, end = measurement(wire.chat, block)
    assert end == ("length" if ending == "length" else "stop")
    assert reply == ("fixtureextra" if ending == "after" else "fixture")
    assert block in wire.sent()[0]["content"]
    assert count == (len(block) if ending == "stop" else 0)


def test_stub_stop_or_replayed_response_has_no_transport_credit(wire, bi):
    block = bi.prepare_look().line
    wire.plan()
    assert measurement(wire.chat, block)[1] == len(block)
    stub = original.reply("fixture")
    stub._terminal_confirmed = stub._body_system_retained = True
    for response in [stub, wire.replies[0]]:
        assert measurement(Mock(return_value=response), block) == ("fixture", 0, "stop")


def test_cancelled_send_has_no_credit_and_does_not_poison_next_call(wire, bi):
    from core.routing.cancellable_brain_call import BrainPreempted

    block = bi.prepare_look().line
    wire.plan(ending="cancel")
    with pytest.raises(BrainPreempted):
        measurement(wire.chat, block)
    assert wire.connections[0].closed and bi._CURSOR is None
    wire.plan()
    assert measurement(wire.chat, block)[1] == len(block)


@pytest.mark.parametrize("edit", ["absent", "other_role", "echo", "changed", "suffix", "append"])
def test_only_complete_lines_at_the_actual_measurement_site(wire, bi, edit):
    look = bi.prepare_look()
    first = "fixture measurement"
    block = first + "\n" + look.line

    def change(messages):
        target = messages[0]
        if edit == "absent":
            messages.clear()
        elif edit == "other_role":
            target["role"] = "user"
        elif edit == "echo":
            messages[1]["content"] = target["content"]
            target["content"] = "fixture"
        elif edit == "changed":
            target["content"] = target["content"].replace(look.line, "changed")
        elif edit == "suffix":
            target["content"] += "0"
        else:
            target["content"] += "\noptional text"

    wire.plan(change=change)
    _, count, _ = measurement(wire.chat, block)
    partial = len(first) if edit in ("changed", "suffix") else 0
    assert count == (len(block) if edit == "append" else partial)
    assert bi.mark_look_delivered([look], block[:count]) == (edit == "append")


@pytest.mark.parametrize(
    "changed,revision,credited",
    [
        (0, "revised", True),
        (1, "revised", False),
        (0, "", False),
        (1, "", True),
        (0, "cancel", False),
        (1, "cancel", True),
        (0, "quiet", True),
        (1, "quiet", False),
    ],
)
def test_focused_optional_pass_uses_only_the_selected_response(
    wire, bi, changed, revision, credited
):
    from core.routing import focused_cognition as fc

    look = bi.prepare_look()
    question = "Did anything change?"
    ws = fc.WorkingSet([], "", question, 0, 0)

    def change(messages):
        messages[-1]["content"] = question

    def send(**call):
        call.pop("experience")  # only script selection of an optional follow-up
        response = wire.chat(**call)
        if len(wire.replies) == 1:
            response.experience_step = object()
        elif revision == "quiet":
            response.experience_quiet = True
        return response

    wire.plan("first", change=change if changed == 0 else None)
    wire.plan(
        revision or "  ",
        change=change if changed == 1 else None,
        ending="cancel" if revision == "cancel" else "stop",
    )
    result = fc.focused_synthesize(
        ws,
        surface="web",
        model="fixture",
        chat_fn=send,
        body_evidence=look.line,
        expected_felt_block=look.line,
        experience=SimpleNamespace(investigation=Mock()),
    )
    assert result.reply == {"cancel": "first", "": "first", "quiet": ""}.get(revision, revision)
    assert result.explicit_quiet == (revision == "quiet")
    assert result.investigation_interrupted == (revision == "cancel")
    assert result.finish_reason == "stop"
    assert wire.sent(1 - changed)[-1]["content"] == question + "\n\n" + look.line
    assert wire.sent(changed)[-1]["content"] == question
    assert result.delivered_felt_chars == (len(look.line) if credited else 0)


@pytest.mark.parametrize(
    "draft_lost,redo,expected",
    [
        (False, None, True),
        (True, None, False),
        (False, "lost", False),
        (True, "whole", True),
        (False, "empty", False),
        (False, "guard", False),
        (False, "audit_error", False),
        (False, "unavailable", False),
        (False, "temporal_guard", False),
        (False, "same_guard", False),
        (False, "partial", True),
    ],
)
def test_legacy_owner_credit_tracks_kept_user_frame(
    wire, bi, monkeypatch, draft_lost, redo, expected
):
    from core.plastic import chat_felt_body
    from core.routing import llm_client, prompt_budget
    from daemon import maez_daemon as md
    from tests.test_memory_integrity_invariant import DaemonHandleMessageContract

    helper = DaemonHandleMessageContract("test_handle_message_source_uses_audited_output")
    daemon = helper._build_daemon_for_handle_message()
    look = bi.prepare_look()

    def body(*a, looks, **kw):
        looks.append(look)
        return "first reading\n" + look.line, "association"

    def drop(messages):
        for entry in messages:
            if entry["role"] == "user":
                entry["content"] = entry["content"].replace(look.line, "missing")

    def audit(text, **kw):
        if redo == "guard":
            kw["outcome"]["mode"] = "guard_substitution"
            return "guard"
        if redo == "audit_error":
            kw["outcome"].update(standing="audit_error", skipped_reason="audit_error")
        elif redo == "unavailable":
            kw["outcome"].update(standing="judge_unavailable", mode="judge_unavailable")
        elif redo == "partial":
            kw["outcome"].update(standing="rewritten", mode="sentence", rewritten=True)
            return "draft"
        else:
            kw["outcome"].update(standing="prefilter_clean", mode="noop", rewritten=False)
        return text

    retry = redo in ("whole", "empty", "lost")
    first = md._ClaimReceiptAuditOutcome("draft", True, False, needs_redo=retry)
    kept = md._ClaimReceiptAuditOutcome("second", True, False)
    monkeypatch.setattr(
        md, "_audit_daemon_reply_for_claim_receipts", Mock(side_effect=[first, kept])
    )
    monkeypatch.setattr(chat_felt_body, "chat_felt_body", body)
    monkeypatch.setattr(prompt_budget, "evaluate_fail_safe", lambda *a, **kw: (None, False, "test"))
    monkeypatch.setattr(daemon, "_record_claim_receipt_redo_scar", Mock())
    wire.plan("draft. additional." if redo == "partial" else "draft", change=drop if draft_lost else None)
    if retry:
        wire.plan("  " if redo == "empty" else "second", change=drop if redo == "lost" else None)
    captured = {}
    with helper._handle_message_mock_stack(md, captured, audit_side_effect=audit):
        if redo in ("temporal_guard", "same_guard"):
            daemon._trf_apply_fragment_guard = md.MaezDaemon._trf_apply_fragment_guard.__get__(daemon)
            monkeypatch.setattr(md, "guard_temporal_ars_fragment", Mock(return_value=SimpleNamespace(
                guard_used=True, reason="fixture", text="replacement" if redo == "temporal_guard" else "draft",
            )))
        llm_client.chat.side_effect = wire.chat
        result = daemon.handle_message(
            "How was the night?",
            source="web",
            experience_owner=True,
            temporal_packet="NOW",
            signals_present=["fixture"],
            signals_absent=["screen"],
        )
    assert captured["audit_assistant_text_mock"].called and len(wire.connections) == (
        2 if retry else 1
    )
    if redo == "temporal_guard":
        assert result == "replacement"
    else:
        assert result == ("guard" if redo == "guard" else "second" if retry else "draft")
    message = wire.sent()[-2 if retry else -1]
    assert message["role"] == "user" and "association\n\nfirst reading\n" in message["content"]
    assert (look.line in message["content"]) == (redo != "lost" if retry else not draft_lost)
    signals = captured["audit_assistant_text_mock"].call_args.kwargs["signals_present"]
    audited = {"guard", "audit_error", "unavailable", "temporal_guard", "same_guard"}
    assert any(look.line in item for item in signals) == (expected or redo in audited)
    assert (bi._CURSOR is look) == expected


@pytest.mark.parametrize("origin,standing,mode,skipped,kept", [
    ("model_output", "judged_clean", "noop", None, True),
    ("model_output", "prefilter_clean", "noop", None, True),
    ("model_rewritten", "rewritten", "sentence", None, True),
    ("model_rewritten", "rewritten", "completion_rail", None, True),
    ("substrate_guard_replacement", "rewritten", "completion_rail", None, False),
    ("model_rewritten", "rewritten", "noop", "env_disabled", False),
    ("model_rewritten", "rewritten", "judge_unavailable", "judge_unavailable", False),
    ("model_rewritten", "rewritten", "action_claim_mismatch", None, False),
    ("model_rewritten", "rewritten", "sentence", "tool_continuation", False),
    ("model_output", "audit_error", "audit_error", None, False),
    ("unknown", "unknown", None, None, False),
])
def test_cycle_audit_cannot_complete_a_replaced_or_unconfirmed_look(
    wire, cycle_without_notebook, cycle, monkeypatch, origin, standing, mode, skipped, kept,
):
    """Run the audit settlement statements only. Never start a daemon loop."""
    import ast
    import inspect
    import textwrap
    from core.routing import llm_client

    monkeypatch.setattr(llm_client, "chat", wire.chat)
    monkeypatch.setattr(cycle.bi, "time", SimpleNamespace(monotonic_ns=lambda: cycle.body.now_ns))
    wire.plan("draft")
    assert cycle.run() == "draft"
    assert cycle.daemon._body_look_receipt
    tree = ast.parse(textwrap.dedent(inspect.getsource(cycle.md.MaezDaemon._loop)))
    block, = [
        n.body for n in ast.walk(tree) if isinstance(n, ast.Try)
        and any("_audit_result = _sc_audit(" in ast.unparse(s) for s in n.body if isinstance(s, ast.Assign))
    ]
    start = next(i for i, s in enumerate(block) if "_cycle_text_origin = _compose_origin(" in ast.unparse(s))
    end = next(i for i, s in enumerate(block) if ast.unparse(s).startswith("if _audit_result.rewritten:"))
    snippet = ast.Module(body=block[start:end], type_ignores=[])
    audit = SimpleNamespace(
        text_origin=origin, standing=standing, mode=mode, skipped_reason=skipped, rewritten=standing == "rewritten",
    )
    if skipped in {"env_disabled", "judge_unavailable"}:
        from core.safety import self_claim_audit as sca

        monkeypatch.setenv("MAEZ_SEMANTIC_AUDIT", "0" if skipped == "env_disabled" else "1")
        monkeypatch.setattr(sca, "_looks_obviously_clean", lambda _: False)
        monkeypatch.setattr(sca, "_find_flags", Mock(return_value=([], False)))
        monkeypatch.setattr(sca, "_emit", Mock())
        monkeypatch.setattr(sca, "_emit_rewrite_outcome", Mock())
        monkeypatch.setattr(sca, "_observe_perception_claim_support", Mock())
        audit = sca.audit("I don't have a grounded answer for that part. Remaining text.", surface="daemon_cycle")
        assert audit.text == "Remaining text."
        assert (audit.text_origin, audit.standing, audit.mode, audit.skipped_reason) == (origin, standing, mode, skipped)
    scope = vars(cycle.md) | dict(
        self=cycle.daemon, _cycle_text_origin="model_output",
        _audit_result=audit,
    )
    exec(compile(snippet, "<cycle-audit-TEST_ONLY>", "exec"), scope)
    cycle.settle()
    assert (cycle.bi._CURSOR is not None) is kept


@pytest.fixture
def cycle_without_notebook(monkeypatch):
    # The existing cycle harness imports the optional notebook. Keep it wholly
    # inactive, independent of the missing vendor journal on this checkout.
    import sys
    from core import learning
    from core.cognition.waking_thought import WakingThought

    monkeypatch.setattr(WakingThought, "begin", lambda *args: None)

    off = SimpleNamespace(runtime_scope=lambda *a, **kw: None, relationships_enabled=lambda: False)
    monkeypatch.setitem(sys.modules, "core.learning.ordinary_experience", off)
    monkeypatch.setattr(learning, "ordinary_experience", off, raising=False)


cycle = original.cycle


@pytest.mark.parametrize(
    "first_lost,later",
    [
        (False, None),
        (True, None),
        (False, "lost"),
        (True, "whole"),
        (False, "missing"),
    ],
)
def test_cycle_cursor_requires_its_completed_frame(
    wire, cycle_without_notebook, cycle, monkeypatch, first_lost, later
):
    from core.cognition import capability_manifest
    from core.routing import llm_client

    monkeypatch.setattr(llm_client, "chat", wire.chat)
    monkeypatch.setattr(cycle.bi, "time", SimpleNamespace(monotonic_ns=lambda: cycle.body.now_ns))
    look = cycle.bi.prepare_look()

    def drop(messages):
        for entry in messages:
            entry["content"] = entry["content"].replace(look.line, "missing")

    wire.plan("HEARTBEAT_OK", change=drop if first_lost else None)
    if later:
        offer = SimpleNamespace(
            capability="read_file",
            params={},
            executed=False,
            failure_reason="unavailable",
            result_text="",
        )
        monkeypatch.setattr(capability_manifest, "build_manifest", lambda **_: [offer])
        cycle.daemon._route_capability_nomination.return_value = offer
        wire.plan(
            "DONE",
            change=drop if later == "lost" else None,
            ending="missing" if later == "missing" else "stop",
        )
    assert cycle.run() == ("DONE" if later else "HEARTBEAT_OK")
    assert len(wire.connections) == (2 if later else 1)
    assert (look.line in wire.sent(0)[-1]["content"]) != first_lost
    assert cycle.bi._CURSOR is None
    if later:
        assert (look.line in wire.sent()[1]["content"]) == (later != "lost")
    cycle.settle()
    assert cycle.daemon._body_look_receipt is None
    assert (cycle.bi._CURSOR is not None) == (later == "whole" if later else not first_lost)


@pytest.mark.parametrize("lost", [0, 1])
def test_photo_retry_does_not_inherit_first_measurement(wire, bi, lost, monkeypatch):
    from core.routing import focused_cognition as fc

    monkeypatch.setattr(fc, "_photo_contradiction_sense_requested", lambda: False)
    line = bi.prepare_look().line

    def drop(messages):
        messages[0]["content"] = "missing"

    wire.plan("no citation", change=drop if lost == 0 else None)
    wire.plan("A garden [E1]", change=drop if lost == 1 else None)
    answer = fc.synthesize_photo_turn(
        analysis_text="A garden",
        caption="What grew?",
        model="fixture",
        surface="web",
        chat_fn=wire.chat,
        felt_measurements=line,
    )
    assert answer.reply == "A garden [E1]" and answer.finish_reason == "stop"
    assert wire.sent(1 - lost)[0]["content"].endswith("\n\n[OWN PROGRAM MEASUREMENTS]\n" + line)
    assert answer.delivered_felt_chars == (len(line) if lost == 0 else 0)


def test_no_coverage_is_the_same_wire_and_reply_even_on_a_changed_copy(wire, monkeypatch):
    results = []
    for value in (None, "0", "1"):
        if value is None:
            monkeypatch.delenv(FLAG)
        else:
            monkeypatch.setenv(FLAG, value)
        wire.plan()
        results.append(measurement(wire.chat, "fixture\n|>", "prefix <|"))
    assert wire.sent(0) == wire.sent(1) == wire.sent(2)
    assert results[0] == results[1] == ("fixture", len("fixture\n|>"), "stop")
    assert results[2] == ("fixture", 0, "stop")


def test_missing_endpoint_cannot_reuse_previous_credit(wire, bi):
    from core.routing.llm_client import BackendError

    line = bi.prepare_look().line
    wire.plan(ending="error")
    with pytest.raises(BackendError):
        measurement(wire.chat, line)
    assert bi._CURSOR is None and not wire.replies
    wire.plan()
    assert measurement(wire.chat, line)[1] == len(line)


def test_only_an_earlier_control_token_is_removed(wire, bi):
    line = bi.prepare_look().line
    wire.plan()
    answer, count, end = measurement(wire.chat, line, "fixture <bos>")
    assert wire.sent()[0]["content"] == "fixture \n\n[OWN PROGRAM MEASUREMENTS]\n" + line
    assert (answer, end) == ("fixture", "stop")
    assert count == len(line)


@pytest.mark.parametrize("focused,small", [(True, True), (True, False), (False, False)])
def test_cycle_echo_after_selection_cannot_grant_or_erase_exposure(
    wire, cycle_without_notebook, cycle, monkeypatch, focused, small
):
    from functools import partial
    from core.routing import llm_client

    monkeypatch.setattr(llm_client, "chat", wire.chat)
    monkeypatch.setattr(cycle.bi, "time", SimpleNamespace(monotonic_ns=lambda: cycle.body.now_ns))
    monkeypatch.setattr(cycle.md, "_cycle_focused_enabled", lambda: focused)
    if small:
        monkeypatch.setattr(
            cycle.md,
            "_build_cycle_focused_prompt",
            partial(cycle.md._build_cycle_focused_prompt, budget_tokens=1),
        )
    cycle.daemon._last_git_context = "fixture"
    line = cycle.bi.prepare_look().line
    cycle.daemon._capability_discovery_result = line
    wire.plan("HEARTBEAT_OK")
    assert cycle.run() == "HEARTBEAT_OK"
    assert wire.sent()[-1]["content"].count(line) == (1 if small else 2)
    cycle.settle()
    assert (cycle.bi._CURSOR is not None) != small


@pytest.mark.parametrize("moved", [False, True])
def test_cycle_credit_stays_at_injection_site_if_a_later_frame_is_added(
    wire, cycle_without_notebook, cycle, monkeypatch, moved
):
    from core.routing import llm_client

    monkeypatch.setattr(llm_client, "chat", wire.chat)
    monkeypatch.setattr(cycle.bi, "time", SimpleNamespace(monotonic_ns=lambda: cycle.body.now_ns))
    line = cycle.bi.prepare_look().line

    def change(messages):
        if moved:
            messages.append(dict(messages[-1]))
            messages[-2]["content"] = "missing"
        else:
            messages.append({"role": "user", "content": "secondary observation"})

    wire.plan("HEARTBEAT_OK", change=change)
    assert cycle.run() == "HEARTBEAT_OK"
    assert (line in wire.sent()[-1]["content"]) == moved
    assert (line in wire.sent()[-2]["content"]) != moved
    cycle.settle()
    assert (cycle.bi._CURSOR is not None) != moved


@pytest.mark.parametrize("at_wire", [False, True])
def test_focused_ineligible_reading_cannot_be_replaced_by_an_identical_echo(wire, bi, at_wire):
    from core.routing import focused_cognition as fc

    line = bi.prepare_look().line
    question = "How was the night?"
    ws = fc.WorkingSet([], "", question, 0, 0)

    def echo(messages):
        assert messages[1]["content"] == question
        messages[1]["content"] += "\n\n" + line

    def send(**call):
        if not at_wire:
            call["messages"] = deepcopy(call["messages"])
            echo(call["messages"])
        return wire.chat(**call)

    wire.plan(change=echo if at_wire else None)
    answer = fc.focused_synthesize(
        ws,
        surface="web",
        model="fixture",
        chat_fn=send,
        expected_felt_block=line,
        body_evidence="",
    )
    assert wire.sent()[1]["content"] == question + "\n\n" + line
    assert answer.delivered_felt_chars == 0
