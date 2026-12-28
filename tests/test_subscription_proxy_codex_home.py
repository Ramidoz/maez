"""No vendor executable or real login is used in these home-boundary tests."""
import asyncio
import json
from pathlib import Path
import sys
import tempfile
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi.testclient import TestClient

from core.subscription_proxy import server
from core.subscription_proxy.adapters.codex_cli import CodexCliAdapter
from core.subscription_proxy.adapters.isolated_cli import CliError, run_once


@pytest.fixture(autouse=True)
def owner(tmp_path, monkeypatch):
    home = tmp_path / "owner"
    account = home / ".codex"
    account.mkdir(parents=True)
    (account / "auth.json").write_text('{"tokens":{"refresh_token":"owner"}}')
    (home / ".agents" / "skills").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("CODEX_HOME", str(account))
    monkeypatch.setenv("MAEZ_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("MAEZ_CONFIG", str(tmp_path))
    monkeypatch.delenv("MAEZ_CODEX_HOME", raising=False)
    return account


def login(path):
    path.mkdir(parents=True, mode=0o700)
    (path / "auth.json").write_text('{"tokens":{"refresh_token":"initial"}}')


def health():
    response = TestClient(server.app).get("/health")
    assert response.status_code == 200
    return next(a for a in response.json()["adapters"] if a["adapter"] == "codex")


@pytest.mark.parametrize("case", [
    "owner", "owner-alias", "missing", "no-login", "linked-login", "hardlinked-login",
    "AGENTS.md", "AGENTS.override.md", "custom-skill", "malformed", "read-only",
])
def test_unsafe_or_missing_account_never_spawns(tmp_path, owner, monkeypatch, case):
    path = tmp_path / "dedicated"
    if case == "owner":
        path = owner
    elif case == "owner-alias":
        path.symlink_to(owner, target_is_directory=True)
    elif case != "missing":
        login(path)
        auth = path / "auth.json"
        if case in ("linked-login", "hardlinked-login", "no-login"):
            auth.unlink()
            if case == "linked-login":
                auth.symlink_to(owner / "auth.json")
            elif case == "hardlinked-login":
                auth.hardlink_to(owner / "auth.json")
        elif case == "custom-skill":
            (path / "skills/custom_skill").mkdir(parents=True)
        elif case == "malformed":
            auth.write_text("bad private contents")
        elif case == "read-only":
            path.chmod(0o500)
        else:
            (path / case).write_text("private instructions")
    monkeypatch.setenv("MAEZ_CODEX_HOME", str(path))
    fake = AsyncMock(return_value=Mock(returncode=0, communicate=AsyncMock(return_value=(
        b'{"type":"item.completed","item":{"type":"agent_message","text":"unexpected"}}', b"",
    ))))
    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake)
    with pytest.raises(CliError, match="^auth_error$"):
        asyncio.run(CodexCliAdapter().call(prompt="test", system_prompt=None, model="codex"))
    info = health()
    fake.assert_not_called()
    assert not info["auth_configured"]
    assert "private" not in str(info) and str(path) not in str(info)
    if case in ("missing", "no-login"):
        assert "CODEX_HOME=" in info["setup"] and "codex login" in info["setup"]
        assert "MAEZ_CODEX_HOME:?" in info["setup"]
        assert not (path / "auth.json").exists()


def test_health_tracks_only_dedicated_login_without_spawning(tmp_path, monkeypatch):
    spawn = Mock(side_effect=AssertionError)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    path = tmp_path / "data/memory/plastic/codex_home"
    assert health()["auth_status"] == "unconfigured"
    assert not path.exists()
    login(path)
    info = health()
    assert info["auth_configured"] and "initial" not in str(info)
    (path / "AGENTS.md").touch()
    assert health()["auth_status"] == "unsafe_home"
    spawn.assert_not_called()


