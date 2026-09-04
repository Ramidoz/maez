# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""Benchmark harness unit tests — fixtures and mocks only, no GPU, no Maez.

The harness IMPLEMENTS the frozen protocol of fcff466. It does not
reinterpret it: warmups are discarded, failures stay visible, and every
sample carries the identity needed to attribute it later.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from tools.bakeoff.bench import (
    STATUS_COMPLETE,
    STATUS_FAILED,
    STATUS_PARTIAL,
    BenchTimeout,
    FakeClock,
    LaneSpec,
    bisect_context_ceiling,
    median,
    prompt_digest,
    quartiles,
    run_lane,
    serialize_lane,
)

ROOT = Path(__file__).resolve().parents[2]


class _Backend:
    """Deterministic stand-in for an engine. Records exactly what it was asked."""

    def __init__(self, *, per_call=None, fail_at=(), timeout_at=(), tokens=8):
        self.calls = []
        self.per_call = per_call or (lambda i: 0.10 + 0.01 * i)
        self.fail_at = set(fail_at)
        self.timeout_at = set(timeout_at)
        self.tokens = tokens

    def generate(self, *, prompt, max_tokens, seed, context_size, clock):
        i = len(self.calls)
        self.calls.append({"prompt": prompt, "max_tokens": max_tokens, "seed": seed,
                           "context_size": context_size})
        if i in self.timeout_at:
            raise BenchTimeout(f"call {i} timed out")
        if i in self.fail_at:
            raise RuntimeError(f"call {i} exploded")
        clock.advance(0.02)
        ttft = clock.now()
        clock.advance(self.per_call(i))
        return {"text": f"out-{i}", "prompt_tokens": 11, "completion_tokens": self.tokens,
                "ttft_s": ttft, "total_s": clock.now()}


def _spec(**kw):
    args = dict(lane="B1", engine="exllamav3", source_commit="5f3c537",
                env_sha256="44ac3d24" * 8, model_sha256="bee238bb" * 8,
                warmups=2, measured=4, seed=20260904, max_tokens=128,
                context_size=40960, ttft_is_end_to_end=False)
    args.update(kw)
    return LaneSpec(**args)


# ---------------- prompt hashing + seeds ----------------

def test_prompt_digest_is_content_addressed_and_stable():
    a = prompt_digest("explain a hash join")
    assert a == prompt_digest("explain a hash join")
    assert a != prompt_digest("explain a hash join ")
    assert len(a) == 64


def test_every_call_receives_the_frozen_seed():
    b = _Backend()
    run_lane(_spec(seed=20260904), b, ["p"], clock=FakeClock())
    assert {c["seed"] for c in b.calls} == {20260904}


def test_prompt_bytes_reach_the_backend_unmodified():
    b = _Backend()
    run_lane(_spec(), b, ["exact bytes\n"], clock=FakeClock())
    assert {c["prompt"] for c in b.calls} == {"exact bytes\n"}


# ---------------- warmup discard ----------------

def test_warmups_run_but_never_enter_the_statistics():
    b = _Backend()
    r = run_lane(_spec(warmups=3, measured=5), b, ["p"], clock=FakeClock())
    assert len(b.calls) == 8, "warmups must actually execute"
    assert sum(1 for s in r["samples"] if s["warmup"]) == 3
    assert r["measured_count"] == 5
    assert all(not s["warmup"] for s in r["samples"] if s["index"] >= 3)


def test_warmup_samples_are_retained_in_the_record_not_deleted():
    r = run_lane(_spec(warmups=2, measured=2), _Backend(), ["p"], clock=FakeClock())
    assert len(r["samples"]) == 4, "discarded from stats, kept in the record"


# ---------------- statistics ----------------

def test_median_is_the_middle_not_the_mean():
    assert median([1, 2, 3, 4, 100]) == 3
    assert median([1, 2, 3, 4]) == 2.5
    assert median([]) is None


def test_quartiles_report_spread():
    q1, q3 = quartiles([1, 2, 3, 4, 5, 6, 7, 8])
    assert q1 < q3


def test_statistics_ignore_warmups_and_failures():
    b = _Backend(per_call=lambda i: 1.0 if i < 2 else 0.5, fail_at=(3,))
    r = run_lane(_spec(warmups=2, measured=3), b, ["p"], clock=FakeClock())
    used = [s for s in r["samples"] if not s["warmup"] and s["ok"]]
    assert len(used) == 2
    assert r["measured_ok"] == 2


# ---------------- token accounting ----------------

def test_decode_rate_uses_completion_tokens_and_post_ttft_time():
    b = _Backend(per_call=lambda i: 0.5, tokens=50)
    r = run_lane(_spec(warmups=0, measured=1), b, ["p"], clock=FakeClock())
    s = r["samples"][0]
    assert s["completion_tokens"] == 50
    assert s["decode_tok_s"] == pytest.approx(100.0, rel=1e-6)


def test_token_counts_are_recorded_per_sample_never_aggregated_away():
    r = run_lane(_spec(warmups=0, measured=3), _Backend(), ["p"], clock=FakeClock())
    for s in r["samples"]:
        assert "prompt_tokens" in s and "completion_tokens" in s


# ---------------- failure and timeout handling ----------------

def test_a_failing_sample_is_recorded_not_dropped():
    b = _Backend(fail_at=(1,))
    r = run_lane(_spec(warmups=0, measured=3), b, ["p"], clock=FakeClock())
    assert len(r["samples"]) == 3
    bad = [s for s in r["samples"] if not s["ok"]]
    assert len(bad) == 1 and "exploded" in bad[0]["error"]


