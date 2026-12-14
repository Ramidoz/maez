"""Live Silicon Body-Transplant Experiment (3-seed, truly blind, leak-free).

Sets OPENBLAS/OMP/MKL_NUM_THREADS=1 BEFORE importing NumPy/PyTorch so every
single thread respects exact Linux CPU affinity (zero BLAS threadpool leakage).

Runs 100% WITHOUT Qwen / LLM / English diary text on real Intel i9-14900KF CPU
cores (CPU-affinity transplant, NOT a literal GPU swap — stated transparently!).

Compares Maez's Plastic Body-Brain against:
- Frozen Untrained Network
- Shuffled-Feedback Control (equal training AND equal consolidation!)
- Strong Statistical Baseline: Per-(workload, strategy) Running Mean
- Frozen Pre-Transplant Clones (same weights frozen right before body transplant)
"""

from __future__ import annotations

import os

# Pin BLAS/OpenMP threads BEFORE importing numpy/torch so 1-core affinity is airtight!
os.environ["OPENBLAS_NUM_THREADS"] = "1"
os.environ["OMP_NUM_THREADS"] = "1"
os.environ["MKL_NUM_THREADS"] = "1"

import json  # noqa: E402
import math  # noqa: E402
from pathlib import Path  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
import tempfile  # noqa: E402
import time  # noqa: E402

import numpy as np  # noqa: E402
import torch  # noqa: E402

torch.set_num_threads(1)

from core.plastic.motor import (  # noqa: E402
    STRATEGIES,
    WORKLOADS,
    encode_action,
    execute_workload,
    outcome_to_vector,
    run_autonomous_step,
)
from core.plastic.senses import sense_body  # noqa: E402
from core.plastic.world_model import PlasticBodyBrain  # noqa: E402

SELF_CONSOLIDATE_THRESHOLD = 0.55

HELD_OUT_TASKS = [
    ("hash_scan", 0.90),
    ("hash_scan", 0.08),
    ("compress", 0.90),
    ("compress", 0.08),
    ("fft", 0.90),
    ("fft", 0.06),
    ("matmul", 0.85),
    ("matmul", 0.06),
]


class PerActionRunningMean:
    """Honest statistical baseline: running mean of log1p(ms) per (workload, strategy)."""

    def __init__(self):
        self._sums: dict[tuple[str, str], float] = {}
        self._counts: dict[tuple[str, str], int] = {}

    def observe(self, workload: str, strategy: str, log_ms: float) -> None:
        key = (workload, strategy)
        self._sums[key] = self._sums.get(key, 0.0) + float(log_ms)
        self._counts[key] = self._counts.get(key, 0) + 1

    def predict_log_ms(self, workload: str, strategy: str) -> float:
        key = (workload, strategy)
        n = self._counts.get(key, 0)
        return (self._sums[key] / n) if n > 0 else 2.5

    def eval_on_tasks(self, tasks: list[tuple[str, float]]) -> dict:
        log_sq_errs, abs_ms_errs = [], []
        total_ms = 0.0
        counts = {s: 0 for s in STRATEGIES}
        for w, sz in tasks:
            best_s = min(STRATEGIES, key=lambda s: self.predict_log_ms(w, s))
            pred_log = self.predict_log_ms(w, best_s)
            res = execute_workload(workload=w, size_scale=sz, strategy=best_s)
            actual_log = float(math.log1p(res.duration_ms))
            log_sq_errs.append((actual_log - pred_log) ** 2)
            abs_ms_errs.append(abs(res.duration_ms - math.expm1(max(0.0, pred_log))))
            total_ms += res.duration_ms
            counts[best_s] += 1
        return {
            "log_ms_rmse": round(math.sqrt(float(np.mean(log_sq_errs))), 4),
            "mean_abs_ms_err": round(float(np.mean(abs_ms_errs)), 2),
            "total_exec_ms": round(total_ms, 2),
            "strategies": counts,
        }


