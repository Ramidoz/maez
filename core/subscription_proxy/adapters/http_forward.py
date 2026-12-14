# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""HTTP-forward adapter base — for backends that already speak
OpenAI-compatible /v1/chat/completions.

Use cases:
  - OpenRouter: one API key, 100+ models (GPT, Claude, Gemini, Grok,
    Llama, etc.). Pay-as-you-go. Cheapest/simplest way to reach
    ChatGPT-class and Grok-class models.
  - Ollama Cloud: Ollama's hosted inference tier.
  - Direct OpenAI / xAI / Mistral APIs when you hold keys for those.

Why separate from subscription-CLI adapters:
  - No subprocess, no auth-via-OAuth flow — just HTTP with a bearer
    token from env.
  - Authentication state = "is the env var set?". No interactive
    flow, no token refresh — the API key is long-lived.
  - Budget naturally expressed as USD-spent, not call-count. This
    base records both so the proxy's budget guard can use whichever
    is meaningful to the user.

Concrete adapters (OpenRouterAdapter, etc.) subclass this and override
the bare minimum: BASE_URL, API_KEY_ENV, supported-model matchers,
and optionally a model alias map.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import urllib.error
import logging
import os
import urllib.request
from typing import Optional

from core.subscription_proxy.adapters.base import Adapter, CallResult

logger = logging.getLogger("maez.subscription_proxy.http")


EXACT_RESPONSE_BYTES = 65536
EXACT_HTTP_ADAPTERS = frozenset({"openai", "xai", "openrouter", "ollama_cloud"})


class _NoExactRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class HttpForwardAdapter(Adapter):
    """Subclass me. At minimum override name, BASE_URL, API_KEY_ENV,
    and handles_model(). Optionally override model alias handling."""

    BASE_URL: str = ""          # e.g. "https://openrouter.ai/api/v1"
    API_KEY_ENV: str = ""       # env var holding the API key
    TIMEOUT_S: float = 120.0

    def _api_key(self) -> Optional[str]:
        key = os.environ.get(self.API_KEY_ENV, "").strip()
        return key or None

    def health(self) -> dict:
        return {
            "adapter": self.name,
            "base_url": self.BASE_URL,
            "configured": bool(self._api_key()),
            "api_key_env": self.API_KEY_ENV,
            "auth_mode": f"Bearer token from ${self.API_KEY_ENV}",
        }

    def handles_model(self, model: str) -> bool:
        # Subclasses override with their own model-prefix rules.
        # Default: match nothing — forces explicit claim per adapter.
        return False

    def resolve_model(self, requested: str) -> str:
        # Subclasses can override to map aliases. Default: pass through.
        return requested or self.default_model()

    @staticmethod
    def exact_body(prompt: str, model: str) -> bytes:
        if not prompt or not model:
            raise ValueError("exact provider prompt and model required")
        return json.dumps({"model": model, "messages": [{"role": "user", "content": prompt}],
                           "stream": False}, ensure_ascii=True, separators=(",", ":")).encode("ascii")

    def exact_destination(self, model: str) -> str:
        if not model or self.resolve_model(model) != model:
            raise ValueError("frontier model changed at adapter")
        return self.BASE_URL.rstrip("/") + "/chat/completions"

    async def call_exact(self, *, prompt: str, model: str, destination: str,
                         approved_body_sha256: str, timeout_s: int) -> CallResult:
        body = self.exact_body(prompt, model)
        if (self.exact_destination(model) != destination
                or hashlib.sha256(body).hexdigest() != approved_body_sha256):
            raise ValueError("frontier adapter request changed")
        key = self._api_key()
        if not key:
            raise RuntimeError("frontier HTTP adapter unavailable")
        request = urllib.request.Request(destination, data=body, method="POST", headers={
            "Content-Type": "application/json", "Authorization": f"Bearer {key}",
        })

        def send_once():
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoExactRedirect())
            try:
                with opener.open(request, timeout=timeout_s) as response:
                    raw = response.read(EXACT_RESPONSE_BYTES + 1)
            except urllib.error.HTTPError as error:
                with error:
                    raise RuntimeError("frontier HTTP status refused") from None
            if len(raw) > EXACT_RESPONSE_BYTES:
                raise ValueError("frontier response exceeded byte limit")
            return json.loads(raw)

        data = await asyncio.to_thread(send_once)
        choice = data["choices"][0]
        reply = choice["message"]["content"]
        if type(reply) is not str:
            raise ValueError("frontier response is not text")
        usage = data.get("usage")
        usage = usage if type(usage) is dict else {}

        def reported(value):
            return value if type(value) is str and len(value) <= 128 and value.isascii() and value.isprintable() else None

        def count(key):
            value = usage.get(key)
            return value if type(value) is int and 0 <= value <= 10_000_000 else None

        return CallResult(reply=reply.strip(), meta={
            "forwarded_body_sha256": approved_body_sha256,
            "provider_reported_model": reported(data.get("model")),
            "provider_reported_finish": reported(choice.get("finish_reason")),
        }, input_toks=count("prompt_tokens"), output_toks=count("completion_tokens"), model_used=model)

    async def call(self, *, prompt: str, system_prompt: Optional[str],
                    model: str) -> CallResult:
        api_key = self._api_key()
        if not api_key:
            raise RuntimeError(
                f"{self.name} adapter not configured — set "
                f"${self.API_KEY_ENV}"
            )

        resolved = self.resolve_model(model)
        messages: list[dict] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})

        payload = {
            "model": resolved,
            "messages": messages,
            "stream": False,
        }
        body = json.dumps(payload).encode("utf-8")

        def _do_request() -> dict:
            req = urllib.request.Request(
                f"{self.BASE_URL.rstrip('/')}/chat/completions",
                data=body,
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {api_key}",
                    "User-Agent": "maez-subscription-proxy/0.1",
                },
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=self.TIMEOUT_S) as resp:
                    raw = resp.read().decode("utf-8", errors="replace")
            except urllib.error.HTTPError as e:
                err_body = e.read().decode("utf-8", errors="replace")[:500]
                raise RuntimeError(f"{self.name} HTTP {e.code}: {err_body}")
            except urllib.error.URLError as e:
                raise RuntimeError(f"{self.name} URL error: {e.reason}")
            try:
                return json.loads(raw)
            except json.JSONDecodeError as e:
                raise RuntimeError(
                    f"{self.name} produced unparseable JSON: {e}; "
                    f"head={raw[:200]!r}"
                )

        # urllib is sync — offload to a thread so we don't block the
        # FastAPI event loop on a slow backend.
        data = await asyncio.to_thread(_do_request)

        # OpenAI-compat response shape
        try:
            reply = (data["choices"][0]["message"]["content"] or "").strip()
        except (KeyError, IndexError, TypeError):
            raise RuntimeError(
                f"{self.name} returned unexpected shape: {data!r}"[:400]
            )

        usage = data.get("usage") or {}
        return CallResult(
            reply=reply,
            meta={"raw_usage": usage, "id": data.get("id")},
            input_toks=usage.get("prompt_tokens"),
            output_toks=usage.get("completion_tokens"),
            model_used=resolved,
        )
