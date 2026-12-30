"""Local HTTP frames, real owner synthesis and a disposable Workshop supervisor."""

import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from tests import test_slice4b_chat_felt_body as body
from tests.test_deliberate_web_search import engine as engine
from tests.test_slice7_unblock_cognition import _count7, _reply7, _s7_llama_wire
from tests.test_slice8a_continuity_and_reasoning_posture import _daemon8, _SNAP8

isolated = body.isolated
organs = body.organs


@pytest.mark.parametrize("field", ["content", "reasoning_content"])
def test_planner_renews_idle_on_model_text_only(monkeypatch, field):
    from core.routing import brain_gateway, llm_client as llm

    now = [0.0]
    monkeypatch.setattr(llm, "_time", SimpleNamespace(monotonic=lambda: now[0]))

    def advance():
        now[0] += 25

    requests, archived = _s7_llama_wire(
        monkeypatch,
        [{field: "x"}] * 6 + [{"content": "DONE"}],
        usage={"prompt_tokens": 32, "completion_tokens": 7},
        advance=advance,
    )
    with brain_gateway.with_purpose("owner_reply", producer="brain_loop.tool_planner"):
        response = llm.chat("local", [], stream=False, think=True, timeout_s=120)
        assert now[0] > 120 and requests[0]["stream"] is True
        hidden = field == "reasoning_content"
        assert response.message.content == ("DONE" if hidden else "xxxxxxDONE")
        assert response.message.thinking == ("xxxxxx" if hidden else None)
        assert archived == [response.message.content]
        assert response.pass_id == "test" and response.finish_reason == "stop"
        assert (response.prompt_tokens, response.completion_tokens) == (32, 7)
        for noise in ({"role": "assistant"}, {"reasoning_content": {"invalid": True}}):
            _s7_llama_wire(monkeypatch, [noise] * 8, advance=advance)
            with pytest.raises(llm.BackendError, match="deadline|malformed"):
                llm.chat("local", [], stream=False, timeout_s=120)


@pytest.fixture
def owner_policy(monkeypatch):
    from core.cognition import waking_thought
    from core.plastic import reasoning_posture

    policy = Mock()
    policy.choose.return_value.think = True
    monkeypatch.setattr(reasoning_posture, "get_live_reasoning_posture", lambda: policy)
    monkeypatch.setattr(waking_thought, "_local", lambda: True)
    return policy


@pytest.mark.parametrize("focused", [False, True])
def test_owner_posture_and_private_length_recovery(organs, monkeypatch, focused, owner_policy):
    from core.cognition import waking_thought
    from core.routing import llm_client

    policy = owner_policy
    monkeypatch.setattr(
        waking_thought,
        "_density",
        (
            llm_client._llamacpp_props_url(),
            waking_thought.time.monotonic(),
            1e-6,
        ),
    )
    result = body.chat(
        organs,
        focused=focused,
        response=[
            _reply7(" ", "length"),
            _reply7(body.REPLY),
        ],
    )
    assert result["focused"] is focused
    assert [c["think"] for c in result["calls"]] == [True, False]
    first, retry = result["calls"]
    assert first["options"]["num_predict"] is None
    assert retry["messages"] == first["messages"]
    assert result["reply"] == body.REPLY
    assert "hidden tokens" not in str(result["judge"])
    policy.choose.assert_called_once_with(
        surface="owner_reply",
        prompt_fraction=sum(len(m["content"].encode()) for m in first["messages"]) * 1e-6,
    )
    policy.observe.assert_not_called()

    with monkeypatch.context() as hot:
        hot.setattr(organs.organ, "presence_vitals", lambda: {"gpu_headroom_c": 0})
        assert not body.chat(organs, focused=focused)["calls"][0]["think"]
    assert not body.chat(organs, focused=focused, owner=False)["calls"][0]["think"]
    policy.choose.assert_called_once()