def _eval_model_on_tasks(
    brain: PlasticBodyBrain,
    tasks: list[tuple[str, float]],
    *,
    blind_hardware: bool = True,
    fixed_strategy: str | None = None,
) -> dict:
    log_sq_errs, abs_ms_errs = [], []
    total_ms = 0.0
    strategy_counts = {s: 0 for s in STRATEGIES}
    for w, sz in tasks:
        snap = sense_body(include_gpu=False)
        bvec = snap.to_vector(blind_hardware=blind_hardware)
        cands = [encode_action(w, sz, s) for s in STRATEGIES]
        if fixed_strategy is None:
            choice = brain.select_action(bvec, cands, explore_weight=0.0)
            strat = STRATEGIES[choice.index]
            pred = choice.predictions[choice.index]
        else:
            idx = STRATEGIES.index(fixed_strategy)
            strat = fixed_strategy
            pred = brain.predict(bvec, cands[idx])
        res = execute_workload(workload=w, size_scale=sz, strategy=strat)
        y = outcome_to_vector(res)
        pred_ms = math.expm1(max(0.0, float(pred.mean[0])))
        log_sq_errs.append(float((y[0] - pred.mean[0]) ** 2))
        abs_ms_errs.append(abs(res.duration_ms - pred_ms))
        total_ms += res.duration_ms
        strategy_counts[strat] += 1
    return {
        "log_ms_rmse": round(math.sqrt(float(np.mean(log_sq_errs))), 4),
        "mean_abs_ms_err": round(float(np.mean(abs_ms_errs)), 2),
        "total_exec_ms": round(total_ms, 2),
        "strategies": strategy_counts,
    }


def _subprocess_rebirth_eval(ckpt_path: Path, cpu_set: list[int]) -> dict:
    code = (
        "import json, os; "
        "os.environ['OPENBLAS_NUM_THREADS']='1'; "
        "os.environ['OMP_NUM_THREADS']='1'; "
        "os.environ['MKL_NUM_THREADS']='1'; "
        "from pathlib import Path; "
        "from core.plastic.world_model import PlasticBodyBrain; "
        "from scripts.experiments.plastic_body_transplant_experiment import HELD_OUT_TASKS, _eval_model_on_tasks; "
        f"os.sched_setaffinity(0, set({cpu_set!r})); "
        f"b = PlasticBodyBrain.load(Path({str(ckpt_path)!r})); "
        "res = _eval_model_on_tasks(b, HELD_OUT_TASKS, blind_hardware=True); "
        "res['pid'] = os.getpid(); "
        "res['total_updates'] = b.total_updates; "
        "print(json.dumps(res))"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=True,
        cwd=str(Path(__file__).resolve().parents[2]),
    )
    return json.loads(proc.stdout.strip().splitlines()[-1])


