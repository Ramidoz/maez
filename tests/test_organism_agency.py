"""Offline owner planning through the real catalogue, action engine and wake store."""

import json
import re
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core.brain import brain_loop as loop
from core.plastic import attention_controller as attention, bridge
from core.routing import generation_boundary
from core.self_dev import workshop_runtime as workshop
from tests.test_deliberate_web_search import engine as engine, provider as provider
from tests.test_watchdog_standby_and_attention import live8 as live8, wake as wake


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    # Import the action engine only after its module-level loggers and stores
    # have a temporary root. Importing the inspection suite opens them early.
    for name in ("MAEZ_HOME", "MAEZ_DATA", "MAEZ_CONFIG", "MAEZ_CACHE"):
        monkeypatch.setenv(name, str(tmp_path))
    for directory in ("core", "daemon", "skills", "scripts", "docs/maez_manual", "tests", "config"):
        (tmp_path / directory).mkdir(parents=True)
    monkeypatch.setenv("MAEZ_CONTEXT_LIMIT_TOKENS", "40960")
    monkeypatch.setattr(bridge, "live_plastic_active", lambda: False)
    monkeypatch.setattr(bridge, "get_live_plastic_organ", lambda: None)
    monkeypatch.setattr(
        generation_boundary, "_local_json", lambda *a, **kw: pytest.fail("live lookup")
    )
    return tmp_path


def request(name, **params):
    return "TOOL_CALL: " + json.dumps(dict(action=name, params=params))


@pytest.fixture
def page(home):
    path = home / "daemon/probe.py"
    path.write_text("".join(f"# page {i} •\n" for i in range(1, 7000)))
    return lambda n: request("read_file", path=str(path), start_line=n, end_line=n)


@pytest.fixture
def plan(engine, home, monkeypatch):
    monkeypatch.setenv("MAEZ_RECALL_TRIAD_ENABLED", "0")
    monkeypatch.setattr(generation_boundary, "_window", None)
    monkeypatch.setattr(workshop, "DEFAULT_WAKES_DB", home / "wakes.db")

    def run(*replies, **kwargs):
        frames = []
        sequence = iter(replies)

        def chat(**kw):
            frames.append(kw["messages"])
            item = next(sequence, "DONE")
            return (
                SimpleNamespace(message=SimpleNamespace(content=item))
                if isinstance(item, str)
                else item
            )

        monkeypatch.setattr(loop._llm_client, "chat", chat)
        result = loop.run_brain_loop(
            "Can you check the daemon source?",
            action_engine=engine,
            get_pipeline=lambda: None,
            user_id="fixture",
            chat_id="fixture",
            surface="telegram_surface",
            model="fixture",
            return_structured=True,
            **kwargs,
        )
        return result, frames

    return run


def test_seven_distinct_pages_then_done(plan, page):
    lines = [6080, 6104, 6130, 6155, 6355, 6410, 6555]
    result, frames = plan(*map(page, lines), "DONE")
    assert len(frames) == 8
    assert [c["status"] for c in result.tool_calls] == ["ok"] * 7
    for line, call in zip(lines, result.tool_calls, strict=True):
        assert f"page {line} •" in call["output_summary"]
    assert not result.tool_window_closed_reason


def test_live_sensors_count_only_returned_utf8_bytes(plan, page):
    result, frames = plan(page(6080), "DONE")
    for n, frame in enumerate(frames, 1):
        (state,) = [
            line for line in frame[-1]["content"].splitlines() if line.startswith("[TURN STATE]")
        ]
        size = len(result.tool_calls[0]["output_summary"].encode()) if n == 2 else 0
        assert re.fullmatch(
            rf"\[TURN STATE\] step={n} elapsed_s=\d+\.\d context_pct=\d+(?:\.\d+)?% "
            rf"last_step_new_bytes={size} gpu_temp=unknown context_source=estimate",
            state,
        )
    assert len(frames) == 2 and "[TURN STATE]" not in result.transcript


def test_prose_voluntarily_stops_before_another_call(plan, page):
    result, frames = plan("I have what I need.", page(1))
    assert len(frames) == 1 and result.transcript == "" and not result.tool_calls


def assert_closed(result, reason):
    assert result.tool_window_closed_reason == reason
    assert f"tool_window_closed_reason={reason}" in result.transcript
    assert "Tool execution for this turn has ended" in result.transcript
    assert "do not emit TOOL_CALL:" in result.transcript


