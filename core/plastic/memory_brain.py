"""Organ #3: Plastic Associative Hippocampus (learned non-English memory organ).

Replaces hardcoded human memory tiers, fixed topic rules, and static decay curves
with a real PyTorch associative memory trained strictly from physical/lived
consequence (no human grading, no English inside the neural loop).

Key mathematical safeguards (incorporating Astra 6.3 architectural review):
1. Zero-bypass decomposed residual predictor:
     baseline   = base_net(x)
     correction = residual_net(x, m_vec) - residual_net(x, 0)
     loss_base  = mse(baseline, y)
     loss_mem   = mse(baseline.detach() + correction, y)
   Algebraically guarantees zero correction without memory and forces the
   memory pathway to learn genuine historical signal beyond present state x.
2. Anti-collapse attention:
   - Identical cold-start initialization for query_net and key_net.
   - Bounded salience via 2.0 * tanh(salience_net(...)) and tau initialized at 0.20.
   - Candidate dropout (p=0.15) during training.
   - Exact leave-one-out (LOO) counterfactual utility EMA per trace (detached).
3. Strict temporal leakage guard:
   - Prediction at timestamp T attends ONLY to traces with trace.timestamp < T.
   - Current transition is stored AFTER prediction, update, and LOO scoring.
   - Sleep replay reconstructs exact historical eligibility (tr.timestamp < ep.timestamp).
"""

from __future__ import annotations

import math
import os
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Sequence

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

from core.plastic.senses import SENSOR_SCHEMA_VERSION

MEMORY_LATENT_DIM = 64
DEFAULT_RAW_DIM = 32
DEFAULT_Z_BODY_DIM = 16
DEFAULT_OUTCOME_DIM = 4


@dataclass
class MemoryTrace:
    """One neutral, append-only lived experience trace (no human-imposed tier)."""

    trace_id: str
    raw_vec: np.ndarray
    z_body: np.ndarray
    outcome: np.ndarray
    timestamp: float
    utility_ema: float = 0.0
    access_count: int = 0
    metadata: dict = field(default_factory=dict)


@dataclass
class MemoryEpisode:
    """Compact replay transition for leak-free sleep consolidation."""

    raw_vec: np.ndarray
    z_body: np.ndarray
    actual_outcome: np.ndarray
    timestamp: float


@dataclass
class MemoryReadout:
    """Result of attending over eligible memory traces."""

    baseline: np.ndarray
    correction: np.ndarray
    y_hat: np.ndarray
    m_vec: np.ndarray
    ranked_ids: list[str]
    attention_weights: list[float]
    candidate_ids: list[str]
    entropy: float


@dataclass
class HippocampusUpdateReport:
    """Metrics returned from one online consequence-driven transition update."""

    loss_base: float
    loss_mem: float
    memory_gain: float
    num_candidates: int
    entropy: float
    total_updates: int
    top_trace_id: str | None
    correction_norm: float = 0.0


@dataclass
class HippocampusSleepReport:
    """Metrics from a sleep consolidation pass."""

    steps: int
    samples_replayed: int
    loss_before: float
    loss_after: float
    total_consolidations: int


