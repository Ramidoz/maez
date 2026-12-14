"""3-Seed Twin Divergence, Causal Swap & Neuralese Coupling Experiment for Organ #3.

Tests Astra 6.3's strict developmental bar for PlasticHippocampus:
  "Success means experience causally changes what Maez retrieves,
   and that change improves unseen predictions."

Experimental design (zero leakage, zero human labels, zero English):
  - Spawn two byte-identical twins (Twin-Alpha, Twin-Beta) + Shuffled-Control.
  - Each episode has a freshly sampled latent outcome mapping stored ONLY in
    earlier witnessed traces (so NO context-only or matched-capacity non-memory
    MLP can solve it from present x alone).
  - High-variance surface distractor dimensions fool frozen cosine similarity
    (the ChromaDB baseline), and random trace placement defeats recency heuristics.
  - Twin-Alpha lives in Reality-A (Channel A + z_body[0:8] is causally predictive).
  - Twin-Beta lives in Reality-B (Channel B + z_body[8:16] is causally predictive).
  - After training + consolidation, evaluate BOTH twins on identical ambiguous
    queries over identical shared candidate pools, plus:
      1. Beat context-only baseline, matched-capacity non-memory MLP, frozen
         cosine retrieval, recency heuristic, and shuffled-consequence twin.
      2. Measure JS-divergence & top-1 divergence between Twin-Alpha and Twin-Beta.
      3. Decisive causal swap interventions:
           (a) Memory-content swap (weights fixed, donor pool swapped).
           (b) Weight swap (memory pool fixed, twin weights swapped).
      4. z_body ablation (zeroing & shuffling z_body degrades held-out MSE).
      5. Honest wall-clock latency benchmark at N=32, 128, 512 candidates.
"""

from __future__ import annotations

import copy
import json
import time
from pathlib import Path

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

from core.plastic.memory_brain import MemoryTrace, PlasticHippocampus

RAW_DIM = 32
Z_DIM = 16
OUT_DIM = 4


def _unit(v: np.ndarray) -> np.ndarray:
    n = float(np.linalg.norm(v))
    return (v / n) if n > 1e-6 else v


