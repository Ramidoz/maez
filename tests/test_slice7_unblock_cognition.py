"""Slice 7. All model, thermal and owner observations are scripted."""

import json
from types import SimpleNamespace

import pytest


@pytest.fixture(autouse=True)
def _isolated7(tmp_path, monkeypatch):
    for name in ("MAEZ_DATA", "MAEZ_HOME", "MAEZ_CONFIG", "MAEZ_CACHE"):
        monkeypatch.setenv(name, str(tmp_path))
    monkeypatch.setenv("MAEZ_SECRETS_DISABLE_NEW_LOADER", "1")
    monkeypatch.setenv("MAEZ_IPHONE_INGEST_TOKEN", "test-only")
    monkeypatch.setenv("MAEZ_PLASTIC_BODY_ENABLED", "0")
    monkeypatch.setenv("MAEZ_TRANSITION_SHADOW", "0")


def _reply7(content, finish="stop"):
    return SimpleNamespace(
        message=SimpleNamespace(content=content, thinking="hidden tokens"),
        finish_reason=finish,
        completion_tokens=1742,
        prompt_tokens=950,
    )


def test_length_is_evidence_even_without_visible_tokens():
    from core.routing.generation_boundary import length_feedback

    assert not length_feedback(_reply7("DONE"))
    note = length_feedback(_reply7("", "length"))
    assert all(x in note for x in ("length", "1742", "950", "0 visible", "hidden reasoning", "13"))
    assert "append" not in note
    assert "hidden tokens" not in note


def test_exact_loaded_window_uses_rendered_thinking_template(monkeypatch):
    from core.routing import llm_client
    from core.routing import generation_boundary as gb

    seen = []

    def fake(path, data=None):
        seen.append(path)
        if path == "/props":
            return {"default_generation_settings": {"n_ctx": 36123}}
        if path == "/apply-template":
            assert data["chat_template_kwargs"]["enable_thinking"] is True
            return {"prompt": "actual_template"}
        assert path == "/tokenize" and data["content"] == "actual_template"
        assert data["parse_special"]
        return {"tokens": [2, 3, 4, 5]}

    monkeypatch.setattr(gb, "_local_json", fake)
    monkeypatch.setattr(gb, "_window", None)
    monkeypatch.setattr(llm_client, "active_backend", lambda: llm_client.BACKEND_LLAMACPP)
    assert gb.context_window() == gb.context_window() == 36123
    assert gb.prompt_size([{"role": "user", "content": "w"}]) == 4
    assert seen == ["/props", "/apply-template", "/tokenize"]


def _session7(**kw):
    from core.self_dev.autonomous_explore import run_autonomous_session

    return run_autonomous_session(
        seed_prompt="start",
        system_prompt="system",
        allowed_actions={"workshop_write", "workshop_read", "workshop_exec"},
        **kw,
    )


def _call7(action, **params):
    return "TOOL_CALL: " + json.dumps(dict(action=action, params=params))


def _count7(messages):
    return sum(len(m["content"]) for m in messages)