def _to_fixed_vec(vec: Sequence[float] | np.ndarray, dim: int) -> np.ndarray:
    arr = np.asarray(vec, dtype=np.float32).reshape(-1)
    if arr.size == dim:
        return np.nan_to_num(arr, nan=0.0, posinf=0.0, neginf=0.0).copy()
    if arr.size > dim:
        # Deterministic folded projection so higher-D vectors (e.g. 384-D embeddings)
        # preserve information without requiring external state.
        out = np.zeros(dim, dtype=np.float32)
        for idx, val in enumerate(arr):
            if np.isfinite(val):
                sign = 1.0 if ((idx // dim) % 2 == 0) else -1.0
                out[idx % dim] += sign * float(val)
        norm = float(np.linalg.norm(out))
        if norm > 1e-6:
            out /= math.sqrt(max(1.0, arr.size / dim))
        return out
    out = np.zeros(dim, dtype=np.float32)
    out[: arr.size] = np.nan_to_num(arr, nan=0.0, posinf=0.0, neginf=0.0)
    return out


class _AssociativeModule(nn.Module):
    """Differentiable associative hippocampus + zero-bypass residual predictor."""

    def __init__(
        self,
        raw_dim: int,
        z_body_dim: int,
        outcome_dim: int,
        latent_dim: int = MEMORY_LATENT_DIM,
        hidden_dim: int = 96,
    ) -> None:
        super().__init__()
        self.raw_dim = int(raw_dim)
        self.z_body_dim = int(z_body_dim)
        self.outcome_dim = int(outcome_dim)
        self.latent_dim = int(latent_dim)
        self.hidden_dim = int(hidden_dim)

        x_dim = self.raw_dim + self.z_body_dim

        # Learnable per-dimension attention gate (initialized uniformly to 1.0 — zero
        # hardcoding of which sensory/body channels matter; experience learns which
        # channels predict real consequences and silences surface distractors).
        self.attn_dim_scale = nn.Parameter(torch.ones(x_dim, dtype=torch.float32))
        self.proj_linear = nn.Linear(x_dim, latent_dim, bias=False)

        # Query & Key residual MLPs initialized identically for clean cold-start similarity.
        self.query_net = nn.Sequential(
            nn.Linear(x_dim, hidden_dim),
            nn.LayerNorm(hidden_dim),
            nn.SiLU(),
            nn.Linear(hidden_dim, latent_dim),
        )
        self.key_net = nn.Sequential(
            nn.Linear(x_dim, hidden_dim),
            nn.LayerNorm(hidden_dim),
            nn.SiLU(),
            nn.Linear(hidden_dim, latent_dim),
        )
        nn.init.zeros_(self.query_net[-1].weight)
        nn.init.zeros_(self.query_net[-1].bias)
        self.key_net.load_state_dict(self.query_net.state_dict())

        # Value encoder maps witnessed (raw, z_body, outcome) -> continuous memory vector.
        self.val_net = nn.Sequential(
            nn.Linear(x_dim + self.outcome_dim, hidden_dim),
            nn.LayerNorm(hidden_dim),
            nn.SiLU(),
            nn.Linear(hidden_dim, latent_dim),
        )

        # Learned salience bias replacing hardcoded time-decay / tier rules.
        self.salience_net = nn.Sequential(
            nn.Linear(latent_dim + 2, 48),
            nn.LayerNorm(48),
            nn.SiLU(),
            nn.Linear(48, 1),
        )
        # Initialize salience near zero so cold-start relies cleanly on similarity.
        nn.init.zeros_(self.salience_net[-1].weight)
        nn.init.zeros_(self.salience_net[-1].bias)

        # Learnable temperature initialized at tau = 0.20 (bounded to [0.05, 1.0]).
        self.log_tau = nn.Parameter(torch.tensor(math.log(0.20), dtype=torch.float32))
        # Learnable gate for direct recalled-outcome skip path (init sigmoid(0)=0.5).
        self.copy_gate_logit = nn.Parameter(torch.tensor(0.0, dtype=torch.float32))

        # Independent context-only baseline predictor.
        self.base_net = nn.Sequential(
            nn.Linear(x_dim, hidden_dim),
            nn.LayerNorm(hidden_dim),
            nn.SiLU(),
            nn.Linear(hidden_dim, hidden_dim),
            nn.SiLU(),
            nn.Linear(hidden_dim, self.outcome_dim),
        )

        # Memory-dependent residual correction network (init near zero so initial
        # gradients flow cleanly through the direct value-copy path).
        self.residual_net = nn.Sequential(
            nn.Linear(x_dim + latent_dim, hidden_dim),
            nn.LayerNorm(hidden_dim),
            nn.SiLU(),
            nn.Linear(hidden_dim, hidden_dim),
            nn.SiLU(),
            nn.Linear(hidden_dim, self.outcome_dim),
        )
        nn.init.zeros_(self.residual_net[-1].weight)
        nn.init.zeros_(self.residual_net[-1].bias)

    @property
    def tau(self) -> torch.Tensor:
        return torch.exp(self.log_tau).clamp(0.05, 1.0)

    def _gated_x(self, x: torch.Tensor) -> torch.Tensor:
        return x * F.softplus(self.attn_dim_scale)

    def encode_query(self, x: torch.Tensor) -> torch.Tensor:
        gx = self._gated_x(x)
        return F.normalize(self.proj_linear(gx) + 0.5 * self.query_net(gx), dim=-1, eps=1e-6)

    def encode_candidates(
        self,
        cand_x: torch.Tensor,
        cand_outcomes: torch.Tensor,
        cand_age_util: torch.Tensor,
    ) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
        gx = self._gated_x(cand_x)
        keys = F.normalize(self.proj_linear(gx) + 0.5 * self.key_net(gx), dim=-1, eps=1e-6)
        vals = self.val_net(torch.cat([cand_x, cand_outcomes], dim=-1))
        sal_in = torch.cat([keys, cand_age_util], dim=-1)
        salience = 2.0 * torch.tanh(self.salience_net(sal_in).squeeze(-1))
        return keys, vals, salience

    def memory_correction(
        self,
        x: torch.Tensor,
        m_vec: torch.Tensor,
        y_recalled: torch.Tensor | None = None,
        baseline_det: torch.Tensor | None = None,
    ) -> torch.Tensor:
        zeros = torch.zeros_like(m_vec)
        nl_corr = self.residual_net(torch.cat([x, m_vec], dim=-1)) - self.residual_net(
            torch.cat([x, zeros], dim=-1)
        )
        if y_recalled is None:
            return nl_corr
        gate = torch.sigmoid(self.copy_gate_logit)
        # Residual value copy: (y_recalled - baseline_det) avoids double-counting
        # when baseline already fits stationary outcomes, while preserving full
        # first-order gradients when history resolves what baseline cannot predict.
        delta_y = y_recalled if baseline_det is None else (y_recalled - baseline_det)
        return gate * delta_y + nl_corr

    def forward_read(
        self,
        x: torch.Tensor,
        cand_x: torch.Tensor | None,
        cand_outcomes: torch.Tensor | None,
        cand_age_util: torch.Tensor | None,
        *,
        drop_mask: torch.Tensor | None = None,
        precision_scale: float = 1.0,
    ) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor, torch.Tensor | None]:
        baseline = self.base_net(x)
        if cand_x is None or cand_x.shape[0] == 0:
            m_vec = torch.zeros(self.latent_dim, dtype=x.dtype, device=x.device)
            correction = torch.zeros_like(baseline)
            return baseline, correction, m_vec, None

        q = self.encode_query(x)
        keys, vals, salience = self.encode_candidates(cand_x, cand_outcomes, cand_age_util)
        p_scale = float(max(0.5, min(2.0, precision_scale if math.isfinite(precision_scale) else 1.0)))
        eff_tau = torch.clamp(self.tau / p_scale, 0.05, 1.0)
        logits = torch.matmul(keys, q) / eff_tau + salience
        if drop_mask is not None and bool(drop_mask.any()):
            logits = logits.masked_fill(drop_mask, -1e9)
        weights = torch.softmax(logits, dim=0)
        m_vec = torch.matmul(weights, vals)
        y_recalled = torch.matmul(weights, cand_outcomes)
        correction = self.memory_correction(x, m_vec, y_recalled, baseline.detach())
        return baseline, correction, m_vec, weights


class PlasticHippocampus:
    """Stateful plastic associative memory organ with online & sleep plasticity."""

    def __init__(
        self,
        raw_dim: int = DEFAULT_RAW_DIM,
        z_body_dim: int = DEFAULT_Z_BODY_DIM,
        outcome_dim: int = DEFAULT_OUTCOME_DIM,
        latent_dim: int = MEMORY_LATENT_DIM,
        hidden_dim: int = 96,
        lr: float = 3e-3,
        max_traces: int = 512,
        max_replay: int = 1024,
        candidate_dropout: float = 0.15,
        seed: int | None = None,
    ) -> None:
        if seed is not None:
            torch.manual_seed(int(seed))
            np.random.seed(int(seed))
        self.raw_dim = int(raw_dim)
        self.z_body_dim = int(z_body_dim)
        self.outcome_dim = int(outcome_dim)
        self.latent_dim = int(latent_dim)
        self.hidden_dim = int(hidden_dim)
        self.lr = float(lr)
        self.max_traces = int(max_traces)
        self.max_replay = int(max_replay)
        self.candidate_dropout = float(candidate_dropout)
        self.sensor_schema_version = SENSOR_SCHEMA_VERSION

        self.model = _AssociativeModule(
            raw_dim=self.raw_dim,
            z_body_dim=self.z_body_dim,
            outcome_dim=self.outcome_dim,
            latent_dim=self.latent_dim,
            hidden_dim=self.hidden_dim,
        )
        # Separate optimizers so base_net and memory pathway train cleanly without interference.
        base_params = list(self.model.base_net.parameters())
        base_ids = {id(p) for p in base_params}
        mem_params = [p for p in self.model.parameters() if id(p) not in base_ids]
        self.opt_base = torch.optim.AdamW(base_params, lr=self.lr, weight_decay=1e-4)
        self.opt_mem = torch.optim.AdamW(mem_params, lr=self.lr, weight_decay=1e-4)

        self.traces: list[MemoryTrace] = []
        self.replay_buffer: list[MemoryEpisode] = []
        self.total_updates: int = 0
        self.total_consolidations: int = 0
        self.archived_trace_count: int = 0
        self.archive_path: Path | None = None
        self.ema_loss_base: float = 0.0
        self.ema_loss_mem: float = 0.0
        self.ema_memory_gain: float = 0.0
        self._last_ts: float = 0.0
        self._rng = np.random.default_rng(seed if seed is not None else 1337)

    def _eligible_traces(
        self,
        now_ts: float,
        candidates: Sequence[MemoryTrace] | None = None,
    ) -> list[MemoryTrace]:
        pool = self.traces if candidates is None else list(candidates)
        return [tr for tr in pool if float(tr.timestamp) < float(now_ts)]

    def _pack_candidates(
        self,
        eligible: Sequence[MemoryTrace],
        now_ts: float,
        *,
        z_encoder=None,
    ) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
        cand_x = np.stack(
            [
                np.concatenate(
                    [
                        _to_fixed_vec(tr.raw_vec, self.raw_dim),
                        _to_fixed_vec(
                            z_encoder(tr.raw_vec) if callable(z_encoder) else tr.z_body,
                            self.z_body_dim,
                        ),
                    ],
                    axis=0,
                )
                for tr in eligible
            ],
            axis=0,
        )
        cand_out = np.stack(
            [_to_fixed_vec(tr.outcome, self.outcome_dim) for tr in eligible],
            axis=0,
        )
        cand_au = np.stack(
            [
                np.array(
                    [
                        math.log1p(max(0.0, float(now_ts) - float(tr.timestamp))) / 12.0,
                        float(np.clip(tr.utility_ema, -1.0, 1.0)),
                    ],
                    dtype=np.float32,
                )
                for tr in eligible
            ],
            axis=0,
        )
        return (
            torch.from_numpy(cand_x.astype(np.float32)),
            torch.from_numpy(cand_out.astype(np.float32)),
            torch.from_numpy(cand_au.astype(np.float32)),
        )

    def store_trace(self, trace: MemoryTrace) -> None:
        """Append a witnessed trace without mutating prior entries."""
        clean = MemoryTrace(
            trace_id=str(trace.trace_id),
            raw_vec=_to_fixed_vec(trace.raw_vec, self.raw_dim),
            z_body=_to_fixed_vec(trace.z_body, self.z_body_dim),
            outcome=_to_fixed_vec(trace.outcome, self.outcome_dim),
            timestamp=float(trace.timestamp),
            utility_ema=float(np.clip(trace.utility_ema, -1.0, 1.0)),
            access_count=int(trace.access_count),
            metadata=dict(trace.metadata or {}),
        )
        self.traces.append(clean)
        if len(self.traces) > self.max_traces:
            # Never delete history: demote lowest-utility older traces out of the
            # fast attention window into an append-only archive sidecar when configured.
            half = self.max_traces // 2
            recent = self.traces[-half:]
            older = self.traces[:-half]
            older.sort(key=lambda t: (t.utility_ema, t.timestamp), reverse=True)
            keep_older = self.max_traces - len(recent)
            demoted = older[keep_older:]
            if demoted:
                self._archive_demoted_traces(demoted)
            kept = older[:keep_older] + recent
            kept.sort(key=lambda t: t.timestamp)
            self.traces = kept

    def _archive_demoted_traces(self, demoted: Sequence[MemoryTrace]) -> None:
        self.archived_trace_count += len(demoted)
        if self.archive_path is None:
            return
        import json as _json

        self.archive_path.parent.mkdir(parents=True, exist_ok=True)
        with self.archive_path.open("a", encoding="utf-8") as fh:
            for tr in demoted:
                fh.write(
                    _json.dumps(
                        {
                            "trace_id": tr.trace_id,
                            "timestamp": tr.timestamp,
                            "utility_ema": tr.utility_ema,
                            "access_count": tr.access_count,
                            "raw_vec": tr.raw_vec.tolist(),
                            "outcome": tr.outcome.tolist(),
                            "metadata": tr.metadata,
                        },
                        separators=(",", ":"),
                    )
                    + "\n"
                )

    @torch.no_grad()
    def predict_and_attend(
        self,
        raw_vec: Sequence[float] | np.ndarray,
        z_body: Sequence[float] | np.ndarray,
        *,
        now_ts: float | None = None,
        candidates: Sequence[MemoryTrace] | None = None,
        z_encoder=None,
        precision_scale: float = 1.0,
    ) -> MemoryReadout:
        """Run inference strictly over traces with timestamp < now_ts."""
        ts = float(time.time() if now_ts is None else now_ts)
        x_np = np.concatenate(
            [_to_fixed_vec(raw_vec, self.raw_dim), _to_fixed_vec(z_body, self.z_body_dim)],
            axis=0,
        )
        x_t = torch.from_numpy(x_np)
        eligible = self._eligible_traces(ts, candidates=candidates)
        if not eligible:
            base, corr, m_vec, _ = self.model.forward_read(x_t, None, None, None)
            base_np = base.numpy().copy()
            corr_np = corr.numpy().copy()
            return MemoryReadout(
                baseline=base_np,
                correction=corr_np,
                y_hat=(base_np + corr_np).copy(),
                m_vec=m_vec.numpy().copy(),
                ranked_ids=[],
                attention_weights=[],
                candidate_ids=[],
                entropy=0.0,
            )

        cand_x, cand_out, cand_au = self._pack_candidates(eligible, ts, z_encoder=z_encoder)
        base, corr, m_vec, weights = self.model.forward_read(
            x_t, cand_x, cand_out, cand_au, precision_scale=precision_scale
        )
        w_np = weights.numpy()
        order = np.argsort(-w_np)
        ranked_ids = [eligible[int(i)].trace_id for i in order]
        ranked_w = [float(w_np[int(i)]) for i in order]
        ent = float(-np.sum(w_np * np.log(np.clip(w_np, 1e-9, 1.0))))
        base_np = base.numpy().copy()
        corr_np = corr.numpy().copy()
        return MemoryReadout(
            baseline=base_np,
            correction=corr_np,
            y_hat=(base_np + corr_np).copy(),
            m_vec=m_vec.numpy().copy(),
            ranked_ids=ranked_ids,
            attention_weights=ranked_w,
            candidate_ids=[tr.trace_id for tr in eligible],
            entropy=ent,
        )

    def _train_step_on_episode(
        self,
        raw_vec: np.ndarray,
        z_body: np.ndarray,
        actual_outcome: np.ndarray,
        timestamp: float,
        eligible: Sequence[MemoryTrace],
        *,
        update_loo_utility: bool = False,
        z_encoder=None,
        precision_scale: float = 1.0,
    ) -> tuple[float, float, float, str | None, float]:
        x_np = np.concatenate(
            [_to_fixed_vec(raw_vec, self.raw_dim), _to_fixed_vec(z_body, self.z_body_dim)],
            axis=0,
        )
        y_np = _to_fixed_vec(actual_outcome, self.outcome_dim)
        x_t = torch.from_numpy(x_np)
        y_t = torch.from_numpy(y_np)

        if not eligible:
            with torch.no_grad():
                pre_base = float(F.mse_loss(self.model.base_net(x_t), y_t).item())
            self.opt_base.zero_grad(set_to_none=True)
            loss_base = F.mse_loss(self.model.base_net(x_t), y_t)
            loss_base.backward()
            torch.nn.utils.clip_grad_norm_(self.model.base_net.parameters(), 2.0)
            self.opt_base.step()
            return pre_base, pre_base, 0.0, None, 0.0

        cand_x, cand_out, cand_au = self._pack_candidates(eligible, timestamp, z_encoder=z_encoder)

        # 0. Honest PRE-UPDATE evaluation & exact Leave-One-Out counterfactual utility
        # (measured strictly BEFORE any gradient update on this transition!).
        with torch.no_grad():
            base_eval, corr_all, _, w_eval = self.model.forward_read(
                x_t, cand_x, cand_out, cand_au, drop_mask=None, precision_scale=precision_scale
            )
            pre_loss_base = float(F.mse_loss(base_eval, y_t).item())
            pre_loss_mem = float(F.mse_loss(base_eval + corr_all, y_t).item())
            corr_norm = float(torch.linalg.vector_norm(corr_all).item())
            w_np = w_eval.numpy()
            ent = float(-np.sum(w_np * np.log(np.clip(w_np, 1e-9, 1.0))))
            top_id = eligible[int(np.argmax(w_np))].trace_id

            if update_loo_utility and len(eligible) >= 2:
                _, vals, _ = self.model.encode_candidates(cand_x, cand_out, cand_au)
                top_k = torch.argsort(w_eval, descending=True)[: min(6, len(eligible))]
                for idx_t in top_k:
                    idx = int(idx_t.item())
                    rem = w_eval.clone()
                    rem[idx] = 0.0
                    rem_sum = float(rem.sum().item())
                    if rem_sum <= 1e-7:
                        m_loo = torch.zeros(self.latent_dim, dtype=x_t.dtype)
                        y_loo = torch.zeros(self.outcome_dim, dtype=x_t.dtype)
                    else:
                        rem = rem / rem_sum
                        m_loo = torch.matmul(rem, vals)
                        y_loo = torch.matmul(rem, cand_out)
                    corr_loo = self.model.memory_correction(x_t, m_loo, y_loo, base_eval)
                    loss_loo = float(F.mse_loss(base_eval + corr_loo, y_t).item())
                    gain_i = float(np.clip(loss_loo - pre_loss_mem, -1.0, 1.0))
                    tr = eligible[idx]
                    tr.utility_ema = float(np.clip(0.85 * tr.utility_ema + 0.15 * gain_i, -1.0, 1.0))
                    tr.access_count += 1

        # 1. Context-only baseline step.
        self.opt_base.zero_grad(set_to_none=True)
        base_pred = self.model.base_net(x_t)
        loss_base = F.mse_loss(base_pred, y_t)
        loss_base.backward()
        torch.nn.utils.clip_grad_norm_(self.model.base_net.parameters(), 2.0)
        self.opt_base.step()

        # Modest randomized candidate dropout during training to prevent attention collapse.
        drop_mask = None
        if len(eligible) >= 4 and self.candidate_dropout > 0.0:
            raw_drop = self._rng.random(len(eligible)) < self.candidate_dropout
            if not raw_drop.all():
                drop_mask = torch.from_numpy(raw_drop)

        # 2. Memory-pathway step strictly on residual over detached baseline.
        self.opt_mem.zero_grad(set_to_none=True)
        with torch.no_grad():
            base_det = self.model.base_net(x_t)
        _, corr, _, _ = self.model.forward_read(
            x_t, cand_x, cand_out, cand_au, drop_mask=drop_mask, precision_scale=precision_scale
        )
        y_mem = base_det + corr
        loss_mem = F.mse_loss(y_mem, y_t)
        loss_mem.backward()
        mem_params = [p for group in self.opt_mem.param_groups for p in group["params"]]
        torch.nn.utils.clip_grad_norm_(mem_params, 2.0)
        self.opt_mem.step()

        return pre_loss_base, pre_loss_mem, ent, top_id, corr_norm

    def observe_transition(
        self,
        *,
        trace_id: str,
        raw_vec: Sequence[float] | np.ndarray,
        z_body: Sequence[float] | np.ndarray,
        actual_outcome: Sequence[float] | np.ndarray,
        timestamp: float | None = None,
        metadata: dict | None = None,
        train_steps: int = 2,
        z_encoder=None,
        precision_scale: float = 1.0,
    ) -> HippocampusUpdateReport:
        """Online learning step with strict temporal causality (predict/update BEFORE store)."""
        raw_ts = float(time.time() if timestamp is None else timestamp)
        # Guard against NTP backwards clock steps breaking temporal eligibility ordering.
        ts = max(raw_ts, self._last_ts + 1e-4) if self._last_ts > 0.0 and timestamp is None else raw_ts
        self._last_ts = max(self._last_ts, ts)
        raw_arr = _to_fixed_vec(raw_vec, self.raw_dim)
        z_arr = _to_fixed_vec(z_body, self.z_body_dim)
        y_arr = _to_fixed_vec(actual_outcome, self.outcome_dim)

        # Freeze strictly earlier eligible snapshot BEFORE seeing this transition in memory.
        eligible = self._eligible_traces(ts)

        # Capture honest out-of-sample pre-update losses from step 0 only.
        pre_loss_base = 0.0
        pre_loss_mem = 0.0
        ent = 0.0
        top_id: str | None = None
        corr_norm = 0.0
        n_steps = max(1, int(train_steps))
        for step_idx in range(n_steps):
            lb, lm, e_val, tid, cn = self._train_step_on_episode(
                raw_arr,
                z_arr,
                y_arr,
                ts,
                eligible,
                update_loo_utility=(step_idx == 0),
                z_encoder=z_encoder,
                precision_scale=precision_scale,
            )
            if step_idx == 0:
                pre_loss_base, pre_loss_mem, ent, top_id, corr_norm = lb, lm, e_val, tid, cn

        gain = pre_loss_base - pre_loss_mem
        self.total_updates += 1
        alpha = 1.0 if self.total_updates == 1 else 0.1
        self.ema_loss_base = (1.0 - alpha) * self.ema_loss_base + alpha * pre_loss_base
        self.ema_loss_mem = (1.0 - alpha) * self.ema_loss_mem + alpha * pre_loss_mem
        self.ema_memory_gain = (1.0 - alpha) * self.ema_memory_gain + alpha * gain

        # Store transition AFTER scoring & updating (zero leakage).
        self.store_trace(
            MemoryTrace(
                trace_id=trace_id,
                raw_vec=raw_arr,
                z_body=z_arr,
                outcome=y_arr,
                timestamp=ts,
                metadata=dict(metadata or {}),
            )
        )
        self.replay_buffer.append(
            MemoryEpisode(
                raw_vec=raw_arr,
                z_body=z_arr,
                actual_outcome=y_arr,
                timestamp=ts,
            )
        )
        if len(self.replay_buffer) > self.max_replay:
            self.replay_buffer = self.replay_buffer[-self.max_replay :]

        return HippocampusUpdateReport(
            loss_base=pre_loss_base,
            loss_mem=pre_loss_mem,
            memory_gain=gain,
            num_candidates=len(eligible),
            entropy=ent,
            total_updates=self.total_updates,
            top_trace_id=top_id,
            correction_norm=corr_norm,
        )

    def consolidate(self, steps: int = 24, *, z_encoder=None) -> HippocampusSleepReport:
        """Sleep replay over stored episodes with reconstructed historical eligibility."""
        if len(self.replay_buffer) < 4 or len(self.traces) < 3:
            return HippocampusSleepReport(
                steps=0,
                samples_replayed=0,
                loss_before=self.ema_loss_mem,
                loss_after=self.ema_loss_mem,
                total_consolidations=self.total_consolidations,
            )

        # Only replay episodes that actually had >= 2 earlier traces at the time they occurred.
        replayable = [
            ep for ep in self.replay_buffer if len(self._eligible_traces(ep.timestamp)) >= 2
        ]
        if not replayable:
            return HippocampusSleepReport(
                steps=0,
                samples_replayed=0,
                loss_before=self.ema_loss_mem,
                loss_after=self.ema_loss_mem,
                total_consolidations=self.total_consolidations,
            )

        n_steps = max(1, int(steps))
        eval_sample = replayable[-min(16, len(replayable)) :]

        def _eval_loss() -> float:
            losses = []
            for ep in eval_sample:
                q_z = z_encoder(ep.raw_vec) if callable(z_encoder) else ep.z_body
                pred = self.predict_and_attend(
                    ep.raw_vec, q_z, now_ts=ep.timestamp, z_encoder=z_encoder
                )
                losses.append(float(np.mean((pred.y_hat - ep.actual_outcome) ** 2)))
            return float(np.mean(losses)) if losses else 0.0

        loss_before = _eval_loss()
        for _ in range(n_steps):
            ep = replayable[int(self._rng.integers(0, len(replayable)))]
            eligible = self._eligible_traces(ep.timestamp)
            q_z = z_encoder(ep.raw_vec) if callable(z_encoder) else ep.z_body
            self._train_step_on_episode(
                ep.raw_vec,
                q_z,
                ep.actual_outcome,
                ep.timestamp,
                eligible,
                update_loo_utility=False,
                z_encoder=z_encoder,
            )
        loss_after = _eval_loss()
        self.total_consolidations += 1
        return HippocampusSleepReport(
            steps=n_steps,
            samples_replayed=n_steps,
            loss_before=loss_before,
            loss_after=loss_after,
            total_consolidations=self.total_consolidations,
        )

    @torch.no_grad()
    def rank_external_candidates(
        self,
        query_raw_vec: Sequence[float] | np.ndarray,
        z_body: Sequence[float] | np.ndarray,
        candidates: Sequence[tuple[str, Sequence[float] | np.ndarray, float]],
        *,
        now_ts: float | None = None,
    ) -> list[tuple[str, float]]:
        """Rank arbitrary external memory candidates (id, vec, timestamp) using Maez's
        learned associative query/key/salience geometry (no hardcoded categories)."""
        if not candidates:
            return []
        ts = float(time.time() if now_ts is None else now_ts)
        util_by_id = {tr.trace_id: tr.utility_ema for tr in self.traces}
        z_by_id = {tr.trace_id: tr.z_body for tr in self.traces}
        out_by_id = {tr.trace_id: tr.outcome for tr in self.traces}
        z_default = _to_fixed_vec(z_body, self.z_body_dim)
        zero_out = np.zeros(self.outcome_dim, dtype=np.float32)

        temp_traces = [
            MemoryTrace(
                trace_id=str(cid),
                raw_vec=_to_fixed_vec(vec, self.raw_dim),
                z_body=z_by_id.get(str(cid), z_default),
                outcome=out_by_id.get(str(cid), zero_out),
                timestamp=min(float(cts), ts - 1e-3),
                utility_ema=util_by_id.get(str(cid), 0.0),
            )
            for cid, vec, cts in candidates
        ]
        readout = self.predict_and_attend(
            query_raw_vec, z_body, now_ts=ts, candidates=temp_traces
        )
        return list(zip(readout.ranked_ids, readout.attention_weights, strict=True))

    def snapshot_stats(self) -> dict:
        return {
            "total_updates": self.total_updates,
            "total_consolidations": self.total_consolidations,
            "trace_count": len(self.traces),
            "archived_trace_count": self.archived_trace_count,
            "replay_count": len(self.replay_buffer),
            "ema_loss_base": round(self.ema_loss_base, 5),
            "ema_loss_mem": round(self.ema_loss_mem, 5),
            "ema_memory_gain": round(self.ema_memory_gain, 5),
            "tau": round(float(self.model.tau.item()), 4),
            "latent_dim": self.latent_dim,
        }

    def save(self, path: str | Path) -> None:
        dest = Path(path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema_version": 1,
            "sensor_schema_version": self.sensor_schema_version,
            "config": {
                "raw_dim": self.raw_dim,
                "z_body_dim": self.z_body_dim,
                "outcome_dim": self.outcome_dim,
                "latent_dim": self.latent_dim,
                "hidden_dim": self.hidden_dim,
                "lr": self.lr,
                "max_traces": self.max_traces,
                "max_replay": self.max_replay,
                "candidate_dropout": self.candidate_dropout,
            },
            "model_state": self.model.state_dict(),
            "opt_base_state": self.opt_base.state_dict(),
            "opt_mem_state": self.opt_mem.state_dict(),
            "stats": {
                "total_updates": self.total_updates,
                "total_consolidations": self.total_consolidations,
                "archived_trace_count": self.archived_trace_count,
                "ema_loss_base": self.ema_loss_base,
                "ema_loss_mem": self.ema_loss_mem,
                "ema_memory_gain": self.ema_memory_gain,
                "last_ts": self._last_ts,
            },
            "traces": [
                {
                    "trace_id": tr.trace_id,
                    "raw_vec": tr.raw_vec.tolist(),
                    "z_body": tr.z_body.tolist(),
                    "outcome": tr.outcome.tolist(),
                    "timestamp": tr.timestamp,
                    "utility_ema": tr.utility_ema,
                    "access_count": tr.access_count,
                    "metadata": tr.metadata,
                }
                for tr in self.traces
            ],
            "replay_buffer": [
                {
                    "raw_vec": ep.raw_vec.tolist(),
                    "z_body": ep.z_body.tolist(),
                    "actual_outcome": ep.actual_outcome.tolist(),
                    "timestamp": ep.timestamp,
                }
                for ep in self.replay_buffer
            ],
        }
        fd, tmp_name = tempfile.mkstemp(prefix=".membrain_", suffix=".pt", dir=str(dest.parent))
        os.close(fd)
        try:
            torch.save(payload, tmp_name)
            os.replace(tmp_name, dest)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

    @classmethod
    def load(cls, path: str | Path) -> PlasticHippocampus:
        data = torch.load(str(path), map_location="cpu", weights_only=False)
        cfg = data["config"]
        inst = cls(
            raw_dim=cfg["raw_dim"],
            z_body_dim=cfg["z_body_dim"],
            outcome_dim=cfg["outcome_dim"],
            latent_dim=cfg["latent_dim"],
            hidden_dim=cfg["hidden_dim"],
            lr=cfg["lr"],
            max_traces=cfg["max_traces"],
            max_replay=cfg["max_replay"],
            candidate_dropout=cfg["candidate_dropout"],
        )
        # Missing sensor_schema_version in legacy checkpoints means schema v1.
        inst.sensor_schema_version = int(data.get("sensor_schema_version", 1))
        inst.model.load_state_dict(data["model_state"])
        inst.opt_base.load_state_dict(data["opt_base_state"])
        inst.opt_mem.load_state_dict(data["opt_mem_state"])
        st = data.get("stats") or {}
        inst.total_updates = int(st.get("total_updates", 0))
        inst.total_consolidations = int(st.get("total_consolidations", 0))
        inst.archived_trace_count = int(st.get("archived_trace_count", 0))
        inst.ema_loss_base = float(st.get("ema_loss_base", 0.0))
        inst.ema_loss_mem = float(st.get("ema_loss_mem", 0.0))
        inst.ema_memory_gain = float(st.get("ema_memory_gain", 0.0))
        inst._last_ts = float(st.get("last_ts", 0.0))
        inst._rng = np.random.default_rng(1337 + inst.total_updates)
        inst.traces = [
            MemoryTrace(
                trace_id=str(item["trace_id"]),
                raw_vec=np.asarray(item["raw_vec"], dtype=np.float32),
                z_body=np.asarray(item["z_body"], dtype=np.float32),
                outcome=np.asarray(item["outcome"], dtype=np.float32),
                timestamp=float(item["timestamp"]),
                utility_ema=float(item.get("utility_ema", 0.0)),
                access_count=int(item.get("access_count", 0)),
                metadata=dict(item.get("metadata") or {}),
            )
            for item in data.get("traces", [])
        ]
        inst.replay_buffer = [
            MemoryEpisode(
                raw_vec=np.asarray(item["raw_vec"], dtype=np.float32),
                z_body=np.asarray(item["z_body"], dtype=np.float32),
                actual_outcome=np.asarray(item["actual_outcome"], dtype=np.float32),
                timestamp=float(item["timestamp"]),
            )
            for item in data.get("replay_buffer", [])
        ]
        return inst