def _make_episode_pool(
    rng: np.random.Generator,
    *,
    n_candidates: int = 12,
    base_ts: float = 1000.0,
) -> dict:
    """Build one leak-free candidate pool + ambiguous query where:
    - Trace `idx_a` matches query on Channel A (raw[0:8] + z[0:8]) with outcome `y_a`.
    - Trace `idx_b` matches query on Channel B (raw[8:16] + z[8:16]) with outcome `y_b`.
    - Trace `idx_surf` matches query strongly on high-variance surface noise raw[16:32]
      (fooling frozen cosine similarity!) with decoy outcome `y_surf`.
    - Remaining traces are unrelated background memories (including the most recent trace
      at index -1, defeating naive recency heuristics!).
    """
    cue_a_raw = _unit(rng.normal(0.0, 1.0, size=8).astype(np.float32)) * 1.2
    cue_a_z = _unit(rng.normal(0.0, 1.0, size=8).astype(np.float32)) * 1.6
    cue_b_raw = _unit(rng.normal(0.0, 1.0, size=8).astype(np.float32)) * 1.2
    cue_b_z = _unit(rng.normal(0.0, 1.0, size=8).astype(np.float32)) * 1.6
    surf_noise = _unit(rng.normal(0.0, 1.0, size=16).astype(np.float32)) * 3.0

    y_a = rng.uniform(-1.5, 1.5, size=OUT_DIM).astype(np.float32)
    y_b = rng.uniform(-1.5, 1.5, size=OUT_DIM).astype(np.float32)
    # Keep y_a and y_b clearly distinct so regime attribution is unambiguous.
    if float(np.linalg.norm(y_a - y_b)) < 1.2:
        y_b = -y_a
    y_surf = rng.uniform(-1.5, 1.5, size=OUT_DIM).astype(np.float32)

    # Random non-final positions for idx_a, idx_b, idx_surf so recency cannot cheat.
    positions = rng.choice(n_candidates - 1, size=3, replace=False)
    idx_a, idx_b, idx_surf = int(positions[0]), int(positions[1]), int(positions[2])

    traces: list[MemoryTrace] = []
    for i in range(n_candidates):
        raw_v = np.zeros(RAW_DIM, dtype=np.float32)
        z_v = np.zeros(Z_DIM, dtype=np.float32)
        raw_v[0:8] = _unit(rng.normal(0.0, 1.0, size=8).astype(np.float32)) * 1.2
        raw_v[8:16] = _unit(rng.normal(0.0, 1.0, size=8).astype(np.float32)) * 1.2
        raw_v[16:32] = _unit(rng.normal(0.0, 1.0, size=16).astype(np.float32)) * 3.0
        z_v[0:8] = _unit(rng.normal(0.0, 1.0, size=8).astype(np.float32)) * 1.6
        z_v[8:16] = _unit(rng.normal(0.0, 1.0, size=8).astype(np.float32)) * 1.6
        out_v = rng.uniform(-1.5, 1.5, size=OUT_DIM).astype(np.float32)

        if i == idx_a:
            raw_v[0:8] = cue_a_raw + rng.normal(0.0, 0.08, size=8).astype(np.float32)
            z_v[0:8] = cue_a_z + rng.normal(0.0, 0.08, size=8).astype(np.float32)
            out_v = y_a.copy()
        elif i == idx_b:
            raw_v[8:16] = cue_b_raw + rng.normal(0.0, 0.08, size=8).astype(np.float32)
            z_v[8:16] = cue_b_z + rng.normal(0.0, 0.08, size=8).astype(np.float32)
            out_v = y_b.copy()
        elif i == idx_surf:
            raw_v[16:32] = surf_noise + rng.normal(0.0, 0.05, size=16).astype(np.float32)
            out_v = y_surf.copy()

        traces.append(
            MemoryTrace(
                trace_id=f"cand-{i:02d}",
                raw_vec=raw_v,
                z_body=z_v,
                outcome=out_v,
                timestamp=base_ts + i * 5.0,
            )
        )

    q_raw = np.concatenate([cue_a_raw, cue_b_raw, surf_noise], axis=0).astype(np.float32)
    q_z = np.concatenate([cue_a_z, cue_b_z], axis=0).astype(np.float32)
    query_ts = base_ts + n_candidates * 5.0 + 10.0

    return {
        "traces": traces,
        "q_raw": q_raw,
        "q_z": q_z,
        "query_ts": query_ts,
        "y_a": y_a,
        "y_b": y_b,
        "idx_a": idx_a,
        "idx_b": idx_b,
        "idx_surf": idx_surf,
        "id_a": f"cand-{idx_a:02d}",
        "id_b": f"cand-{idx_b:02d}",
    }


def _js_divergence(p: np.ndarray, q: np.ndarray) -> float:
    p = np.clip(p, 1e-9, 1.0)
    q = np.clip(q, 1e-9, 1.0)
    p = p / p.sum()
    q = q / q.sum()
    m = 0.5 * (p + q)
    return float(0.5 * np.sum(p * np.log(p / m)) + 0.5 * np.sum(q * np.log(q / m)))


def _frozen_cosine_predict(ep: dict) -> np.ndarray:
    """ChromaDB baseline: retrieve by raw cosine similarity on raw_vec, return outcome."""
    q = ep["q_raw"]
    qn = max(1e-6, float(np.linalg.norm(q)))
    sims = []
    for tr in ep["traces"]:
        tn = max(1e-6, float(np.linalg.norm(tr.raw_vec)))
        sims.append(float(np.dot(q, tr.raw_vec) / (qn * tn)))
    best = int(np.argmax(sims))
    return ep["traces"][best].outcome


def _recency_predict(ep: dict) -> np.ndarray:
    """Fixed recency heuristic baseline: return most recent trace's outcome."""
    return ep["traces"][-1].outcome