def test_repeated_identical_request_brakes_after_feedback(plan, page):
    result, frames = plan(*([page(1)] * 30))
    assert len(frames) == 3
    assert "REPEAT_SUPPRESSED" in frames[-1][-1]["content"]
    assert "last_step_new_bytes=0" in frames[-1][-1]["content"]
    assert [c["exec_state"]["result_status"] for c in result.tool_calls] == [
        "success",
        "duplicate_suppressed",
        "duplicate_suppressed",
    ]
    assert_closed(result, "zero_progress")


def test_one_suppression_can_be_corrected(plan, page):
    result, frames = plan(page(1), page(1), page(2), "DONE")
    assert len(frames) == 4 and result.tool_calls[-1]["status"] == "ok"
    assert not result.tool_window_closed_reason


@pytest.mark.parametrize("limit", [1, 24])
def test_fuse_hands_off_real_evidence(plan, page, limit):
    result, frames = plan(*map(page, range(1, 27)), **({"max_iters": limit} if limit == 1 else {}))
    assert len(frames) == len(result.tool_calls) == limit
    assert_closed(result, "max_iters")
    assert "page 1 •" in result.transcript


def test_context_includes_assembled_packets_before_inference(plan, page, monkeypatch):
    monkeypatch.setenv("MAEZ_CONTEXT_LIMIT_TOKENS", "8192")
    result, frames = plan(page(1), delivery_packet="large " * 9000)
    assert frames == [] and not result.tool_calls
    assert_closed(result, "context_ceiling")


@pytest.mark.parametrize("expired", [False, True], ids=["cold", "expired"])
def test_planner_refreshes_loaded_window_for_long_turn(plan, page, monkeypatch, expired):
    monkeypatch.delenv("MAEZ_CONTEXT_LIMIT_TOKENS")
    monkeypatch.setenv("MAEZ_LLM_BACKEND", "llamacpp")
    if expired:
        stale = (loop._llm_client._llamacpp_props_url(), time.monotonic() - 301, 8192)
        monkeypatch.setattr(generation_boundary, "_window", stale)
    props = Mock(return_value={"default_generation_settings": {"n_ctx": 40960}})
    monkeypatch.setattr(generation_boundary, "_local_json", props)
    result, frames = plan(
        *map(page, range(1, 8)),
        "DONE",
        delivery_packet="x" * 5000,
        chat_history=[{"content": "a" * 800}] * 12,
    )
    assert not result.tool_window_closed_reason
    assert len(frames) == 8 and [c["status"] for c in result.tool_calls] == ["ok"] * 7
    props.assert_called_once_with("/props")
    for frame in frames:
        # Byte estimate plus template prelude and per-message overhead.
        tokens = sum(len(m["content"].encode()) for m in frame) // 3 + 64 + 8 * len(frame)
        pct = float(re.search(r"context_pct=([\d.]+)%", frame[-1]["content"])[1])
        assert pct == pytest.approx(100 * tokens / 40960, abs=0.06)


def test_offline_planner_keeps_conservative_fallback(plan, monkeypatch):
    monkeypatch.delenv("MAEZ_CONTEXT_LIMIT_TOKENS")
    monkeypatch.setenv("MAEZ_LLM_BACKEND", "llamacpp")
    props = Mock(side_effect=OSError("offline"))
    monkeypatch.setattr(generation_boundary, "_local_json", props)
    result, frames = plan("DONE", delivery_packet="x" * 24000)
    props.assert_called_once_with("/props")
    assert not frames
    assert_closed(result, "context_ceiling")


def test_unavailable_repeat_stops_after_route_feedback(plan):
    result, frames = plan(*([request("no_such_tool")] * 24))
    assert_closed(result, "zero_progress")
    assert len(frames) == 2 and "route_unavailable" in frames[-1][-1]["content"]
    assert all(not call["exec_state"]["execution_started"] for call in result.tool_calls)


def test_typo_recovery_resets_only_after_real_work(plan, page):
    typo = request("no_such_tool")
    result, frames = plan(typo, page(1), typo, page(2), "DONE")
    assert len(frames) == 5 and not result.tool_window_closed_reason
    assert [c["status"] for c in result.tool_calls[1::2]] == ["ok", "ok"]


def test_identical_truncation_never_executes_parseable_prefix(plan, page):
    truncated = SimpleNamespace(message=SimpleNamespace(content=page(1)), finish_reason="length")
    result, frames = plan(*([truncated] * 24))
    assert_closed(result, "zero_progress")
    assert len(frames) == 2 and not result.tool_calls
    assert "finish_reason=length" in result.transcript


