"""Organ #5 — Global Wordless Continuous Neuromodulator (Phase 3b Pass 2, POLICY_VERSION = 3).

A lightweight CPU-only PyTorch continuous Gaussian contextual bandit that maps
an immutable 40-D wordless internal state vector (captured strictly BEFORE
inference from a lock-free cached snapshot — zero English text, zero prompt
hashes, zero post-call leakage) into TWO coordinated continuous outputs:

1. Continuous Cortical Controller (`40 -> 64 -> 32` trunk -> `μ(s), σ(s)` +
   independent critic baseline `V_φ(s)`):
   - Replaces preset 3-button menus with continuous baseline-centered sigmoid
     controls over wide engineering operating domains:
       * `temperature ∈ [0.0, 1.5]` (neutral = exact caller default)
       * `top_p       ∈ [0.10, 1.0]` (neutral = 0.95)
       * `min_p       ∈ [0.0, 0.40]` (neutral = 0.05)
   - Neutral / shadow / randomized control episodes (~20%) bypass transformation
     completely and preserve exact original wire bytes (`top_p=None, min_p=None`).
   - Trained via score-function Gaussian contextual bandit with detached latent
     samples, independent critic baseline `V_φ(s)`, bounded likelihood ratio,
     analytic Gaussian KL trust region (`KL <= 0.01`), and adaptive survival
     pullback/suspension if modulated failures exceed concurrent defaults.
   - `owner_reply` stays strictly observation-only (ADR 0024; zero pre-call DB
     fsync, zero modulation, zero training). Planner/background generation budgets,
     `max_iters`, `think`, prompt text, and permissions remain untouched.

2. Continuous Multi-Organ Broadcast Head (`40 -> 32 -> (μ, log_σ)`):
   - Baseline-centered sigmoid in log-gain space spanning survival-only bounds
     `[0.1x, 8.0x]` (`u = 0 -> exact 1.0x`), with randomized neutral `1.0x`
     control steps (~20%) to verify causal benefit against ordinary learning.
   - Strictly separated out-of-sample credit assignment & baselines:
       * `motor`       (`_ema_motor_err`)  -> channels `(0=arousal, 2=plasticity)`
       * `cortex`      (`_ema_cortex_err`) -> channel  `(2=plasticity)` ONLY
       * `hippocampus` (`_ema_hippo_gain`) -> channel  `(1=precision)` ONLY

Durability & Ruling #6 guarantees:
- Append-only SQLite companion tables (`policy_epochs`, `continuous_decisions`,
  `continuous_outcomes`, `continuous_feedback`) with WAL + `PRAGMA synchronous=FULL`
  and immutable `BEFORE UPDATE`/`BEFORE DELETE` triggers.
- Canonical little-endian float32 BLOB storage (`<f4`); live training consumes
  the exact persisted float32 bytes so uninterrupted training, crash-recovery
  reconciliation, and cold `rebuild_from_ledger()` produce bit-exact weights.
- Legacy v2 tables and checkpoints are preserved / archived non-destructively
  (Decision 12). Single-writer guard + advisory `flock` prevent clobbering.
"""

from __future__ import annotations

from contextlib import contextmanager
import copy
from dataclasses import dataclass
import fcntl
import json
import logging
import math
import os
from pathlib import Path
import sqlite3
import sys
import threading
import time
import uuid
from typing import Iterator, Sequence

import numpy as np
import torch
from torch import nn
import torch.nn.functional as F

from core.plastic.senses import SENSOR_SCHEMA_VERSION

logger = logging.getLogger(__name__)

NEUROMOD_STATE_DIM = 40
POLICY_VERSION = 3
SURFACES = ("daemon_cycle", "tool_planner", "owner_reply")

# Wide continuous cortical control domains (engineering domains, not preset buttons).
TEMP_BOUNDS = (0.0, 1.5)
TOP_P_BOUNDS = (0.10, 1.0)
MIN_P_BOUNDS = (0.0, 0.40)
DEFAULT_TOP_P = 0.95
DEFAULT_MIN_P = 0.05

# Wide survival-only continuous organ gain domain (protected downstream by AdamW rollback).
GAIN_MIN = 0.1
GAIN_MAX = 8.0

# Adaptive survival pullback thresholds vs concurrent exact-default control episodes.
MIN_CTRL_SURVIVAL = 4
MIN_MOD_SURVIVAL = 6
PULLBACK_EXCESS_FAIL = 0.15
SUSPEND_EXCESS_FAIL = 0.35

# Latent log-std numerical sanity clamp: std in [~0.018, ~1.5]
LOG_STD_MIN = -4.0
LOG_STD_MAX = 0.40
INIT_ACTOR_STD = 0.12
INIT_BROADCAST_STD = 0.15

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_STATE_DIR = Path(os.environ.get("MAEZ_HOME") or REPO_ROOT) / "memory" / "plastic"


def _read_boot_id() -> str:
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text(encoding="utf-8").strip()
    except OSError:
        return f"fallback-{uuid.uuid4().hex[:12]}"


_BOOT_ID = _read_boot_id()


def _is_writer_process(state_dir: Path) -> bool:
    """Single-writer guard for the live shared state dir; isolated temp dirs always write."""
    try:
        if state_dir.resolve() != DEFAULT_STATE_DIR.resolve():
            return True
    except OSError:
        return True
    if os.environ.get("MAEZ_NEUROMOD_ALLOW_WRITER", "").strip() == "1":
        return True
    main_mod = sys.modules.get("__main__")
    main_file = str(getattr(main_mod, "__file__", "") or "")
    return "maez_daemon.py" in main_file


def _clip01(v: float) -> float:
    return float(max(0.0, min(1.0, v)))


def _is_finite_number(v: object) -> bool:
    if isinstance(v, bool):
        return True
    try:
        return math.isfinite(float(v))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return False


def _pack_f32(arr: Sequence[float] | np.ndarray) -> bytes:
    return np.asarray(arr, dtype="<f4").ravel().tobytes()


def _unpack_f32(blob: bytes, n: int) -> np.ndarray:
    return np.frombuffer(blob, dtype="<f4").copy().reshape(n).astype(np.float32)


def _roundtrip_f32(arr: Sequence[float] | np.ndarray, n: int) -> np.ndarray:
    return _unpack_f32(_pack_f32(arr), n)


def _sigmoid(z: float) -> float:
    zc = max(-20.0, min(20.0, float(z)))
    return 1.0 / (1.0 + math.exp(-zc))


def latent_to_control(u: float, base: float, lo: float, hi: float) -> float:
    """Baseline-centered sigmoid transform: u=0 maps to exact `base`, spans (lo, hi)."""
    span = max(1e-6, float(hi) - float(lo))
    p0 = min(1.0 - 1e-4, max(1e-4, (float(base) - float(lo)) / span))
    bias = math.log(p0 / (1.0 - p0))
    return float(float(lo) + span * _sigmoid(bias + float(u)))


def latent_to_gain(u: float, lo: float = GAIN_MIN, hi: float = GAIN_MAX) -> float:
    """Baseline-centered sigmoid in log-gain space: u=0 maps to exact 1.0x."""
    ll = math.log(float(lo))
    lh = math.log(float(hi))
    span = max(1e-6, lh - ll)
    p0 = min(1.0 - 1e-4, max(1e-4, (-ll) / span))
    bias = math.log(p0 / (1.0 - p0))
    return float(math.exp(ll + span * _sigmoid(bias + float(u))))


def _gaussian_log_prob_per_dim(
    u: torch.Tensor, mu: torch.Tensor, std: torch.Tensor
) -> torch.Tensor:
    var = std * std + 1e-12
    return -0.5 * (((u - mu) ** 2) / var + 2.0 * torch.log(std + 1e-8) + math.log(2.0 * math.pi))


def _gaussian_kl(
    mu_old: torch.Tensor,
    std_old: torch.Tensor,
    mu_new: torch.Tensor,
    std_new: torch.Tensor,
) -> float:
    var_old = std_old * std_old + 1e-12
    var_new = std_new * std_new + 1e-12
    kl = 0.5 * torch.sum(
        2.0 * torch.log((std_new + 1e-8) / (std_old + 1e-8))
        + (var_old + (mu_old - mu_new) ** 2) / var_new
        - 1.0
    )
    return float(kl.item())


@dataclass(frozen=True)
class PreCallState:
    """Immutable 40-D wordless state snapshot captured strictly BEFORE inference."""

    surface: str
    vector: np.ndarray  # shape (40,), float32, always finite
    valid: bool
    invalid_reason: str = ""


@dataclass(frozen=True)
class BroadcastSignals:
    """Wordless continuous global neuromodulatory broadcast multipliers ([0.1x, 8.0x])."""

    arousal: float            # latent u[0]
    precision: float          # latent u[1]
    plasticity: float         # latent u[2]
    exploration_gain: float   # [0.1, 8.0] -> Motor Brain curiosity exploration
    precision_gain: float     # [0.1, 8.0] -> Hippocampus inverse attention tau
    plasticity_gain: float    # [0.1, 8.0] -> Motor & Cortex Brain online LR


@dataclass(frozen=True)
class SampledBroadcast:
    """Exact behavior-policy sample for out-of-sample organ feedback credit assignment."""

    signals: BroadcastSignals
    is_control: bool
    mu: np.ndarray           # shape (3,) float32
    std: np.ndarray          # shape (3,) float32
    sampled_u: np.ndarray    # shape (3,) float32
    log_probs: np.ndarray    # shape (3,) float32


@dataclass(frozen=True)
class EpisodeDecision:
    """Episode-level continuous neuromodulation decision held constant across retries."""

    episode_id: str
    surface: str
    boot_id: str
    started_mono_ns: int
    policy_version: int
    active_modulation: bool
    is_control: bool
    base_temperature: float
    transmitted_temperature: float
    transmitted_top_p: float | None
    transmitted_min_p: float | None
    base_max_iters: int
    transmitted_max_iters: int
    broadcast: BroadcastSignals
    mu: tuple[float, float, float]
    std: tuple[float, float, float]
    sampled_u: tuple[float, float, float]
    log_prob: float
    persisted: bool = True
    fallback_reason: str = ""


@dataclass(frozen=True)
class EpisodeOutcome:
    """Immutable post-episode scoring receipt."""

    episode_id: str
    surface: str
    active_modulation: bool
    is_control: bool
    primary_utility: float
    truncation_flag: bool
    malformed_flag: bool
    backend_error_flag: bool
    latency_ms: float
    gpu_temp_delta_c: float
    disqualified_reason: str
    trained: bool