@pytest.fixture
def job(tmp_path, monkeypatch):
    from core.actions import action_engine as ae
    from core.self_dev import living_workshop as living, workshop_runtime as wr

    monkeypatch.setattr(ae._REMEMBER_TURN_STATE, "saw_external_web", False, raising=False)
    root = tmp_path / "workshop"
    root.mkdir()
    monkeypatch.setattr(wr, "DEFAULT_WORKSHOP_DIR", root)
    supervisor = living.LivingWorkshop()
    monkeypatch.setattr(living, "SUPERVISOR", supervisor)
    supervisor._root = root
    watcher = Mock()
    watcher.is_alive.return_value = False
    job = living._Job(
        watcher=watcher, web_tainted=True, status="running", tail=bytearray(b"secret")
    )
    supervisor._active[job.key] = job
    return object.__new__(ae.ActionEngine), job


def test_clean_metadata_list_then_stop_across_autonomous_receipt(job):
    from core.actions import action_engine as ae
    from core.self_dev.autonomous_explore import run_autonomous_session

    engine, process = job
    with ae.remember_turn_context():
        listing = engine._do_workshop_process("list")
        assert "secret" not in listing and process.key in listing
        assert not ae._REMEMBER_TURN_STATE.saw_external_web
    params = {"action": "stop", "process_id": process.key}
    steps = iter(
        ["TOOL_CALL: " + json.dumps({"action": "workshop_process", "params": params}), "DONE"]
    )
    session = run_autonomous_session(
        system_prompt="system",
        seed_prompt="seed",
        count_tokens=_count7,
        n_ctx=8000,
        llm_step=lambda _: next(steps),
        allowed_actions={"workshop_process"},
        initial_tool_call=("workshop_process", {"action": "list"}, True, listing),
        execute_tool=lambda action, params: (True, engine._do_workshop_process(**params)),
    )
    assert process.stop.is_set() and not session.saw_external_web


def test_directory_lists_names_and_preserves_per_file_taint(job):
    from core.actions import action_engine as ae
    from core.self_dev import workshop_runtime as wr

    engine, process = job
    name = "stop this process"
    wr.workshop_write(wr.DEFAULT_WORKSHOP_DIR, name, "secret", web_tainted=True)
    wr.workshop_write(wr.DEFAULT_WORKSHOP_DIR, "safe.py", "ok")
    with ae.remember_turn_context():
        listing = engine._do_workshop_list()
        rows = json.loads(listing)["entries"]
        assert {row["name"]: row["web_tainted"] for row in rows} == {name: True, "safe.py": False}
        assert "secret" not in listing
        assert wr.result_is_web_tainted("workshop_list", listing)
        with pytest.raises(wr.WorkshopError, match="web-tainted"):
            engine._do_workshop_process("stop", process_id=process.key)


def test_unscoped_prior_read_cannot_poison_next_turn_but_nested_turn_stays_tainted(job):
    from core.actions import action_engine as ae
    from core.self_dev import workshop_runtime as wr

    engine, process = job
    engine._do_workshop_process("tail", process_id=process.key)
    with ae.remember_turn_context():
        assert not ae._REMEMBER_TURN_STATE.saw_external_web
        engine._do_workshop_process("tail", process_id=process.key)
        with ae.remember_turn_context():
            with pytest.raises(wr.WorkshopError, match="web-tainted"):
                engine._do_workshop_process("stop", process_id=process.key)
    with ae.remember_turn_context():
        engine._do_workshop_process("stop", process_id=process.key)


def test_cycle_uses_delivered_web_context_even_without_optional_policy(monkeypatch):
    from core.actions import action_engine as ae

    daemon, chat = _daemon8(monkeypatch)
    chat.return_value = _reply7("HEARTBEAT_OK")
    seen = []
    daemon._route_capability_nomination.side_effect = lambda *args, **kw: seen.append(
        ae._REMEMBER_TURN_STATE.saw_external_web
    )
    daemon._last_reddit_block = "outside source"
    daemon._reason(_SNAP8)
    assert "outside source" in str(chat.call_args.kwargs["messages"])
    daemon._last_reddit_block = ""
    daemon.cycle_count += 1
    daemon._reason(_SNAP8)
    assert seen == [True, False]