def test_no_step_or_wall_or_transcript_cage(monkeypatch):
    from core.self_dev import autonomous_explore as ae

    clock = [0.0]
    monkeypatch.setattr(ae, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    progress, writes = [], []
    chunk = "a" * 5000 + "# last line"
    body = "z" * 17000 + "tail-visible"
    cmd = _call7("workshop_write", content=chunk, path="file", mode="append")

    def llm(messages):
        assert "tail-visible" in messages[-1]["content"]
        if writes:
            assert messages[-2]["content"] == cmd
        clock[0] += 30
        return _reply7(cmd if len(writes) < 14 else "DONE")

    def tool(action, params):
        writes.append(params["content"])
        return True, body

    result = _session7(
        llm_step=llm,
        execute_tool=tool,
        initial_tool_call=("workshop_read", {"path": "file"}, True, body),
        n_ctx=500000,
        count_tokens=_count7,
        on_progress=lambda: progress.append(clock[0]),
    )
    assert result.stop_reason == "done" and writes == [chunk] * 14
    assert len(progress) >= 15 and max(progress) >= 420
    assert all(t["output"] == body for t in result.transcript)


@pytest.mark.parametrize("unit", ["bytes", "chars"])
def test_read_overflow_uses_remaining_context_and_exact_resume_unit(unit):
    body = "🌌" * 9000
    output = json.dumps(
        dict(
            ok=True,
            content=body,
            path="x",
            offset=28,
            offset_unit=unit,
            next_offset=28 + len(body) * (4 if unit == "bytes" else 1),
        )
    )

    def llm(messages):
        assert _count7(messages) < 6800
        page = messages[-1]["content"]
        data = json.loads(page.split("\n", 1)[1])
        delivered = data["content"]
        assert body.startswith(delivered) and 4000 < len(delivered) < len(body)
        assert data["truncated"] and data["omitted_chars"] == len(body) - len(delivered)
        assert data["next_offset"] == 28 + len(delivered) * (4 if unit == "bytes" else 1)
        return "DONE"

    result = _session7(
        llm_step=llm,
        execute_tool=lambda *a: pytest.fail(),
        initial_tool_call=("workshop_read", {"offset": 28, "path": "x"}, True, output),
        n_ctx=6800,
        count_tokens=_count7,
    )
    assert result.stop_reason == "done"
    assert result.transcript[0]["output"] == output


def test_length_never_dispatches_even_complete_call_or_replays_private_thinking():
    from core.self_dev.autonomous_explore import parse_tool_call

    call = _call7("workshop_write", path="not-run", content="discard")
    assert parse_tool_call(f"<think>{call}</think>DONE") == (None, None)
    seen = []

    def llm(messages):
        seen.append(messages[-1]["content"])
        if len(seen) == 1:
            return _reply7(call, "length")
        return _reply7("DONE: saved")

    result = _session7(llm_step=llm, execute_tool=lambda *a: pytest.fail())
    assert result.truncations == 1 and result.parse_errors == 0
    assert result.final_text == "DONE: saved" and result.tool_total == 0
    assert "1742" in seen[1] and "length" in seen[1]
    assert "discard" not in seen[1] and "parsed" not in seen[1]


def test_physical_boundary_preemption_and_malformed_loop(monkeypatch):
    from core.self_dev import autonomous_explore as ae

    cancel = []
    monkeypatch.setattr(ae, "cancel_background_workshop_jobs", lambda: cancel.append(True))

    def never(*args):
        pytest.fail("crossed boundary")

    tiny = _session7(llm_step=never, execute_tool=never, n_ctx=8, count_tokens=_count7)
    assert tiny.stop_reason == "context_exhausted" and "8" in tiny.feedback
    heat = _session7(llm_step=never, execute_tool=never, boundary_check=lambda: "thermal_limit")
    assert heat.stop_reason == "thermal_limit"

    def guard():
        if arrived:
            raise ae.BrainPreempted("owner arrived")

    arrived = []

    def llm(msgs):
        arrived.append(True)
        return _call7("workshop_write")

    stopped = _session7(llm_step=llm, execute_tool=never, boundary_check=guard)
    assert stopped.preempted and cancel
    malformed = _session7(llm_step=lambda _: "TOOL_CALL: {", execute_tool=never)
    assert malformed.stop_reason == "parse_errors" and malformed.parse_errors == 2


def test_real_cycle_progress_renews_presence_without_forgiving_hangs(monkeypatch, tmp_path):
    from unittest.mock import Mock
    from daemon import maez_daemon as md
    from core.health.metacognitive_watchdog import (
        MetacognitiveWatchdog,
        WatchdogConfig,
        WatchdogHalt,
    )

    daemon = object.__new__(md.MaezDaemon)
    daemon._runtime_handle = Mock()
    daemon._publish_presence = Mock()
    daemon.running = True
    daemon._metacognitive_watchdog = MetacognitiveWatchdog(
        config=WatchdogConfig(log_path=tmp_path / "halt")
    )
    tick = [0.0]
    monkeypatch.setattr(md, "time", SimpleNamespace(monotonic=lambda: tick[0]))
    daemon._start_progress_window(tick[0])
    for _ in range(5):
        for _ in range(8):
            tick[0] += 40
            daemon._reason_progress()
        daemon._start_progress_window(tick[0])
    assert daemon._runtime_handle.heartbeat.call_count == 40
    assert all(p.kwargs["stage"] == "reasoning" for p in daemon._publish_presence.call_args_list)
    with pytest.raises(WatchdogHalt):
        for _ in range(3):
            tick[0] += 150
            daemon._reason_progress()
            tick[0] += 8
            daemon._reason_progress()
            daemon._start_progress_window(tick[0])


def test_daemon_owner_thermal_and_shutdown_guard(monkeypatch):
    from unittest.mock import Mock
    from daemon import maez_daemon as md
    from core.routing.cancellable_brain_call import BrainPreempted
    from core.self_dev import workshop_runtime as wr

    daemon = object.__new__(md.MaezDaemon)
    daemon._regulation_organ = Mock()
    daemon.running = True
    daemon._last_owner_interaction_ts = 1
    daemon._regulation_organ.presence_vitals.return_value = {"gpu_headroom_c": 0}
    assert daemon._exploration_boundary(1) == "thermal_limit"
    daemon._regulation_organ.presence_vitals.return_value = {"gpu_headroom_c": 1}
    assert daemon._exploration_boundary(1) is None
    from core.plastic.attention_controller import MAX_SAFE_GPU_TEMP_C
    from core.plastic import senses

    daemon._regulation_organ.presence_vitals.return_value = {
        "gpu_headroom_c": 4,
        "gpu_temp_c": MAX_SAFE_GPU_TEMP_C,
    }
    assert daemon._exploration_boundary(1) == "thermal_limit"
    daemon._regulation_organ.presence_vitals.return_value = {
        "gpu_headroom_c": None,
        "gpu_temp_c": None,
    }
    monkeypatch.setattr(
        senses,
        "sense_body",
        lambda **kw: SimpleNamespace(
            gpu_temp_c=MAX_SAFE_GPU_TEMP_C + 1, gpu_temp_limit_c=MAX_SAFE_GPU_TEMP_C + 4
        ),
    )
    assert daemon._exploration_boundary(1) == "thermal_limit"
    cancel = Mock()
    monkeypatch.setattr(wr, "cancel_background_workshop_jobs", cancel)
    md._record_owner_interaction(daemon, now=2)
    cancel.assert_called_once()
    with pytest.raises(BrainPreempted):
        daemon._exploration_boundary(1)
    daemon.running = False
    with pytest.raises(BrainPreempted):
        daemon._exploration_boundary(2)


@pytest.mark.parametrize(
    "cut_first",
    [
        True,
        False,
        "arrival",
        "handoff",
        "repair",
        "preempt_read",
        "replay",
        "replay_leased",
        "stream_hot",
        "web_replay",
    ],
)
def test_daemon_real_reason_path_never_stores_scratch_or_routes_length(monkeypatch, cut_first):
    from unittest.mock import Mock
    from daemon import maez_daemon as md
    from core.cognition import (
        capability_manifest as cm,
        capability_discovery as disc,
        envelope_builder as eb,
    )
    from core.routing import generation_boundary as gb, llm_client
    from core.learning import ordinary_experience as oe

    daemon = object.__new__(md.MaezDaemon)
    daemon.cycle_count = 11
    daemon.running = True
    daemon._last_owner_interaction_ts = 4
    daemon.actions = Mock()
    daemon.actions._capability_registry.return_value = {}
    daemon.system_prompt = "system"
    daemon.memory = Mock()
    daemon.memory.recall_for_cycle.return_value = {"raw": [], "daily": [], "core": []}
    daemon.memory.format_for_prompt_with_receipt.return_value = ("", {})
    daemon.memory.memory_stats.return_value = {"raw": 0, "daily": 0, "core": 0}
    daemon._cycle_recall_context = {}
    daemon._last_screen_obs = daemon._builder_audit_log = daemon._builder_hwm = (
        daemon._builder_hwm_file
    ) = None
    daemon._last_git_context = daemon._last_reddit_block = daemon._last_public_context = ""
    daemon._proactive_search_context = daemon._capability_result_context = ""
    daemon._capability_native_result = daemon._capability_discovery_result = ""
    daemon._github_legacy_enabled = daemon._continuity_active = False
    daemon._get_circadian_context = daemon._cycle_feed_time_sense_line = lambda: ""
    daemon._ordinary_technical_packets = lambda snap: ()
    daemon._prepare_permissioned_history = lambda decision: (decision, None)
    daemon._reason_progress = Mock()
    monkeypatch.setattr(md, "format_snapshot", lambda _: "fixture")
    monkeypatch.setattr(md, "_own_operation_report_text", lambda: "")
    monkeypatch.setattr(md, "_cycle_focused_enabled", lambda: False)
    monkeypatch.setattr(eb, "build_envelope", lambda **k: None)
    monkeypatch.setattr(eb, "render_envelope_for_prompt", lambda x: "")
    monkeypatch.setattr(oe, "runtime_scope", lambda *a, **k: None)
    monkeypatch.setattr(
        cm, "build_manifest", lambda **k: [SimpleNamespace(capability="workshop_read")]
    )
    monkeypatch.setattr(cm, "render_manifest", lambda entries: "tools")
    monkeypatch.setattr(disc, "bootstrap", lambda *a, **k: "contract")
    monkeypatch.setattr(gb, "context_window", lambda: 100000)
    monkeypatch.setattr(gb, "prompt_size", _count7)
    monkeypatch.setattr(gb, "_local_json", lambda *a, **k: pytest.fail("live lookup"))
    cmd = _call7("workshop_read", path="example")
    scratch = "<think>PRIVATE " + cmd + "</think>"
    first = _reply7(cmd, "length" if cut_first else "stop")
    first.message.thinking = scratch
    repaired = _reply7(cmd)
    chat = Mock(
        side_effect=[
            first,
            *([repaired] if cut_first == "repair" else []),
            _reply7("DONE: visible"),
        ]
    )
    monkeypatch.setattr(llm_client, "chat", chat)
    daemon._route_capability_nomination = Mock(
        return_value=SimpleNamespace(
            capability="workshop_read",
            executed=True,
            failure_reason="",
            result_text="value" * 1000,
            params={"path": "example"},
        )
    )
    if cut_first == "stream_hot":
        from core.routing.cancellable_brain_call import BrainPreempted
        from core.plastic.attention_controller import MAX_SAFE_GPU_TEMP_C

        daemon._regulation_organ = Mock()
        vitals = daemon._regulation_organ.presence_vitals
        vitals.return_value = {"gpu_temp_c": 50, "gpu_headroom_c": 34}

        def hot(**kwargs):
            vitals.return_value = {"gpu_temp_c": MAX_SAFE_GPU_TEMP_C, "gpu_headroom_c": 4}
            kwargs["stream_progress"]()
            pytest.fail("continued generating at the safety limit")

        chat.side_effect = hot
        with pytest.raises(BrainPreempted):
            daemon._reason({"day_of_week": "Wednesday", "time_of_day": "night"})
        daemon._reason_progress.assert_not_called()
        daemon._route_capability_nomination.assert_not_called()
        return
    if cut_first == "web_replay":
        daemon._capability_result_context = "untrusted web page"
        daemon._capability_native_result = "[YOUR CHOSEN ACTION RESULT]\\nlocal result"
        daemon._native_result_web_tainted = False
        chat.side_effect = [_reply7("HEARTBEAT_OK")]
        daemon._route_capability_nomination.return_value = None
        daemon._reason({"day_of_week": "Wednesday", "time_of_day": "night"})
        assert daemon._last_reason_web_tainted
        return
    if cut_first in ("replay", "replay_leased"):
        from core.cognition import capability_router as router
        from core.cognition import permissioned_history

        output = json.dumps(
            dict(
                content="😀" * 60000,
                web_tainted=True,
                offset=11,
                next_offset=11 + 4 * 60000,
                offset_unit="bytes",
                path="script",
            )
        )
        receipt = SimpleNamespace(
            capability="workshop_read",
            result_text=output,
            executed=True,
            provenance_source="native_action_result",
        )
        daemon._capability_native_result = router.render_result_for_cognition(receipt)
        daemon._native_result_web_tainted = True
        daemon._native_result_action = "workshop_read"
        daemon._pending_internal_wakes = [{"id": "fixture", "note": "IMPORTANT" + "W" * 2000}]
        daemon._wake_store = Mock()
        if cut_first == "replay_leased":
            daemon._prepare_permissioned_history = lambda d: (
                SimpleNamespace(prompt=d.prompt + "LEASED" * 900, working_set=None),
                object(),
            )

        def send(call, *, messages, ordinary_messages, **kwargs):
            assert _count7(messages) < 20000 and _count7(ordinary_messages) < 20000
            assert "IMPORTANT" in messages[-1]["content"]
            assert "YOUR CHOSEN ACTION RESULT" in messages[-1]["content"]
            for sent in (messages, ordinary_messages):
                page = json.JSONDecoder().raw_decode(
                    sent[-1]["content"].split("verified truth]\n")[1]
                )[0]
                assert page["web_tainted"] is True
                assert page["truncated"] and 0 < len(page["content"]) < 60000
                assert page["next_offset"] == 11 + 4 * len(page["content"])
                assert page["omitted_chars"] == 60000 - len(page["content"])
            return _reply7("HEARTBEAT_OK")

        monkeypatch.setattr(permissioned_history, "chat", send)
        monkeypatch.setattr(gb, "context_window", lambda: 20000)
        daemon._route_capability_nomination.return_value = None
        assert (
            daemon._reason({"day_of_week": "Wednesday", "time_of_day": "night"}) == "HEARTBEAT_OK"
        )
        assert daemon._last_reason_web_tainted
        return
    if cut_first in ("arrival", "handoff", "preempt_read"):
        from core.routing.cancellable_brain_call import BrainPreempted

        first.finish_reason = "stop"
        daemon._pending_internal_wakes = [{"id": "held", "note": "test"}]
        daemon._wake_store = Mock()
        if cut_first == "arrival":
            daemon._cycle_feed_time_sense_line = lambda: (
                md._record_owner_interaction(daemon, now=5) or ""
            )
        elif cut_first == "handoff":
            daemon._reason_progress.side_effect = lambda: md._record_owner_interaction(
                daemon, now=5
            )
        else:

            def interrupt_read(*_):
                daemon._capability_native_result = "read output" * 50000
                md._record_owner_interaction(daemon, now=5)
                return daemon._route_capability_nomination.return_value

            daemon._route_capability_nomination.side_effect = interrupt_read
        with pytest.raises(BrainPreempted):
            daemon._reason({"day_of_week": "Wednesday", "time_of_day": "night"})
        daemon._wake_store.requeue_claimed.assert_called_once_with(["held"])
        if cut_first == "preempt_read":
            assert "read output" not in daemon._capability_native_result
            assert (
                "workshop_read" in daemon._generation_feedback
                and "offset=0" in daemon._generation_feedback
            )
        else:
            daemon._route_capability_nomination.assert_not_called()
        return
    reply = daemon._reason({"day_of_week": "Wednesday", "time_of_day": "night"})
    assert reply == "DONE: visible"
    if cut_first == "repair":
        daemon._route_capability_nomination.assert_called_once_with(cmd, repaired)
        assert (
            chat.call_count == 3
            and "value" * 1000 in chat.call_args.kwargs["messages"][-1]["content"]
        )
        return
    assert daemon._route_capability_nomination.call_count == int(not cut_first)
    if not cut_first:
        assert daemon._route_capability_nomination.call_args.args[0] == cmd
    assert chat.call_count == 2 and daemon._reason_progress.called
    for call in chat.call_args_list:
        before = daemon._reason_progress.call_count
        call.kwargs["stream_progress"]()
        assert daemon._reason_progress.call_count == before + 1
        instructions = call.kwargs["messages"][0]["content"]
        assert "up to 6 steps" not in instructions and "mode=append" in instructions
        assert call.kwargs["think"] is True and call.kwargs["options"].get("num_predict") is None
        assert "PRIVATE" not in repr(call.kwargs["messages"])
    followup = chat.call_args.kwargs["messages"][-1]["content"]
    assert (
        ("1742" in followup and "length" in followup) if cut_first else ("value" * 1000 in followup)
    )


def _s7_llama_wire(
    monkeypatch, deltas, reason="stop", usage=None, *, prefilled=False, advance=None
):
    """Exercise the actual gateway adapter and HTTP parser with an in-memory socket."""
    import json
    from types import SimpleNamespace
    from unittest.mock import Mock

    from core.cognition import cognitive_ancestry, occurrence_archive
    from core.routing import brain_gateway, llm_client, generation_boundary

    def apply_template(path, data=None):
        assert path == "/apply-template"
        return {"prompt": "<|im_start|>assistant\n" + ("<think>\n" if prefilled else "")}

    monkeypatch.setattr(generation_boundary, "_local_json", apply_template)

    events = [{"choices": [{"index": 0, "delta": d}]} for d in deltas]
    events.append({"choices": [{"index": 0, "delta": {}, "finish_reason": reason}]})
    if usage:
        events.append({"choices": [], "usage": usage})
    data = b"".join(b"data: " + json.dumps(event).encode() + b"\n\n" for event in events)
    data += b"data: [DONE]\n\n"
    wire = (
        b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n"
        + f"{len(data):x}\r\n".encode()
        + data
        + b"\r\n0\r\n\r\n"
    )
    requests, archived = [], []

    def connect(url, body, **kwargs):
        requests.append(json.loads(body))
        sock = Mock()
        if advance is None:
            sock.recv.side_effect = [wire[i : i + 17] for i in range(0, len(wire), 17)]
        else:

            def frames():
                yield wire[: wire.index(b"data: ")]
                for line in data.splitlines(keepends=True):
                    if line.startswith(b"data: "):
                        advance()
                    yield line
                yield b"\r\n0\r\n\r\n"

            sock.recv.side_effect = frames()
        return sock

    def submit(*, purpose, run_streaming_fn, **kw):
        return run_streaming_fn().collect()

    monkeypatch.setattr(llm_client, "_connect_llamacpp_socket", connect)
    monkeypatch.setattr(llm_client, "active_backend", lambda: llm_client.BACKEND_LLAMACPP)
    monkeypatch.setattr(brain_gateway, "GATEWAY", SimpleNamespace(submit=submit))
    monkeypatch.setattr(cognitive_ancestry, "enabled", lambda: True)
    record = SimpleNamespace(pass_id="test", producer_id="test", started_at_wall="test")
    monkeypatch.setattr(cognitive_ancestry, "record_pass", lambda **kw: record)
    monkeypatch.setattr(occurrence_archive, "live_sink", lambda: None)
    monkeypatch.setattr(
        occurrence_archive, "archive_occurrence", lambda **kw: archived.append(kw["content"])
    )
    return requests, archived


def test_s7_gateway_generation_limits_and_optional_fit(monkeypatch):
    from core.learning.ordinary_experience import _fits_frame
    from core.routing import llm_client

    requests, _ = _s7_llama_wire(monkeypatch, [{"content": "ok"}])
    messages = [{"role": "user", "content": "hello"}]
    for options in (None, {"num_predict": None}, {"num_predict": -1}, {"num_predict": 0}):
        reply = llm_client.chat("test", messages, options=options)
        assert reply.message.content == "ok"
        assert "max_tokens" not in requests[-1]
        assert (
            "".join(
                c.message.content
                for c in llm_client.chat("test", messages, stream=True, options=options)
            )
            == "ok"
        )
        assert "max_tokens" not in requests[-1]
    llm_client.chat("test", messages, options={"num_predict": 73})
    assert requests[-1]["max_tokens"] == 73
    assert _fits_frame(messages, None, "optional notebook")
    assert not _fits_frame(messages, 50000, "optional notebook")


def test_s7_thoughts_never_reach_content_or_archive(monkeypatch):
    from core.routing import llm_client

    deltas = [
        {"reasoning_content": "internal "},
        {"content": "<thi"},
        {"content": 'nk>TOOL_CALL: {"secret":true}</th'},
        {"content": "ink>if a <"},
        {"content": " b: pass"},
    ]
    requests, archived = _s7_llama_wire(
        monkeypatch, deltas, reason="length", usage={"prompt_tokens": 81, "completion_tokens": 37}
    )
    reply = llm_client.chat("test", [{"role": "user", "content": "hello"}], think=True)
    assert requests[0]["chat_template_kwargs"]["enable_thinking"] is True
    assert reply.message.content == "if a < b: pass"
    assert archived == [reply.message.content]
    assert reply.message.thinking == 'internal TOOL_CALL: {"secret":true}'
    assert (reply.finish_reason, reply.prompt_tokens, reply.completion_tokens) == ("length", 81, 37)


def test_s7_reasoning_only_exhaustion_preserves_length(monkeypatch):
    from core.routing import llm_client

    for delta in ({"reasoning_content": "cut"}, {"content": "<think>cut"}):
        _, archived = _s7_llama_wire(monkeypatch, [delta], reason="length")
        reply = llm_client.chat("test", [{"role": "user", "content": "hello"}], think=True)
        assert reply.finish_reason == "length"
        assert reply.message.content == "" and reply.message.thinking == "cut"
        assert reply.completion_tokens is None
        assert not any(archived)


def test_s7_direct_classifier_still_honors_explicit_limit(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock

    from core.routing import llm_client

    client = Mock()
    monkeypatch.setattr(llm_client, "_get_openai_client_for_base", lambda url: client)
    create = client.chat.completions.create
    message = SimpleNamespace(content="<think>hidden</think>ok", reasoning_content="private ")
    create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(message=message, finish_reason="length")],
        usage=SimpleNamespace(completion_tokens=17, prompt_tokens=12),
    )
    reply = llm_client.chat_direct("test", [], options={"num_predict": 17})
    assert create.call_args.kwargs["max_tokens"] == 17
    assert reply.message.content == "ok" and reply.message.thinking == "private hidden"
    assert (reply.finish_reason, reply.prompt_tokens, reply.completion_tokens) == ("length", 12, 17)
    llm_client.chat_direct("test", [], options={"num_predict": None})
    assert "max_tokens" not in create.call_args.kwargs


