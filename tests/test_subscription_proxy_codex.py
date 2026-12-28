"""Offline CLI boundary and subscription-only consultation routing."""

import asyncio
from contextlib import asynccontextmanager
import hashlib
from itertools import pairwise
import sqlite3
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi.testclient import TestClient

from core.self_dev.frontier_allowance import FrontierAllowance
from core.subscription_proxy import server


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("MAEZ_CONFIG", str(tmp_path))
    monkeypatch.setenv("MAEZ_DATA", str(tmp_path))
    monkeypatch.setenv("MAEZ_FRONTIER_ALLOWANCE_DB", str(tmp_path / "ledger"))
    monkeypatch.setenv("MAEZ_FRONTIER_CONSULT_ENABLED", "1")
    monkeypatch.delenv("CODEX_HOME", raising=False)
    config = tmp_path / "maez-codex"
    config.mkdir()
    (config / "auth.json").write_text('{"tokens":{"refresh_token":"fixture"}}')
    monkeypatch.setenv("MAEZ_CODEX_HOME", str(config))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "never-forward")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "never-forward")
    monkeypatch.setenv("MAEZ_EGRESS_TELEMETRY_KEY", "fake-key")
    monkeypatch.setattr(server, "DB_PATH", tmp_path / "calls.db")
    monkeypatch.setattr(server, "_BUDGET_LOCKS", {})
    monkeypatch.setattr(asyncio, "create_subprocess_exec", Mock(side_effect=AssertionError))


def test_codex_routing_and_health(tmp_path, monkeypatch):
    binary = tmp_path / "fake"
    binary.touch(mode=0o700)
    monkeypatch.setenv("MAEZ_CODEX_BIN", str(binary))
    for alias in ("codex", "codex:gpt-6", "codex-mini", "o3", "o4"):
        assert [a.name for a in server.ADAPTERS if a.handles_model(alias)] == ["codex"]
    for alias in ("gpt-5.4", "gpt-6", "o3-mini", "o4-mini"):
        assert server._route(alias).name == "openai"
    client = TestClient(server.app)
    health = client.get("/health").json()["adapters"]
    assert next(a for a in health if a["adapter"] == "codex")["bin_available"]
    monkeypatch.setenv("MAEZ_CODEX_HOURLY_CAP", "2")
    caps = client.get("/budget").json()["codex"]
    assert caps["hourly_cap"] == 2 and caps["daily_cap"] == 120


def cli(monkeypatch, *, stdout=b"", stderr=b"", rc=0, output=None, timeout=False):
    process = Mock(pid=777, returncode=rc, wait=AsyncMock())
    monkeypatch.setattr("os.killpg", Mock(side_effect=ProcessLookupError))
    dirs = []

    async def spawn(*args, cwd, env, **kwargs):
        work = Path(cwd)
        home = Path(env["HOME"])
        assert list(work.iterdir()) == []
        assert work != home
        if "CODEX_HOME" in env:
            assert home != Path.home() and not list(home.iterdir())
            assert Path(env["CODEX_HOME"]) == Path.home() / "maez-codex"
            dirs.append(home)
        else:
            assert home == Path.home()
        assert kwargs["start_new_session"] is True
        assert "OPENAI_API_KEY" not in env and "ANTHROPIC_API_KEY" not in env
        dirs.insert(0, work)
        dirs.append(Path(env["TMPDIR"]))

        async def communicate(data):
            if timeout:
                raise asyncio.TimeoutError
            if output is not None:
                Path(args[args.index("-o") + 1]).write_text(output)
            return stdout, stderr

        process.communicate = AsyncMock(side_effect=communicate)
        return process

    fake = AsyncMock(side_effect=spawn)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake)
    return fake, process, dirs


def call():
    from core.subscription_proxy.adapters import CodexCliAdapter

    return asyncio.run(CodexCliAdapter().call(
        prompt="question", system_prompt="instructions", model="codex:gpt-5.4",
    ))