_NEUTRAL_BROADCAST = BroadcastSignals(
    arousal=0.0,
    precision=0.0,
    plasticity=0.0,
    exploration_gain=1.0,
    precision_gain=1.0,
    plasticity_gain=1.0,
)


def _neutral_sampled_broadcast() -> SampledBroadcast:
    zeros = np.zeros(3, dtype=np.float32)
    ones = np.ones(3, dtype=np.float32) * float(INIT_BROADCAST_STD)
    return SampledBroadcast(
        signals=_NEUTRAL_BROADCAST,
        is_control=True,
        mu=zeros,
        std=ones,
        sampled_u=zeros,
        log_probs=zeros,
    )


def _broadcast_from_latent(u3: np.ndarray) -> BroadcastSignals:
    u0 = float(u3[0])
    u1 = float(u3[1])
    u2 = float(u3[2])
    return BroadcastSignals(
        arousal=round(u0, 4),
        precision=round(u1, 4),
        plasticity=round(u2, 4),
        exploration_gain=round(latent_to_gain(u0), 4),
        precision_gain=round(latent_to_gain(u1), 4),
        plasticity_gain=round(latent_to_gain(u2), 4),
    )


def build_pre_call_state(
    *,
    surface: str,
    z_body: Sequence[float] | np.ndarray | None = None,
    surprise: float = 0.0,
    strain: float = 0.0,
    curiosity_pressure: float = 0.0,
    consolidation_pressure: float = 0.0,
    cortex_pred_log_ms: float = 0.0,
    cortex_epistemic: float = 0.0,
    hippo_attn_entropy: float = 0.0,
    hippo_corr_norm: float = 0.0,
    hippo_memory_gain: float = 0.0,
    trans_witnessed_logloss: float = 0.0,
    trans_witnessed_n: int = 0,
    trans_attempt_logloss: float = 0.0,
    trans_attempt_n: int = 0,
    gpu_temp_c: float = 40.0,
    gpu_temp_limit_c: float = 0.0,
    gpu_util_pct: float = 0.0,
    gpu_vram_ratio: float = 0.0,
    gpu_power_w: float = 0.0,
    gpu_power_limit_w: float = 0.0,
    input_chars: int = 0,
    gpu_valid: bool = False,
    hippo_valid: bool = False,
    transition_valid: bool = False,
) -> PreCallState:
    """Construct the exact 40-D wordless numeric state vector (SENSOR_SCHEMA_VERSION = 2)."""
    if surface not in SURFACES:
        return PreCallState(
            surface="owner_reply",
            vector=np.zeros(NEUROMOD_STATE_DIM, dtype=np.float32),
            valid=False,
            invalid_reason=f"unknown_surface:{surface}",
        )

    valid = True
    invalid_reason = ""

    if z_body is None:
        z_arr = np.zeros(16, dtype=np.float32)
    else:
        raw_z = np.asarray(z_body, dtype=np.float32).ravel()
        if raw_z.size != 16 or not bool(np.all(np.isfinite(raw_z))):
            valid = False
            invalid_reason = "nonfinite_or_bad_z_body"
        z_arr = np.zeros(16, dtype=np.float32)
        n_copy = min(16, raw_z.size)
        if n_copy > 0:
            z_arr[:n_copy] = np.nan_to_num(raw_z[:n_copy], nan=0.0, posinf=6.0, neginf=-6.0)
        z_arr = np.clip(z_arr, -6.0, 6.0) / 3.0

    scalars = (
        surprise,
        strain,
        curiosity_pressure,
        consolidation_pressure,
        cortex_pred_log_ms,
        cortex_epistemic,
        hippo_attn_entropy,
        hippo_corr_norm,
        hippo_memory_gain,
        trans_witnessed_logloss,
        trans_witnessed_n,
        trans_attempt_logloss,
        trans_attempt_n,
        gpu_temp_c,
        gpu_temp_limit_c,
        gpu_util_pct,
        gpu_vram_ratio,
        gpu_power_w,
        gpu_power_limit_w,
        input_chars,
    )
    if valid and not all(_is_finite_number(x) for x in scalars):
        valid = False
        invalid_reason = "nonfinite_scalar"

    def _safe(v: float, default: float = 0.0) -> float:
        try:
            fv = float(v)
            return fv if math.isfinite(fv) else default
        except (TypeError, ValueError):
            return default

    vec = np.zeros(NEUROMOD_STATE_DIM, dtype=np.float32)
    vec[0:16] = z_arr
    vec[16] = _clip01(_safe(surprise) / 5.0)
    vec[17] = _clip01(_safe(strain))
    vec[18] = _clip01(_safe(curiosity_pressure))
    vec[19] = _clip01(_safe(consolidation_pressure))
    vec[20] = _clip01(_safe(cortex_pred_log_ms) / 10.0)
    vec[21] = _clip01(_safe(cortex_epistemic) / 2.0)
    if hippo_valid:
        vec[22] = _clip01(_safe(hippo_attn_entropy) / 4.0)
        vec[23] = _clip01(_safe(hippo_corr_norm) / 4.0)
        vec[24] = float(math.tanh(max(-4.0, min(4.0, _safe(hippo_memory_gain) * 2.0))))
    if transition_valid:
        vec[25] = _clip01(_safe(trans_witnessed_logloss) / 3.0)
        vec[26] = _clip01(math.log1p(max(0.0, _safe(trans_witnessed_n))) / 8.0)
        vec[27] = _clip01(_safe(trans_attempt_logloss) / 3.0)
        vec[28] = _clip01(math.log1p(max(0.0, _safe(trans_attempt_n))) / 8.0)
    if gpu_valid:
        t_c = max(0.0, _safe(gpu_temp_c, 0.0))
        t_lim = max(0.0, _safe(gpu_temp_limit_c, 0.0))
        if t_c <= 0.0:
            vec[29] = 0.0
        elif t_lim > 25.0:
            vec[29] = _clip01((t_c - 20.0) / (t_lim - 20.0))
        else:
            vec[29] = _clip01(t_c / 100.0)
        vec[30] = _clip01(_safe(gpu_util_pct) / 100.0)
        vec[31] = _clip01(_safe(gpu_vram_ratio))
        p_w = max(0.0, _safe(gpu_power_w))
        p_lim = max(0.0, _safe(gpu_power_limit_w))
        if p_lim > 0.0:
            vec[32] = _clip01(p_w / p_lim)
        else:
            vec[32] = float(math.tanh(math.log1p(p_w) / 6.0)) if p_w > 0.0 else 0.0
    vec[33 + SURFACES.index(surface)] = 1.0
    vec[36] = _clip01(math.log1p(max(0.0, _safe(input_chars))) / 12.0)
    vec[37] = 1.0 if gpu_valid else 0.0
    vec[38] = 1.0 if hippo_valid else 0.0
    vec[39] = 1.0 if transition_valid else 0.0

    vec = _roundtrip_f32(np.nan_to_num(vec, nan=0.0, posinf=1.0, neginf=-1.0), NEUROMOD_STATE_DIM)
    return PreCallState(
        surface=surface,
        vector=vec,
        valid=valid,
        invalid_reason=invalid_reason,
    )


def score_planner_episode(
    *,
    tool_total: int,
    tool_succeeded: int,
    tool_failed: int,
    tool_pending: int,
    parse_errors: int,
    truncations: int,
    exhausted_iters: bool,
    backend_error: bool = False,
) -> tuple[float, str]:
    """Objective, non-compulsive scoring for tool-planning episodes."""
    if backend_error:
        return -0.75, ""

    n_total = max(0, int(tool_total))
    n_ok = max(0, int(tool_succeeded))
    n_fail = max(0, int(tool_failed))
    n_pend = max(0, int(tool_pending))
    n_parse = max(0, int(parse_errors))
    n_trunc = max(0, int(truncations))

    if n_total == 0 and n_parse == 0 and n_trunc == 0 and not exhausted_iters:
        return 0.0, "neutral_no_tool"

    if n_ok == 0 and n_fail == 0 and n_pend > 0 and n_parse == 0 and n_trunc == 0 and not exhausted_iters:
        return 0.0, "pending_owner_consent"

    decided = n_ok + n_fail
    base = float(n_ok - n_fail) / float(decided) if decided > 0 else 0.0
    penalty = (
        0.25 * min(2, n_parse)
        + 0.30 * min(2, n_trunc)
        + (0.25 if exhausted_iters else 0.0)
    )
    utility = float(max(-1.0, min(1.0, base - penalty)))
    return utility, ""


def score_background_episode(
    *,
    heartbeat_ok: bool,
    nomination_ok: bool | None,
    truncations: int,
    backend_error: bool,
) -> tuple[float, str]:
    """Objective non-compulsive scoring for autonomous background cycles."""
    if backend_error:
        return -0.75, ""
    if int(truncations) > 0:
        return -0.40, ""
    if heartbeat_ok and nomination_ok is None:
        return 0.0, "neutral_heartbeat_ok"
    if nomination_ok is True:
        return 0.75, ""
    if nomination_ok is False:
        return -0.50, ""
    return 0.0, "neutral_unverified_background"