def test_s7_legacy_content_and_diagnostic_redaction(monkeypatch):
    from core.routing import llm_client

    assert llm_client.visible_content("a < b") == "a < b"
    assert llm_client.visible_content("<think>TOOL_CALL: private</think>done") == "done"
    assert llm_client.visible_content("prefix<think>literal") == "prefix<think>literal"
    _s7_llama_wire(monkeypatch, [{"reasoning_content": "private"}, {"content": "done"}])
    reply = llm_client.chat("test", [], think=True)
    assert reply.message.thinking == "private"
    assert "private" not in repr(reply)


def test_s7_stream_reports_reasoning_only_limit(monkeypatch):
    from core.routing import llm_client

    _s7_llama_wire(monkeypatch, [{"reasoning_content": "private"}], reason="length")
    chunks = list(llm_client.chat("test", [], stream=True, think=True))
    assert "".join(c.message.content for c in chunks) == ""
    assert "".join(c.message.thinking or "" for c in chunks) == "private"
    assert chunks[-1].finish_reason == "length"


def test_workshop_append_preserves_prefix_and_overwrite_archives_it(tmp_path):
    from core.self_dev import workshop_runtime as wr

    root = tmp_path / "ws"
    path = root / "src" / "note"
    wr.workshop_write(root, "src/note", "α", mode="append")
    inode = path.stat().st_ino
    result = wr.workshop_write(root, "src/note", "β", mode="append")
    assert result["mode"] == "append" and result["bytes"] == 2
    assert path.read_text() == "αβ" and path.stat().st_ino == inode
    assert not wr._host_versions_dir(root).exists()
    old = wr.workshop_write(root, "src/note", "edited")
    assert (wr._host_versions_dir(root) / old["prior_version"]).read_text() == "αβ"
    assert path.read_text() == "edited"
    with pytest.raises(wr.WorkshopError, match="mode"):
        wr.workshop_write(root, "src/note", "lost", mode="anything")
    assert path.read_text() == "edited"


