"""Direct probe caller, real receipts and cold SQLite readback. No model or shell."""
from __future__ import annotations

from io import StringIO
import json
import logging
import subprocess
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest

from core.evolution import want_pursuit_bridge, wonderings
from daemon import wondering_cycle as cycle


FLAG = "MAEZ_WONDERING_OUTCOME_INTEGRITY_ENABLED"
COMMAND = "cat fixture-optics"
PROPOSAL = f"```bash\n{COMMAND}\n```"
REPORT = "amber optic 71"


@pytest.fixture
def inquiry(tmp_path, monkeypatch):
    store = wonderings.Wonderings(tmp_path / "probe.db")
    wid = store.add("Which optic was on the fictional kite?", source="want:" + uuid4().hex)
    receipts = tmp_path / "attempts.jsonl"
    monkeypatch.setenv("MAEZ_EXECUTION_RECEIPTS_LOG", str(receipts))
    monkeypatch.setenv("MAEZ_PROVENANCE_CLASS", "test")
    monkeypatch.setattr(wonderings, "get_store", lambda: store)
    monkeypatch.setattr(store, "record_probe", Mock(wraps=store.record_probe))
    monkeypatch.setattr(cycle, "ambient_prompt_block", lambda: "")
    monkeypatch.setattr(cycle, "_legacy_synthetic_rc_probe_ids", frozenset)
    monkeypatch.setattr(cycle, "_call_llm", Mock())
    # Keep the real read-only classifier, run_shell, timeout conversion,
    # run_probe_with_identity, receipt, store and cognition event formatting.
    runner = Mock()
    monkeypatch.setattr(cycle.tool_loop, "subprocess", SimpleNamespace(
        run=runner, TimeoutExpired=subprocess.TimeoutExpired,
    ))
    events = StringIO()
    logger = logging.Logger("test.life06.cognition", logging.INFO)
    logger.addHandler(logging.StreamHandler(events))
    monkeypatch.setattr(cycle, "_cog_logger", logger)
    return SimpleNamespace(
        daemon=SimpleNamespace(memory=Mock()), store=store, wid=wid, runner=runner,
        receipts=receipts, events=events, llm=cycle._call_llm,
    )


def attempt(case, process_result, answer, *, enabled):
    case.runner.side_effect = [process_result]
    case.llm.side_effect = [PROPOSAL, answer]
    result = cycle.advance_one(case.daemon)
    cold = wonderings.Wonderings(case.store.db_path)
    row = cold.recent_probes(case.wid)[0]
    receipts = [json.loads(line) for line in case.receipts.read_text().splitlines()]
    receipt = receipts[-1]
    events = case.events.getvalue().splitlines()
    assert len(receipts) == len(events) == case.runner.call_count == case.store.record_probe.call_count
    assert case.runner.call_args.args[0][-1] == COMMAND
    assert 0 < case.runner.call_args.kwargs["timeout"] <= cycle.tool_loop.TOOL_TIMEOUT_SEC
    assert receipt["action"] == "wondering_probe" and receipt["provenance_class"] == "test"
    assert receipt["execution_root_id"] and row["id"] == result["probe_id"]
    assert row["cmd"] == COMMAND and not row["deferred"]
    if not enabled:
        # Older recorders cannot accept an extra keyword, including a null one.
        assert "execution_root_id" not in case.store.record_probe.call_args.kwargs
        assert row["execution_root_id"] is None
    cards = Mock()
    assert want_pursuit_bridge.maybe_propose_terminal(result, cold, cards) is None
    cards.create_card.assert_not_called()
    return result, cold, row, receipt, events[-1]


@pytest.mark.parametrize("enabled", [False, True])
@pytest.mark.parametrize("rc", [0, 2])
def test_completed_probe_preserves_exit_and_receipt(inquiry, monkeypatch, enabled, rc):
    monkeypatch.setenv(FLAG, str(int(enabled)))
    process = subprocess.CompletedProcess(
        [], rc, REPORT if rc == 0 else "", "" if rc == 0 else "empty index",
    )
    result, cold, row, receipt, event = attempt(inquiry, process, REPORT, enabled=enabled)
    if enabled:
        assert row["execution_root_id"] == receipt["execution_root_id"]
    assert result["action"] == "advanced" and inquiry.llm.call_count == 2
    assert result["cmd"] == COMMAND and f"cmd={COMMAND}" in event
    assert result["rc"] == row["returncode"] == receipt["returncode"] == rc
    assert receipt["execution_completed"]
    assert receipt["result_status"] == ("success" if rc == 0 else "runtime_error")
    assert cold.get(inquiry.wid)["advance_count"] == 1
    assert result["evidence_tied"] == row["evidence_tied"] == (rc == 0)
    assert inquiry.daemon.memory.store.call_count == int(rc == 0)
    expected = REPORT if rc == 0 else wonderings.LEARNING_SYNTH_BLOCKED
    assert result["learning"] == row["learning"] == expected
    state = "tied" if rc == 0 else "invalidated"
    assert f"action=advanced evidence_tied={int(rc == 0)} synth_state={state} rc={rc}" in event