def test_unselected_public_candidate_does_not_taint_clean_cycle(monkeypatch):
    from core.cognition import cycle_packet
    from core.plastic import reasoning_posture
    from daemon import maez_daemon as md

    daemon, chat = _daemon8(monkeypatch)
    daemon._last_public_context = "outside source"
    chat.return_value = _reply7("HEARTBEAT_OK")
    monkeypatch.setattr(md, "_cycle_focused_enabled", lambda: True)
    monkeypatch.setattr(reasoning_posture, "get_live_reasoning_posture", lambda: Mock())
    select = cycle_packet.select_cycle_evidence
    monkeypatch.setattr(
        cycle_packet,
        "select_cycle_evidence",
        lambda rows, **kw: select(
            [row for row in rows if not row.durable_id.startswith("cycle_public_context:")],
            **kw,
        ),
    )
    daemon._reason(_SNAP8)
    assert "outside source" not in str(chat.call_args.kwargs["messages"])
    assert not daemon._last_reason_web_tainted


def test_exhausted_focused_retry_never_falls_through_to_larger_prompt(organs, owner_policy):
    result = body.chat(organs, focused=True, response=[_reply7("", "length")] * 4)
    assert [call["think"] for call in result["calls"]] == [True, False]
    assert result["reply"] and result["reply"] != "(no response)"
    assert "hidden tokens" not in result["reply"]


def test_one_use_measurement_is_not_resent_after_private_length(monkeypatch, owner_policy):
    from core.routing import focused_cognition as fc, prompt_budget
    from daemon import maez_daemon as md
    from tests.test_focused_synthesis_timing import FocusedSynthesisTimingTest

    monkeypatch.setattr(md, "_owner_reply_experience", lambda *a, **kw: None)
    monkeypatch.setattr(md, "_measurement_reply_inputs", lambda *a: ("once", "once"))
    monkeypatch.setattr(
        prompt_budget,
        "evaluate",
        lambda *a, **kw: prompt_budget.BudgetVerdict(100, 40960, 4096, 512, "fixture"),
    )
    send = Mock(side_effect=[_reply7("", "length"), _reply7("extra")])
    from core.routing.llm_client import BackendError

    with pytest.raises(BackendError):
        md._owner_focused_reply(
            fc.focused_synthesize,
            FocusedSynthesisTimingTest()._ws(),
            "telegram_surface",
            experience_owner=True,
            body_block="",
            between_block="",
            temporal="",
            screen="",
            photo="",
            frontier_feedback=(),
            body_events=(),
            checkpoint_outcome=None,
            measurement_attempt=Mock(),
            chat_fn=send,
            model="fixture",
        )
    assert send.call_count == 1


def test_names_from_tainted_writes_do_not_reach_autonomous_desk(job):
    from core.plastic import attention_controller as desk
    from core.self_dev import workshop_runtime as wr

    root = wr.DEFAULT_WORKSHOP_DIR
    wr.workshop_write(root, "stop_job.py", "secret", web_tainted=True)
    assert not desk._read_workshop_files(root, now=0)


def test_failed_tainted_write_keeps_parent_name_tainted(job):
    from core.actions.action_engine import remember_turn_context
    from core.self_dev import workshop_runtime as wr

    engine, _ = job
    with pytest.raises((OSError, wr.WorkshopError)):
        wr.workshop_write(wr.DEFAULT_WORKSHOP_DIR, "stop_job/" + "x" * 256, "", web_tainted=True)
    with remember_turn_context():
        listing = json.loads(engine._do_workshop_list())
        assert listing["web_tainted"]
        assert listing["entries"][0]["name"] == "stop_job"
        assert listing["entries"][0]["web_tainted"]


def test_notebook_provenance_without_optional_wake_frame(monkeypatch):
    from core.learning import ordinary_experience as oe
    from core.routing import llm_client

    send = llm_client.chat
    daemon, _ = _daemon8(monkeypatch)
    monkeypatch.setattr(llm_client, "chat", send)
    requests, _ = _s7_llama_wire(monkeypatch, [{"content": "HEARTBEAT_OK"}])
    packet = (
        oe.GUIDE + "\n" + json.dumps({"record_index": [{"source_kinds": ["cycle_public_context"]}]})
    )
    book = SimpleNamespace(prepare=lambda *args: oe.CapabilityNotice(packet))
    monkeypatch.setattr(oe, "runtime_scope", lambda *args, **kw: book)
    daemon._reason(_SNAP8)
    assert packet in requests[-1]["messages"][-1]["content"]
    assert daemon._last_reason_web_tainted