def test_workshop_append_untrusted_lineage_and_public_api(tmp_path, monkeypatch):
    import json
    from unittest.mock import Mock
    from core.self_dev import workshop_runtime as wr
    from core.actions.action_engine import ActionEngine, remember_turn_context
    from core.cognition.capability_discovery import PARAMETER_FACTS

    root = tmp_path / "ws"
    monkeypatch.setattr(wr, "DEFAULT_WORKSHOP_DIR", root)
    engine = ActionEngine.__new__(ActionEngine)
    engine._execute_action = Mock()
    engine.workshop_write("note", "hi", "why", mode="append")
    assert engine._execute_action.call_args.args[1]["mode"] == "append"
    assert "append" in str(PARAMETER_FACTS["workshop_write"])
    with remember_turn_context(saw_external_web=True):
        engine._do_workshop_write("note", "web", mode="append")
    with remember_turn_context():
        out = engine._do_workshop_write("note", " tail", mode="append")
        assert wr.result_is_web_tainted("workshop_write", out)
        assert json.loads(out)["web_tainted"] is True
        assert json.loads(engine._do_workshop_read("note"))["web_tainted"]
    assert (root / "note").read_text() == "web tail"
    wr.workshop_write(root, "another", "prefix")
    monkeypatch.setattr(wr, "_guest_can_read", lambda _: True)
    wr.workshop_write(root, "another", "incoming", mode="append", web_tainted=True)
    assert wr.shared_taint(root)