class ContinuousNeuromodulatorNet(nn.Module):
    """Continuous Gaussian contextual bandit + independent critic + organ broadcast head."""

    def __init__(self, state_dim: int = NEUROMOD_STATE_DIM):
        super().__init__()
        self.state_dim = int(state_dim)

        # 1. Cortical continuous Gaussian actor: (temperature, top_p, min_p) in latent space.
        self.actor_trunk = nn.Sequential(
            nn.Linear(self.state_dim, 64),
            nn.LayerNorm(64),
            nn.SiLU(),
            nn.Linear(64, 32),
            nn.LayerNorm(32),
            nn.SiLU(),
        )
        self.actor_mu = nn.Linear(32, 3)
        self.actor_log_std = nn.Linear(32, 3)
        nn.init.zeros_(self.actor_mu.weight)
        nn.init.zeros_(self.actor_mu.bias)
        nn.init.zeros_(self.actor_log_std.weight)
        nn.init.constant_(self.actor_log_std.bias, math.log(INIT_ACTOR_STD))

        # 2. Independent scalar value critic V_phi(s) (no shared trunk interference).
        self.critic_net = nn.Sequential(
            nn.Linear(self.state_dim, 64),
            nn.LayerNorm(64),
            nn.SiLU(),
            nn.Linear(64, 32),
            nn.LayerNorm(32),
            nn.SiLU(),
            nn.Linear(32, 1),
        )
        nn.init.zeros_(self.critic_net[-1].weight)
        nn.init.zeros_(self.critic_net[-1].bias)

        # 3. Continuous multi-organ broadcast Gaussian policy: [arousal, precision, plasticity].
        self.broadcast_trunk = nn.Sequential(
            nn.Linear(self.state_dim, 32),
            nn.LayerNorm(32),
            nn.SiLU(),
        )
        self.broadcast_mu = nn.Linear(32, 3)
        self.broadcast_log_std = nn.Linear(32, 3)
        nn.init.zeros_(self.broadcast_mu.weight)
        nn.init.zeros_(self.broadcast_mu.bias)
        nn.init.zeros_(self.broadcast_log_std.weight)
        nn.init.constant_(self.broadcast_log_std.bias, math.log(INIT_BROADCAST_STD))

    def forward_actor(self, x: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
        h = self.actor_trunk(x)
        mu = self.actor_mu(h)
        log_std = torch.clamp(self.actor_log_std(h), LOG_STD_MIN, LOG_STD_MAX)
        return mu, torch.exp(log_std)

    def forward_critic(self, x: torch.Tensor) -> torch.Tensor:
        return self.critic_net(x).squeeze(-1)

    def forward_broadcast(self, x: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
        h = self.broadcast_trunk(x)
        mu = self.broadcast_mu(h)
        log_std = torch.clamp(self.broadcast_log_std(h), LOG_STD_MIN, LOG_STD_MAX)
        return mu, torch.exp(log_std)


def _survival_stats_empty() -> dict[str, dict[str, float]]:
    return {
        surf: {
            "ctrl_n": 0.0,
            "ctrl_fail": 0.0,
            "mod_n": 0.0,
            "mod_fail": 0.0,
            "mod_utility_sum": 0.0,
            "ctrl_utility_sum": 0.0,
            "mod_latency_sum": 0.0,
            "ctrl_latency_sum": 0.0,
        }
        for surf in SURFACES
    }


def _qualifies_for_survival(
    *,
    surface: str,
    active_modulation: bool,
    is_control: bool,
    disqualified_reason: str,
) -> bool:
    """Single shared predicate across live finish, delta reconciliation, and cold rebuild."""
    if surface == "owner_reply":
        return False
    if disqualified_reason in (
        "retrospective_outcome",
        "cross_boot_outcome",
        "preempted",
        "shadow_observation",
        "observation_only_adr0024",
        "episode_not_persisted",
    ):
        return False
    return bool(active_modulation or is_control)


class LiveNeuromodulator:
    """Durable, lock-safe, single-writer, bit-exact Ruling #6 Organ #5 runtime (v3)."""

    def __init__(
        self,
        *,
        state_dir: Path | str = DEFAULT_STATE_DIR,
        seed: int | None = None,
        lr: float = 1e-3,
        critic_lr: float = 3e-3,
        broadcast_lr: float = 1e-3,
        control_prob: float = 0.20,
        max_kl: float = 0.01,
    ) -> None:
        self.state_dir = Path(state_dir)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.ckpt_path = self.state_dir / "neuromodulator.pt"
        self.db_path = self.state_dir / "neuromodulator_episodes.db"
        self.lock_path = self.state_dir / ".neuromodulator.lock"

        self.model_seed = 1337 if seed is None else int(seed)
        self.lr = float(lr)
        self.critic_lr = float(critic_lr)
        self.broadcast_lr = float(broadcast_lr)
        self.control_prob = float(max(0.0, min(1.0, control_prob)))
        self.max_kl = float(max(1e-4, max_kl))
        self.is_writer = _is_writer_process(self.state_dir)

        self._lock = threading.RLock()
        self._rng = np.random.default_rng(seed)
        self._init_models(self.model_seed)
        self._survival = _survival_stats_empty()
        self.total_bandit_updates: int = 0
        self.total_organ_updates: int = 0
        self._last_outcome_seq: int = 0
        self._last_feedback_seq: int = 0
        self._loaded_mtime_ns: int = 0
        self._last_broadcast: BroadcastSignals = _NEUTRAL_BROADCAST

        # Strictly separated out-of-sample baselines per organ!
        self._ema_motor_err: float | None = None
        self._ema_cortex_err: float | None = None
        self._ema_hippo_gain: float = 0.0

        self._open_episodes: dict[str, dict] = {}
        self._unsaved: int = 0

        self._init_db()
        self._load_and_reconcile_on_startup()

    def _init_models(self, seed: int) -> None:
        # Preserve process-wide torch RNG state so rebuilding Organ #5 never perturbs other organs.
        saved_rng = torch.random.get_rng_state()
        try:
            torch.manual_seed(int(seed))
            self.net = ContinuousNeuromodulatorNet(state_dim=NEUROMOD_STATE_DIM)
        finally:
            torch.random.set_rng_state(saved_rng)
        actor_params = (
            list(self.net.actor_trunk.parameters())
            + list(self.net.actor_mu.parameters())
            + list(self.net.actor_log_std.parameters())
        )
        critic_params = list(self.net.critic_net.parameters())
        broadcast_params = (
            list(self.net.broadcast_trunk.parameters())
            + list(self.net.broadcast_mu.parameters())
            + list(self.net.broadcast_log_std.parameters())
        )
        self.opt_actor = torch.optim.AdamW(actor_params, lr=self.lr, weight_decay=1e-4)
        self.opt_critic = torch.optim.AdamW(critic_params, lr=self.critic_lr, weight_decay=1e-4)
        self.opt_broadcast = torch.optim.AdamW(
            broadcast_params, lr=self.broadcast_lr, weight_decay=1e-4
        )

    @contextmanager
    def _file_lock(self) -> Iterator[None]:
        fh = open(self.lock_path, "a+")
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            yield
        finally:
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            finally:
                fh.close()

    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.db_path, timeout=5.0)
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA synchronous=FULL")
        con.execute("PRAGMA busy_timeout=5000")
        return con

    def _init_db(self) -> None:
        con = self._connect()
        try:
            con.executescript(
                """
                CREATE TABLE IF NOT EXISTS policy_epochs (
                    epoch_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    policy_version INTEGER NOT NULL,
                    sensor_schema_version INTEGER NOT NULL,
                    model_seed INTEGER NOT NULL,
                    config_json TEXT NOT NULL,
                    created_wall_ts REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS continuous_decisions (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    episode_id TEXT UNIQUE NOT NULL,
                    policy_version INTEGER NOT NULL,
                    sensor_schema_version INTEGER NOT NULL,
                    boot_id TEXT NOT NULL,
                    started_mono_ns INTEGER NOT NULL,
                    created_wall_ts REAL NOT NULL,
                    surface TEXT NOT NULL,
                    active_modulation INTEGER NOT NULL,
                    is_control INTEGER NOT NULL,
                    state_blob BLOB NOT NULL,
                    base_controls_json TEXT NOT NULL,
                    mu_blob BLOB NOT NULL,
                    std_blob BLOB NOT NULL,
                    sampled_u_blob BLOB NOT NULL,
                    applied_controls_json TEXT NOT NULL,
                    log_prob REAL NOT NULL,
                    fallback_reason TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS continuous_outcomes (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    episode_id TEXT UNIQUE NOT NULL,
                    boot_id TEXT NOT NULL,
                    ended_mono_ns INTEGER NOT NULL,
                    recorded_wall_ts REAL NOT NULL,
                    primary_utility REAL NOT NULL,
                    truncation_flag INTEGER NOT NULL,
                    malformed_flag INTEGER NOT NULL,
                    backend_error_flag INTEGER NOT NULL,
                    latency_ms REAL NOT NULL,
                    gpu_temp_delta_c REAL NOT NULL,
                    disqualified_reason TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS continuous_feedback (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    policy_version INTEGER NOT NULL,
                    sensor_schema_version INTEGER NOT NULL,
                    boot_id TEXT NOT NULL,
                    recorded_wall_ts REAL NOT NULL,
                    organ TEXT NOT NULL,
                    is_control INTEGER NOT NULL,
                    state_blob BLOB NOT NULL,
                    mu_blob BLOB NOT NULL,
                    std_blob BLOB NOT NULL,
                    sampled_u_blob BLOB NOT NULL,
                    log_probs_blob BLOB NOT NULL,
                    proposed_gain REAL NOT NULL,
                    applied_gain REAL NOT NULL,
                    raw_error REAL NOT NULL,
                    raw_baseline REAL NOT NULL,
                    advantage REAL NOT NULL
                );
                CREATE TRIGGER IF NOT EXISTS policy_epochs_no_update
                BEFORE UPDATE ON policy_epochs
                BEGIN SELECT RAISE(ABORT, 'policy_epochs is append-only'); END;
                CREATE TRIGGER IF NOT EXISTS policy_epochs_no_delete
                BEFORE DELETE ON policy_epochs
                BEGIN SELECT RAISE(ABORT, 'policy_epochs is append-only'); END;
                CREATE TRIGGER IF NOT EXISTS continuous_decisions_no_update
                BEFORE UPDATE ON continuous_decisions
                BEGIN SELECT RAISE(ABORT, 'continuous_decisions is append-only'); END;
                CREATE TRIGGER IF NOT EXISTS continuous_decisions_no_delete
                BEFORE DELETE ON continuous_decisions
                BEGIN SELECT RAISE(ABORT, 'continuous_decisions is append-only'); END;
                CREATE TRIGGER IF NOT EXISTS continuous_outcomes_no_update
                BEFORE UPDATE ON continuous_outcomes
                BEGIN SELECT RAISE(ABORT, 'continuous_outcomes is append-only'); END;
                CREATE TRIGGER IF NOT EXISTS continuous_outcomes_no_delete
                BEFORE DELETE ON continuous_outcomes
                BEGIN SELECT RAISE(ABORT, 'continuous_outcomes is append-only'); END;
                CREATE TRIGGER IF NOT EXISTS continuous_feedback_no_update
                BEFORE UPDATE ON continuous_feedback
                BEGIN SELECT RAISE(ABORT, 'continuous_feedback is append-only'); END;
                CREATE TRIGGER IF NOT EXISTS continuous_feedback_no_delete
                BEFORE DELETE ON continuous_feedback
                BEGIN SELECT RAISE(ABORT, 'continuous_feedback is append-only'); END;
                """
            )
            dec_cols = {
                r[1] for r in con.execute("PRAGMA table_info(continuous_decisions)").fetchall()
            }
            if "fallback_reason" not in dec_cols:
                con.execute(
                    "ALTER TABLE continuous_decisions ADD COLUMN fallback_reason TEXT NOT NULL DEFAULT ''"
                )
            if self.is_writer:
                has_epoch = con.execute(
                    """
                    SELECT COUNT(*) FROM policy_epochs
                    WHERE policy_version = ? AND sensor_schema_version = ?
                    """,
                    (POLICY_VERSION, SENSOR_SCHEMA_VERSION),
                ).fetchone()[0]
                if not has_epoch:
                    cfg = {
                        "lr": self.lr,
                        "critic_lr": self.critic_lr,
                        "broadcast_lr": self.broadcast_lr,
                        "max_kl": self.max_kl,
                        "gain_bounds": [GAIN_MIN, GAIN_MAX],
                        "temp_bounds": list(TEMP_BOUNDS),
                        "top_p_bounds": list(TOP_P_BOUNDS),
                        "min_p_bounds": list(MIN_P_BOUNDS),
                    }
                    con.execute(
                        """
                        INSERT INTO policy_epochs (
                            policy_version, sensor_schema_version, model_seed,
                            config_json, created_wall_ts
                        ) VALUES (?, ?, ?, ?, ?)
                        """,
                        (
                            POLICY_VERSION,
                            SENSOR_SCHEMA_VERSION,
                            self.model_seed,
                            json.dumps(cfg, sort_keys=True),
                            time.time(),
                        ),
                    )
            con.commit()
        finally:
            con.close()

    def _archive_checkpoint_locked(self, tag: str) -> None:
        if not self.is_writer or not self.ckpt_path.exists():
            return
        archive = self.ckpt_path.with_name(f"{self.ckpt_path.name}.{tag}.archive.{int(time.time())}")
        try:
            self.ckpt_path.replace(archive)
            logger.info("Archived neuromodulator checkpoint (%s) -> %s", tag, archive.name)
        except OSError:
            logger.warning("Failed to archive neuromodulator checkpoint (%s)", tag)

    def _load_and_reconcile_on_startup(self) -> None:
        loaded_ok = False
        if self.ckpt_path.exists():
            try:
                with self._file_lock():
                    st_stat = self.ckpt_path.stat()
                    payload = torch.load(self.ckpt_path, map_location="cpu", weights_only=False)
                ckpt_ver = int(payload.get("version", 1))
                ckpt_schema = int(payload.get("sensor_schema_version", 1))
                if ckpt_ver != POLICY_VERSION:
                    self._archive_checkpoint_locked(f"policy_v{ckpt_ver}")
                    self.rebuild_from_ledger(save_after=self.is_writer)
                    return
                if ckpt_schema != SENSOR_SCHEMA_VERSION:
                    self._archive_checkpoint_locked(f"schema_v{ckpt_schema}")
                    self.rebuild_from_ledger(save_after=self.is_writer)
                    return
                self.net.load_state_dict(payload["model_state"])
                self.opt_actor.load_state_dict(payload["opt_actor_state"])
                self.opt_critic.load_state_dict(payload["opt_critic_state"])
                self.opt_broadcast.load_state_dict(payload["opt_broadcast_state"])
                self.total_bandit_updates = int(payload.get("total_bandit_updates", 0))
                self.total_organ_updates = int(payload.get("total_organ_updates", 0))
                self._last_outcome_seq = int(payload.get("last_outcome_seq", 0))
                self._last_feedback_seq = int(payload.get("last_feedback_seq", 0))
                self._ema_motor_err = payload.get("ema_motor_err", None)
                self._ema_cortex_err = payload.get("ema_cortex_err", None)
                self._ema_hippo_gain = float(payload.get("ema_hippo_gain", 0.0))
                self._loaded_mtime_ns = st_stat.st_mtime_ns
                saved_surv = payload.get("survival")
                if isinstance(saved_surv, dict):
                    merged = _survival_stats_empty()
                    for surf in SURFACES:
                        if isinstance(saved_surv.get(surf), dict):
                            for k in merged[surf]:
                                if k in saved_surv[surf]:
                                    merged[surf][k] = float(saved_surv[surf][k])
                    self._survival = merged
                loaded_ok = True
            except Exception as exc:
                self._archive_checkpoint_locked("corrupt")
                logger.warning("Rebuilding neuromodulator from ledger after load error: %s", exc)

        if not loaded_ok:
            self.rebuild_from_ledger(save_after=self.is_writer)
            return

        self._reconcile_delta_from_ledger()

    def _reconcile_delta_from_ledger(self) -> int:
        replayed = 0
        with self._lock:
            con = self._connect()
            try:
                outcome_rows = con.execute(
                    """
                    SELECT o.seq, d.surface, d.active_modulation, d.is_control,
                           d.state_blob, d.sampled_u_blob, d.log_prob, d.fallback_reason,
                           o.primary_utility, o.truncation_flag, o.malformed_flag,
                           o.backend_error_flag, o.latency_ms, o.disqualified_reason
                    FROM continuous_outcomes o
                    JOIN continuous_decisions d ON d.episode_id = o.episode_id
                    WHERE o.seq > ? AND d.policy_version = ? AND d.sensor_schema_version = ?
                    ORDER BY o.seq ASC
                    """,
                    (self._last_outcome_seq, POLICY_VERSION, SENSOR_SCHEMA_VERSION),
                ).fetchall()
                fb_rows = con.execute(
                    """
                    SELECT seq, organ, is_control, state_blob, sampled_u_blob,
                           log_probs_blob, proposed_gain, applied_gain, raw_error, advantage
                    FROM continuous_feedback
                    WHERE seq > ? AND policy_version = ? AND sensor_schema_version = ?
                    ORDER BY seq ASC
                    """,
                    (self._last_feedback_seq, POLICY_VERSION, SENSOR_SCHEMA_VERSION),
                ).fetchall()
            finally:
                con.close()

            for (
                seq,
                surface,
                active_mod,
                is_ctrl,
                state_blob,
                u_blob,
                beh_lp,
                fb_reason,
                utility,
                trunc_flag,
                malf_flag,
                err_flag,
                latency_ms,
                dq_reason,
            ) in outcome_rows:
                self._last_outcome_seq = max(self._last_outcome_seq, int(seq))
                if _qualifies_for_survival(
                    surface=str(surface),
                    active_modulation=bool(active_mod),
                    is_control=bool(is_ctrl),
                    disqualified_reason=str(dq_reason),
                ):
                    self._record_survival_locked(
                        surface=str(surface),
                        is_control=bool(is_ctrl),
                        utility=float(utility),
                        failed=bool(trunc_flag or malf_flag or err_flag),
                        latency_ms=float(latency_ms),
                    )
                if (
                    active_mod
                    and not is_ctrl
                    and str(dq_reason) == ""
                    and str(fb_reason or "") != "survival_pullback"
                ):
                    vec = _unpack_f32(state_blob, NEUROMOD_STATE_DIM)
                    u_arr = _unpack_f32(u_blob, 3)
                    self._bandit_update_locked(vec, u_arr, float(utility), float(beh_lp))
                    replayed += 1

            for (
                seq,
                organ,
                is_ctrl,
                state_blob,
                u_blob,
                lp_blob,
                prop_g,
                app_g,
                raw_err,
                adv,
            ) in fb_rows:
                self._last_feedback_seq = max(self._last_feedback_seq, int(seq))
                self._advance_organ_baseline_locked(str(organ), float(raw_err))
                if not is_ctrl and abs(float(app_g) - float(prop_g)) <= 1e-3:
                    vec = _unpack_f32(state_blob, NEUROMOD_STATE_DIM)
                    u_arr = _unpack_f32(u_blob, 3)
                    lp_arr = _unpack_f32(lp_blob, 3)
                    self._broadcast_update_locked(str(organ), vec, u_arr, lp_arr, float(adv))
                    replayed += 1

            if replayed > 0 and self.is_writer:
                with self._file_lock():
                    self._save_locked()
        return replayed

    def _reload_if_newer_locked(self) -> None:
        if self.is_writer or not self.ckpt_path.exists():
            return
        try:
            mtime = self.ckpt_path.stat().st_mtime_ns
            if mtime <= self._loaded_mtime_ns:
                return
            payload = torch.load(self.ckpt_path, map_location="cpu", weights_only=False)
            if int(payload.get("version", 0)) != POLICY_VERSION:
                return
            self.net.load_state_dict(payload["model_state"])
            self.total_bandit_updates = int(payload.get("total_bandit_updates", 0))
            self.total_organ_updates = int(payload.get("total_organ_updates", 0))
            self._last_outcome_seq = int(payload.get("last_outcome_seq", 0))
            self._last_feedback_seq = int(payload.get("last_feedback_seq", 0))
            self._loaded_mtime_ns = mtime
        except Exception:
            pass

    def save(self) -> Path | None:
        if not self.is_writer:
            return None
        with self._lock, self._file_lock():
            return self._save_locked()

    def _save_locked(self) -> Path | None:
        if not self.is_writer:
            return None
        tmp = self.ckpt_path.with_suffix(".pt.tmp")
        payload = {
            "version": POLICY_VERSION,
            "sensor_schema_version": SENSOR_SCHEMA_VERSION,
            "model_seed": self.model_seed,
            "lr": self.lr,
            "critic_lr": self.critic_lr,
            "broadcast_lr": self.broadcast_lr,
            "model_state": self.net.state_dict(),
            "opt_actor_state": self.opt_actor.state_dict(),
            "opt_critic_state": self.opt_critic.state_dict(),
            "opt_broadcast_state": self.opt_broadcast.state_dict(),
            "total_bandit_updates": self.total_bandit_updates,
            "total_organ_updates": self.total_organ_updates,
            "last_outcome_seq": self._last_outcome_seq,
            "last_feedback_seq": self._last_feedback_seq,
            "ema_motor_err": self._ema_motor_err,
            "ema_cortex_err": self._ema_cortex_err,
            "ema_hippo_gain": self._ema_hippo_gain,
            "survival": self._survival,
        }
        torch.save(payload, tmp)
        tmp.replace(self.ckpt_path)
        self._loaded_mtime_ns = self.ckpt_path.stat().st_mtime_ns
        self._unsaved = 0
        return self.ckpt_path

    def _surface_survival_state_locked(self, surface: str) -> tuple[bool, float]:
        """Return `(suspended, pullback_scale)` comparing modulated vs concurrent defaults."""
        if surface == "owner_reply":
            return True, 0.0
        st = self._survival.get(surface)
        if not st:
            return False, 1.0
        cn, mn = st["ctrl_n"], st["mod_n"]
        if cn < MIN_CTRL_SURVIVAL or mn < MIN_MOD_SURVIVAL:
            return False, 1.0
        ctrl_rate = st["ctrl_fail"] / cn
        mod_rate = st["mod_fail"] / mn
        excess = mod_rate - ctrl_rate
        if excess > SUSPEND_EXCESS_FAIL:
            return True, 0.0
        if excess > PULLBACK_EXCESS_FAIL:
            return False, 0.5
        return False, 1.0

    def is_surface_suspended(self, surface: str) -> bool:
        with self._lock:
            suspended, _ = self._surface_survival_state_locked(surface)
            return suspended

    def mean_controls(
        self,
        state: PreCallState,
        *,
        base_temperature: float = 0.15,
    ) -> tuple[float, float, float]:
        """Deterministic mean `(temperature, top_p, min_p)` for evaluation & diagnostics."""
        if not state.valid:
            return float(base_temperature), DEFAULT_TOP_P, DEFAULT_MIN_P
        with self._lock:
            self._reload_if_newer_locked()
            self.net.eval()
            with torch.no_grad():
                mu_t, _ = self.net.forward_actor(torch.from_numpy(state.vector).unsqueeze(0))
                mu = mu_t.squeeze(0).numpy()
        return (
            latent_to_control(float(mu[0]), base_temperature, *TEMP_BOUNDS),
            latent_to_control(float(mu[1]), DEFAULT_TOP_P, *TOP_P_BOUNDS),
            latent_to_control(float(mu[2]), DEFAULT_MIN_P, *MIN_P_BOUNDS),
        )

    def broadcast_signals(
        self,
        state: PreCallState,
        *,
        explore: bool = False,
    ) -> BroadcastSignals:
        """Return current wordless continuous organ broadcast multipliers."""
        return self.sample_organ_broadcast(state, explore=explore).signals

    def sample_organ_broadcast(
        self,
        state: PreCallState,
        *,
        explore: bool = False,
        force_control: bool | None = None,
    ) -> SampledBroadcast:
        """Sample continuous organ broadcast gains in [0.1x, 8.0x] with exact 1.0x controls."""
        if not state.valid:
            return _neutral_sampled_broadcast()
        with self._lock:
            self._reload_if_newer_locked()
            self.net.eval()
            with torch.no_grad():
                mu_t, std_t = self.net.forward_broadcast(
                    torch.from_numpy(state.vector).unsqueeze(0)
                )
                mu_np = _roundtrip_f32(mu_t.squeeze(0).numpy(), 3)
                std_np = _roundtrip_f32(std_t.squeeze(0).numpy(), 3)

            if force_control is True:
                is_ctrl = True
                u_np = np.zeros(3, dtype=np.float32)
            elif not explore:
                is_ctrl = False
                u_np = mu_np.copy()
            else:
                is_ctrl = (
                    bool(force_control)
                    if force_control is not None
                    else bool(self._rng.random() < self.control_prob)
                )
                if is_ctrl:
                    u_np = np.zeros(3, dtype=np.float32)
                else:
                    eps = self._rng.normal(0.0, 1.0, size=3).astype(np.float32)
                    u_np = _roundtrip_f32(mu_np + std_np * eps, 3)

            with torch.no_grad():
                lp_t = _gaussian_log_prob_per_dim(
                    torch.from_numpy(u_np),
                    torch.from_numpy(mu_np),
                    torch.from_numpy(std_np),
                )
                lp_np = _roundtrip_f32(lp_t.numpy(), 3)

            sig = _NEUTRAL_BROADCAST if is_ctrl else _broadcast_from_latent(u_np)
            self._last_broadcast = sig
            return SampledBroadcast(
                signals=sig,
                is_control=is_ctrl,
                mu=mu_np,
                std=std_np,
                sampled_u=u_np,
                log_probs=lp_np,
            )

    @staticmethod
    def _owner_decision(ep_id, started_ns, base_temperature, base_max_iters, bcast):
        return EpisodeDecision(
            episode_id=ep_id,
            surface="owner_reply",
            boot_id=_BOOT_ID,
            started_mono_ns=started_ns,
            policy_version=POLICY_VERSION,
            active_modulation=False,
            is_control=False,
            base_temperature=float(base_temperature),
            transmitted_temperature=float(base_temperature),
            transmitted_top_p=None,
            transmitted_min_p=None,
            base_max_iters=int(base_max_iters),
            transmitted_max_iters=int(base_max_iters),
            broadcast=bcast,
            mu=(0.0, 0.0, 0.0),
            std=(INIT_ACTOR_STD, INIT_ACTOR_STD, INIT_ACTOR_STD),
            sampled_u=(0.0, 0.0, 0.0),
            log_prob=0.0,
            persisted=False,
            fallback_reason="observation_only_adr0024",
        )

    def prepare_owner_observation(self, state: PreCallState, *, base_temperature: float):
        """Capture the pre-call facts, returning a detached timing recorder.

        ADR 0024: the daemon sends fixed controls. Do not compute a broadcast or
        touch the learner's pending episodes, even if the call never completes.
        """
        if not self.is_writer or state.surface != "owner_reply":
            return None
        decision = self._owner_decision(
            f"nm-{uuid.uuid4().hex[:16]}", time.monotonic_ns(), base_temperature, 1, _NEUTRAL_BROADCAST
        )
        created = time.time()
        vector = _roundtrip_f32(state.vector, NEUROMOD_STATE_DIM)

        def record(*, ended_mono_ns: int, truncations: int, latency_ms: float):
            # The existing outcome path reads back the decision from the ledger.
            if self._persist_decision(decision, vector, created, cache=False):
                return self.finish_episode(
                    episode_id=decision.episode_id, ended_mono_ns=ended_mono_ns,
                    truncations=truncations, latency_ms=latency_ms,
                )

        return record

    def begin_episode(
        self,
        *,
        state: PreCallState,
        base_temperature: float,
        base_max_iters: int = 1,
        allow_active: bool = False,
        force_control: bool | None = None,
    ) -> EpisodeDecision:
        """Capture one immutable episode decision BEFORE inference starts.

        - `owner_reply`: strictly observation-only (ADR 0024), zero pre-call DB fsync.
        - Shadow / invalid / suspended / randomized control episodes: exact neutral
          bypass (`transmitted_temperature == base_temperature`, `top_p=None`, `min_p=None`).
        - Never mutates `max_iters`, `max_tokens`, `think`, or prompt text.
        """
        ep_id = f"nm-{uuid.uuid4().hex[:16]}"
        started_ns = time.monotonic_ns()
        created_ts = time.time()
        vec_f32 = _roundtrip_f32(state.vector, NEUROMOD_STATE_DIM)

        # Hard ADR 0024 guard: owner_reply is observation-only (NEVER a randomized control!).
        if state.surface == "owner_reply":
            bcast = self.broadcast_signals(state, explore=False)
            dec = self._owner_decision(ep_id, started_ns, base_temperature, base_max_iters, bcast)
            with self._lock:
                self._cache_open_episode_locked(dec, vec_f32, persisted=False, created_ts=created_ts)
            return dec

        if not state.valid:
            dec = EpisodeDecision(
                episode_id=ep_id,
                surface=state.surface,
                boot_id=_BOOT_ID,
                started_mono_ns=started_ns,
                policy_version=POLICY_VERSION,
                active_modulation=False,
                is_control=False,
                base_temperature=float(base_temperature),
                transmitted_temperature=float(base_temperature),
                transmitted_top_p=None,
                transmitted_min_p=None,
                base_max_iters=int(base_max_iters),
                transmitted_max_iters=int(base_max_iters),
                broadcast=_NEUTRAL_BROADCAST,
                mu=(0.0, 0.0, 0.0),
                std=(INIT_ACTOR_STD, INIT_ACTOR_STD, INIT_ACTOR_STD),
                sampled_u=(0.0, 0.0, 0.0),
                log_prob=0.0,
                persisted=False,
                fallback_reason=f"invalid_state:{state.invalid_reason}",
            )
            with self._lock:
                self._cache_open_episode_locked(dec, vec_f32, persisted=False, created_ts=created_ts)
            return dec

        with self._lock:
            self._reload_if_newer_locked()
            bcast = self.broadcast_signals(state, explore=False)
            suspended, pullback = self._surface_survival_state_locked(state.surface)
            self.net.eval()
            with torch.no_grad():
                mu_t, std_t = self.net.forward_actor(torch.from_numpy(vec_f32).unsqueeze(0))
                mu_np = _roundtrip_f32(mu_t.squeeze(0).numpy() * pullback, 3)
                std_np = _roundtrip_f32(std_t.squeeze(0).numpy() * max(0.25, pullback), 3)

            want_active = bool(allow_active and self.is_writer and not suspended)
            if not want_active:
                # Non-active / shadow / suspended / non-writer rows are NEVER randomized controls!
                is_ctrl = False
                active = False
                u_np = np.zeros(3, dtype=np.float32)
                lp_val = 0.0
                tx_temp = float(base_temperature)
                tx_top_p = None
                tx_min_p = None
                reason = (
                    "survival_suspended"
                    if suspended and allow_active
                    else ("non_writer_process" if not self.is_writer else "shadow_mode")
                )
            else:
                is_ctrl = (
                    bool(force_control)
                    if force_control is not None
                    else bool(self._rng.random() < self.control_prob)
                )
                if is_ctrl:
                    # Randomized exact-default control: bypass transformation completely!
                    active = False
                    u_np = np.zeros(3, dtype=np.float32)
                    lp_val = 0.0
                    tx_temp = float(base_temperature)
                    tx_top_p = None
                    tx_min_p = None
                    reason = "randomized_control"
                else:
                    active = True
                    eps = self._rng.normal(0.0, 1.0, size=3).astype(np.float32)
                    u_np = _roundtrip_f32(mu_np + std_np * eps, 3)
                    with torch.no_grad():
                        lp_val = float(
                            _gaussian_log_prob_per_dim(
                                torch.from_numpy(u_np),
                                torch.from_numpy(mu_np),
                                torch.from_numpy(std_np),
                            )
                            .sum()
                            .item()
                        )
                    tx_temp = latent_to_control(float(u_np[0]), base_temperature, *TEMP_BOUNDS)
                    tx_top_p = latent_to_control(float(u_np[1]), DEFAULT_TOP_P, *TOP_P_BOUNDS)
                    tx_min_p = latent_to_control(float(u_np[2]), DEFAULT_MIN_P, *MIN_P_BOUNDS)
                    reason = "survival_pullback" if pullback < 1.0 else ""

        dec = EpisodeDecision(
            episode_id=ep_id,
            surface=state.surface,
            boot_id=_BOOT_ID,
            started_mono_ns=started_ns,
            policy_version=POLICY_VERSION,
            active_modulation=active,
            is_control=is_ctrl,
            base_temperature=float(base_temperature),
            transmitted_temperature=float(tx_temp),
            transmitted_top_p=tx_top_p,
            transmitted_min_p=tx_min_p,
            base_max_iters=int(base_max_iters),
            transmitted_max_iters=int(base_max_iters),
            broadcast=bcast,
            mu=(float(mu_np[0]), float(mu_np[1]), float(mu_np[2])),
            std=(float(std_np[0]), float(std_np[1]), float(std_np[2])),
            sampled_u=(float(u_np[0]), float(u_np[1]), float(u_np[2])),
            log_prob=float(lp_val),
            persisted=False,
            fallback_reason=reason,
        )
        if active or (allow_active and is_ctrl and self.is_writer and not suspended):
            persisted = self._persist_decision(dec, vec_f32, created_ts)
            dec = EpisodeDecision(**{**dec.__dict__, "persisted": persisted})
        else:
            with self._lock:
                self._cache_open_episode_locked(dec, vec_f32, persisted=False, created_ts=created_ts)
        return dec

    def _cache_open_episode_locked(
        self,
        dec: EpisodeDecision,
        state_vec: np.ndarray,
        *,
        persisted: bool,
        created_ts: float,
    ) -> None:
        self._open_episodes[dec.episode_id] = {
            "decision": dec,
            "surface": dec.surface,
            "boot_id": dec.boot_id,
            "started_mono_ns": dec.started_mono_ns,
            "created_wall_ts": float(created_ts),
            "active_modulation": dec.active_modulation,
            "is_control": dec.is_control,
            "fallback_reason": dec.fallback_reason,
            "state_vec": state_vec.copy(),
            "sampled_u": np.asarray(dec.sampled_u, dtype=np.float32),
            "log_prob": float(dec.log_prob),
            "persisted": bool(persisted),
        }
        if len(self._open_episodes) > 256:
            self._open_episodes.pop(next(iter(self._open_episodes)), None)

    def _persist_decision(
        self,
        dec: EpisodeDecision,
        state_vec: np.ndarray,
        created_wall_ts: float,
        *,
        cache: bool = True,
    ) -> bool:
        persisted = False
        base_ctrl = json.dumps(
            {"temperature": dec.base_temperature, "top_p": DEFAULT_TOP_P, "min_p": DEFAULT_MIN_P}
        )
        applied_ctrl = json.dumps(
            {
                "temperature": dec.transmitted_temperature,
                "top_p": dec.transmitted_top_p,
                "min_p": dec.transmitted_min_p,
            }
        )
        try:
            con = self._connect()
            try:
                con.execute(
                    """
                    INSERT INTO continuous_decisions (
                        episode_id, policy_version, sensor_schema_version,
                        boot_id, started_mono_ns, created_wall_ts,
                        surface, active_modulation, is_control,
                        state_blob, base_controls_json, mu_blob, std_blob,
                        sampled_u_blob, applied_controls_json, log_prob, fallback_reason
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        dec.episode_id,
                        dec.policy_version,
                        SENSOR_SCHEMA_VERSION,
                        dec.boot_id,
                        dec.started_mono_ns,
                        created_wall_ts,
                        dec.surface,
                        1 if dec.active_modulation else 0,
                        1 if dec.is_control else 0,
                        _pack_f32(state_vec),
                        base_ctrl,
                        _pack_f32(dec.mu),
                        _pack_f32(dec.std),
                        _pack_f32(dec.sampled_u),
                        applied_ctrl,
                        float(dec.log_prob),
                        str(dec.fallback_reason),
                    ),
                )
                con.commit()
                persisted = True
            finally:
                con.close()
        except Exception as exc:
            logger.debug("continuous decision persist skipped: %s", exc)
            persisted = False

        if not cache:
            return persisted
        with self._lock:
            self._cache_open_episode_locked(
                dec, state_vec, persisted=persisted, created_ts=created_wall_ts
            )
        return persisted

    def _lookup_episode(self, episode_id: str) -> dict | None:
        with self._lock:
            cached = self._open_episodes.pop(episode_id, None)
            if cached is not None:
                return cached
        try:
            con = self._connect()
            try:
                row = con.execute(
                    """
                    SELECT surface, boot_id, started_mono_ns, active_modulation,
                           is_control, state_blob, sampled_u_blob, log_prob, fallback_reason
                    FROM continuous_decisions WHERE episode_id = ?
                    """,
                    (episode_id,),
                ).fetchone()
            finally:
                con.close()
            if row is None:
                return None
            return {
                "decision": None,
                "surface": str(row[0]),
                "boot_id": str(row[1]),
                "started_mono_ns": int(row[2]),
                "created_wall_ts": time.time(),
                "active_modulation": bool(row[3]),
                "is_control": bool(row[4]),
                "state_vec": _unpack_f32(row[5], NEUROMOD_STATE_DIM),
                "sampled_u": _unpack_f32(row[6], 3),
                "log_prob": float(row[7]),
                "fallback_reason": str(row[8] or ""),
                "persisted": True,
            }
        except Exception:
            return None

    def _record_survival_locked(
        self,
        *,
        surface: str,
        is_control: bool,
        utility: float,
        failed: bool,
        latency_ms: float,
    ) -> None:
        st = self._survival.get(surface)
        if st is None:
            return
        if is_control:
            st["ctrl_n"] += 1.0
            st["ctrl_fail"] += 1.0 if failed else 0.0
            st["ctrl_utility_sum"] += float(utility)
            st["ctrl_latency_sum"] += max(0.0, float(latency_ms))
        else:
            st["mod_n"] += 1.0
            st["mod_fail"] += 1.0 if failed else 0.0
            st["mod_utility_sum"] += float(utility)
            st["mod_latency_sum"] += max(0.0, float(latency_ms))

    def _bandit_update_locked(
        self,
        state_vec: np.ndarray,
        sampled_u: np.ndarray,
        utility: float,
        behavior_log_prob: float,
    ) -> None:
        """Score-function Gaussian contextual bandit update with KL <= max_kl trust region."""
        x_t = torch.from_numpy(state_vec.astype(np.float32)).unsqueeze(0)
        u_det = torch.from_numpy(sampled_u.astype(np.float32)).detach()
        r_t = torch.tensor(float(utility), dtype=torch.float32)

        # 1. Compute advantage A = r - V_phi(s) BEFORE updating critic.
        self.net.eval()
        with torch.no_grad():
            v_pred0 = self.net.forward_critic(x_t).squeeze(0)
            adv = float(torch.clamp(r_t - v_pred0, -2.0, 2.0).item())
            mu_old, std_old = self.net.forward_actor(x_t)
            mu_old = mu_old.squeeze(0).detach().clone()
            std_old = std_old.squeeze(0).detach().clone()

        # 2. Update independent critic baseline V_phi(s).
        self.net.train()
        self.opt_critic.zero_grad(set_to_none=True)
        v_pred = self.net.forward_critic(x_t).squeeze(0)
        loss_c = F.mse_loss(v_pred, r_t)
        loss_c.backward()
        torch.nn.utils.clip_grad_norm_(self.net.critic_net.parameters(), max_norm=2.0)
        self.opt_critic.step()

        # 3. Update actor with analytic Gaussian KL <= max_kl rollback & halving guard.
        actor_params = (
            list(self.net.actor_trunk.parameters())
            + list(self.net.actor_mu.parameters())
            + list(self.net.actor_log_std.parameters())
        )
        snap_actor = {
            k: v.detach().clone()
            for k, v in self.net.state_dict().items()
            if k.startswith("actor_")
        }
        snap_opt = copy.deepcopy(self.opt_actor.state_dict())

        step_scale = 1.0
        try:
            for _attempt in range(7):
                for pg in self.opt_actor.param_groups:
                    pg["lr"] = self.lr * step_scale
                self.net.train()
                self.opt_actor.zero_grad(set_to_none=True)
                mu_cur, std_cur = self.net.forward_actor(x_t)
                cur_lp = _gaussian_log_prob_per_dim(
                    u_det, mu_cur.squeeze(0), std_cur.squeeze(0)
                ).sum()
                # Importance ratio for delayed updates (== 1.0 on-policy).
                ratio = torch.exp(torch.clamp(cur_lp.detach() - float(behavior_log_prob), -2.0, 2.0))
                loss_a = -(ratio * adv * cur_lp)
                if not bool(torch.isfinite(loss_a).all()):
                    ok = False
                else:
                    loss_a.backward()
                    torch.nn.utils.clip_grad_norm_(actor_params, max_norm=2.0)
                    self.opt_actor.step()
                    with torch.no_grad():
                        mu_new, std_new = self.net.forward_actor(x_t)
                        mu_new = mu_new.squeeze(0)
                        std_new = std_new.squeeze(0)
                        kl = _gaussian_kl(mu_old, std_old, mu_new, std_new)
                        ok = (
                            math.isfinite(kl)
                            and kl <= self.max_kl
                            and all(bool(torch.isfinite(p).all()) for p in actor_params)
                        )
                if ok:
                    break
                # Roll back actor + optimizer moments cleanly and halve step size.
                sd = self.net.state_dict()
                sd.update(snap_actor)
                self.net.load_state_dict(sd)
                self.opt_actor.load_state_dict(snap_opt)
                step_scale *= 0.5
        finally:
            for pg in self.opt_actor.param_groups:
                pg["lr"] = self.lr

        self.total_bandit_updates += 1

    def _preview_organ_baseline_locked(self, organ: str, raw_val: float) -> tuple[float, float]:
        """Compute (baseline, advantage) WITHOUT mutating EMA state (commit only after DB insert)."""
        if organ == "motor":
            if self._ema_motor_err is None:
                return raw_val, 0.0
            base = float(self._ema_motor_err)
            return base, float(max(-1.0, min(1.0, base - raw_val)))
        if organ == "cortex":
            if self._ema_cortex_err is None:
                return raw_val, 0.0
            base = float(self._ema_cortex_err)
            return base, float(max(-1.0, min(1.0, base - raw_val)))
        base = float(self._ema_hippo_gain)
        return base, float(max(-1.0, min(1.0, raw_val - base)))

    def _advance_organ_baseline_locked(self, organ: str, raw_val: float) -> tuple[float, float]:
        """Update the organ's OWN strictly separate running baseline and return (baseline, adv)."""
        base, adv = self._preview_organ_baseline_locked(organ, raw_val)
        if organ == "motor":
            self._ema_motor_err = raw_val if self._ema_motor_err is None else 0.90 * base + 0.10 * raw_val
        elif organ == "cortex":
            self._ema_cortex_err = raw_val if self._ema_cortex_err is None else 0.90 * base + 0.10 * raw_val
        else:
            self._ema_hippo_gain = 0.90 * base + 0.10 * raw_val
        return base, adv

    def _broadcast_update_locked(
        self,
        organ: str,
        state_vec: np.ndarray,
        sampled_u: np.ndarray,
        behavior_log_probs: np.ndarray,
        advantage: float,
    ) -> None:
        """Strictly separated score-function Gaussian update on ONLY the credited channel(s).

        Note: Motor and Cortex both credit `plasticity` (channel 2) using their own
        separate running baselines; `arousal` (channel 0) is NOT credited with next-step
        motor error (exploring uncertain actions intentionally raises immediate error).
        """
        if organ in ("motor", "cortex"):
            channels = (2,)    # plasticity ONLY (separate baselines per organ)
        elif organ == "hippocampus":
            channels = (1,)    # precision ONLY
        else:
            return

        if not math.isfinite(advantage) or advantage == 0.0:
            return

        x_t = torch.from_numpy(state_vec.astype(np.float32)).unsqueeze(0)
        u_det = torch.from_numpy(sampled_u.astype(np.float32)).detach()
        adv = float(max(-1.0, min(1.0, advantage)))

        b_params = (
            list(self.net.broadcast_trunk.parameters())
            + list(self.net.broadcast_mu.parameters())
            + list(self.net.broadcast_log_std.parameters())
        )
        self.net.eval()
        with torch.no_grad():
            mu_old, std_old = self.net.forward_broadcast(x_t)
            mu_old = mu_old.squeeze(0).detach().clone()
            std_old = std_old.squeeze(0).detach().clone()

        snap_b = {
            k: v.detach().clone()
            for k, v in self.net.state_dict().items()
            if k.startswith("broadcast_")
        }
        snap_opt = copy.deepcopy(self.opt_broadcast.state_dict())

        step_scale = 1.0
        try:
            for _attempt in range(7):
                for pg in self.opt_broadcast.param_groups:
                    pg["lr"] = self.broadcast_lr * step_scale
                self.net.train()
                self.opt_broadcast.zero_grad(set_to_none=True)
                mu_cur, std_cur = self.net.forward_broadcast(x_t)
                lp_vec = _gaussian_log_prob_per_dim(
                    u_det, mu_cur.squeeze(0), std_cur.squeeze(0)
                )
                losses = []
                for ch in channels:
                    ratio = torch.exp(
                        torch.clamp(lp_vec[ch].detach() - float(behavior_log_probs[ch]), -2.0, 2.0)
                    )
                    losses.append(-(ratio * adv * lp_vec[ch]))
                loss = torch.stack(losses).mean()
                if not bool(torch.isfinite(loss).all()):
                    ok = False
                else:
                    loss.backward()
                    torch.nn.utils.clip_grad_norm_(b_params, max_norm=2.0)
                    self.opt_broadcast.step()
                    with torch.no_grad():
                        mu_new, std_new = self.net.forward_broadcast(x_t)
                        mu_new = mu_new.squeeze(0)
                        std_new = std_new.squeeze(0)
                        idx = torch.tensor(list(channels), dtype=torch.long)
                        kl = _gaussian_kl(mu_old[idx], std_old[idx], mu_new[idx], std_new[idx])
                        ok = (
                            math.isfinite(kl)
                            and kl <= self.max_kl
                            and all(bool(torch.isfinite(p).all()) for p in b_params)
                        )
                if ok:
                    break
                sd = self.net.state_dict()
                sd.update(snap_b)
                self.net.load_state_dict(sd)
                self.opt_broadcast.load_state_dict(snap_opt)
                step_scale *= 0.5
        finally:
            for pg in self.opt_broadcast.param_groups:
                pg["lr"] = self.broadcast_lr

        self.total_organ_updates += 1

    def finish_episode(
        self,
        *,
        episode_id: str,
        ended_mono_ns: int | None = None,
        tool_total: int = 0,
        tool_succeeded: int = 0,
        tool_failed: int = 0,
        tool_pending: int = 0,
        parse_errors: int = 0,
        truncations: int = 0,
        exhausted_iters: bool = False,
        heartbeat_ok: bool = False,
        nomination_ok: bool | None = None,
        backend_error: bool = False,
        preempted: bool = False,
        latency_ms: float = 0.0,
        gpu_temp_delta_c: float = 0.0,
    ) -> EpisodeOutcome:
        """Score a completed episode, persist durably, and train if qualified."""
        end_ns = int(time.monotonic_ns() if ended_mono_ns is None else ended_mono_ns)
        ep = self._lookup_episode(episode_id)
        if ep is None:
            return EpisodeOutcome(
                episode_id=episode_id,
                surface="unknown",
                active_modulation=False,
                is_control=True,
                primary_utility=0.0,
                truncation_flag=False,
                malformed_flag=False,
                backend_error_flag=bool(backend_error),
                latency_ms=float(latency_ms),
                gpu_temp_delta_c=float(gpu_temp_delta_c),
                disqualified_reason="unknown_episode",
                trained=False,
            )

        surface = ep["surface"]
        active = bool(ep["active_modulation"])
        is_ctrl = bool(ep["is_control"])
        trunc_flag = int(truncations) > 0
        malf_flag = int(parse_errors) > 0
        err_flag = bool(backend_error)

        if not self.is_writer:
            return EpisodeOutcome(
                episode_id=episode_id,
                surface=surface,
                active_modulation=active,
                is_control=is_ctrl,
                primary_utility=0.0,
                truncation_flag=trunc_flag,
                malformed_flag=malf_flag,
                backend_error_flag=err_flag,
                latency_ms=max(0.0, float(latency_ms)),
                gpu_temp_delta_c=float(gpu_temp_delta_c),
                disqualified_reason="non_writer_process",
                trained=False,
            )

        # Deferred insert for shadow/owner rows (zero pre-call fsync on owner_reply!).
        ep_persisted = bool(ep.get("persisted", False))
        if not ep_persisted and ep.get("decision") is not None:
            ep_persisted = self._persist_decision(
                ep["decision"], ep["state_vec"], float(ep.get("created_wall_ts", time.time()))
            )

        disqualified = ""
        utility = 0.0
        if ep["boot_id"] != _BOOT_ID:
            disqualified = "cross_boot_outcome"
        elif end_ns <= int(ep["started_mono_ns"]):
            disqualified = "retrospective_outcome"
        elif preempted:
            disqualified = "preempted"
        elif not ep_persisted:
            disqualified = "episode_not_persisted"
        elif surface == "owner_reply":
            disqualified = "observation_only_adr0024"
        elif surface == "tool_planner":
            utility, disqualified = score_planner_episode(
                tool_total=tool_total,
                tool_succeeded=tool_succeeded,
                tool_failed=tool_failed,
                tool_pending=tool_pending,
                parse_errors=parse_errors,
                truncations=truncations,
                exhausted_iters=exhausted_iters,
                backend_error=backend_error,
            )
            if not active and not is_ctrl and disqualified == "":
                disqualified = "shadow_observation"
        elif surface == "daemon_cycle":
            utility, disqualified = score_background_episode(
                heartbeat_ok=heartbeat_ok,
                nomination_ok=nomination_ok,
                truncations=truncations,
                backend_error=backend_error,
            )
            if not active and not is_ctrl and disqualified == "":
                disqualified = "shadow_observation"
        else:
            disqualified = "unsupported_surface"

        # Serialize (DB INSERT -> survival accounting -> bandit update -> seq advance)
        # under `self._lock` so concurrent finishes NEVER interleave ledger seq vs train order!
        inserted_seq = 0
        trained = False
        with self._lock:
            if ep_persisted:
                try:
                    con = self._connect()
                    try:
                        cur = con.execute(
                            """
                            INSERT INTO continuous_outcomes (
                                episode_id, boot_id, ended_mono_ns, recorded_wall_ts,
                                primary_utility, truncation_flag, malformed_flag,
                                backend_error_flag, latency_ms, gpu_temp_delta_c,
                                disqualified_reason
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                episode_id,
                                _BOOT_ID,
                                end_ns,
                                time.time(),
                                float(utility),
                                1 if trunc_flag else 0,
                                1 if malf_flag else 0,
                                1 if err_flag else 0,
                                max(0.0, float(latency_ms)),
                                float(gpu_temp_delta_c),
                                disqualified,
                            ),
                        )
                        inserted_seq = int(cur.lastrowid or 0)
                        con.commit()
                    finally:
                        con.close()
                except sqlite3.IntegrityError:
                    disqualified = "duplicate_outcome"
                except Exception as exc:
                    logger.debug("continuous outcome persist skipped: %s", exc)

            if inserted_seq > 0 and ep_persisted:
                self._last_outcome_seq = max(self._last_outcome_seq, inserted_seq)
                if _qualifies_for_survival(
                    surface=surface,
                    active_modulation=active,
                    is_control=is_ctrl,
                    disqualified_reason=disqualified,
                ):
                    self._record_survival_locked(
                        surface=surface,
                        is_control=is_ctrl,
                        utility=utility,
                        failed=bool(trunc_flag or malf_flag or err_flag),
                        latency_ms=latency_ms,
                    )
                # Never train actor on pulled-back behavior samples (avoids importance-ratio bias).
                if (
                    active
                    and not is_ctrl
                    and disqualified == ""
                    and str(ep.get("fallback_reason") or "") != "survival_pullback"
                ):
                    self._bandit_update_locked(
                        ep["state_vec"], ep["sampled_u"], utility, float(ep["log_prob"])
                    )
                    trained = True
                self._unsaved += 1
                if self._unsaved >= 3:
                    with self._file_lock():
                        self._save_locked()

        return EpisodeOutcome(
            episode_id=episode_id,
            surface=surface,
            active_modulation=active,
            is_control=is_ctrl,
            primary_utility=float(utility),
            truncation_flag=trunc_flag,
            malformed_flag=malf_flag,
            backend_error_flag=err_flag,
            latency_ms=max(0.0, float(latency_ms)),
            gpu_temp_delta_c=float(gpu_temp_delta_c),
            disqualified_reason=disqualified,
            trained=trained,
        )

    def observe_organ_feedback(
        self,
        *,
        organ: str,
        state: PreCallState,
        sampled: SampledBroadcast,
        applied_gain: float,
        next_pre_rmse: float | None = None,
        hippo_pre_loss_base: float | None = None,
        hippo_pre_loss_mem: float | None = None,
    ) -> BroadcastSignals:
        """Out-of-sample continuous broadcast learning with strictly separated organ credit."""
        if not state.valid or not self.is_writer or organ not in ("motor", "cortex", "hippocampus"):
            return self._last_broadcast

        if organ in ("motor", "cortex"):
            if next_pre_rmse is None or not math.isfinite(next_pre_rmse):
                return self._last_broadcast
            raw_val = float(max(0.0, next_pre_rmse))
            proposed_gain = sampled.signals.plasticity_gain
        else:
            if (
                hippo_pre_loss_base is None
                or hippo_pre_loss_mem is None
                or not math.isfinite(hippo_pre_loss_base)
                or not math.isfinite(hippo_pre_loss_mem)
            ):
                return self._last_broadcast
            raw_val = float(hippo_pre_loss_base - hippo_pre_loss_mem)
            proposed_gain = sampled.signals.precision_gain

        vec_f32 = _roundtrip_f32(state.vector, NEUROMOD_STATE_DIM)
        mu_f32 = _roundtrip_f32(sampled.mu, 3)
        std_f32 = _roundtrip_f32(sampled.std, 3)
        u_f32 = _roundtrip_f32(sampled.sampled_u, 3)
        lp_f32 = _roundtrip_f32(sampled.log_probs, 3)

        # Serialize (preview -> DB INSERT -> baseline commit -> broadcast update -> seq advance)
        # under `self._lock` so concurrent threads NEVER diverge from ledger order.
        with self._lock:
            baseline, adv = self._preview_organ_baseline_locked(organ, raw_val)
            inserted_seq = 0
            try:
                con = self._connect()
                try:
                    cur = con.execute(
                        """
                        INSERT INTO continuous_feedback (
                            policy_version, sensor_schema_version, boot_id, recorded_wall_ts,
                            organ, is_control, state_blob, mu_blob, std_blob,
                            sampled_u_blob, log_probs_blob, proposed_gain, applied_gain,
                            raw_error, raw_baseline, advantage
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            POLICY_VERSION,
                            SENSOR_SCHEMA_VERSION,
                            _BOOT_ID,
                            time.time(),
                            organ,
                            1 if sampled.is_control else 0,
                            _pack_f32(vec_f32),
                            _pack_f32(mu_f32),
                            _pack_f32(std_f32),
                            _pack_f32(u_f32),
                            _pack_f32(lp_f32),
                            float(proposed_gain),
                            float(applied_gain),
                            float(raw_val),
                            float(baseline),
                            float(adv),
                        ),
                    )
                    inserted_seq = int(cur.lastrowid or 0)
                    con.commit()
                finally:
                    con.close()
            except Exception as exc:
                logger.debug("continuous_feedback persist skipped: %s", exc)
                return self._last_broadcast

            if inserted_seq <= 0:
                return self._last_broadcast

            self._advance_organ_baseline_locked(organ, raw_val)
            self._last_feedback_seq = max(self._last_feedback_seq, inserted_seq)
            # Only credit sampled gain if downstream guard did NOT halve/reject it!
            if not sampled.is_control and abs(float(applied_gain) - float(proposed_gain)) <= 1e-3:
                self._broadcast_update_locked(organ, vec_f32, u_f32, lp_f32, adv)
            self.net.eval()
            with torch.no_grad():
                mu_new, _ = self.net.forward_broadcast(torch.from_numpy(vec_f32).unsqueeze(0))
                sig = _broadcast_from_latent(mu_new.squeeze(0).numpy())
            self._last_broadcast = sig
            self._unsaved += 1
            if self._unsaved >= 5:
                with self._file_lock():
                    self._save_locked()
            return sig

    def rebuild_from_ledger(self, *, save_after: bool = True) -> tuple[int, int]:
        """Bit-exact Ruling #6 deterministic rebuild of actor, critic, AND broadcast from BLOB ledger."""
        with self._lock:
            con = self._connect()
            try:
                outcome_rows = con.execute(
                    """
                    SELECT o.seq, d.surface, d.active_modulation, d.is_control,
                           d.state_blob, d.sampled_u_blob, d.log_prob, d.fallback_reason,
                           o.primary_utility, o.truncation_flag, o.malformed_flag,
                           o.backend_error_flag, o.latency_ms, o.disqualified_reason
                    FROM continuous_outcomes o
                    JOIN continuous_decisions d ON d.episode_id = o.episode_id
                    WHERE d.policy_version = ? AND d.sensor_schema_version = ?
                    ORDER BY o.seq ASC
                    """,
                    (POLICY_VERSION, SENSOR_SCHEMA_VERSION),
                ).fetchall()
                fb_rows = con.execute(
                    """
                    SELECT seq, organ, is_control, state_blob, sampled_u_blob,
                           log_probs_blob, proposed_gain, applied_gain, raw_error, advantage
                    FROM continuous_feedback
                    WHERE policy_version = ? AND sensor_schema_version = ?
                    ORDER BY seq ASC
                    """,
                    (POLICY_VERSION, SENSOR_SCHEMA_VERSION),
                ).fetchall()
            finally:
                con.close()

            self._init_models(self.model_seed)
            self._survival = _survival_stats_empty()
            self.total_bandit_updates = 0
            self.total_organ_updates = 0
            self._last_outcome_seq = 0
            self._last_feedback_seq = 0
            self._ema_motor_err = None
            self._ema_cortex_err = None
            self._ema_hippo_gain = 0.0

            for (
                seq,
                surface,
                active_mod,
                is_ctrl,
                state_blob,
                u_blob,
                beh_lp,
                fb_reason,
                utility,
                trunc_flag,
                malf_flag,
                err_flag,
                latency_ms,
                dq_reason,
            ) in outcome_rows:
                self._last_outcome_seq = max(self._last_outcome_seq, int(seq))
                if _qualifies_for_survival(
                    surface=str(surface),
                    active_modulation=bool(active_mod),
                    is_control=bool(is_ctrl),
                    disqualified_reason=str(dq_reason),
                ):
                    self._record_survival_locked(
                        surface=str(surface),
                        is_control=bool(is_ctrl),
                        utility=float(utility),
                        failed=bool(trunc_flag or malf_flag or err_flag),
                        latency_ms=float(latency_ms),
                    )
                if (
                    active_mod
                    and not is_ctrl
                    and str(dq_reason) == ""
                    and str(fb_reason or "") != "survival_pullback"
                ):
                    vec = _unpack_f32(state_blob, NEUROMOD_STATE_DIM)
                    u_arr = _unpack_f32(u_blob, 3)
                    self._bandit_update_locked(vec, u_arr, float(utility), float(beh_lp))

            for (
                seq,
                organ,
                is_ctrl,
                state_blob,
                u_blob,
                lp_blob,
                prop_g,
                app_g,
                raw_err,
                adv,
            ) in fb_rows:
                self._last_feedback_seq = max(self._last_feedback_seq, int(seq))
                self._advance_organ_baseline_locked(str(organ), float(raw_err))
                if not is_ctrl and abs(float(app_g) - float(prop_g)) <= 1e-3:
                    vec = _unpack_f32(state_blob, NEUROMOD_STATE_DIM)
                    u_arr = _unpack_f32(u_blob, 3)
                    lp_arr = _unpack_f32(lp_blob, 3)
                    self._broadcast_update_locked(str(organ), vec, u_arr, lp_arr, float(adv))

            if save_after and self.is_writer:
                with self._file_lock():
                    self._save_locked()
            return self.total_bandit_updates, self.total_organ_updates

    def snapshot_stats(self) -> dict:
        with self._lock:
            b = self._last_broadcast
            surv_out = {}
            for surf in ("tool_planner", "daemon_cycle"):
                st = self._survival[surf]
                cn = int(st["ctrl_n"])
                mn = int(st["mod_n"])
                susp, pb = self._surface_survival_state_locked(surf)
                surv_out[surf] = {
                    "ctrl_n": cn,
                    "ctrl_fail_rate": round(st["ctrl_fail"] / cn, 4) if cn > 0 else None,
                    "mod_n": mn,
                    "mod_fail_rate": round(st["mod_fail"] / mn, 4) if mn > 0 else None,
                    "suspended": susp,
                    "pullback_scale": pb,
                }
            return {
                "policy_version": POLICY_VERSION,
                "sensor_schema_version": SENSOR_SCHEMA_VERSION,
                "mode": "continuous_gaussian_bandit",
                "state_dim": NEUROMOD_STATE_DIM,
                "is_writer": self.is_writer,
                "total_bandit_updates": self.total_bandit_updates,
                "total_organ_updates": self.total_organ_updates,
                "last_outcome_seq": self._last_outcome_seq,
                "last_feedback_seq": self._last_feedback_seq,
                "gain_bounds": [GAIN_MIN, GAIN_MAX],
                "control_domains": {
                    "temperature": list(TEMP_BOUNDS),
                    "top_p": list(TOP_P_BOUNDS),
                    "min_p": list(MIN_P_BOUNDS),
                },
                "broadcast": {
                    "arousal": b.arousal,
                    "precision": b.precision,
                    "plasticity": b.plasticity,
                    "exploration_gain": b.exploration_gain,
                    "precision_gain": b.precision_gain,
                    "plasticity_gain": b.plasticity_gain,
                },
                "survival": surv_out,
                "planner_active": os.environ.get("MAEZ_NEUROMOD_PLANNER_ACTIVE", "0").strip() == "1",
                "background_active": os.environ.get("MAEZ_NEUROMOD_BACKGROUND_ACTIVE", "0").strip() == "1",
                "owner_reply_mode": "observation_only_adr0024",
            }