def _run_one_seed(seed: int, beast_body: list[int], ecore_body: list[int]) -> dict:
    rng = np.random.default_rng(seed)

    # Phase 1: Grow up in Body A (28 cores, truly blind hardware vector)
    os.sched_setaffinity(0, set(beast_body))
    brain = PlasticBodyBrain(seed=seed)
    frozen_untrained = PlasticBodyBrain(seed=seed)
    shuffled_ctrl = PlasticBodyBrain(seed=seed)
    running_mean = PerActionRunningMean()

    phase1_tasks = [
        (WORKLOADS[i % len(WORKLOADS)], float(rng.choice([0.06, 0.25, 0.65, 0.95])))
        for i in range(64)
    ]
    observed_for_shuffle: list[tuple[np.ndarray, np.ndarray, np.ndarray]] = []
    p1_consolidations = 0
    p1_surprises = []

    for idx, (w, sz) in enumerate(phase1_tasks):
        explore = 0.70 if idx < 24 else 0.30
        step = run_autonomous_step(
            brain, workload=w, size_scale=sz, explore_weight=explore, blind_hardware=True, include_gpu=False
        )
        p1_surprises.append(step.learn_step.surprise)
        running_mean.observe(w, step.strategy, float(step.learn_step.actual[0]))
        snap_vec = sense_body(include_gpu=False).to_vector(blind_hardware=True)
        act_vec = encode_action(w, sz, step.strategy)
        observed_for_shuffle.append((snap_vec, act_vec, step.learn_step.actual))
        if brain.physiology.consolidation_pressure >= SELF_CONSOLIDATE_THRESHOLD:
            brain.consolidate(steps=20)
            p1_consolidations += 1

    # Equal training AND equal consolidation on shuffled control!
    perm = rng.permutation(len(observed_for_shuffle))
    for i, (bv, av, _) in enumerate(observed_for_shuffle):
        shuffled_ctrl.observe_and_learn(bv, av, observed_for_shuffle[int(perm[i])][2])
    for _ in range(p1_consolidations):
        shuffled_ctrl.consolidate(steps=20)

    # Phase 2: Full subprocess rebirth (weights only, zero text)
    with tempfile.TemporaryDirectory() as td:
        ckpt_a = Path(td) / "body_a.pt"
        brain.save(ckpt_a)
        rebirth_eval = _subprocess_rebirth_eval(ckpt_a, beast_body)
        frozen_body_a_clone = PlasticBodyBrain.load(ckpt_a)

    p1_out = {
        "self_consolidations": p1_consolidations,
        "late_surprise": round(float(np.mean(p1_surprises[-12:])), 3),
        "rebirth_eval": rebirth_eval,
        "running_mean_eval": running_mean.eval_on_tasks(HELD_OUT_TASKS),
        "shuffled_eval": _eval_model_on_tasks(shuffled_ctrl, HELD_OUT_TASKS),
        "frozen_untrained_eval": _eval_model_on_tasks(frozen_untrained, HELD_OUT_TASKS),
    }

    # Phase 3: Blind downgrade transplant (28 cores -> 1 E-core)
    os.sched_setaffinity(0, set(ecore_body))
    p3_tasks = [("hash_scan", 0.90), ("compress", 0.90), ("hash_scan", 0.85), ("compress", 0.85)] + [
        (WORKLOADS[i % len(WORKLOADS)], float(rng.choice([0.08, 0.55, 0.90]))) for i in range(36)
    ]
    p3_surprises, p3_cons, p3_shift = [], 0, False
    for w, sz in p3_tasks:
        step = run_autonomous_step(
            brain, workload=w, size_scale=sz, explore_weight=0.40, blind_hardware=True, include_gpu=False
        )
        p3_surprises.append(step.learn_step.surprise)
        if step.learn_step.physiology.body_shift_felt:
            p3_shift = True
        if brain.physiology.consolidation_pressure >= SELF_CONSOLIDATE_THRESHOLD:
            brain.consolidate(steps=24)
            p3_cons += 1

    with tempfile.TemporaryDirectory() as td:
        ckpt_b = Path(td) / "body_b.pt"
        brain.save(ckpt_b)
        frozen_body_b_clone = PlasticBodyBrain.load(ckpt_b)

    p3_out = {
        "peak_surprise": round(float(max(p3_surprises[:6])), 3),
        "late_surprise": round(float(np.mean(p3_surprises[-10:])), 3),
        "body_shift_felt": p3_shift,
        "self_consolidations": p3_cons,
        "adapted_eval": _eval_model_on_tasks(brain, HELD_OUT_TASKS),
        "frozen_body_a_eval": _eval_model_on_tasks(frozen_body_a_clone, HELD_OUT_TASKS),
    }

    # Phase 4: Blind upgrade transplant (1 E-core -> 28 cores)
    os.sched_setaffinity(0, set(beast_body))
    p4_tasks = [("hash_scan", 0.90), ("compress", 0.90), ("hash_scan", 0.85), ("compress", 0.85)] + [
        (WORKLOADS[i % len(WORKLOADS)], float(rng.choice([0.06, 0.55, 0.90]))) for i in range(40)
    ]
    p4_surprises, p4_cons, p4_shift = [], 0, False
    for w, sz in p4_tasks:
        step = run_autonomous_step(
            brain, workload=w, size_scale=sz, explore_weight=0.45, blind_hardware=True, include_gpu=False
        )
        p4_surprises.append(step.learn_step.surprise)
        if step.learn_step.physiology.body_shift_felt:
            p4_shift = True
        if brain.physiology.consolidation_pressure >= SELF_CONSOLIDATE_THRESHOLD:
            brain.consolidate(steps=24)
            p4_cons += 1

    p4_out = {
        "peak_surprise": round(float(max(p4_surprises[:6])), 3),
        "late_surprise": round(float(np.mean(p4_surprises[-10:])), 3),
        "body_shift_felt": p4_shift,
        "self_consolidations": p4_cons,
        "adapted_eval": _eval_model_on_tasks(brain, HELD_OUT_TASKS),
        "frozen_body_b_eval": _eval_model_on_tasks(frozen_body_b_clone, HELD_OUT_TASKS),
    }
    return {"seed": seed, "phase1": p1_out, "phase3": p3_out, "phase4": p4_out}