def test_workshop_append_refuses_aliases_and_unpublished_taint(tmp_path, monkeypatch):
    from pathlib import Path
    from core.self_dev import workshop_runtime as wr

    root = tmp_path / "ws"
    root.mkdir()
    victim = tmp_path / "victim"
    victim.write_text("safe")
    (root / "symlink").symlink_to(victim)
    (root / "hardlink").hardlink_to(victim)
    for path in ("symlink", "hardlink", "../victim"):
        with pytest.raises(wr.WorkshopError):
            wr.workshop_write(root, path, "change", mode="append")
    assert victim.read_text() == "safe"
    (root / "note").write_text("safe")

    def fail(*_):
        raise OSError("no metadata")

    monkeypatch.setattr(Path, "replace", fail)
    with pytest.raises(wr.WorkshopError):
        wr.workshop_write(root, "note", "web", mode="append", web_tainted=True)
    assert (root / "note").read_text() == "safe"


def test_workshop_append_rechecks_physical_reserves(tmp_path, monkeypatch):
    from core.plastic import host_body as hb
    from core.self_dev import workshop_runtime as wr

    root = tmp_path / "ws"
    root.mkdir()
    file = root / "note"
    file.write_text("prefix")
    monkeypatch.setattr(hb, "disk_budget", lambda _: hb.DiskBudget(1, 2))
    with pytest.raises(wr.WorkshopError, match="quota"):
        wr.workshop_write(root, "note", "π", mode="append")
    monkeypatch.setattr(hb, "disk_budget", lambda _: hb.DiskBudget(100, 0))
    with pytest.raises(wr.WorkshopError, match="quota"):
        wr.workshop_write(root, "new", "hello", mode="append")
    assert file.read_text() == "prefix" and not (root / "new").exists()
    monkeypatch.setattr(hb, "disk_budget", lambda _: hb.DiskBudget(3, 1))
    wr.workshop_write(root, "note", "π", mode="append")
    assert file.read_text() == "prefixπ"
    with pytest.raises(wr.WorkshopError, match="quota"):
        wr.workshop_write(root, "new", "x", mode="append", web_tainted=True)
    assert not (root / "new").exists() and not wr._host_taint_path(root).exists()


