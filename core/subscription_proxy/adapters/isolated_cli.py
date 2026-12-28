# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""One-shot subscription CLIs with a private home and empty working directory."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path


class CliError(RuntimeError):
    """Only pass a stable, content-free failure code to proxy telemetry."""


def classify_failure(details: str) -> CliError:
    lower = details.lower()
    for code, markers in (
        ("quota_exhausted", ("quota", "usage limit", "out of credits", "usage_limit")),
        ("rate_limited", ("429", "rate limit", "rate_limit")),
        ("auth_error", ("401", "403", "auth", "not logged", "login", "sign in")),
        ("timeout", ("timed out", "timeout")),
    ):
        if any(marker in lower for marker in markers):
            return CliError(code)
    return CliError("adapter_error")


async def run_once(
    root: Path, provider: str, argv: list[str], prompt: str, timeout: float,
) -> bytes:
    # The caller owns a private TemporaryDirectory enclosing both directories.
    # Do not inherit the repository, API keys, user instruction/config files,
    # plugins, or runtime databases. Stage only the CLI's file-backed login.
    work = root / "work"
    home = root / "home"
    work.mkdir()
    home.mkdir()
    if provider == "codex":
        key, subdir, login = "CODEX_HOME", ".codex", "auth.json"
    else:
        key, subdir, login = "CLAUDE_CONFIG_DIR", ".claude", ".credentials.json"
    source = Path(os.getenv(key) or Path.home() / subdir) / login
    config = home / subdir
    config.mkdir()
    if source.is_file():
        try:
            contents = source.read_bytes()
            login_data = json.loads(contents)
        except (ValueError, OSError):
            raise CliError("auth_error") from None
        if not isinstance(login_data, dict) or login_data.get("OPENAI_API_KEY"):
            raise CliError("auth_error")
        dest = config / login
        dest.touch(mode=0o600)
        dest.write_bytes(contents)
    env = {
        "PATH": os.environ.get("PATH", os.defpath),
        "HOME": str(home),
        "TMPDIR": str(root),
        key: str(config),
    }
    try:
        proc = await asyncio.create_subprocess_exec(
            *argv, cwd=work, env=env,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except OSError:
        raise CliError("adapter_error") from None
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(prompt.encode()), timeout)
    except (asyncio.TimeoutError, asyncio.CancelledError) as error:
        proc.kill()
        await proc.wait()
        if isinstance(error, asyncio.CancelledError):
            raise
        raise CliError("timeout") from None
    if proc.returncode:
        raise classify_failure((stderr + stdout).decode(errors="replace"))
    return stdout