@pytest.mark.parametrize("enabled", [False, True])
@pytest.mark.parametrize("timeout", [False, True])
def test_no_exit_then_one_fresh_proposal(inquiry, monkeypatch, enabled, timeout):
    if enabled:
        monkeypatch.setenv(FLAG, "1")
    else:
        monkeypatch.delenv(FLAG, raising=False)
    failure = subprocess.TimeoutExpired(COMMAND, 3) if timeout else OSError("fixture unavailable")
    echo = "timeout after" if timeout else "runner error"
    result, cold, failed, receipt, event = attempt(inquiry, failure, echo, enabled=enabled)
    assert inquiry.runner.call_count == 1
    assert receipt["returncode"] is failed["returncode"] is result["rc"] is None
    assert not receipt["execution_completed"] and receipt["result_status"] == "runtime_error"
    assert echo in failed["stderr"] and failed["stderr"] == receipt["stderr_excerpt"]
    if enabled:
        assert inquiry.llm.call_count == 1 and result["action"] == "incomplete"
        assert failed["execution_root_id"] == receipt["execution_root_id"]
        assert result["learning"] == failed["learning"] == wonderings.LEARNING_NO_EXIT
        assert not result["evidence_tied"] and not failed["evidence_tied"]
        assert cold.get(inquiry.wid)["advance_count"] == 0 and cold.get(inquiry.wid)["status"] == "open"
        assert cold.stats()["invalidated"] == cold.stats()["timeout"] == 0
        assert "action=incomplete evidence_tied=0 synth_state=na rc=null" in event
        assert "cmd=" not in event and not result["cmd"] and echo not in event
        inquiry.daemon.memory.store.assert_not_called()
    else:
        # Adverse legacy control. An overlapping diagnostic still gets credit.
        assert inquiry.llm.call_count == 2 and result["action"] == "advanced"
        assert result["cmd"] == COMMAND and f"cmd={COMMAND}" in event
        assert cold.get(inquiry.wid)["advance_count"] == 1
        assert "action=advanced evidence_tied=1 synth_state=tied rc=null" in event
        inquiry.daemon.memory.store.assert_called_once()

    # A second caller invocation with a new proposal is the only retry.
    inquiry.llm.reset_mock()
    inquiry.daemon.memory.store.reset_mock()
    completed = subprocess.CompletedProcess([], 0, REPORT, "")
    again, cold, new, second, _ = attempt(inquiry, completed, REPORT, enabled=enabled)
    assert inquiry.runner.call_count == inquiry.llm.call_count == 2
    assert failed["learning"] in inquiry.llm.call_args_list[0].args[1]
    assert second["execution_root_id"] != receipt["execution_root_id"]
    if enabled:
        assert new["execution_root_id"] == second["execution_root_id"]
    assert cold.recent_probes(inquiry.wid) == [new, failed]
    assert again["action"] == "advanced" and new["learning"] == REPORT
    assert cold.get(inquiry.wid)["advance_count"] == (1 if enabled else 2)
    inquiry.daemon.memory.store.assert_called_once()


@pytest.mark.parametrize("rc", [None, 0])
def test_no_exit_is_distinct_from_a_completed_probe_out_of_synthesis_time(inquiry, monkeypatch, rc):
    monkeypatch.setenv(FLAG, "1")
    # Leave less than three seconds after the runner returns, without sleeping.
    monkeypatch.setattr(cycle, "time", SimpleNamespace(
        time=lambda: 100 + (cycle._INTERNAL_CAP_SEC - 1 if inquiry.runner.called else 0),
    ))
    process = (subprocess.TimeoutExpired(COMMAND, 3) if rc is None
               else subprocess.CompletedProcess([], 0, REPORT, ""))
    result, cold, row, receipt, event = attempt(inquiry, process, REPORT, enabled=True)
    state, action, learning = (
        ("na", "incomplete", wonderings.LEARNING_NO_EXIT)
        if rc is None else ("timeout", "advanced", wonderings.LEARNING_SYNTH_TIMEOUT)
    )
    assert result["action"] == action and f"synth_state={state}" in event
    assert result["learning"] == row["learning"] == learning
    assert cold.get(inquiry.wid)["advance_count"] == int(rc is not None)
    assert row["execution_root_id"] == receipt["execution_root_id"]
    assert inquiry.llm.call_count == 1
    inquiry.daemon.memory.store.assert_not_called()


def test_boolean_is_not_a_confirmed_zero_exit(inquiry, monkeypatch):
    monkeypatch.setenv(FLAG, "1")
    malformed = subprocess.CompletedProcess([], False, REPORT, "")
    result, cold, row, receipt, event = attempt(inquiry, malformed, REPORT, enabled=True)
    assert receipt["result_status"] == "runtime_error" and not receipt["execution_completed"]
    assert receipt["returncode"] is row["returncode"] is result["rc"] is None
    assert row["execution_root_id"] == receipt["execution_root_id"]
    assert inquiry.llm.call_count == 1 and result["action"] == "incomplete"
    assert "action=incomplete evidence_tied=0 synth_state=na rc=null" in event
    assert cold.get(inquiry.wid)["advance_count"] == 0
    inquiry.daemon.memory.store.assert_not_called()