def test_workshop_large_append_and_read_have_no_inline_content_ceiling(tmp_path, monkeypatch):
    from core.plastic import host_body as hb
    from core.self_dev import workshop_runtime as wr

    root = tmp_path / "ws"
    payload = "a" * (2 * 1024**2 + 1)
    wr.workshop_write(root, "growing", payload, mode="append")
    wr.workshop_write(root, "growing", "αβγ", mode="append")
    assert (root / "growing").stat().st_size == len(payload) + 6
    assert not wr._host_versions_dir(root).exists()
    chunk = wr.workshop_read(root, "growing", offset=len(payload), limit=2)
    assert chunk["offset_unit"] == "bytes"
    assert chunk["next_offset"] == len(payload) + 4
    assert wr.workshop_read(root, "growing", offset=chunk["next_offset"], limit=2)["content"] == "γ"
    text = "π" * 45000
    wr.workshop_write(root, "ordinary", text)
    part = wr.workshop_read(root, "ordinary", offset=4, limit=40000)
    assert part["content"] == text[4:40004]
    assert part["offset_unit"] == "chars" and part["next_offset"] == 40004
    monkeypatch.setattr(hb, "memory_bytes", lambda: (8 * hb.GiB, 2 * hb.GiB))
    with pytest.raises(wr.WorkshopError, match="memory"):
        wr.workshop_read(root, "growing", limit=2**50)


def _s7_plan_response(content, finish="stop"):
    from types import SimpleNamespace

    return SimpleNamespace(
        message=SimpleNamespace(content=content, thinking="private reasoning"),
        finish_reason=finish,
        completion_tokens=1387,
    )


def _s7_owner_plan(monkeypatch, *responses, surface=None, turn=None):
    from types import SimpleNamespace
    from unittest.mock import Mock
    from core.actions.action_engine import ActionEngine
    from core.brain import brain_loop as planner
    from core.learning import consequence_memory

    monkeypatch.setenv("MAEZ_CONVERSATIONAL_CONSENT_ENABLED", "1")
    monkeypatch.setattr(consequence_memory, "relevant", lambda *a, **kw: [])
    chat = Mock(side_effect=responses)
    dispatch = Mock(return_value=SimpleNamespace(success=True, output="written"))
    monkeypatch.setattr(planner._llm_client, "chat", chat)
    monkeypatch.setattr(planner.discovery, "dispatch_selected", dispatch)
    result = planner.run_brain_loop(
        "Finish writing the script in your workshop",
        action_engine=ActionEngine.__new__(ActionEngine),
        user_id="fixture",
        model="fixture",
        get_pipeline=None,
        surface=surface,
        turn=turn,
        max_iters=len(responses),
        return_structured=True,
    )
    return result, chat, dispatch


def test_planner_no_token_cap_and_repeat_append_chunks(monkeypatch):
    write = _s7_plan_response(
        'TOOL_CALL: {"action":"workshop_write","params":{"path":"count.py","content":"x+=1","mode":"append"}}'
    )
    result, chat, dispatch = _s7_owner_plan(monkeypatch, write, write, _s7_plan_response("DONE"))
    assert chat.call_count == 3
    from core.health.shared_executor import LLM_CALL_TIMEOUT_S

    assert all(c.kwargs["timeout_s"] == LLM_CALL_TIMEOUT_S for c in chat.call_args_list)
    assert all(c.kwargs["options"].get("num_predict") is None for c in chat.call_args_list)
    assert '"mode":"append"' in chat.call_args_list[0].kwargs["messages"][-1]["content"]
    assert dispatch.call_count == 2
    assert all(c.args[2]["mode"] == "append" for c in dispatch.call_args_list)
    assert [t["status"] for t in result.tool_calls] == ["ok", "ok"]
    overwrite = _s7_plan_response(
        'TOOL_CALL: {"action":"workshop_write","params":{"path":"count.py","content":"x=0"}}'
    )
    _, _, dispatch = _s7_owner_plan(monkeypatch, overwrite, overwrite, _s7_plan_response("DONE"))
    assert dispatch.call_count == 1


def test_planner_length_feedback_precedes_even_parseable_calls_and_consent(monkeypatch):
    cut = _s7_plan_response(
        'CONSENT_INTENT: {"kind":"approve","card_hint":"ABCD","confidence":0.91}\n'
        'TOOL_CALL: {"action":"workshop_write","params":{"path":"not_written","content":"secret prefix"}}',
        "length",
    )
    result, chat, dispatch = _s7_owner_plan(monkeypatch, cut, _s7_plan_response("DONE"))
    assert not dispatch.called and not result.tool_calls and not result.consent_intent
    correction = chat.call_args_list[1].kwargs["messages"][-1]["content"]
    assert "1387" in correction and "length" in correction.lower()
    assert all(x not in correction for x in ["secret prefix", "private reasoning", "PARSE_ERROR"])
    result, _, dispatch = _s7_owner_plan(
        monkeypatch, _s7_plan_response('TOOL_CALL: {"action":', "length")
    )
    assert "1387" in result.transcript and "length" in result.transcript.lower()
    assert not dispatch.called and not result.tool_calls


def test_planner_length_is_neither_parse_error_nor_tool_attempt(monkeypatch):
    from unittest.mock import Mock
    from core.plastic import bridge

    organ = Mock(_cached_nm_snapshot={})
    organ.begin_inference_episode.return_value = Mock(
        transmitted_temperature=0.15,
        transmitted_top_p=None,
        transmitted_min_p=None,
        transmitted_max_iters=1,
    )
    monkeypatch.setattr(bridge, "get_live_plastic_organ", lambda: organ)
    monkeypatch.setattr(bridge, "live_plastic_active", lambda: True)
    turn = Mock()
    _s7_owner_plan(monkeypatch, _s7_plan_response("TOOL_CALL: {", "length"), turn=turn)
    counters = organ.finish_inference_episode.call_args.kwargs
    assert counters["truncations"] == 1
    assert counters["parse_errors"] == counters["tool_total"] == 0
    receipt = turn.llm_call.call_args.kwargs
    assert receipt["metadata"]["finish_reason"] == "length"
    # Slice 2 (1e15af8b) keeps unscreened partial tool payloads out of traces.
    assert receipt["output"] == "[tool request omitted]"


def test_attended_workbench_keeps_authorized_bound_and_refuses_truncated_actions(monkeypatch):
    from unittest.mock import Mock
    from core.learning import attended_workbench_trial as aw

    trial = Mock(dialogue=[])
    trial.continuity.return_value = ("system", "")
    trial.packet.return_value = "trial"
    native = Mock(return_value=None)
    monkeypatch.setattr(aw, "current", lambda: trial)
    monkeypatch.setattr(aw, "native_step", native)
    result, chat, _ = _s7_owner_plan(
        monkeypatch, _s7_plan_response("TOOL_CALL: {", "length"), surface="attended_workbench"
    )
    assert chat.call_args.kwargs["options"]["num_predict"] == 512
    assert not native.called
    assert "1387" in result.transcript and "length" in result.transcript.lower()
    assert "workshop_write" not in result.transcript


