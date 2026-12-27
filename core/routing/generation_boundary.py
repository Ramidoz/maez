"""Measured llama.cpp admission and explicit refusal of partial generations."""

from __future__ import annotations

from http.client import HTTPConnection, HTTPException
import json
import time
from urllib.parse import urlsplit

from core.routing import llm_client, prompt_budget

_window: tuple[str, float, int] | None = None


def length_feedback(response, *, workshop: bool = True) -> str:
    if getattr(response, "finish_reason", None) != "length":
        return ""
    size = len(getattr(getattr(response, "message", None), "content", "") or "")
    counts = [f"{size} visible characters"]
    for name in ("completion_tokens", "prompt_tokens"):
        count = getattr(response, name, None)
        if type(count) is int and count >= 0:
            counts.append(f"{name}={count}")
    thinking = getattr(getattr(response, "message", None), "thinking", None)
    if not size and isinstance(thinking, str) and thinking:
        counts.append(f"{len(thinking)} hidden reasoning characters")
        return (
            f"Context or backend length limit reached (finish_reason=length, {', '.join(counts)}). "
            "Hidden reasoning consumed the generation before any visible output. "
            "No action ran. Retry with shorter reasoning."
        )
    return (
        f"Context or backend length limit reached (finish_reason=length, {', '.join(counts)}). "
        "No action from this generation ran. Retry with a smaller complete call. "
        + (
            "Split large workshop_write contents into chunks using mode=append for subsequent pieces."
            if workshop
            else ""
        )
    )


def _local_json(path: str, data: dict | None = None) -> dict:
    # Never redirect private prompts or send them to an auxiliary tokenizer.
    base = urlsplit(llm_client._llamacpp_props_url())
    if base.scheme != "http" or base.hostname not in ("localhost", "127.0.0.1", "::1"):
        raise ValueError("No local llama.cpp tokenizer")
    conn = HTTPConnection(base.hostname, base.port, timeout=2.0)
    try:
        conn.request(
            "GET" if data is None else "POST",
            base.path.removesuffix("/props") + path,
            body=None if data is None else json.dumps(data).encode(),
            headers={"Content-Type": "application/json"},
        )
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError(f"{path} failed ({response.status})")
        result = json.loads(response.read())
        if not isinstance(result, dict):
            raise ValueError(f"invalid {path} response")
        return result
    finally:
        conn.close()


def cached_context_window() -> int | None:
    """Owner planning may read the last fresh measurement without a new RPC."""
    if llm_client.active_backend() != llm_client.BACKEND_LLAMACPP:
        return None
    url = llm_client._llamacpp_props_url()
    cached = _window
    if cached and cached[0] == url and time.monotonic() - cached[1] < prompt_budget._PROPS_TTL_S:
        return cached[2]
    return None


def context_window() -> int | None:
    """Only use measured capacity. Never substitute a configured or guessed window."""
    global _window
    cached = cached_context_window()
    if cached or llm_client.active_backend() != llm_client.BACKEND_LLAMACPP:
        return cached
    url = llm_client._llamacpp_props_url()
    try:
        props = _local_json("/props")
    except (OSError, HTTPException, ValueError):
        return None
    settings = props.get("default_generation_settings")
    capacity = (settings.get("n_ctx") if isinstance(settings, dict) else None) or props.get("n_ctx")
    if type(capacity) is int and capacity > 0:
        _window = (url, time.monotonic(), capacity)
        return capacity
    return None


def thinking_prefilled(payload: dict, *, roles_only: bool = False) -> bool | None:
    """Only a rendered assistant prefix proves the opening delimiter was supplied."""
    fields = {k: payload[k] for k in ("messages", "model", "chat_template_kwargs") if k in payload}
    if roles_only:
        # No second transmission of a leased history or its contents.
        fields["messages"] = [{"role": m["role"], "content": "."} for m in fields["messages"]]
    try:
        rendered = _local_json("/apply-template", fields).get("prompt")
    except (OSError, HTTPException, ValueError):
        return None
    if not isinstance(rendered, str) or not rendered.strip():
        return None
    return rendered.rstrip().endswith("<|im_start|>assistant\n<think>")


def prompt_size(messages: list[dict[str, str]], *, think: bool = True) -> int:
    """Count the rendered request, including the actual thinking template."""
    payload = {
        "messages": llm_client._sanitize_messages_for_llamacpp(messages),
        "model": llm_client.LLAMACPP_MODEL,
        "chat_template_kwargs": llm_client._chat_template_kwargs(think=think, options=None),
    }
    rendered = _local_json("/apply-template", payload).get("prompt")
    if not isinstance(rendered, str):
        raise ValueError("missing rendered prompt")
    tokens = _local_json(
        "/tokenize", {"content": rendered, "add_special": True, "parse_special": True}
    ).get("tokens")
    if not isinstance(tokens, list) or not tokens:
        raise ValueError("missing token count")
    return len(tokens)