def test_a_lane_with_any_failure_is_partial_not_complete():
    r = run_lane(_spec(warmups=0, measured=3), _Backend(fail_at=(2,)), ["p"], clock=FakeClock())
    assert r["status"] == STATUS_PARTIAL


def test_a_lane_where_everything_fails_is_failed():
    r = run_lane(_spec(warmups=0, measured=2), _Backend(fail_at=(0, 1)), ["p"], clock=FakeClock())
    assert r["status"] == STATUS_FAILED
    assert r["decode_tok_s_median"] is None


def test_a_clean_lane_is_complete():
    r = run_lane(_spec(warmups=1, measured=2), _Backend(), ["p"], clock=FakeClock())
    assert r["status"] == STATUS_COMPLETE


def test_timeouts_are_distinguished_from_other_failures():
    r = run_lane(_spec(warmups=0, measured=2), _Backend(timeout_at=(0,)), ["p"], clock=FakeClock())
    s = r["samples"][0]
    assert s["ok"] is False and s["error_kind"] == "timeout"


# ---------------- attribution ----------------

def test_every_sample_carries_full_attribution():
    r = run_lane(_spec(), _Backend(), ["p"], clock=FakeClock())
    for s in r["samples"]:
        for k in ("lane", "engine", "source_commit", "env_sha256", "model_sha256",
                  "prompt_sha256", "seed", "max_tokens", "context_size",
                  "ttft_s", "total_s", "output_sha256"):
            assert k in s, k


def test_the_lane_record_names_its_own_identity_and_settings():
    r = run_lane(_spec(lane="C2", engine="exllamav3-fork"), _Backend(), ["p"], clock=FakeClock())
    assert r["lane"] == "C2" and r["engine"] == "exllamav3-fork"
    assert r["context_size"] == 40960 and r["seed"] == 20260904


def test_ttft_is_labelled_end_to_end_only_where_it_is():
    inproc = run_lane(_spec(ttft_is_end_to_end=False), _Backend(), ["p"], clock=FakeClock())
    http = run_lane(_spec(lane="A", ttft_is_end_to_end=True), _Backend(), ["p"], clock=FakeClock())
    assert inproc["ttft_is_end_to_end"] is False
    assert http["ttft_is_end_to_end"] is True


# ---------------- VRAM sampling ----------------

def test_vram_is_sampled_through_an_injected_reader():
    seen = []
    r = run_lane(_spec(warmups=0, measured=2), _Backend(), ["p"], clock=FakeClock(),
                 vram_reader=lambda: (seen.append(1), 1234)[1])
    assert r["vram_mib_peak"] == 1234 and len(seen) >= 2


def test_a_broken_vram_reader_does_not_kill_the_lane():
    def boom():
        raise OSError("nvidia-smi missing")
    r = run_lane(_spec(warmups=0, measured=1), _Backend(), ["p"], clock=FakeClock(),
                 vram_reader=boom)
    assert r["vram_mib_peak"] is None and r["status"] == STATUS_COMPLETE


# ---------------- context ceiling bisection ----------------

def test_bisection_finds_the_true_ceiling():
    assert bisect_context_ceiling(lambda c: c <= 131072, 40960, 262144, step=8192) == 131072


def test_bisection_reports_none_when_even_the_floor_fails():
    assert bisect_context_ceiling(lambda c: False, 40960, 262144, step=8192) is None


def test_bisection_never_exceeds_the_declared_maximum():
    assert bisect_context_ceiling(lambda c: True, 40960, 262144, step=8192) == 262144


def test_bisection_records_every_probe_it_made():
    probes = []
    bisect_context_ceiling(lambda c: (probes.append(c), c <= 100000)[1], 40960, 262144,
                           step=8192)
    assert len(probes) >= 3 and probes == sorted(set(probes), key=probes.index)


# ---------------- serialization ----------------

def test_results_serialize_as_one_json_line_per_lane(tmp_path):
    out = tmp_path / "results.jsonl"
    r = run_lane(_spec(), _Backend(), ["p"], clock=FakeClock())
    serialize_lane(r, out)
    serialize_lane(run_lane(_spec(lane="B2"), _Backend(), ["p"], clock=FakeClock()), out)
    lines = out.read_text().splitlines()
    assert len(lines) == 2
    assert {json.loads(l)["lane"] for l in lines} == {"B1", "B2"}


def test_serialized_records_round_trip_without_loss(tmp_path):
    out = tmp_path / "r.jsonl"
    r = run_lane(_spec(), _Backend(), ["p"], clock=FakeClock())
    serialize_lane(r, out)
    assert json.loads(out.read_text().splitlines()[0]) == r


def test_a_smoke_run_is_marked_excluded_from_the_experiment(tmp_path):
    out = tmp_path / "r.jsonl"
    r = run_lane(_spec(lane="A"), _Backend(), ["p"], clock=FakeClock(), excluded="harness_smoke")
    serialize_lane(r, out)
    row = json.loads(out.read_text().splitlines()[0])
    assert row["excluded_from_experiment"] == "harness_smoke"


def test_ordinary_runs_are_not_marked_excluded():
    assert run_lane(_spec(), _Backend(), ["p"], clock=FakeClock())["excluded_from_experiment"] is None


# ---------------- the harness touches nothing of Maez's ----------------

def test_the_harness_cannot_reach_maez_stores():
    src = (ROOT / "tools/bakeoff/bench.py").read_text()
    for banned in ("core.memory", "core.cognition", "daemon.", "chroma", "maez_daemon",
                   "occurrence_archive", "candidate_delivery", "memory/db"):
        assert banned not in src, f"harness must not reference {banned!r}"