@pytest.mark.parametrize("override", [False, True])
def test_dedicated_login_persists_across_empty_sessions(tmp_path, owner, monkeypatch, override):
    path = tmp_path / ("alternate" if override else "data/memory/plastic/codex_home")
    login(path)
    if override:
        monkeypatch.setenv("MAEZ_CODEX_HOME", str(path))
    (owner / "AGENTS.md").write_text("private instructions")
    (owner / "skills").mkdir()
    # Simulate the CLI's in-place rotation and installation data. Refuse
    # to write to anything other than the explicit fixture directory.
    probe = """
import json, os, sys
from pathlib import Path
home, config = Path.home(), Path(os.environ["CODEX_HOME"])
cwd, tmp = Path.cwd(), Path(os.environ["TMPDIR"])
login, install = config / "auth.json", config / "installation_id"
prior = json.loads(login.read_text())["tokens"]["refresh_token"]
print(json.dumps(dict(home=str(home), config=str(config), prior=prior,
    isolated=all(not list(d.iterdir()) for d in (home, cwd, tmp)),
    skills=(home / ".agents/skills").exists() or (config / "skills").exists(),
    instructions=(config / "AGENTS.md").exists(), installed=install.exists())))
if config == Path(sys.argv[1]):
    install.write_text("fixture")
    login.write_text(json.dumps({"tokens":{"refresh_token":"rotated"}}))
"""
    command = [sys.executable, "-I", "-S", "-B", "-c", probe, str(path)]
    for prior in ("initial", "rotated"):
        with tempfile.TemporaryDirectory(dir=tmp_path) as folder:
            root = Path(folder)
            info = json.loads(asyncio.run(run_once(root, "codex", command, "test", 5)))
            assert (path / "installation_id").is_file()
            assert info["isolated"] and not info["skills"] and not info["instructions"]
            assert Path(info["home"]).parent == root
            assert not list(root.rglob("auth.json"))
        assert not root.exists()
        assert info["config"] == str(path) and info["prior"] == prior
        assert info["installed"] == (prior == "rotated")
        assert (path / "installation_id").read_text() == "fixture"
        assert "rotated" in (path / "auth.json").read_text()
        assert "owner" in (owner / "auth.json").read_text()


def test_codex_can_run_again_after_bundled_skill_setup(tmp_path, monkeypatch):
    path = tmp_path / "dedicated"
    login(path)
    monkeypatch.setenv("MAEZ_CODEX_HOME", str(path))
    # Simulate a CLI version that leaves its bundled directory behind,
    # even if the option to disable installation has been passed.
    probe = """
import os
from pathlib import Path
system = Path(os.environ["CODEX_HOME"]) / "skills" / ".system"
system.mkdir(parents=True, exist_ok=True)
print('{"type":"item.completed","item":{"type":"agent_message","text":"advice"}}')
print('{"type":"turn.completed"}')
"""
    async def fake_cli(*args, **kwargs):
        return await asyncio.subprocess.create_subprocess_exec(
            sys.executable, "-I", "-S", "-B", "-c", probe, **kwargs,
        )

    spawn = AsyncMock(side_effect=fake_cli)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    adapter = CodexCliAdapter()

    def call():
        return asyncio.run(adapter.call(prompt="question", system_prompt=None, model="codex"))

    assert call().reply == "advice"
    assert (path / "skills/.system").is_dir()
    assert call().reply == "advice"
    assert health()["auth_status"] == "configured"

    (path / "skills/custom_skill").mkdir()
    assert health()["auth_status"] == "unsafe_home"
    with pytest.raises(CliError, match="^auth_error$"):
        call()
    assert spawn.await_count == 2


def test_empty_skills_directory_is_safe(tmp_path, monkeypatch):
    path = tmp_path / "dedicated"
    login(path)
    monkeypatch.setenv("MAEZ_CODEX_HOME", str(path))
    (path / "skills").mkdir()
    assert health()["auth_status"] == "configured"


@pytest.mark.parametrize("entry", ["skills", "skills/.system", "skills/custom_skill"])
@pytest.mark.parametrize("kind", ["file", "link", "dangling"])
def test_skill_links_and_non_directories_are_unsafe(tmp_path, monkeypatch, entry, kind):
    path = tmp_path / "dedicated"
    login(path)
    monkeypatch.setenv("MAEZ_CODEX_HOME", str(path))
    item = path / entry
    item.parent.mkdir(exist_ok=True)
    if kind == "file":
        item.touch()
    else:
        target = tmp_path / "target"
        if kind == "link":
            target.mkdir()
        item.symlink_to(target, target_is_directory=True)
    spawn = Mock(side_effect=AssertionError)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    assert health()["auth_status"] == "unsafe_home"
    with pytest.raises(CliError, match="^auth_error$"):
        asyncio.run(CodexCliAdapter().call(prompt="question", system_prompt=None, model="codex"))
    spawn.assert_not_called()