def test_malformed_and_suppressed_cannot_reset_each_other(plan, page):
    result, frames = plan(page(1), *([page(1), 'TOOL_CALL: {"action":'] * 12))
    assert_closed(result, "zero_progress")
    assert len(frames) <= 4
    assert sum(c["status"] == "ok" for c in result.tool_calls) == 1


@pytest.fixture
def frontier(monkeypatch):
    from core.dispatcher import frontier_investigation

    monkeypatch.setattr(frontier_investigation, "planner_offer", lambda: "frontier_investigate")
    monkeypatch.setattr(loop, "_planner_experience_scope", lambda *a, **kw: None)
    dispatch = Mock(return_value='{"authorization":"pending"}')
    monkeypatch.setattr(loop, "_frontier_action", dispatch)
    return dispatch


def test_frontier_request_does_not_issue_duplicate_cards(plan, frontier):
    proposal = request(
        "frontier_investigate", operation="request", question="private", evidence_ids=[]
    )
    result, frames = plan(*([proposal] * 24), experience_owner=True, frontier_feedback=[])
    assert_closed(result, "zero_progress")
    assert len(frames) == 2 and "FRONTIER STATUS" in frames[-1][-1]["content"]
    frontier.assert_called_once()
    assert not result.tool_calls and "private" not in result.transcript


def test_frontier_status_can_change_before_stalling(plan, frontier):
    poll = request("frontier_investigate", operation="status", card_id="fixture")
    frontier.side_effect = ["pending", "approved", "approved"]
    result, frames = plan(poll, poll, poll, "DONE", experience_owner=True, frontier_feedback=[])
    assert_closed(result, "zero_progress")
    assert len(frames) == 3 and "FRONTIER STATUS: approved" in frames[-1][-1]["content"]


def test_changed_frontier_status_breaks_a_stall(plan, page, frontier):
    poll = request("frontier_investigate", operation="status", card_id="fixture")
    typo = request("no_such_tool")
    frontier.side_effect = ["pending", "approved"]
    result, frames = plan(
        poll, typo, poll, typo, page(1), "DONE", experience_owner=True, frontier_feedback=[]
    )
    assert not result.tool_window_closed_reason and len(frames) == 6
    assert result.tool_calls[-1]["status"] == "ok"
    assert "last_step_new_bytes=8 " in frames[3][-1]["content"]


@pytest.mark.parametrize(
    "hot",
    [
        {"gpu_temp_c": attention.MAX_SAFE_GPU_TEMP_C + 1},
        {"gpu_temp_c": 75, "gpu_headroom_c": 0},
    ],
)
def test_fresh_thermal_read_per_step(plan, page, monkeypatch, hot):
    organ = Mock()
    organ.presence_vitals.side_effect = [{"gpu_temp_c": 64.0}, OSError("no telemetry"), hot]
    organ._cached_nm_snapshot = {}
    organ.begin_inference_episode.return_value = SimpleNamespace(
        transmitted_temperature=0.15,
        transmitted_top_p=None,
        transmitted_min_p=None,
        transmitted_max_iters=24,
    )
    monkeypatch.setattr(bridge, "live_plastic_active", lambda: True)
    monkeypatch.setattr(bridge, "get_live_plastic_organ", lambda: organ)
    result, frames = plan(page(1), page(2), page(3))
    assert len(frames) == len(result.tool_calls) == 2
    assert "gpu_temp=64" in frames[0][-1]["content"]
    assert "gpu_temp=unknown" in frames[1][-1]["content"]
    assert_closed(result, "thermal_ceiling")


@pytest.mark.parametrize("tainted", [False, True])
def test_owner_turn_parks_for_self_without_delegating_owner_delivery(
    plan, home, monkeypatch, tainted
):
    if tainted:
        monkeypatch.setattr(loop, "_dispatcher_enabled", lambda *_: True)
        monkeypatch.setattr(
            loop,
            "_run_dispatcher_pipeline",
            lambda **kw: SimpleNamespace(
                transcript="external observation",
                external_planner_context="public page",
                recall_items=(),
            ),
        )

    def wake(owner):
        return request(
            "schedule_wake", delay_seconds=600, note="continue reading", deliver_to_owner=owner
        )

    result, frames = plan(*([wake(True)] if tainted else []), wake(False), "DONE")
    assert "schedule_wake" in frames[0][-1]["content"]
    assert result.tool_calls[-1]["status"] == "ok"
    store = workshop.WakeScheduleStore(db_path=home / "wakes.db")
    (pending,) = store.list_pending()
    assert not pending["deliver_to_owner"] and bool(pending["web_tainted"]) == tainted
    desk = attention.collect_open_threads(
        wakes_db_path=home / "wakes.db",
        workshop_dir=home / "workshop",
        dream_db_path=home / "dream.db",
        wonderings_db_path=home / "wonder.db",
    )
    if tainted:
        assert "refused" in result.transcript.lower() and not desk.pending_wakes
        assert workshop.result_is_web_tainted(
            "schedule_wake", result.tool_calls[-1]["output_summary"]
        )
    else:
        assert "continue reading" in attention.format_open_threads_block(desk)
    (claimed,) = store.claim_due(now=pending["due_at"])
    assert claimed["id"] == pending["id"] and not claimed["deliver_to_owner"]
    assert not store.claim_due(now=pending["due_at"])
    assert not result.tool_window_closed_reason