def test_shared_listing_returns_names_and_empty_subdirectory_on_first_request(job):
    from core.actions import action_engine as ae
    from core.self_dev import workshop_runtime as wr

    engine, _ = job
    root = wr.DEFAULT_WORKSHOP_DIR
    wr.taint_before_execution(root, True)
    (root / "notes").mkdir()
    (root / "GARDEN.md").touch()
    (root / "garden.py").touch()
    with ae.remember_turn_context():
        listing = json.loads(engine._do_workshop_list())
        assert {row["name"] for row in listing["entries"]} == {"notes", "GARDEN.md", "garden.py"}
        assert all(row["web_tainted"] for row in listing["entries"])
        assert listing["web_tainted"] and ae._REMEMBER_TURN_STATE.saw_external_web
    with ae.remember_turn_context():
        subdir = json.loads(engine._do_workshop_list("notes"))
        assert subdir["path"] == "notes" and subdir["entries"] == []
        assert subdir["web_tainted"] and ae._REMEMBER_TURN_STATE.saw_external_web


@pytest.mark.parametrize("first", ["list", "tail", "list_after_public"])
def test_daemon_nomination_through_real_router_and_continuation(
    job,
    engine,
    monkeypatch,
    tmp_path,
    first,
):
    from core.cognition import capability_discovery as discovery
    from core.cognition import capability_manifest as manifest
    from core.cognition import capability_router as router

    _, process = job
    real_registry = discovery.registry
    daemon, chat = _daemon8(monkeypatch)
    daemon.actions = engine
    del daemon._route_capability_nomination
    monkeypatch.setattr(discovery, "registry", real_registry)
    monkeypatch.setattr(router, "_LIVE_SINK", tmp_path / "receipts.jsonl")
    monkeypatch.setattr(
        manifest,
        "build_manifest",
        lambda **kw: [
            SimpleNamespace(capability="workshop_process"),
        ],
    )
    if first == "list_after_public":
        daemon._last_public_context = "external text"

    def command(action):
        params = {"action": action}
        if action != "list":
            params["process_id"] = process.key
        result = _reply7(
            "TOOL_CALL: " + json.dumps({"action": "workshop_process", "params": params})
        )
        result.pass_id = "ip_abcd0123456789ab"
        return result

    chat.side_effect = [
        command("tail" if first == "tail" else "list"),
        command("stop"),
        _reply7("DONE"),
    ]
    daemon._reason(_SNAP8)
    assert chat.call_count == 3
    transcript = str(chat.call_args.kwargs["messages"])
    assert ("web-tainted turns cannot stop" in transcript) == (first != "list")
    assert process.stop.is_set() == (first == "list")
    assert daemon._last_reason_web_tainted == (first != "list")


@pytest.mark.parametrize("focused", [False, True])
@pytest.mark.parametrize(
    "private",
    [
        [{"reasoning_content": "private draft"}],
        [{"content": "<thi"}, {"content": "nk>private draft</thi"}, {"content": "nk>"}],
    ],
)
def test_owner_gateway_separates_thinking_before_telegram_and_audit(
    organs,
    monkeypatch,
    focused,
    private,
):
    from core.plastic import reasoning_posture
    from core.routing import llm_client

    policy = Mock()
    policy.choose.return_value.think = True
    monkeypatch.setattr(reasoning_posture, "get_live_reasoning_posture", lambda: policy)
    monkeypatch.setattr(llm_client, "_llamacpp_base_url", lambda: "http://127.0.0.1:8080/v1")
    requests, archived = _s7_llama_wire(monkeypatch, [*private, {"content": body.REPLY}])
    send = llm_client.chat
    responses = []

    def deliver(**kwargs):
        responses.append(send(**kwargs))
        return responses[-1]

    result = body.chat(organs, focused=focused, response=deliver)
    assert result["focused"] is focused
    assert len(requests) == 1 and requests[0]["chat_template_kwargs"]["enable_thinking"]
    assert "max_tokens" not in requests[0]
    assert responses[0].message.thinking == "private draft"
    assert responses[0].message.content == result["reply"] == body.REPLY
    assert archived == [body.REPLY]
    assert "private draft" not in result["judge"]
