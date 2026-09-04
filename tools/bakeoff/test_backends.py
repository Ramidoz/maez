# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""Backend tests — fixtures only. No server, no GPU, no Maez."""
from __future__ import annotations

import json

import pytest

from tools.bakeoff.bench import BenchTimeout, FakeClock
from tools.bakeoff.backends import HttpChatBackend, parse_stream_chunk


def _sse(deltas, usage):
    lines = []
    for d in deltas:
        lines.append("data: " + json.dumps(
            {"choices": [{"delta": {"content": d}}]}) + "\n")
    lines.append("data: " + json.dumps({"choices": [], "usage": usage}) + "\n")
    lines.append("data: [DONE]\n")
    return [l.encode() for l in lines]


class _Resp:
    def __init__(self, lines, clock, per_line=0.05):
        self._lines, self._clock, self._per = lines, clock, per_line

    def __iter__(self):
        for l in self._lines:
            self._clock.advance(self._per)
            yield l

    def __enter__(self): return self
    def __exit__(self, *a): return False


def test_parse_stream_chunk_handles_delta_usage_done_and_noise():
    assert parse_stream_chunk('data: {"choices":[{"delta":{"content":"hi"}}]}') == ("delta", "hi")
    assert parse_stream_chunk("data: [DONE]") == ("done", None)
    assert parse_stream_chunk("") is None
    assert parse_stream_chunk(": keepalive") is None
    assert parse_stream_chunk("data: not json") is None


def test_ttft_is_the_first_delta_not_the_total():
    clock = FakeClock()
    b = HttpChatBackend("http://x/v1/chat/completions", "m",
                        opener=lambda body, t: _Resp(_sse(["a", "b", "c"],
                                                          {"prompt_tokens": 5,
                                                           "completion_tokens": 3}), clock))
    r = b.generate(prompt="p", max_tokens=8, seed=1, context_size=4096, clock=clock)
    assert r["text"] == "abc"
    assert r["ttft_s"] == pytest.approx(0.05)
    assert r["total_s"] == pytest.approx(0.25)
    assert r["ttft_s"] < r["total_s"]


def test_token_counts_come_from_the_server_never_estimated():
    clock = FakeClock()
    b = HttpChatBackend("http://x", "m",
                        opener=lambda body, t: _Resp(_sse(["hello world"], {}), clock))
    r = b.generate(prompt="p", max_tokens=8, seed=1, context_size=4096, clock=clock)
    assert r["completion_tokens"] is None, "an unreported count is unknown, not guessed"


def test_the_request_carries_the_frozen_sampling_settings():
    seen = {}
    def opener(body, t):
        seen.update(body)
        return _Resp(_sse(["x"], {"completion_tokens": 1}), FakeClock())
    HttpChatBackend("http://x", "qwen38-27b", opener=opener).generate(
        prompt="p", max_tokens=99, seed=20260904, context_size=4096, clock=FakeClock())
    assert seen["temperature"] == 0 and seen["top_p"] == 1
    assert seen["seed"] == 20260904 and seen["max_tokens"] == 99
    assert seen["stream"] is True
    assert seen["chat_template_kwargs"] == {"enable_thinking": False}


def test_a_transport_timeout_becomes_a_bench_timeout():
    def opener(body, t):
        raise TimeoutError("read timed out")
    with pytest.raises(BenchTimeout):
        HttpChatBackend("http://x", "m", opener=opener).generate(
            prompt="p", max_tokens=8, seed=1, context_size=4096, clock=FakeClock())