def test_string_false_cannot_authorize_owner_delivery(plan, home):
    result, _ = plan(
        request("schedule_wake", delay_seconds=600, note="private", deliver_to_owner="false")
    )
    assert not workshop.WakeScheduleStore(db_path=home / "wakes.db").list_pending()
    assert "refused" in result.transcript.lower()


def test_backend_capacity_rejection_is_a_physical_stop(engine, monkeypatch):
    from core.routing.llm_client import LlamaCppContextRejected

    def unavailable(*args, **kwargs):
        raise LlamaCppContextRejected(9000, 8192)

    monkeypatch.setattr(loop._llm_client, "chat", unavailable)
    result = loop.run_brain_loop(
        "Read the source", action_engine=engine, get_pipeline=lambda: None, return_structured=True
    )
    assert not result.tool_calls
    assert_closed(result, "context_ceiling")


def test_untrusted_larger_limit_cannot_remove_fuse(plan, page):
    result, frames = plan(*map(page, range(1, 27)), max_iters=100)
    assert len(frames) == 24
    assert_closed(result, "max_iters")


def test_duplicate_pipeline_output_has_zero_new_bytes(plan, monkeypatch):
    from core.decision_pipeline import PipelineStatus

    dispatch = Mock(
        side_effect=[
            SimpleNamespace(
                status=PipelineStatus.EXECUTED, execution_output=out, execution_success=True
            )
            for out in ("   ", "same", "same")
        ]
    )
    monkeypatch.setattr(loop.discovery, "dispatch_selected", dispatch)
    result, frames = plan(*(request("run_shell", cmd=f"example-{n}") for n in range(3)))
    assert len(frames) == 4 and len(result.tool_calls) == 3
    assert [
        int(re.search(r"last_step_new_bytes=(\d+)", frame[-1]["content"])[1]) for frame in frames
    ] == [0, 0, 4, 0]


def test_idle_process_poll_stops_on_identical_result(plan, monkeypatch):
    dispatch = Mock(return_value=SimpleNamespace(success=True, output='{"jobs": []}'))
    monkeypatch.setattr(loop.discovery, "dispatch_selected", dispatch)
    result, frames = plan(*([request("workshop_process", action="list")] * 9))
    assert len(frames) < 9 and dispatch.call_count >= 2
    assert_closed(result, "zero_progress")


@pytest.mark.parametrize("flag_on", [False, True])
def test_no_internal_transcript_fallback_when_synthesis_is_empty(monkeypatch, flag_on):
    from tests.test_inbound_core_equivalence import (
        FakeDaemon,
        FakeEvent,
        InboundCoreEquivalenceTests,
    )

    planner = loop.BrainLoopResult(
        transcript=loop.tool_window_notice("thermal_ceiling"),
        tool_window_closed_reason="thermal_ceiling",
    )
    handle = Mock(return_value="")
    monkeypatch.setattr(FakeDaemon, "handle_message", handle)
    reply, _ = InboundCoreEquivalenceTests()._drive(
        flag_on=flag_on, event=FakeEvent(text="Any news?"), brain_result=planner
    )
    assert handle.call_args.kwargs["tool_window_closed_reason"] == "thermal_ceiling"
    assert reply is None


def test_prompt_usage_anchors_next_step_without_tokenizer_rpc(plan, page, monkeypatch):
    def unavailable(*args, **kwargs):
        pytest.fail("no separate owner-prompt tokenizer RPC")

    monkeypatch.setattr(generation_boundary, "_local_json", unavailable)
    result, frames = plan(
        SimpleNamespace(message=SimpleNamespace(content=page(1)), prompt_tokens=40000), page(2)
    )
    assert len(frames) == len(result.tool_calls) == 1
    assert_closed(result, "context_ceiling")