def test_measured_generation_headroom_and_resume_on_length():
    output = json.dumps({"content": "z" * 6000, "offset": 30, "offset_unit": "chars"})
    requests = []

    def llm(messages):
        if not requests:
            assert _count7(messages) <= 8000 - 2400
        requests.append(messages[-1]["content"])
        return _reply7("partial", "length")

    res = _session7(
        llm_step=llm,
        execute_tool=lambda *a: pytest.fail(),
        count_tokens=_count7,
        n_ctx=8000,
        initial_completion_tokens=2400,
        initial_tool_call=("workshop_read", {"offset": 30}, True, output),
    )
    page = json.loads(requests[0].split("\n", 1)[1])
    assert "length" in res.feedback and str(page["next_offset"]) in res.feedback
    assert str(page["omitted_chars"]) in res.feedback


def test_unavailable_tokenizer_preserves_length_receipt():
    def broken(*a):
        raise OSError()

    res = _session7(
        llm_step=lambda _: pytest.fail(),
        execute_tool=lambda *a: pytest.fail(),
        initial_feedback="length at 3001",
        count_tokens=broken,
        n_ctx=8000,
    )
    assert res.stop_reason == "context_unavailable" and "length at 3001" in res.feedback


def test_progress_cannot_mask_owner_handoff():
    from core.routing.cancellable_brain_call import BrainPreempted

    stamp = []

    def check():
        if stamp:
            raise BrainPreempted()

    res = _session7(
        llm_step=lambda _: _call7("workshop_read"),
        execute_tool=lambda *a: pytest.fail(),
        boundary_check=check,
        on_progress=lambda: stamp.append(1),
    )
    assert res.preempted


def test_workshop_read_does_not_confuse_token_and_character_units(tmp_path, monkeypatch):
    from core.self_dev import workshop_runtime as wr
    from core.routing import generation_boundary as gb
    from core.plastic import bridge

    monkeypatch.setattr(bridge, "live_plastic_active", lambda: True)
    monkeypatch.setattr(gb, "context_window", lambda: 4096)
    content = "    a = 1\n" * 1600
    (tmp_path / "file").write_text(content)
    assert wr.workshop_read(tmp_path, "file")["content"] == content
    explicit = wr.workshop_read(tmp_path, "file", limit=101)
    assert explicit["omitted_chars"] == len(content) - 101
    with (tmp_path / "large").open("wb") as f:
        f.seek(wr.MAX_WRITE_BYTES + 1)
        f.write(b"x\xffz")
    with pytest.raises(wr.WorkshopError, match="UTF-8"):
        wr.workshop_read(tmp_path, "large", offset=wr.MAX_WRITE_BYTES + 1)


def test_first_repair_requires_nomination_receipt():
    from unittest.mock import Mock

    nomination = Mock(return_value=None)
    response = _reply7(_call7("workshop_read", path="x"))
    res = _session7(
        llm_step=lambda msgs: response,
        execute_tool=lambda *a: pytest.fail(),
        initial_feedback="length",
        first_nomination=nomination,
    )
    nomination.assert_called_once_with(response.message.content, response)
    assert res.stop_reason == "nomination_refused" and res.tool_total == 0


def test_prompt_primed_thinking_never_dispatches_or_archives_a_prefix(monkeypatch):
    from core.routing import llm_client
    from core.self_dev.autonomous_explore import parse_tool_call

    secret = _call7("workshop_write", path="not-authorized")
    chunks = [{"content": s} for s in (secret, "</thi", "nk>\n", "DONE")]
    _, archived = _s7_llama_wire(monkeypatch, chunks, prefilled=True)
    reply = llm_client.chat("test", [], think=True)
    assert reply.message.thinking == secret
    assert reply.message.content.strip() == "DONE"
    assert archived == [reply.message.content]
    assert parse_tool_call(reply.message.content) == (None, None)
    assert llm_client.visible_content("ordinary </think> text") == "ordinary </think> text"
    streamed = list(llm_client.chat("test", [], think=True, stream=True))
    assert "".join(p.message.content for p in streamed).strip() == "DONE"
    _, _ = _s7_llama_wire(monkeypatch, [{"content": "no tags here"}])
    assert llm_client.chat("test", [], think=True).message.content == "no tags here"


@pytest.mark.parametrize(
    "prefix,prefilled", [(" \n<THINK>plan</think>", False), ("plan</think>", True), ("", False)]
)
def test_literal_think_tags_survive_wire_parser_action_and_disk(
    monkeypatch, tmp_path, prefix, prefilled
):
    from core.routing import llm_client
    from core.self_dev import workshop_runtime as wr

    script = 'close="</think>"\nopen="<think>"\nprint("<think>α</think>")\n'
    cmd = _call7("workshop_write", path="tags.py", content=script)
    _, archived = _s7_llama_wire(
        monkeypatch, [{"content": c} for c in (prefix + cmd)], prefilled=prefilled
    )
    reply = llm_client.chat("test", [{"role": "user", "content": "write"}], think=True)
    assert reply.message.content == cmd
    assert (reply.message.thinking or "") == ("plan" if prefix else "")
    assert archived == [cmd]
    steps = iter([reply, "DONE"])

    def execute(action, params):
        assert action == "workshop_write"
        return True, json.dumps(wr.workshop_write(tmp_path, **params))

    result = _session7(llm_step=lambda m: next(steps), execute_tool=execute)
    assert result.tool_succeeded == 1
    assert (tmp_path / "tags.py").read_bytes() == script.encode()


def test_one_split_only_and_prefill_is_not_a_thinking_flag(monkeypatch):
    from core.routing import llm_client

    for body in ("<think>code</think>DONE", 'print("</think>")', "<think>", "a < b"):
        raw = "<think>private</think>" + body
        for i in range(len(raw) + 1):
            split = llm_client._ReasoningSplit()
            visible = split.feed(raw[:i]) + split.feed(raw[i:], final=True)
            assert visible == body and split.thinking == "private"
    _s7_llama_wire(monkeypatch, [{"content": "private"}], reason="length", prefilled=True)
    reply = llm_client.chat("test", [], think=True)
    assert reply.message.thinking == "private" and reply.message.content == ""
    _s7_llama_wire(monkeypatch, [{"content": "text </think>"}], prefilled=False)
    assert llm_client.chat("test", [], think=True).message.content == "text </think>"


