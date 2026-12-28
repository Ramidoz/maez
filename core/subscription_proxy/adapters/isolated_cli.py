# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""One-shot subscription CLIs with in-place subscription logins and empty working directories."""

from __future__ import annotations

import asyncio
import json
import os
import re
import signal
from contextlib import suppress
from pathlib import Path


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


async def run_once(
    root: Path, provider: str, argv: list[str], prompt: str, timeout: float,
) -> bytes:
    # ProtectHome=read-only guards the original login. A disposable copy
    # could lose a rotated refresh token when the working tree is removed.
    work, scratch = root / "work", root / "tmp"
    work.mkdir(mode=0o700)
    scratch.mkdir(mode=0o700)
    home = Path.home()
    if provider == "codex":
        key, subdir = "CODEX_HOME", ".codex"
    else:
        key, subdir = "CLAUDE_CONFIG_DIR", ".claude"
    config = Path(os.getenv(key) or home / subdir).absolute()
    if provider == "codex":
        try:
            login = json.loads((config / "auth.json").read_bytes())
        except FileNotFoundError:
            pass  # The CLI reports missing subscription authentication.
        except (ValueError, OSError):
            raise CliError("auth_error") from None
        else:
            if not isinstance(login, dict) or login.get("OPENAI_API_KEY"):
                raise CliError("auth_error")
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
