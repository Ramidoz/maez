"""Real physical silicon motor repertoire for Maez's plastic body-brain.

Zero mocks, zero time.sleep(): executes genuine CPU/RAM computational workloads
using GIL-releasing kernels (SHA-256, zlib, NumPy FFT/matmul) across distinct
execution strategies so hardware topology (P-cores vs E-cores, core count,
contention) produces real physical differences that Maez must feel and adapt to.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import hashlib
import math
import os
import time
import zlib

import numpy as np
import psutil

from core.plastic.senses import sense_body
from core.plastic.world_model import ActionChoice, LearnStep, PlasticBodyBrain

WORKLOADS = ("hash_scan", "compress", "fft", "matmul")
STRATEGIES = ("single_thread", "multi_thread_4", "multi_thread_12", "chunked_stream")

# Pre-generated deterministic buffers so data creation doesn't distort kernel timing
_RAW_BYTES = (bytes(range(256)) * 4096)  # 1 MiB structured+repeating
_RNG = np.random.default_rng(2026)
_NOISE_BYTES = _RNG.integers(0, 256, size=1024 * 1024, dtype=np.uint8).tobytes()
_MIXED_BLOCK = bytes(a ^ b for a, b in zip(_RAW_BYTES[:262144], _NOISE_BYTES[:262144], strict=True))


@dataclass(frozen=True)
class ExecutionResult:
    workload: str
    size_scale: float
    strategy: str
    duration_ms: float
    cpu_cost: float
    mem_delta_mb: float
    strain_delta: float
    ok: bool


@dataclass(frozen=True)
class AutonomousStep:
    workload: str
    size_scale: float
    strategy: str
    choice: ActionChoice
    execution: ExecutionResult
    learn_step: LearnStep


def encode_action(workload: str, size_scale: float, strategy: str) -> np.ndarray:
    """Encode (workload, size_scale, strategy) into an 8-float action vector."""
    w_idx = WORKLOADS.index(workload) if workload in WORKLOADS else 0
    s_idx = STRATEGIES.index(strategy) if strategy in STRATEGIES else 0
    # 3 workload bits/index + size + 4 strategy one-hot slots = 8 dims
    w_norm = float(w_idx) / max(1, len(WORKLOADS) - 1)
    size_clamped = float(min(1.5, max(0.02, size_scale)))
    parallel_hint = {
        "single_thread": 0.0,
        "chunked_stream": 0.15,
        "multi_thread_4": 0.5,
        "multi_thread_12": 1.0,
    }.get(strategy, 0.0)
    onehot = [1.0 if i == s_idx else 0.0 for i in range(4)]
    return np.array(
        [size_clamped, parallel_hint, w_norm, float(w_idx == 3), *onehot],
        dtype=np.float32,
    )


def _run_hash_chunk(n_iters: int) -> bytes:
    buf = _MIXED_BLOCK
    digest = b""
    for _ in range(max(1, n_iters)):
        digest = hashlib.sha256(buf).digest()
    return digest


def _run_compress_chunk(n_iters: int, level: int = 3) -> int:
    # Mix compressible + noisy data so zlib actually does real work
    chunk = _RAW_BYTES[:98304] + _MIXED_BLOCK[:32768]
    total = 0
    for _ in range(max(1, n_iters)):
        total += len(zlib.compress(chunk, level=level))
    return total


def _run_fft_chunk(n_iters: int, side: int = 128) -> float:
    arr = np.linspace(0.0, 1.0, side * side, dtype=np.float32).reshape(side, side)
    acc = 0.0
    for _ in range(max(1, n_iters)):
        acc += float(np.fft.rfft2(arr).real[0, 0])
    return acc


def _run_matmul_chunk(n_iters: int, side: int = 128) -> float:
    a = np.linspace(0.1, 1.0, side * side, dtype=np.float32).reshape(side, side)
    b = a.T
    acc = 0.0
    for _ in range(max(1, n_iters)):
        acc += float((a @ b)[0, 0])
    return acc


def execute_workload(
    *,
    workload: str,
    size_scale: float,
    strategy: str,
) -> ExecutionResult:
    """Execute a real, reversible silicon workload using the chosen physical strategy."""
    scale = float(min(1.5, max(0.05, size_scale)))
    # Total units of real CPU work scaled smoothly by size_scale
    # (small size_scale=0.1 stays fast ~3ms; size_scale=1.0 does substantial multi-core work ~40-120ms)
    total_units = {
        "hash_scan": max(4, int(round(640 * scale))),
        "compress": max(2, int(round(160 * scale))),
        "fft": max(4, int(round(240 * scale))),
        "matmul": max(4, int(round(200 * scale))),
    }.get(workload, max(4, int(round(240 * scale))))

    proc = psutil.Process()
    cpu_before = proc.cpu_times()
    rss_before = proc.memory_info().rss
    body_before = sense_body(include_gpu=False)
    t0 = time.perf_counter()

    ok = True
    try:
        if workload == "hash_scan":
            fn = _run_hash_chunk
        elif workload == "compress":
            fn = _run_compress_chunk
        elif workload == "fft":
            fn = _run_fft_chunk
        elif workload == "matmul":
            fn = _run_matmul_chunk
        else:
            fn = _run_hash_chunk

        if strategy == "single_thread":
            fn(total_units)
        elif strategy == "chunked_stream":
            # Break into cache-friendly micro-chunks with explicit pacing
            step = max(1, total_units // 8)
            rem = total_units
            while rem > 0:
                take = min(step, rem)
                fn(take)
                rem -= take
        elif strategy in ("multi_thread_4", "multi_thread_12"):
            avail = max(2, (os.process_cpu_count() if hasattr(os, "process_cpu_count") else os.cpu_count()) or 4)
            # Cap safely to smaller hosts while preserving exact 4/12 worker counts
            # on multi-core workstations (and still exposing thread contention when
            # affinity is pinned to 1 core during blind body-transplant probes).
            workers = (
                min(4, max(2, avail))
                if strategy == "multi_thread_4"
                else min(12, max(4, avail))
            )
            base, extra = divmod(total_units, workers)
            chunks = [base + (1 if i < extra else 0) for i in range(workers)]
            chunks = [c for c in chunks if c > 0]
            with ThreadPoolExecutor(max_workers=workers) as ex:
                list(ex.map(fn, chunks))
        else:
            fn(total_units)
    except Exception:
        ok = False

    duration_ms = max(0.05, (time.perf_counter() - t0) * 1000.0)
    cpu_after = proc.cpu_times()
    rss_after = proc.memory_info().rss
    body_after = sense_body(include_gpu=False)

    cpu_used_s = max(0.0, (cpu_after.user - cpu_before.user) + (cpu_after.system - cpu_before.system))
    # CPU occupancy ratio (cpu_time / wall_time) capped smoothly
    cpu_cost = float(min(4.0, cpu_used_s / max(duration_ms / 1000.0, 1e-4))) / 4.0
    mem_delta_mb = float((rss_after - rss_before) / (1024.0 * 1024.0))
    strain_delta = float(body_after.strain - body_before.strain)

    return ExecutionResult(
        workload=workload,
        size_scale=scale,
        strategy=strategy,
        duration_ms=duration_ms,
        cpu_cost=cpu_cost,
        mem_delta_mb=mem_delta_mb,
        strain_delta=strain_delta,
        ok=ok,
    )


def outcome_to_vector(res: ExecutionResult) -> np.ndarray:
    return np.array(
        [
            float(math.log1p(max(0.0, res.duration_ms))),
            float(res.cpu_cost),
            float(max(-2.0, min(2.0, res.mem_delta_mb / 16.0))),
            float(max(-1.0, min(1.0, res.strain_delta + (0.0 if res.ok else 1.0)))),
        ],
        dtype=np.float32,
    )


def run_autonomous_step(
    brain: PlasticBodyBrain,
    *,
    workload: str,
    size_scale: float,
    explore_weight: float = 0.45,
    blind_hardware: bool = False,
    include_gpu: bool = False,
    learn: bool = True,
    lr_scale: float = 1.0,
    curiosity_scale: float = 1.0,
) -> AutonomousStep:
    """Full non-linguistic sensorimotor cycle: sense -> choose -> execute -> feel surprise -> learn."""
    snap = sense_body(include_gpu=include_gpu)
    body_vec = snap.to_vector(blind_hardware=blind_hardware)
    candidates = [encode_action(workload, size_scale, s) for s in STRATEGIES]
    choice = brain.select_action(
        body_vec,
        candidates,
        explore_weight=explore_weight,
        curiosity_scale=curiosity_scale,
    )
    strategy = STRATEGIES[choice.index]

    exec_res = execute_workload(workload=workload, size_scale=size_scale, strategy=strategy)
    actual_vec = outcome_to_vector(exec_res)

    if learn:
        learn_step = brain.observe_and_learn(
            body_vec,
            candidates[choice.index],
            actual_vec,
            lr_scale=lr_scale,
        )
    else:
        pred = choice.predictions[choice.index]
        raw_mse = float(np.mean((actual_vec - pred.mean) ** 2))
        learn_step = LearnStep(
            prediction=pred,
            actual=actual_vec,
            raw_mse=raw_mse,
            surprise=math.sqrt(max(0.0, raw_mse)),
            online_loss=0.0,
            physiology=brain.physiology,
        )

    return AutonomousStep(
        workload=workload,
        size_scale=size_scale,
        strategy=strategy,
        choice=choice,
        execution=exec_res,
        learn_step=learn_step,
    )
