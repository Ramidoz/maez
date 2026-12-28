# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""One-shot ChatGPT subscription adapter. Never select a paid API key."""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from pathlib import Path

from core.subscription_proxy.adapters.base import Adapter, CallResult
from core.subscription_proxy.adapters.isolated_cli import CliError, classify_failure, codex_home_status, run_once


def _binary() -> str:
    return os.environ.get("MAEZ_CODEX_BIN", "/home/rohit/.local/bin/codex")


def _parse(stdout: bytes, output: Path, model: str) -> CallResult:
    # Prefer --output-last-message. Older CLI versions can emit only JSONL.
    # Neither a reasoning item nor a partial result followed by a failed turn
    # qualifies as a reply.
    usage = {}
    message = ""
    pending_error = None
    completed = False
    try:
        for line in stdout.splitlines():
            if not line.strip():
                continue
            event = json.loads(line)
            kind = event.get("type")
            if kind == "turn.failed":
                raise classify_failure(str(event))
            if kind == "error":
                # Codex also emits these while reconnecting within a turn.
                pending_error = classify_failure(str(event))
            if kind == "item.completed":
                item = event.get("item", {})
                if item.get("type") == "agent_message":
                    message = item.get("text")
            if kind == "turn.completed":
                completed = True
                usage = event.get("usage") or {}
        if output.is_file():
            message = output.read_text(encoding="utf-8")
    except (ValueError, AttributeError, OSError):
        raise CliError("content_failure") from None
    has_answer = isinstance(message, str) and bool(message.strip())
    if pending_error is not None and not (completed and has_answer):
        raise pending_error
    if not has_answer or not isinstance(usage, dict):
        raise CliError("content_failure")
    for count in (usage.get("input_tokens"), usage.get("output_tokens")):
        if count is not None and (type(count) is not int or not 0 <= count < 2**63):
            raise CliError("content_failure")
    return CallResult(
        reply=message.strip(), model_used=model,
        input_toks=usage.get("input_tokens"), output_toks=usage.get("output_tokens"),
    )


class CodexCliAdapter(Adapter):
    name = "codex"

    def handles_model(self, model: str) -> bool:
        # Keep existing GPT and o*- API routes stable even when no key is set.
        name = model.strip().lower()
        return name in {"codex", "o3", "o4"} or name.startswith(("codex:", "codex-"))

    def default_model(self) -> str:
        return os.environ.get("MAEZ_CODEX_DEFAULT_MODEL", "gpt-5.4")

    def resolve_model(self, requested: str) -> str:
        name = requested.strip().lower()
        model = self.default_model() if name in ("", "codex") else name.removeprefix("codex:")
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}", model):
            raise CliError("invalid_model")
        return model

    def health(self) -> dict:
        config, status = codex_home_status()
        return {
            "adapter": self.name, "bin": _binary(), "bin_available": bool(shutil.which(_binary())),
            "default_model": self.default_model(), "auth_mode": "ChatGPT subscription",
            "auth_configured": config is not None, "auth_status": status,
            "setup": None if config else (
                'Use a clean writable directory and run CODEX_HOME="${MAEZ_CODEX_HOME:?set dedicated path}" codex login once.'
            ),
        }

    async def call(self, *, prompt: str, system_prompt: str | None, model: str) -> CallResult:
        resolved = self.resolve_model(model)
        timeout = float(os.getenv("MAEZ_CODEX_TIMEOUT_S", "180"))
        with tempfile.TemporaryDirectory(prefix="maez-codex-") as directory:
            root = Path(directory)
            output = root / "last-message"
            argv = [
                _binary(), "exec", "--sandbox", "read-only", "--ephemeral",
                "--ignore-user-config", "--ignore-rules",
                "--skip-git-repo-check", "--color", "never", "--json",
                "-o", str(output), "-C", str(root / "work"), "-m", resolved,
                "-c", 'forced_login_method="chatgpt"',
                "-c", "skills.bundled.enabled=false",
                "-c", "features.shell_tool=false", "-c", "features.unified_exec=false",
                "-c", "features.view_image=false", "-c", "features.apps=false",
                "-c", "features.multi_agent=false", "-c", 'web_search="disabled"',
                "-c", "project_doc_max_bytes=0", "-",
            ]
            text = f"{system_prompt}\n\n{prompt}" if system_prompt else prompt
            stdout = await run_once(root, self.name, argv, text, timeout)
            return _parse(stdout, output, resolved)
