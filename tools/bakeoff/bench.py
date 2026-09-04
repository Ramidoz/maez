# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""Inference bakeoff harness — implements the protocol frozen at fcff466.

    The harness implements the protocol. It does not reinterpret it.

Three properties it exists to guarantee, because each has burned this
project before:

    Warmups run and are then discarded from the statistics, but they stay
    in the record. A discarded sample that vanishes is indistinguishable
    from one that never happened.

    A failing sample is recorded, never dropped. A lane with any failure
    is PARTIAL and says so; a lane where nothing succeeded is FAILED and
    reports no median at all. Silently shrinking n is how a bad lane
    starts to look like a good one.

    Every sample carries its own attribution — lane, engine, source
    commit, environment hash, model hash, prompt hash, settings and raw
    timings — so no number ever has to be traced back by memory.

TTFT is measured everywhere but is only comparable where the transport is
the same. `ttft_is_end_to_end` marks the lane served over HTTP, and that
flag is the licence to quote it as a production figure rather than an
engine one.

Nothing here reaches any live store; results are written where the caller
says and nowhere else.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import time
from dataclasses import dataclass, asdict
from pathlib import Path

STATUS_COMPLETE = "complete"
STATUS_PARTIAL = "partial"
STATUS_FAILED = "failed"

ERROR_TIMEOUT = "timeout"
ERROR_OTHER = "error"


class BenchTimeout(Exception):
    """A generation exceeded its deadline. Distinct from an engine fault."""


class RealClock:
    def now(self) -> float:
        return time.perf_counter()

    def advance(self, seconds: float) -> None:      # real time advances itself
        pass


class FakeClock:
    """Deterministic clock so timing logic is testable without sleeping."""

    def __init__(self, start: float = 0.0):
        self._t = start

    def now(self) -> float:
        return self._t

    def advance(self, seconds: float) -> None:
        self._t += seconds


@dataclass(frozen=True)
class LaneSpec:
    lane: str
    engine: str
    source_commit: str
    env_sha256: str
    model_sha256: str
    warmups: int
    measured: int
    seed: int
    max_tokens: int
    context_size: int
    ttft_is_end_to_end: bool


def prompt_digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def median(values):
    vals = sorted(v for v in values if v is not None)
    if not vals:
        return None
    mid = len(vals) // 2
    if len(vals) % 2:
        return vals[mid]
    return (vals[mid - 1] + vals[mid]) / 2


def quartiles(values):
    vals = sorted(v for v in values if v is not None)
    if not vals:
        return (None, None)
    mid = len(vals) // 2
    lower = vals[:mid]
    upper = vals[mid + 1:] if len(vals) % 2 else vals[mid:]
    return (median(lower), median(upper))


def read_vram_mib() -> int:
    """Peak-sampling reader. Injected in tests; never assumed to work."""
    out = subprocess.run(
        ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
        capture_output=True, text=True, timeout=30,
    ).stdout.strip().splitlines()[0]
    return int(out)


def _sample(spec: LaneSpec, *, index, warmup, prompt, result=None, error=None,
            error_kind=None) -> dict:
    ttft = result.get("ttft_s") if result else None
    total = result.get("total_s") if result else None
    completion = result.get("completion_tokens") if result else None
    decode = None
    if result and completion and ttft is not None and total is not None and total > ttft:
        decode = completion / (total - ttft)
    return {
        "index": index,
        "warmup": bool(warmup),
        "lane": spec.lane,
        "engine": spec.engine,
        "source_commit": spec.source_commit,
        "env_sha256": spec.env_sha256,
        "model_sha256": spec.model_sha256,
        "prompt_sha256": prompt_digest(prompt),
        "seed": spec.seed,
        "max_tokens": spec.max_tokens,
        "context_size": spec.context_size,
        "prompt_tokens": result.get("prompt_tokens") if result else None,
        "completion_tokens": completion,
        "ttft_s": ttft,
        "total_s": total,
        "decode_tok_s": decode,
        "output_sha256": prompt_digest(result["text"]) if result else None,
        "ok": error is None,
        "error": error or "",
        "error_kind": error_kind,
    }