@pytest.mark.parametrize("output", ["final\n", None])
def test_one_shot_isolated_command_and_jsonl(monkeypatch, output):
    events = (
        b'{"type":"item.completed","item":{"type":"agent_message","text":"phase one"}}\n'
        b'{"type":"item.completed","item":{"type":"agent_message","text":"phase two"}}\n'
        b'{"type":"turn.completed","usage":{"input_tokens":42,"output_tokens":3}}\n'
    )
    fake, process, dirs = cli(monkeypatch, stdout=events, output=output)
    result = call()
    assert result.reply == ("final" if output else "phase two")
    assert (result.input_toks, result.output_toks, result.model_used) == (42, 3, "gpt-5.4")
    fake.assert_awaited_once()
    args = fake.call_args.args
    assert args[1] == "exec" and args[-1] == "-"
    for key, value in (("--sandbox", "read-only"), ("--color", "never"),
                       ("-C", str(dirs[0])), ("-m", "gpt-5.4")):
        assert args[args.index(key) + 1] == value
    assert {"--ephemeral", "--skip-git-repo-check", "--json"}.issubset(args)
    assert "features.shell_tool=false" in args
    assert ("-c", "skills.bundled.enabled=false") in pairwise(args)
    assert {"--ignore-user-config", "--ignore-rules"}.issubset(args)
    assert fake.call_args.kwargs["stdin"] == asyncio.subprocess.PIPE
    assert "question" not in args and "instructions" not in args
    process.communicate.assert_awaited_once_with(b"instructions\n\nquestion")
    assert not Path(args[args.index("-o") + 1]).exists()
    assert all(not d.exists() for d in dirs)


@pytest.mark.parametrize(("options", "reason"), [
    ({"rc": 1, "stderr": b"429 rate limit: private-details"}, "rate_limited"),
    ({"rc": 1, "stderr": b"insufficient_quota private-details"}, "quota_exhausted"),
    ({"rc": 1, "stderr": b"401 unauthorized private-details"}, "auth_error"),
    ({"rc": 7, "stderr": b"private-details"}, "adapter_error"),
    ({"stdout": b'{"type":"turn.failed","error":{"message":"not logged in"}}'}, "auth_error"),
    ({"stdout": b"garbage"}, "content_failure"),
    ({"output": "  "}, "content_failure"),
    ({"timeout": True}, "timeout"),
])
def test_cli_error_closed_once_no_raw_details(monkeypatch, options, reason):
    fake, process, dirs = cli(monkeypatch, **options)
    with pytest.raises(RuntimeError, match=reason) as caught:
        call()
    assert "private-details" not in str(caught.value)
    fake.assert_awaited_once()
    if options.get("timeout"):
        process.kill.assert_called_once()
        process.wait.assert_awaited_once()
    assert all(not d.exists() for d in dirs)


PATH = "/v1/frontier/consult"
HEADERS = {"X-Maez-Caller": "frontier_consult"}


def reserve(model="codex", prompt="question"):
    ledger = FrontierAllowance()
    ledger.provision()
    provider = "codex" if model == "codex" else "claude"
    row = ledger.reserve(provider, payload_sha256=hashlib.sha256(prompt.encode()).hexdigest())
    assert ledger.settle(row["request_id"], send=True)
    return {**HEADERS, "X-Maez-Consult-Id": row["request_id"]}


def body(model="codex", prompt="question"):
    return {"model": model, "messages": [{"role": "user", "content": prompt}]}


def test_consult_requires_bound_route_and_unchanged_prompt(monkeypatch):
    monkeypatch.setenv("MAEZ_EGRESS_REDACT_SHADOW", "1")
    client = TestClient(server.app)
    assert client.post(PATH, json=body()).status_code == 403
    for payload in (body(prompt="secrets.local.env"), body("unknown"), body("gpt-5"), body(prompt="a@example.org"),
                    dict(body(), maez_frontier_approval={})):
        headers = reserve(prompt=payload["messages"][0]["content"])
        assert client.post(PATH, json=payload, headers=headers).status_code == 403
    assert client.post("/v1/chat/completions", json=body(), headers=HEADERS).status_code == 403


