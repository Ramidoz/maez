"""Offline CLI event handling, process-tree cleanup, and sanitized error codes."""

import asyncio
import os
import signal
import sys
import time
from unittest.mock import AsyncMock, Mock

import pytest

from core.subscription_proxy.adapters.codex_cli import _parse
from core.subscription_proxy.adapters.isolated_cli import CliError, classify_failure, run_once


_RECONNECT = b'{"type":"error","message":"Reconnecting... 1/5"}\n'
_ANSWER = b'{"type":"item.completed","item":{"type":"agent_message","text":"answer"}}\n'
_DONE = b'{"type":"turn.completed","usage":{"input_tokens":1,"output_tokens":2}}\n'
_FAILED = b'{"type":"turn.failed","error":{"message":"unauthorized"}}\n'


@pytest.mark.parametrize("file_answer", [False, True])
def test_transient_reconnect_preserves_completed_answer(tmp_path, file_answer):
    output = tmp_path / "last"
    if file_answer:
        output.write_text("final")
    result = _parse(_RECONNECT + _ANSWER + _DONE, output, "codex")
    assert result.reply == ("final" if file_answer else "answer")
    assert (result.input_toks, result.output_toks) == (1, 2)


@pytest.mark.parametrize("events", [
    _RECONNECT + _ANSWER,
    _RECONNECT + _DONE,
    _ANSWER + _FAILED,
    _RECONNECT + _ANSWER + _FAILED + _DONE,
])
def test_error_without_completed_answer_or_failed_turn_never_succeeds(tmp_path, events):
    with pytest.raises(CliError):
        _parse(events, tmp_path / "last", "codex")


@pytest.mark.parametrize(("detail", "code"), [
    ('{"type":"thread.started","thread_id":"0192fa42901ab"}', "adapter_error"),
    ("thread_id=job-429-fd33", "adapter_error"),
    ("No authority granted", "adapter_error"),
    ("HTTP 429", "rate_limited"),
    ('{"status":429}', "rate_limited"),
    ("rate_limit_exceeded", "rate_limited"),
    ("insufficient_quota", "quota_exhausted"),
    ("usage_limit_reached", "quota_exhausted"),
    ("quota_exhausted", "quota_exhausted"),
    ("authentication failed", "auth_error"),
    ("auth_failed", "auth_error"),
    ("401 Unauthorized", "auth_error"),
    ("operation timed out", "timeout"),
    ("request_timeout", "timeout"),
])
def test_error_classification_uses_distinct_words_and_codes(detail, code):
    assert str(classify_failure(detail)) == code


def test_timeout_releases_pipes_held_by_grandchild(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    config = tmp_path / "fixture"
    config.mkdir()
    (config / "auth.json").write_text('{"tokens":{"refresh_token":"fixture"}}')
    monkeypatch.setenv("MAEZ_CODEX_HOME", str(config))
    # The grandchild holds both output pipes after the CLI dies. It exits
    # independently after two seconds even on a regression in group cleanup.
    grandchild = """
from pathlib import Path
import sys, time
Path(sys.argv[1]).touch()
time.sleep(2)
Path(sys.argv[2]).touch()
"""
    parent = """
import subprocess, sys
subprocess.run([sys.executable, '-I', '-S', '-B', '-c', *sys.argv[1:]], check=True)
"""
    started, finished = tmp_path / "started", tmp_path / "finished"
    command = [sys.executable, "-I", "-S", "-B", "-c", parent, grandchild, str(started), str(finished)]
    before = time.monotonic()
    with pytest.raises(CliError, match="timeout"):
        asyncio.run(run_once(tmp_path, "codex", command, "fixture", 0.5))
    assert started.exists()
    assert time.monotonic() - before < 1.5
    assert not finished.exists()


@pytest.mark.parametrize("fallback", [False, True])
def test_cancellation_reaps_the_same_group_and_propagates(tmp_path, monkeypatch, fallback):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "fixture"))
    process = Mock(pid=7349, communicate=AsyncMock(side_effect=asyncio.CancelledError),
                   wait=AsyncMock())
    spawn = AsyncMock(return_value=process)
    killpg = Mock(side_effect=PermissionError if fallback else None)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    monkeypatch.setattr(os, "killpg", killpg)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(run_once(tmp_path, "claude", ["fixture"], "fixture", 1))
    assert spawn.call_args.kwargs.get("start_new_session") is True
    killpg.assert_called_once_with(process.pid, signal.SIGKILL)
    assert process.kill.call_count == int(fallback)
    process.wait.assert_awaited_once()
