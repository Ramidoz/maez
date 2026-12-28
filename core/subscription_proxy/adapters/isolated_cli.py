# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""One-shot subscription CLIs with in-place subscription logins and empty working directories."""

from __future__ import annotations

import asyncio
import json
import os
import re
import signal
import stat
from contextlib import suppress
from pathlib import Path

from core.infra import paths


class CliError(RuntimeError):
    """Only pass a stable, content-free failure code to proxy telemetry."""


def classify_failure(details: str) -> CliError:
    # Separate snake_case words in named errors, leaving IDs like job_429 intact.
    words = re.sub(r"(?<=[a-z])_(?=[a-z])", " ", details.lower())
    for code, pattern in (
        ("quota_exhausted", r"\b(?:quota|usage limits?|out of credits)\b"),
        ("rate_limited", r"(?<![\w-])429(?![\w-])|\brate[ -]limit(?:ed|s|ing)?\b"),
        ("auth_error", r"(?<![\w-])(?:401|403)(?![\w-])|"
                       r"\b(?:auth(?:entication|orization)?|unauthorized|not logged|login|sign in)\b"),
        ("timeout", r"\b(?:timed out|timeout)\b"),
    ):
        if re.search(pattern, words):
            return CliError(code)
    return CliError("adapter_error")


def _safe_skills_directory(path: Path) -> bool:
    """Codex may leave skills/.system behind. Never follow either link."""
    try:
        fd = os.open(path, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY)
        try:
            with os.scandir(fd) as entries:
                return all(entry.name == ".system" and entry.is_dir(follow_symlinks=False)
                           for entry in entries)
        finally:
            os.close(fd)
    except OSError:
        return False


def codex_home_status() -> tuple[Path | None, str]:
    """Local preflight only. Never inherit CODEX_HOME or provision a login."""
    try:
        configured = os.environ.get("MAEZ_CODEX_HOME")
        root = Path(configured) if configured else paths.memory_dir() / "plastic" / "codex_home"
        config = root.resolve(strict=True)
        owner = (Path.home() / ".codex").resolve()
        if config.is_relative_to(owner) or not config.is_dir():
            return None, "unsafe_home"
        # Check names, including dangling links. These entries can supply
        # unscreened instructions even with --ignore-user-config.
        entries = set(os.listdir(config))
        if {"AGENTS.md", "AGENTS.override.md"} & entries:
            return None, "unsafe_home"
        if "skills" in entries and not _safe_skills_directory(config / "skills"):
            return None, "unsafe_home"
        auth = config / "auth.json"
        info = auth.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            return None, "unsafe_home"
        if not os.access(config, os.W_OK | os.X_OK) or not os.access(auth, os.R_OK | os.W_OK):
            return None, "unwritable"
        login = json.loads(auth.read_bytes())
        if not isinstance(login, dict) or login.get("OPENAI_API_KEY"):
            return None, "invalid_login"
    except FileNotFoundError:
        return None, "unconfigured"
    except (OSError, ValueError, RuntimeError):
        return None, "invalid_login"
    return config, "configured"


async def run_once(
    root: Path, provider: str, argv: list[str], prompt: str, timeout: float,
) -> bytes:
    # Login state must survive token rotation. Only the workspace, scratch
    # directory and Codex's otherwise empty HOME are disposable.
    work, scratch = root / "work", root / "tmp"
    work.mkdir(mode=0o700)
    scratch.mkdir(mode=0o700)
    if provider == "codex":
        key = "CODEX_HOME"
        config, _ = codex_home_status()
        if config is None:
            raise CliError("auth_error")
        home = root / "home"
        home.mkdir(mode=0o700)
    else:
        key = "CLAUDE_CONFIG_DIR"
        home = Path.home()
        config = Path(os.getenv(key) or home / ".claude").absolute()
    env = {
        "PATH": os.environ.get("PATH", os.defpath),
        "HOME": str(home),
        "TMPDIR": str(scratch),
        key: str(config),
    }
    try:
        proc = await asyncio.create_subprocess_exec(
            *argv, cwd=work, env=env, start_new_session=True,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except OSError:
        raise CliError("adapter_error") from None
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(prompt.encode()), timeout)
    except (asyncio.TimeoutError, asyncio.CancelledError) as error:
        # Descendants can keep the CLI pipes open even after its leader exits.
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            with suppress(ProcessLookupError):
                proc.kill()
        await proc.wait()
        if isinstance(error, asyncio.CancelledError):
            raise
        raise CliError("timeout") from None
    if proc.returncode:
        raise classify_failure((stderr + stdout).decode(errors="replace"))
    return stdout