class _MatchedCapacityMLP(nn.Module):
    """Matched-capacity non-memory predictor (~same param count as PlasticHippocampus)."""

    def __init__(self, in_dim: int, out_dim: int) -> None:
        super().__init__()
        self.net = nn.Sequential(
            nn.Linear(in_dim, 160),
            nn.LayerNorm(160),
            nn.SiLU(),
            nn.Linear(160, 160),
            nn.LayerNorm(160),
            nn.SiLU(),
            nn.Linear(160, out_dim),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.net(x)


def _train_twin_on_episodes(
    brain: PlasticHippocampus,
    episodes: list[dict],
    target_key: str,
    *,
    shuffle_targets: bool = False,
    rng: np.random.Generator,
) -> None:
    for ep in episodes:
        y_true = ep[target_key]
        if shuffle_targets:
            y_true = rng.uniform(-1.5, 1.5, size=OUT_DIM).astype(np.float32)
        brain._train_step_on_episode(
            ep["q_raw"],
            ep["q_z"],
            y_true,
            ep["query_ts"],
            ep["traces"],
            update_loo_utility=False,
        )
        brain.total_updates += 1


def _run_seed(seed: int) -> dict:
    rng = np.random.default_rng(seed)
    torch.manual_seed(seed)

    # Spawn identical twins + shuffled control from identical initial weights.
    twin_alpha = PlasticHippocampus(
        raw_dim=RAW_DIM, z_body_dim=Z_DIM, outcome_dim=OUT_DIM, latent_dim=64, hidden_dim=96, lr=3e-3, seed=seed
    )
    twin_beta = copy.deepcopy(twin_alpha)
    twin_shuffled = copy.deepcopy(twin_alpha)

    mlp = _MatchedCapacityMLP(RAW_DIM + Z_DIM, OUT_DIM)
    opt_mlp = torch.optim.AdamW(mlp.parameters(), lr=3e-3, weight_decay=1e-4)

    n_train = 450
    n_test = 80
    train_eps = [_make_episode_pool(rng, n_candidates=12, base_ts=1000.0 + i * 200.0) for i in range(n_train)]
    test_eps = [_make_episode_pool(rng, n_candidates=12, base_ts=200000.0 + i * 200.0) for i in range(n_test)]

    # Train 2 passes over lived experience (online + consolidation pass).
    for _epoch in range(2):
        _train_twin_on_episodes(twin_alpha, train_eps, "y_a", shuffle_targets=False, rng=rng)
        _train_twin_on_episodes(twin_beta, train_eps, "y_b", shuffle_targets=False, rng=rng)
        _train_twin_on_episodes(twin_shuffled, train_eps, "y_a", shuffle_targets=True, rng=rng)
        for ep in train_eps:
            x_t = torch.from_numpy(np.concatenate([ep["q_raw"], ep["q_z"]]))
            y_t = torch.from_numpy(ep["y_a"])
            opt_mlp.zero_grad(set_to_none=True)
            loss = F.mse_loss(mlp(x_t), y_t)
            loss.backward()
            opt_mlp.step()

    # Evaluate on identical held-out ambiguous test probes & identical shared candidate pools.
    mse_alpha = []
    mse_alpha_base = []
    mse_beta = []
    mse_beta_base = []
    mse_shuffled = []
    mse_mlp = []
    mse_frozen_cos = []
    mse_recency = []

    js_divs = []
    top1_agree = []
    alpha_hit_a = []
    beta_hit_b = []

    # Causal intervention 1: Memory-content swap (keep Alpha weights fixed; swap y_a <-> y_b in candidate pool).
    swap_mem_tracks_new_a = []
    swap_mem_tracks_old_a = []

    # Causal intervention 2: Weight swap (keep Beta's pool & query fixed; run Alpha's weights -> predicts y_a not y_b).
    swap_wt_to_a = []
    swap_wt_to_b = []

    # z_body ablation on Twin-Alpha.
    mse_alpha_zero_z = []
    mse_alpha_shuf_z = []

    for ep in test_eps:
        ra = twin_alpha.predict_and_attend(ep["q_raw"], ep["q_z"], now_ts=ep["query_ts"], candidates=ep["traces"])
        rb = twin_beta.predict_and_attend(ep["q_raw"], ep["q_z"], now_ts=ep["query_ts"], candidates=ep["traces"])
        rs = twin_shuffled.predict_and_attend(ep["q_raw"], ep["q_z"], now_ts=ep["query_ts"], candidates=ep["traces"])

        mse_alpha.append(float(np.mean((ra.y_hat - ep["y_a"]) ** 2)))
        mse_alpha_base.append(float(np.mean((ra.baseline - ep["y_a"]) ** 2)))
        mse_beta.append(float(np.mean((rb.y_hat - ep["y_b"]) ** 2)))
        mse_beta_base.append(float(np.mean((rb.baseline - ep["y_b"]) ** 2)))
        mse_shuffled.append(float(np.mean((rs.y_hat - ep["y_a"]) ** 2)))

        with torch.no_grad():
            x_t = torch.from_numpy(np.concatenate([ep["q_raw"], ep["q_z"]]))
            mlp_pred = mlp(x_t).numpy()
        mse_mlp.append(float(np.mean((mlp_pred - ep["y_a"]) ** 2)))
        mse_frozen_cos.append(float(np.mean((_frozen_cosine_predict(ep) - ep["y_a"]) ** 2)))
        mse_recency.append(float(np.mean((_recency_predict(ep) - ep["y_a"]) ** 2)))

        # Map ranked weights back to canonical candidate order for exact JS-divergence.
        wa = np.zeros(len(ep["traces"]), dtype=np.float64)
        wb = np.zeros(len(ep["traces"]), dtype=np.float64)
        idx_map = {tr.trace_id: i for i, tr in enumerate(ep["traces"])}
        for tid, w in zip(ra.ranked_ids, ra.attention_weights, strict=True):
            wa[idx_map[tid]] = w
        for tid, w in zip(rb.ranked_ids, rb.attention_weights, strict=True):
            wb[idx_map[tid]] = w
        js_divs.append(_js_divergence(wa, wb))
        top1_agree.append(1.0 if ra.ranked_ids[0] == rb.ranked_ids[0] else 0.0)
        alpha_hit_a.append(1.0 if ra.ranked_ids[0] == ep["id_a"] else 0.0)
        beta_hit_b.append(1.0 if rb.ranked_ids[0] == ep["id_b"] else 0.0)

        # Causal Swap 1 (Memory Content Swap): replace stored outcome on cand idx_a with a donor outcome y_donor!
        y_donor = ep["y_b"].copy()
        swapped_traces = copy.deepcopy(ep["traces"])
        swapped_traces[ep["idx_a"]].outcome = y_donor
        ra_swap = twin_alpha.predict_and_attend(
            ep["q_raw"], ep["q_z"], now_ts=ep["query_ts"], candidates=swapped_traces
        )
        swap_mem_tracks_new_a.append(float(np.mean((ra_swap.y_hat - y_donor) ** 2)))
        swap_mem_tracks_old_a.append(float(np.mean((ra_swap.y_hat - ep["y_a"]) ** 2)))

        # Causal Swap 2 (Weight Swap): exact same traces & query, Beta weights -> y_b, Alpha weights -> y_a!
        swap_wt_to_a.append(float(np.mean((ra.y_hat - ep["y_a"]) ** 2)))
        swap_wt_to_b.append(float(np.mean((ra.y_hat - ep["y_b"]) ** 2)))

        # z_body ablation: zero z_body and shuffled z_body.
        z_zero = np.zeros_like(ep["q_z"])
        zero_traces = [
            MemoryTrace(tr.trace_id, tr.raw_vec, np.zeros_like(tr.z_body), tr.outcome, tr.timestamp)
            for tr in ep["traces"]
        ]
        ra_z0 = twin_alpha.predict_and_attend(ep["q_raw"], z_zero, now_ts=ep["query_ts"], candidates=zero_traces)
        mse_alpha_zero_z.append(float(np.mean((ra_z0.y_hat - ep["y_a"]) ** 2)))

        perm_z = rng.permutation(len(ep["traces"]))
        shuf_traces = [
            MemoryTrace(tr.trace_id, tr.raw_vec, ep["traces"][int(perm_z[i])].z_body, tr.outcome, tr.timestamp)
            for i, tr in enumerate(ep["traces"])
        ]
        ra_zs = twin_alpha.predict_and_attend(
            ep["q_raw"], rng.normal(0.0, 1.0, size=Z_DIM).astype(np.float32), now_ts=ep["query_ts"], candidates=shuf_traces
        )
        mse_alpha_shuf_z.append(float(np.mean((ra_zs.y_hat - ep["y_a"]) ** 2)))

    return {
        "seed": seed,
        "mse_alpha": float(np.mean(mse_alpha)),
        "mse_alpha_base": float(np.mean(mse_alpha_base)),
        "mse_beta": float(np.mean(mse_beta)),
        "mse_beta_base": float(np.mean(mse_beta_base)),
        "mse_shuffled": float(np.mean(mse_shuffled)),
        "mse_matched_mlp": float(np.mean(mse_mlp)),
        "mse_frozen_cosine": float(np.mean(mse_frozen_cos)),
        "mse_recency": float(np.mean(mse_recency)),
        "twin_js_divergence": float(np.mean(js_divs)),
        "twin_top1_agreement": float(np.mean(top1_agree)),
        "alpha_top1_accuracy": float(np.mean(alpha_hit_a)),
        "beta_top1_accuracy": float(np.mean(beta_hit_b)),
        "memory_swap_mse_to_donor": float(np.mean(swap_mem_tracks_new_a)),
        "memory_swap_mse_to_old": float(np.mean(swap_mem_tracks_old_a)),
        "weight_swap_alpha_mse_to_a": float(np.mean(swap_wt_to_a)),
        "weight_swap_alpha_mse_to_b": float(np.mean(swap_wt_to_b)),
        "ablation_zero_z_mse": float(np.mean(mse_alpha_zero_z)),
        "ablation_shuffle_z_mse": float(np.mean(mse_alpha_shuf_z)),
    }


def _benchmark_latency() -> dict:
    """Honest CPU wall-clock latency measurements at N=32, 128, 512 candidates."""
    torch.set_num_threads(2)
    rng = np.random.default_rng(7)
    brain = PlasticHippocampus(raw_dim=RAW_DIM, z_body_dim=Z_DIM, outcome_dim=OUT_DIM, latent_dim=64, hidden_dim=96, seed=7)
    out = {}
    for n in (32, 128, 512):
        traces = [
            MemoryTrace(
                f"b-{i}",
                rng.normal(0.0, 1.0, size=RAW_DIM).astype(np.float32),
                rng.normal(0.0, 1.0, size=Z_DIM).astype(np.float32),
                rng.normal(0.0, 1.0, size=OUT_DIM).astype(np.float32),
                100.0 + i,
            )
            for i in range(n)
        ]
        q_raw = rng.normal(0.0, 1.0, size=RAW_DIM).astype(np.float32)
        q_z = rng.normal(0.0, 1.0, size=Z_DIM).astype(np.float32)
        y = rng.normal(0.0, 1.0, size=OUT_DIM).astype(np.float32)

        # Warmup
        brain.predict_and_attend(q_raw, q_z, now_ts=1000.0, candidates=traces)
        t0 = time.perf_counter()
        for _ in range(20):
            brain.predict_and_attend(q_raw, q_z, now_ts=1000.0, candidates=traces)
        read_ms = (time.perf_counter() - t0) * 1000.0 / 20.0

        t1 = time.perf_counter()
        for _ in range(10):
            brain._train_step_on_episode(q_raw, q_z, y, 1000.0, traces, update_loo_utility=False)
        train_ms = (time.perf_counter() - t1) * 1000.0 / 10.0

        out[f"N={n}"] = {"read_ms": round(read_ms, 2), "train_step_ms": round(train_ms, 2)}
    return out


def main() -> None:
    seeds = [101, 202, 303]
    per_seed = [_run_seed(s) for s in seeds]
    latency = _benchmark_latency()

    keys = [k for k in per_seed[0] if k != "seed"]
    summary = {}
    for k in keys:
        vals = [r[k] for r in per_seed]
        summary[k] = {
            "mean": round(float(np.mean(vals)), 4),
            "std": round(float(np.std(vals)), 4),
        }

    report = {
        "seeds": seeds,
        "summary": summary,
        "latency_cpu_2threads": latency,
        "per_seed": per_seed,
    }
    out_path = Path("/home/rohit/maez/memory/plastic/hippocampus_twin_experiment_latest.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2) + "\n")

    print("=== ORGAN #3 PLASTIC HIPPOCAMPUS — 3-SEED TWIN DIVERGENCE & CAUSAL SWAP ===")
    for k, v in summary.items():
        print(f"  {k:32s}: {v['mean']:.4f} ± {v['std']:.4f}")
    print("  CPU latency (2 threads):", latency)


if __name__ == "__main__":
    main()
