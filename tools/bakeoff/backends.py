# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""Backends for the bakeoff harness. One per stack, same interface.

    Lane A is served over HTTP because that is how it is served in
    production. The ExLlama lanes run in process because upstream ships no
    server, and inventing one would add a variable rather than remove one.

So TTFT is not comparable between them, and the harness marks which is
which rather than quietly averaging the two.

TTFT is captured by STREAMING. A non-streamed request can only report
total latency, and calling that "time to first token" would be a
measurement that names something it did not measure.
"""
from __future__ import annotations

import json
import urllib.request

from tools.bakeoff.bench import BenchTimeout


def parse_stream_chunk(line: str):
    """One SSE line -> delta text, or None. Returns ('done', None) at the sentinel."""
    line = line.strip()
    if not line or not line.startswith("data:"):
        return None
    payload = line[5:].strip()
    if payload == "[DONE]":
        return ("done", None)
    try:
        obj = json.loads(payload)
    except json.JSONDecodeError:
        return None
    choices = obj.get("choices") or []
    if not choices:
        return ("usage", obj.get("usage"))
    delta = (choices[0].get("delta") or {}).get("content")
    if delta is None:
        return ("usage", obj.get("usage"))
    return ("delta", delta)


class HttpChatBackend:
    """OpenAI-compatible chat endpoint, streamed. Lane A only."""

    def __init__(self, url, model, *, timeout_s=600, opener=None, thinking=False):
        self.url = url
        self.model = model
        self.timeout_s = timeout_s
        self.opener = opener or self._urlopen
        self.thinking = thinking

    def _urlopen(self, body, timeout):
        req = urllib.request.Request(
            self.url, data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json"},
        )
        return urllib.request.urlopen(req, timeout=timeout)

    def generate(self, *, prompt, max_tokens, seed, context_size, clock):
        body = {
            "model": self.model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0, "top_p": 1, "seed": seed,
            "max_tokens": max_tokens, "stream": True,
            "stream_options": {"include_usage": True},
            "chat_template_kwargs": {"enable_thinking": self.thinking},
        }
        start = clock.now()
        ttft = None
        text = []
        usage = {}
        try:
            resp = self.opener(body, self.timeout_s)
        except TimeoutError as exc:
            raise BenchTimeout(str(exc)) from exc
        with resp:
            for raw in resp:
                parsed = parse_stream_chunk(
                    raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw
                )
                if not parsed:
                    continue
                kind, value = parsed
                if kind == "delta":
                    if ttft is None and value:
                        ttft = clock.now() - start
                    text.append(value)
                elif kind == "usage" and value:
                    usage = value
                elif kind == "done":
                    break
        total = clock.now() - start
        out = "".join(text)
        return {
            "text": out,
            "prompt_tokens": usage.get("prompt_tokens"),
            # Fall back to nothing rather than to a guess: a token count the
            # server did not report is unknown, not len(text)//4.
            "completion_tokens": usage.get("completion_tokens"),
            "ttft_s": ttft,
            "total_s": total,
        }


class ExllamaBackend:
    """In-process ExLlamaV3. Constructed once per lane, reused across samples."""

    def __init__(self, model, cache, tokenizer, generator, *, timeout_s=600):
        self.model = model
        self.cache = cache
        self.tokenizer = tokenizer
        self.generator = generator
        self.timeout_s = timeout_s

    def generate(self, *, prompt, max_tokens, seed, context_size, clock):
        from exllamav3 import Job, Sampler

        ids = self.tokenizer.encode(prompt, add_bos=True)
        job = Job(input_ids=ids, max_new_tokens=max_tokens,
                  sampler=Sampler.Greedy() if hasattr(Sampler, "Greedy") else None,
                  seed=seed)
        start = clock.now()
        ttft = None
        pieces = []
        emitted = 0
        self.generator.enqueue(job)
        while self.generator.num_remaining_jobs():
            for result in self.generator.iterate():
                chunk = result.get("text", "")
                if chunk:
                    if ttft is None:
                        ttft = clock.now() - start
                    pieces.append(chunk)
                emitted += len(result.get("token_ids", []) or [])
                if clock.now() - start > self.timeout_s:
                    raise BenchTimeout(f"exceeded {self.timeout_s}s")
        total = clock.now() - start
        return {
            "text": "".join(pieces),
            "prompt_tokens": len(ids[0]) if hasattr(ids, "__getitem__") else None,
            "completion_tokens": emitted or None,
            "ttft_s": ttft,
            "total_s": total,
        }