@pytest.mark.parametrize("model", ["codex", "sonnet"])
def test_consult_uses_isolated_adapter_and_no_previews(monkeypatch, model):
    fake, _, dirs = cli(monkeypatch, stdout=b'{"result":"advice"}', output=(
        "advice" if model == "codex" else None
    ))
    client = TestClient(server.app)
    response = client.post(PATH, json=body(model), headers=reserve(model))
    assert response.status_code == 200
    assert response.json()["choices"][0]["message"]["content"] == "advice"
    fake.assert_awaited_once()
    if model == "sonnet":
        assert "--strict-mcp-config" in fake.call_args.args
        assert "--tools" in fake.call_args.args
    assert all(not d.exists() for d in dirs)
    with sqlite3.connect(server.DB_PATH) as db:
        assert db.execute(
            "SELECT prompt_preview,reply_preview,provenance_source,trust_tier,training_eligible,egress_origin_classes "
            "FROM calls"
        ).fetchall() == [("", "", "frontier_consult", "untrusted", 0, "model_output")]


@pytest.mark.parametrize(("model", "options", "status", "reason"), [
    ("codex", {"rc": 1, "stderr": b"rate limit"}, 429, "rate_limited"),
    ("sonnet", {"stdout": b'{"is_error":true,"result":"Not logged in secret"}'}, 502, "auth_error"),
    ("sonnet", {"stdout": b'{"result":"  "}'}, 502, "content_failure"),
    ("codex", {"timeout": True}, 502, "timeout"),
])
def test_consult_reports_sanitized_failures(monkeypatch, model, options, status, reason):
    fake, _, _ = cli(monkeypatch, **options)
    client = TestClient(server.app)
    headers = reserve(model)
    response = client.post(PATH, json=body(model), headers=headers)
    assert response.status_code == status
    assert response.json() == {"detail": reason}
    assert client.post(PATH, json=body(model), headers=headers).status_code == 403
    fake.assert_awaited_once()


def test_api_key_login_cannot_spend_paid_quota(monkeypatch, tmp_path):
    account = tmp_path / "maez-codex"
    (account / "auth.json").write_text('{"OPENAI_API_KEY":"private-details"}')
    fake, _, _ = cli(monkeypatch, output="unexpected")
    with pytest.raises(RuntimeError, match="auth_error"):
        call()
    fake.assert_not_called()


def test_bad_usage_cannot_break_proxy_after_success(monkeypatch):
    events = b'{"type":"turn.completed","usage":{"input_tokens":"unexpected"}}'
    cli(monkeypatch, stdout=events, output="advice")
    with pytest.raises(RuntimeError, match="content_failure"):
        call()


def test_missing_or_unknown_id_never_dispatches(monkeypatch):
    fake, _, _ = cli(monkeypatch, output="advice")
    client = TestClient(server.app)
    for headers in (HEADERS, {**HEADERS, "X-Maez-Consult-Id": "a" * 32}):
        assert client.post(PATH, json=body(), headers=headers).status_code == 403
    fake.assert_not_awaited()


def test_only_one_dispatch_for_exact_provider_and_prompt(monkeypatch):
    headers = reserve()
    fake, _, _ = cli(monkeypatch, output="advice")
    client = TestClient(server.app)
    for payload in (body("sonnet"), body(prompt="changed")):
        assert client.post(PATH, json=payload, headers=headers).status_code == 403
    monkeypatch.setenv("MAEZ_FRONTIER_CONSULT_ENABLED", "true")
    assert client.post(PATH, json=body(), headers=headers).status_code == 403
    fake.assert_not_awaited()
    monkeypatch.setenv("MAEZ_FRONTIER_CONSULT_ENABLED", "1")
    assert client.post(PATH, json=body(), headers=headers).status_code == 200
    assert client.post(PATH, json=body(), headers=headers).status_code == 403
    fake.assert_awaited_once()