def run_lane(spec: LaneSpec, backend, prompts, *, clock=None, vram_reader=None,
             excluded=None) -> dict:
    """Run one lane end to end and return a fully attributed record."""
    clock = clock or RealClock()
    prompts = list(prompts) or [""]
    samples = []
    vram_peak = None

    total_calls = spec.warmups + spec.measured
    for i in range(total_calls):
        prompt = prompts[i % len(prompts)]
        warmup = i < spec.warmups
        try:
            res = backend.generate(prompt=prompt, max_tokens=spec.max_tokens,
                                   seed=spec.seed, context_size=spec.context_size,
                                   clock=clock)
            samples.append(_sample(spec, index=i, warmup=warmup, prompt=prompt, result=res))
        except BenchTimeout as exc:
            samples.append(_sample(spec, index=i, warmup=warmup, prompt=prompt,
                                   error=str(exc), error_kind=ERROR_TIMEOUT))
        except Exception as exc:                     # an engine fault is data, not a crash
            samples.append(_sample(spec, index=i, warmup=warmup, prompt=prompt,
                                   error=f"{type(exc).__name__}: {exc}",
                                   error_kind=ERROR_OTHER))
        if vram_reader is not None:
            try:
                got = vram_reader()
                vram_peak = got if vram_peak is None else max(vram_peak, got)
            except Exception:
                pass                                  # a broken probe never fails a lane

    measured = [s for s in samples if not s["warmup"]]
    ok = [s for s in measured if s["ok"]]
    if not ok and measured:
        status = STATUS_FAILED
    elif any(not s["ok"] for s in samples):
        status = STATUS_PARTIAL
    else:
        status = STATUS_COMPLETE

    dec = [s["decode_tok_s"] for s in ok]
    ttft = [s["ttft_s"] for s in ok]
    q1, q3 = quartiles(dec)
    outputs = {s["output_sha256"] for s in ok}
    return {
        "lane": spec.lane,
        "engine": spec.engine,
        "source_commit": spec.source_commit,
        "env_sha256": spec.env_sha256,
        "model_sha256": spec.model_sha256,
        "seed": spec.seed,
        "max_tokens": spec.max_tokens,
        "context_size": spec.context_size,
        "warmups": spec.warmups,
        "measured_count": len(measured),
        "measured_ok": len(ok),
        "failures": len(measured) - len(ok),
        "timeouts": sum(1 for s in samples if s["error_kind"] == ERROR_TIMEOUT),
        "status": status,
        "decode_tok_s_median": median(dec),
        "decode_tok_s_q1": q1,
        "decode_tok_s_q3": q3,
        "ttft_s_median": median(ttft),
        "ttft_is_end_to_end": bool(spec.ttft_is_end_to_end),
        "vram_mib_peak": vram_peak,
        "deterministic": (len(outputs) == 1) if ok else None,
        "distinct_outputs": len(outputs),
        "excluded_from_experiment": excluded,
        "prompt_sha256s": sorted({prompt_digest(p) for p in prompts}),
        "samples": samples,
    }


def bisect_context_ceiling(probe, lo: int, hi: int, *, step: int):
    """Largest step-aligned context that PROBES GOOD. Bisected, never guessed.

    Returns None when even the floor fails — an honest "no headroom",
    which is different from a small ceiling.
    """
    if not probe(lo):
        return None
    if probe(hi):
        return hi
    lo_k, hi_k = lo // step, hi // step
    while hi_k - lo_k > 1:
        mid = (lo_k + hi_k) // 2
        if probe(mid * step):
            lo_k = mid
        else:
            hi_k = mid
    return lo_k * step


def serialize_lane(record: dict, path) -> None:
    """One JSON line per lane, appended. Never overwrites a prior run."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