def test_stream_progress_only_from_tokens_keeps_real_watchdog_and_presence_live(
    monkeypatch, tmp_path
):
    from unittest.mock import Mock
    from daemon import maez_daemon as md
    from core.routing import llm_client
    from core.health.metacognitive_watchdog import (
        MetacognitiveWatchdog,
        WatchdogConfig,
        WatchdogHalt,
    )

    daemon = object.__new__(md.MaezDaemon)
    daemon.running = True
    daemon._metacognitive_watchdog = MetacognitiveWatchdog(
        config=WatchdogConfig(log_path=tmp_path / "halt")
    )
    daemon._runtime_handle = Mock()
    daemon._publish_presence = Mock()
    ticks = [0.0]
    clock = SimpleNamespace(monotonic=lambda: ticks[0])
    monkeypatch.setattr(md, "time", clock)
    monkeypatch.setattr(llm_client, "_time", clock)

    def advance():
        ticks[0] += 5

    daemon._start_progress_window(0.0)
    for delta in ({"reasoning_content": "private"}, {"content": "hidden"}, {"content": "visible"}):
        parts = [delta] * 36
        if delta.get("content") == "hidden":
            parts = [{"content": "<think>"}, *parts, {"content": "</think>"}]
        _s7_llama_wire(monkeypatch, [*parts, {"content": "DONE"}], advance=advance)
        prior = daemon._runtime_handle.heartbeat.call_count
        llm_client.chat("test", [], think=True, stream_progress=daemon._reason_progress)
        daemon._start_progress_window(ticks[0])
        assert 9 <= daemon._runtime_handle.heartbeat.call_count - prior <= 14
    assert daemon._runtime_handle.heartbeat.call_count == daemon._publish_presence.call_count
    assert all(c.kwargs["stage"] == "reasoning" for c in daemon._publish_presence.call_args_list)
    daemon._runtime_handle.heartbeat.reset_mock()
    _s7_llama_wire(monkeypatch, [{"role": "assistant"}, {}] * 40, advance=advance)
    for _ in range(3):
        with pytest.raises(llm_client.BackendError, match="token|timeout|deadline"):
            llm_client.chat("test", [], think=True, stream_progress=daemon._reason_progress)
        daemon._runtime_handle.heartbeat.assert_not_called()
    ticks[0] += 150
    with pytest.raises(WatchdogHalt):
        for _ in range(3):
            daemon._start_progress_window(ticks[0])
            ticks[0] += 150


def test_owner_request_deadline_does_not_reset_on_each_token(monkeypatch):
    from core.routing import llm_client, brain_gateway

    ticks = [0.0]
    monkeypatch.setattr(llm_client, "_time", SimpleNamespace(monotonic=lambda: ticks[0]))

    def advance():
        ticks[0] += 1

    requests, _ = _s7_llama_wire(monkeypatch, [{"content": "x"}] * 30, advance=advance)
    with pytest.raises(llm_client.BackendError, match="deadline"):
        llm_client.chat("test", [], think=False, timeout_s=6, purpose="owner_reply")
    assert 6 <= ticks[0] <= 7
    assert "max_tokens" not in requests[0]
    # No new work can start if admission itself consumed the allowance.
    gw = brain_gateway.BrainGateway()
    with pytest.raises(TimeoutError):
        gw.submit(purpose="owner_reply", run_streaming_fn=lambda: pytest.fail(), deadline=0)
    assert gw._in_flight is None and gw._ordinary_waiters == 0


def test_archive_grown_file_streams_without_destroying_prior_revision(tmp_path, monkeypatch):
    import os
    import hashlib
    from core.self_dev import workshop_runtime as wr

    root = tmp_path / "workshop"
    content = "😀λ" * 500000
    for chunk in (content, "tail"):
        wr.workshop_write(root, "grown.py", chunk, mode="append")
    expected = (content + "tail").encode()
    real_fdopen = os.fdopen
    reads = []

    def tracked(fd, mode, *args, **kwargs):
        fh = real_fdopen(fd, mode, *args, **kwargs)
        if mode == "rb":
            read = fh.read

            def bounded(n=-1):
                assert 0 < n < len(expected)
                reads.append(n)
                return read(n)

            fh.read = bounded
        return fh

    monkeypatch.setattr(wr.os, "fdopen", tracked)
    record = wr.workshop_write(root, "grown.py", "new text")
    assert len(reads) > 1
    assert record["prior_version"].startswith(hashlib.sha256(expected).hexdigest()[:12])
    saved = wr._host_versions_dir(root) / record["prior_version"]
    assert saved.read_bytes() == expected
    assert saved.stat().st_mode & 0o777 == 0o600
    assert (root / "grown.py").read_text() == "new text"


def test_archive_failure_preserves_bytes_and_cleans_partial(tmp_path, monkeypatch):
    import os
    from core.self_dev import workshop_runtime as wr

    root = tmp_path / "workshop"
    content = "x" * (wr.MAX_WRITE_BYTES + 1)
    wr.workshop_write(root, "large", content, mode="append", web_tainted=True)
    monkeypatch.setattr(os, "fsync", lambda *_: (_ for _ in ()).throw(OSError("no space")))
    with pytest.raises((wr.WorkshopError, OSError), match="no space"):
        wr.workshop_write(root, "large", "replacement")
    assert (root / "large").read_text() == content
    assert wr.is_workshop_path_tainted(root, "large")
    assert not list(wr._host_versions_dir(root).iterdir())


def test_unknown_thinking_template_never_exposes_an_ambiguous_prefix(monkeypatch):
    from core.routing import llm_client, generation_boundary as gb

    _, archived = _s7_llama_wire(
        monkeypatch, [{"content": 'TOOL_CALL: {"secret":true}</think>DONE'}]
    )
    monkeypatch.setattr(gb, "_local_json", lambda *args: (_ for _ in ()).throw(TimeoutError()))
    with pytest.raises(llm_client.BackendError, match="prefill"):
        llm_client.chat("test", [], think=True)
    assert not archived

    # Explicitly framed reasoning remains usable during a failed template lookup.
    _s7_llama_wire(monkeypatch, [{"content": "<think>private</think>DONE"}])
    monkeypatch.setattr(gb, "_local_json", lambda *args: {})
    assert llm_client.chat("test", [], think=True).message.content == "DONE"


def test_prefill_probe_does_not_duplicate_permissioned_history(monkeypatch):
    from core.routing import generation_boundary as gb

    def template(path, body):
        assert "private lease" not in repr(body)
        assert [m["role"] for m in body["messages"]] == ["system", "user"]
        return {"prompt": "<|im_start|>assistant\n<think>\n"}

    monkeypatch.setattr(gb, "_local_json", template)
    assert gb.thinking_prefilled(
        {
            "messages": [
                {"role": "system", "content": "s"},
                {"role": "user", "content": "private lease"},
            ]
        },
        roles_only=True,
    )