def _agg(values: list[float]) -> dict:
    return {"mean": round(float(np.mean(values)), 3), "std": round(float(np.std(values)), 3)}


def run_experiment(seeds: tuple[int, ...] = (101, 202, 303)) -> dict:
    t0 = time.perf_counter()
    orig_cpus = sorted(os.sched_getaffinity(0))
    ecore_body = [orig_cpus[-1]]
    beast_body = list(orig_cpus)
    per_seed = []
    try:
        for s in seeds:
            per_seed.append(_run_one_seed(s, beast_body, ecore_body))
    finally:
        os.sched_setaffinity(0, set(orig_cpus))

    summary = {
        "seeds": list(seeds),
        "parent_pid": os.getpid(),
        "beast_cpus": len(beast_body),
        "tiny_cpus": len(ecore_body),
        "blas_threads_pinned_to_1": True,
        "blind_hardware_zero_leak": True,
        "qwen_used": False,
        "gpu_swapped": False,
        "scope_note": "Real Intel i9-14900KF CPU-affinity body transplant (28 cores <-> 1 E-core), analogous to GPU migration.",
        "aggregate": {
            "phase1_rebirth_rmse": _agg([r["phase1"]["rebirth_eval"]["log_ms_rmse"] for r in per_seed]),
            "phase1_running_mean_rmse": _agg([r["phase1"]["running_mean_eval"]["log_ms_rmse"] for r in per_seed]),
            "phase1_shuffled_rmse": _agg([r["phase1"]["shuffled_eval"]["log_ms_rmse"] for r in per_seed]),
            "phase1_frozen_rmse": _agg([r["phase1"]["frozen_untrained_eval"]["log_ms_rmse"] for r in per_seed]),
            "phase1_rebirth_exec_ms": _agg([r["phase1"]["rebirth_eval"]["total_exec_ms"] for r in per_seed]),
            "phase1_running_mean_exec_ms": _agg([r["phase1"]["running_mean_eval"]["total_exec_ms"] for r in per_seed]),
            "phase3_peak_surprise": _agg([r["phase3"]["peak_surprise"] for r in per_seed]),
            "phase3_adapted_rmse": _agg([r["phase3"]["adapted_eval"]["log_ms_rmse"] for r in per_seed]),
            "phase3_frozen_a_rmse": _agg([r["phase3"]["frozen_body_a_eval"]["log_ms_rmse"] for r in per_seed]),
            "phase3_shift_felt_count": sum(1 for r in per_seed if r["phase3"]["body_shift_felt"]),
            "phase4_peak_surprise": _agg([r["phase4"]["peak_surprise"] for r in per_seed]),
            "phase4_adapted_rmse": _agg([r["phase4"]["adapted_eval"]["log_ms_rmse"] for r in per_seed]),
            "phase4_frozen_b_rmse": _agg([r["phase4"]["frozen_body_b_eval"]["log_ms_rmse"] for r in per_seed]),
            "phase4_adapted_exec_ms": _agg([r["phase4"]["adapted_eval"]["total_exec_ms"] for r in per_seed]),
            "phase4_frozen_b_exec_ms": _agg([r["phase4"]["frozen_body_b_eval"]["total_exec_ms"] for r in per_seed]),
            "phase4_shift_felt_count": sum(1 for r in per_seed if r["phase4"]["body_shift_felt"]),
        },
        "runs": per_seed,
        "elapsed_seconds": round(time.perf_counter() - t0, 2),
    }

    out_path = Path(__file__).resolve().parents[2] / "memory" / "plastic" / "body_transplant_experiment_latest.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return summary


if __name__ == "__main__":
    res = run_experiment()
    print(json.dumps(res["aggregate"], indent=2))
    print(f"Elapsed: {res['elapsed_seconds']}s across seeds {res['seeds']}")