def test_stage_notice_alone_cannot_count_as_tool_evidence(plan, monkeypatch):
    monkeypatch.setenv("MAEZ_CONTEXT_LIMIT_TOKENS", "500")
    result, frames = plan("DONE")
    assert not frames and result.transcript
    assert loop.tool_evidence_text(result.transcript, result.tool_window_closed_reason) == ""
    assert loop.tool_evidence_text(result.transcript, "") == result.transcript


def test_recovery_pages_also_obey_physical_fuse_and_typed_done(plan, page):
    result, frames = plan(
        *map(page, range(1, 7)),
        "DONE",
        recovery_seed={
            "failed_action": "run_shell",
            "failed_params": {},
            "error": "fixture",
            "original_intent": "check source",
            "recovery_depth": 1,
        },
    )
    assert len(frames) == 7 and len(result.tool_calls) == 6
    assert not result.tool_window_closed_reason


def test_repeated_malformed_tool_request_returns_no_authority(plan):
    result, frames = plan(*(['TOOL_CALL: {"action":'] * 30))
    assert len(frames) == 2 and not result.tool_calls
    assert_closed(result, "zero_progress")


def test_recovery_still_stops_at_first_approval_card(plan, monkeypatch):
    from core.decision_pipeline import PipelineStatus

    dispatch = Mock(return_value=SimpleNamespace(status=PipelineStatus.PENDING_APPROVAL))
    monkeypatch.setattr(loop.discovery, "dispatch_selected", dispatch)
    result, frames = plan(
        request("run_shell", cmd="first"),
        request("run_shell", cmd="second"),
        recovery_seed={"original_intent": "check the project"},
    )
    assert len(frames) == dispatch.call_count == 1
    assert result.tool_calls[0]["status"] == "pending"
    assert not result.tool_calls[0]["exec_state"]["execution_started"]


def test_planner_web_result_blocks_owner_wake_in_same_turn(plan, home, provider):
    result, _ = plan(
        request("web_search", query="Linux proc stat CPU accounting"),
        request("schedule_wake", delay_seconds=60, note="from page", deliver_to_owner=True),
    )
    assert provider.searched == ["Linux proc stat CPU accounting"]
    assert result.tool_calls[0]["status"] == "ok"
    assert "refused" in result.tool_calls[1]["output_summary"].lower()
    assert not workshop.WakeScheduleStore(db_path=home / "wakes.db").list_pending()


@pytest.mark.parametrize("owner", [False, True])
def test_chat_wake_reaches_daemon_once_and_unconfirmed_owner_send_fails(
    wake, owner, plan, home, monkeypatch
):
    from tests.test_watchdog_standby_and_attention import _Boundary, _reply7, real_registry

    daemon, chat, *_ = wake
    monkeypatch.setattr(bridge, "_LIVE_ORGAN", None)
    monkeypatch.setattr(bridge, "LivePlasticOrgan", lambda **kw: pytest.fail("live plastic DB"))
    monkeypatch.setattr(loop.discovery, "registry", real_registry)
    result, _ = plan(
        request(
            "schedule_wake", delay_seconds=600, note="revisit chapter five", deliver_to_owner=owner
        ),
        "DONE",
    )
    assert result.tool_calls[0]["status"] == "ok"
    store = workshop.WakeScheduleStore(db_path=home / "wakes.db")
    (pending,) = store.list_pending()
    due = store.claim_due
    store.claim_due = lambda **kw: due(now=pending["due_at"], **kw)
    store.mark_done = Mock(wraps=store.mark_done)
    daemon._get_wake_store = lambda: store
    daemon._send_telegram_notice = Mock(return_value=False)
    monkeypatch.setattr("core.safety.audited_output.audit_assistant_text", lambda text, **kw: text)
    monkeypatch.setattr(loop._llm_client, "chat", chat)
    chat.return_value = _reply7("HEARTBEAT_OK")
    with pytest.raises(_Boundary):
        daemon._loop()
    assert not store.claim_due()
    if owner:
        daemon._send_telegram_notice.assert_called_once()
        store.mark_done.assert_called_once_with(pending["id"], status="failed")
    else:
        daemon._send_telegram_notice.assert_not_called()
        frame = str(chat.call_args.kwargs["messages"])
        assert "SELF-SCHEDULED WAKEUP" in frame and "revisit chapter five" in frame
        store.mark_done.assert_called_once_with(pending["id"], status="fired")


def test_incomplete_recovery_does_not_repeat_correction_to_fuse(plan):
    result, frames = plan("DONE", "DONE", recovery_seed={"original_intent": "review the project"})
    assert len(frames) == 2 and "INCOMPLETE:" in frames[1][-1]["content"]
    assert not result.tool_calls
    assert_closed(result, "zero_progress")