def test_revoke_while_waiting_for_adapter_lock(monkeypatch):
    headers = reserve()
    fake, _, _ = cli(monkeypatch, output="advice")

    @asynccontextmanager
    async def revoke_before_entering(provider):
        FrontierAllowance().revoke(provider)
        yield

    monkeypatch.setattr(server, "_budget_lock", revoke_before_entering)
    assert TestClient(server.app).post(PATH, json=body(), headers=headers).status_code == 403
    fake.assert_not_awaited()


@pytest.mark.parametrize(("provider", "model"), [("codex", "gpt-5.4"), ("claude", "sonnet")])
def test_advisor_proxy_and_cli_share_one_reservation(monkeypatch, provider, model):
    from core.self_dev import frontier_advisor

    monkeypatch.setenv("MAEZ_CODEX_DEFAULT_MODEL", "gpt-5.4")
    ledger = FrontierAllowance()
    ledger.provision(provider)
    fake, process, _ = cli(
        monkeypatch,
        stdout=b'{"result":"advice"}' if provider == "claude" else b"",
        output="advice" if provider == "codex" else None,
    )
    client = TestClient(server.app)
    connection = Mock()

    def loopback(method, path, raw, headers):
        response = client.request(method, path, content=raw, headers=headers)
        connection.getresponse.return_value = Mock(
            status=response.status_code, read=Mock(return_value=response.content),
        )

    connection.request.side_effect = loopback
    monkeypatch.setattr("http.client.HTTPConnection", Mock(return_value=connection))
    result = frontier_advisor.consult(
        subject_kind="code_self_dev", provider=provider, question="Why busy?", context="SQLite error 5",
    )
    assert result["status"] == "results", result
    assert (result["provider"], result["model"]) == (provider, model)
    assert "advice" in result["reply"] and result["receipt_id"] in result["reply"]
    assert "<<EXT:" in result["reply"] and "<</EXT:" in result["reply"]
    connection.request.assert_called_once()
    assert connection.request.call_args.kwargs["headers"]["X-Maez-Consult-Id"] == result["receipt_id"]
    assert ledger.status(provider)["daily_used"] == 1
    fake.assert_awaited_once()
    prompt = process.communicate.call_args.args[0]
    assert b"Why busy?" in prompt and b"SQLite error 5" in prompt
    assert not ledger.claim_dispatch(provider, result["receipt_id"], hashlib.sha256(prompt).hexdigest())


@pytest.mark.parametrize("override", [False, True])
def test_claude_reads_original_login_from_empty_workdir(tmp_path, monkeypatch, override):
    import json
    import sys
    from tempfile import TemporaryDirectory

    from core.subscription_proxy.adapters.isolated_cli import run_once

    # Only a local Python probe is allowed. Observe the live temporary tree
    # before cleanup, including any credential copies that would be discarded.
    key, filename = "CLAUDE_CONFIG_DIR", ".credentials.json"
    config = tmp_path / ("custom" if override else ".claude")
    if override:
        monkeypatch.setenv(key, str(config))
    config.mkdir()
    login = config / filename
    login.write_text('{"fixture":true}')
    monkeypatch.setattr(asyncio, "create_subprocess_exec", asyncio.subprocess.create_subprocess_exec)
    probe = """
import json, os, sys
from pathlib import Path
work, scratch = Path.cwd(), Path(os.environ["TMPDIR"])
login = Path(os.environ[sys.argv[1]]) / sys.argv[2]
print(json.dumps([str(login), login.is_file(), str(Path.home()), list(work.iterdir()) == [],
                  scratch.is_dir() and not list(scratch.iterdir()), work != scratch,
                  [str(f) for f in work.parent.rglob(sys.argv[2])]]))
"""
    command = [sys.executable, "-I", "-S", "-B", "-c", probe, key, filename]
    with TemporaryDirectory(dir=tmp_path) as root:
        result = asyncio.run(run_once(Path(root), "claude", command, "fixture", 5))
        assert json.loads(result) == [str(login), True, str(tmp_path), True, True, True, []]
    assert login.read_text() == '{"fixture":true}'
    assert not Path(root).exists()
