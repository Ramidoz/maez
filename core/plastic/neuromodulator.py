"""Organ #5 — Global Wordless Neuromodulator (Phase 3b, RTX 4090 native).

A lightweight CPU-only PyTorch neural controller that maps an immutable 40-D
wordless internal state vector (captured strictly BEFORE inference from a
lock-free cached snapshot — zero English text, zero prompt hashes, zero
post-call leakage, zero training-lock stall) into TWO coordinated outputs:

1. Cortical Posture Head (constrained contextual bandit):
   Selects an episode-level sampling/step posture (conservative / balanced /
   exploratory) for bounded tool-planning & background inference calls, while:
   - Keeping `owner_reply` strictly observation-only (ADR 0024 voice protection;
     zero pre-call DB fsync, zero modulation, zero training).
   - Keeping both `tool_planner` and `daemon_cycle` in shadow-first mode unless
     explicitly opted in via `MAEZ_NEUROMOD_PLANNER_ACTIVE=1` /
     `MAEZ_NEUROMOD_BACKGROUND_ACTIVE=1`.
   - Preserving exact caller identity on arm 1 (balanced/default).
   - Separating safety constraints (truncation, malformed tool calls, latency)
     from primary task utility, and excluding 0-tool `DONE` / `HEARTBEAT_OK` /
     `pending` consent episodes from bandit training so the controller cannot
     learn compulsive tool-calling or empty-reply collapse.

2. Multi-Organ Broadcast Head (`[arousal, precision, plasticity]`):
   Broadcasts global wordless gain multipliers in `[0.5, 2.0]` to:
   - Motor Brain & Cortex Brain online learning rates (`plasticity_gain`)
   - Motor Brain autonomous exploration drive (`exploration_gain`)
   - Plastic Hippocampus associative retrieval sharpness (`precision_gain`)
   Trained purely via out-of-sample advantage (NEXT-step pre-update Motor/Cortex
   RMSE vs running baseline; Hippocampus pre-update `loss_base - loss_mem` vs
   running baseline) — ZERO hardcoded heuristic target formulas and ZERO
   in-sample training-loss feedback loops.

Durability & Ruling #6 guarantees:
- Append-only SQLite ledger (`neuromodulator_episodes.db`) with WAL +
  `PRAGMA synchronous=FULL`, immutable `BEFORE UPDATE`/`BEFORE DELETE` triggers
  across `episodes`, `outcomes`, AND `organ_feedback`.
- Retrospective (`ended <= started` same boot) AND cross-boot (`boot_id != current`)
  outcomes are strictly disqualified — never patched.
- Single-writer protection (`maez_daemon.py` or explicit non-live temp dir) +
  advisory `flock` + `mtime_ns` sync prevent multi-process weight clobbering.
- Checkpoint records `(last_outcome_seq, last_organ_seq)` and automatically
  reconciles any missed ledger rows on startup; `rebuild_from_ledger()`
  deterministically reconstructs BOTH `q_net` AND `broadcast_net` from scratch.
"""

from __future__ import annotations

from contextlib import contextmanager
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
NUM_ARMS = 3  # 0=conservative, 1=balanced(default), 2=exploratory
ARM_NAMES = ("conservative", "balanced", "exploratory")

SURFACES = ("daemon_cycle", "tool_planner", "owner_reply")

SURFACE_TEMPS: dict[str, tuple[float, float, float]] = {
    "daemon_cycle": (0.45, 0.70, 0.85),
    "tool_planner": (0.05, 0.15, 0.25),
    "owner_reply": (0.70, 0.70, 0.70),
}
SURFACE_ITER_DELTAS: dict[str, tuple[int, int, int]] = {
    "daemon_cycle": (0, 0, 0),
    "tool_planner": (-1, 0, 1),
    "owner_reply": (0, 0, 0),
}

MIN_CONSTRAINT_SAMPLES = 4
MAX_TRUNC_SLACK = 0.10
MAX_MALFORMED_SLACK = 0.10
MAX_LATENCY_RATIO = 1.65

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_STATE_DIR = Path(os.environ.get("MAEZ_HOME") or REPO_ROOT) / "memory" / "plastic"
POLICY_VERSION = 2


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


@dataclass(frozen=True)
class PreCallState:
    """Immutable 40-D wordless state snapshot captured strictly BEFORE inference."""

    surface: str
    vector: np.ndarray  # shape (40,), float32, always finite
    valid: bool
    invalid_reason: str = ""


@dataclass(frozen=True)
class BroadcastSignals:
    """Wordless global neuromodulatory broadcast multipliers for all plastic organs."""

    arousal: float            # [-1, +1]
    precision: float          # [-1, +1]
    plasticity: float         # [-1, +1]
    exploration_gain: float   # [0.5, 2.0] -> Motor Brain curiosity exploration
    precision_gain: float     # [0.5, 2.0] -> Hippocampus inverse attention tau
    plasticity_gain: float    # [0.5, 2.0] -> Motor & Cortex Brain online LR


@dataclass(frozen=True)
class EpisodeDecision:
    """Episode-level neuromodulation decision held constant across retries."""

    episode_id: str
    surface: str
    boot_id: str
    started_mono_ns: int
    arm: int
    arm_name: str
    propensity: float
    policy_version: int
    active_modulation: bool
    base_temperature: float
    transmitted_temperature: float
    base_max_iters: int
    transmitted_max_iters: int
    broadcast: BroadcastSignals
    q_values: tuple[float, float, float]
    persisted: bool = True
    fallback_reason: str = ""


@dataclass(frozen=True)
class EpisodeOutcome:
    """Immutable post-episode scoring receipt."""

    episode_id: str
    surface: str
    arm: int
    primary_utility: float
    truncation_flag: bool
    malformed_flag: bool
    latency_ms: float
    gpu_temp_delta_c: float
    disqualified_reason: str
    trained: bool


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
    """Construct the exact 40-D wordless numeric state vector.

    Accepts ONLY numeric scalars/vectors and the 3-way surface identifier.
    Never accepts prompt text, tokens, or textual hashes.
    """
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

    vec = np.nan_to_num(vec, nan=0.0, posinf=1.0, neginf=-1.0).astype(np.float32)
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
    """Objective, non-compulsive scoring for tool-planning episodes.

    - Pure `DONE` (0 tools, clean stop) -> excluded (`neutral_no_tool`) so the
      bandit only compares postures conditioned on actual tool attempts and
      cannot learn to reward making gratuitous tool calls over `DONE`.
    - Pending Lane-2 consent card(s) only -> excluded (`pending_owner_consent`).
    - Backend exception -> negative (-0.75).
    - Decided tool executions -> centered success rate in [-1, +1] minus
      malformed/truncation/exhaustion penalties.
    """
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
    if decided > 0:
        base = float(n_ok - n_fail) / float(decided)
    else:
        base = 0.0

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


class NeuromodulatorNet(nn.Module):
    """Dual-head CPU-only wordless neuromodulator (~6.6K parameters)."""

    def __init__(self, state_dim: int = NEUROMOD_STATE_DIM, num_arms: int = NUM_ARMS):
        super().__init__()
        self.state_dim = int(state_dim)
        self.num_arms = int(num_arms)

        self.q_trunk = nn.Sequential(
            nn.Linear(self.state_dim, 64),
            nn.LayerNorm(64),
            nn.SiLU(),
            nn.Linear(64, 32),
            nn.LayerNorm(32),
            nn.SiLU(),
        )
        self.q_head = nn.Linear(32, self.num_arms)
        nn.init.zeros_(self.q_head.weight)
        with torch.no_grad():
            self.q_head.bias.zero_()
            if self.num_arms > 1:
                self.q_head.bias[1] = 0.05

        self.broadcast_net = nn.Sequential(
            nn.Linear(self.state_dim, 32),
            nn.LayerNorm(32),
            nn.SiLU(),
            nn.Linear(32, 3),
        )
        # Exact 1.0x cold-start broadcast gains across all plastic organs.
        nn.init.zeros_(self.broadcast_net[-1].weight)
        nn.init.zeros_(self.broadcast_net[-1].bias)

    def forward_q(self, x: torch.Tensor) -> torch.Tensor:
        return self.q_head(self.q_trunk(x))

    def forward_broadcast(self, x: torch.Tensor) -> torch.Tensor:
        return torch.tanh(self.broadcast_net(x))


def _broadcast_from_vec(raw_3: np.ndarray) -> BroadcastSignals:
    arousal = float(max(-1.0, min(1.0, raw_3[0])))
    precision = float(max(-1.0, min(1.0, raw_3[1])))
    plasticity = float(max(-1.0, min(1.0, raw_3[2])))
    ln2 = math.log(2.0)
    return BroadcastSignals(
        arousal=round(arousal, 4),
        precision=round(precision, 4),
        plasticity=round(plasticity, 4),
        exploration_gain=round(float(math.exp(ln2 * arousal)), 4),
        precision_gain=round(float(math.exp(ln2 * precision)), 4),
        plasticity_gain=round(float(math.exp(ln2 * plasticity)), 4),
    )


_NEUTRAL_BROADCAST = BroadcastSignals(
    arousal=0.0,
    precision=0.0,
    plasticity=0.0,
    exploration_gain=1.0,
    precision_gain=1.0,
    plasticity_gain=1.0,
)


def _arm_stats_empty() -> dict[str, dict[int, dict[str, float]]]:
    return {
        surf: {
            arm: {
                "n": 0.0,
                "utility_sum": 0.0,
                "trunc_sum": 0.0,
                "malformed_sum": 0.0,
                "latency_sum": 0.0,
            }
            for arm in range(NUM_ARMS)
        }
        for surf in SURFACES
    }


def _apply_surface_envelope(
    surface: str,
    arm: int,
    base_temperature: float,
    base_max_iters: int,
) -> tuple[float, int]:
    """Map discrete arm to bounded surface controls; arm 1 is EXACT identity."""
    idx = arm if 0 <= arm < NUM_ARMS else 1
    if idx == 1:
        return float(base_temperature), int(base_max_iters)
    temps = SURFACE_TEMPS.get(surface, (base_temperature, base_temperature, base_temperature))
    deltas = SURFACE_ITER_DELTAS.get(surface, (0, 0, 0))
    temp = float(temps[idx])
    base_i = int(base_max_iters)
    if surface == "tool_planner" and 2 <= base_i <= 8:
        eff_iters = max(2, min(8, base_i + int(deltas[idx])))
    else:
        eff_iters = base_i
    return temp, eff_iters


class LiveNeuromodulator:
    """Durable, lock-safe, single-writer, ledger-reconciled Organ #5 runtime."""

    def __init__(
        self,
        *,
        state_dir: Path | str = DEFAULT_STATE_DIR,
        seed: int | None = None,
        lr: float = 5e-3,
        broadcast_lr: float = 3e-3,
        explore_eps: float = 0.25,
        broadcast_explore_std: float = 0.18,
    ) -> None:
        self.state_dir = Path(state_dir)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.ckpt_path = self.state_dir / "neuromodulator.pt"
        self.db_path = self.state_dir / "neuromodulator_episodes.db"
        self.lock_path = self.state_dir / ".neuromodulator.lock"

        # Deterministic torch init seed (always 1337 unless caller sets one for rebuild parity),
        # while live exploration RNG uses OS entropy unless explicit seed is provided.
        self.model_seed = 1337 if seed is None else int(seed)
        self.lr = float(lr)
        self.broadcast_lr = float(broadcast_lr)
        self.explore_eps = float(max(0.0, min(1.0, explore_eps)))
        self.broadcast_explore_std = float(max(0.0, min(0.5, broadcast_explore_std)))
        self.is_writer = _is_writer_process(self.state_dir)

        self._lock = threading.RLock()
        self._rng = np.random.default_rng(seed)
        self._init_models(self.model_seed)
        self._arm_stats = _arm_stats_empty()
        self.total_bandit_updates: int = 0
        self.total_organ_updates: int = 0
        self._last_outcome_seq: int = 0
        self._last_organ_seq: int = 0
        self._loaded_mtime_ns: int = 0
        self._last_broadcast: BroadcastSignals = _NEUTRAL_BROADCAST
        self._ema_motor_err: float | None = None
        self._ema_hippo_gain: float = 0.0
        self._open_episodes: dict[str, dict] = {}
        self._unsaved: int = 0

        self._init_db()
        self._load_and_reconcile_on_startup()

    def _init_models(self, seed: int) -> None:
        torch.manual_seed(int(seed))
        self.net = NeuromodulatorNet(state_dim=NEUROMOD_STATE_DIM, num_arms=NUM_ARMS)
        q_params = list(self.net.q_trunk.parameters()) + list(self.net.q_head.parameters())
        b_params = list(self.net.broadcast_net.parameters())
        self.opt_bandit = torch.optim.AdamW(q_params, lr=self.lr, weight_decay=1e-4)
        self.opt_broadcast = torch.optim.AdamW(b_params, lr=self.broadcast_lr, weight_decay=1e-4)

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
                CREATE TABLE IF NOT EXISTS episodes (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    episode_id TEXT UNIQUE NOT NULL,
                    boot_id TEXT NOT NULL,
                    started_mono_ns INTEGER NOT NULL,
                    created_wall_ts REAL NOT NULL,
                    surface TEXT NOT NULL,
                    active_modulation INTEGER NOT NULL,
                    arm INTEGER NOT NULL,
                    propensity REAL NOT NULL,
                    policy_version INTEGER NOT NULL,
                    state_json TEXT NOT NULL,
                    broadcast_json TEXT NOT NULL,
                    base_temp REAL NOT NULL,
                    transmitted_temp REAL NOT NULL,
                    base_max_iters INTEGER NOT NULL,
                    transmitted_max_iters INTEGER NOT NULL,
                    sensor_schema_version INTEGER NOT NULL DEFAULT 1
                );
                CREATE TABLE IF NOT EXISTS outcomes (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    episode_id TEXT UNIQUE NOT NULL,
                    boot_id TEXT NOT NULL,
                    ended_mono_ns INTEGER NOT NULL,
                    recorded_wall_ts REAL NOT NULL,
                    primary_utility REAL NOT NULL,
                    truncation_flag INTEGER NOT NULL,
                    malformed_flag INTEGER NOT NULL,
                    latency_ms REAL NOT NULL,
                    gpu_temp_delta_c REAL NOT NULL,
                    tool_total INTEGER NOT NULL,
                    tool_succeeded INTEGER NOT NULL,
                    tool_failed INTEGER NOT NULL,
                    tool_pending INTEGER NOT NULL,
                    heartbeat_ok INTEGER NOT NULL,
                    exhausted_iters INTEGER NOT NULL,
                    disqualified_reason TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS organ_feedback (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    boot_id TEXT NOT NULL,
                    recorded_wall_ts REAL NOT NULL,
                    state_json TEXT NOT NULL,
                    applied_m_json TEXT NOT NULL,
                    motor_adv REAL,
                    hippo_adv REAL,
                    sensor_schema_version INTEGER NOT NULL DEFAULT 1
                );
                CREATE TRIGGER IF NOT EXISTS episodes_no_update
                BEFORE UPDATE ON episodes
                BEGIN
                    SELECT RAISE(ABORT, 'episodes table is append-only');
                END;
                CREATE TRIGGER IF NOT EXISTS episodes_no_delete
                BEFORE DELETE ON episodes
                BEGIN
                    SELECT RAISE(ABORT, 'episodes table is append-only');
                END;
                CREATE TRIGGER IF NOT EXISTS outcomes_no_update
                BEFORE UPDATE ON outcomes
                BEGIN
                    SELECT RAISE(ABORT, 'outcomes table is append-only');
                END;
                CREATE TRIGGER IF NOT EXISTS outcomes_no_delete
                BEFORE DELETE ON outcomes
                BEGIN
                    SELECT RAISE(ABORT, 'outcomes table is append-only');
                END;
                CREATE TRIGGER IF NOT EXISTS organ_feedback_no_update
                BEFORE UPDATE ON organ_feedback
                BEGIN
                    SELECT RAISE(ABORT, 'organ_feedback table is append-only');
                END;
                CREATE TRIGGER IF NOT EXISTS organ_feedback_no_delete
                BEFORE DELETE ON organ_feedback
                BEGIN
                    SELECT RAISE(ABORT, 'organ_feedback table is append-only');
                END;
                """
            )
            # Forward-compatible migration for existing v1 DBs (safe append-only ALTER TABLE ADD COLUMN).
            for tbl in ("episodes", "organ_feedback"):
                cols = {r[1] for r in con.execute(f"PRAGMA table_info({tbl})").fetchall()}
                if "sensor_schema_version" not in cols:
                    con.execute(
                        f"ALTER TABLE {tbl} ADD COLUMN sensor_schema_version INTEGER NOT NULL DEFAULT 1"
                    )
            con.commit()
        finally:
            con.close()

    def _load_and_reconcile_on_startup(self) -> None:
        loaded_ok = False
        if self.ckpt_path.exists():
            try:
                with self._file_lock():
                    st_stat = self.ckpt_path.stat()
                    payload = torch.load(self.ckpt_path, map_location="cpu", weights_only=False)
                ckpt_schema = int(payload.get("sensor_schema_version", 1))
                if ckpt_schema != SENSOR_SCHEMA_VERSION:
                    if self.is_writer:
                        archive = self.ckpt_path.with_name(
                            f"{self.ckpt_path.name}.schema_v{ckpt_schema}.archive.{int(time.time())}"
                        )
                        try:
                            self.ckpt_path.replace(archive)
                            logger.info(
                                "Archived neuromodulator checkpoint (sensor_schema v%d -> v%d) -> %s",
                                ckpt_schema,
                                SENSOR_SCHEMA_VERSION,
                                archive.name,
                            )
                        except OSError:
                            logger.warning("Failed to archive legacy neuromodulator checkpoint")
                    self.rebuild_from_ledger(save_after=self.is_writer)
                    return
                self.net.load_state_dict(payload["model_state"])
                self.opt_bandit.load_state_dict(payload["opt_bandit_state"])
                self.opt_broadcast.load_state_dict(payload["opt_broadcast_state"])
                self.total_bandit_updates = int(payload.get("total_bandit_updates", 0))
                self.total_organ_updates = int(payload.get("total_organ_updates", 0))
                self._last_outcome_seq = int(payload.get("last_outcome_seq", 0))
                self._last_organ_seq = int(payload.get("last_organ_seq", 0))
                self._ema_motor_err = payload.get("ema_motor_err", None)
                self._ema_hippo_gain = float(payload.get("ema_hippo_gain", 0.0))
                self._loaded_mtime_ns = st_stat.st_mtime_ns
                saved_stats = payload.get("arm_stats")
                if isinstance(saved_stats, dict):
                    merged = _arm_stats_empty()
                    for surf in SURFACES:
                        if surf in saved_stats:
                            for arm in range(NUM_ARMS):
                                row = saved_stats[surf].get(arm) or saved_stats[surf].get(str(arm))
                                if isinstance(row, dict):
                                    for k in merged[surf][arm]:
                                        if k in row:
                                            merged[surf][arm][k] = float(row[k])
                    self._arm_stats = merged
                loaded_ok = True
            except Exception as exc:
                if self.is_writer:
                    quarantine = self.ckpt_path.with_suffix(f".pt.corrupt.{int(time.time())}")
                    try:
                        self.ckpt_path.replace(quarantine)
                        logger.warning(
                            "Quarantined corrupt neuromodulator checkpoint -> %s (%s)",
                            quarantine,
                            exc,
                        )
                    except OSError:
                        logger.warning("Failed to quarantine corrupt neuromodulator checkpoint: %s", exc)

        if not loaded_ok:
            self.rebuild_from_ledger(save_after=self.is_writer)
            return

        # Reconcile any ledger rows written after the last checkpoint flush (crash recovery).
        self._reconcile_delta_from_ledger()

    def _reconcile_delta_from_ledger(self) -> int:
        con = self._connect()
        try:
            outcome_rows = con.execute(
                """
                SELECT o.seq, e.surface, e.active_modulation, e.arm, e.propensity, e.state_json,
                       o.primary_utility, o.truncation_flag, o.malformed_flag,
                       o.latency_ms, o.disqualified_reason
                FROM outcomes o
                JOIN episodes e ON e.episode_id = o.episode_id
                WHERE o.seq > ? AND e.sensor_schema_version = ?
                ORDER BY o.seq ASC
                """,
                (self._last_outcome_seq, SENSOR_SCHEMA_VERSION),
            ).fetchall()
            organ_rows = con.execute(
                """
                SELECT seq, state_json, applied_m_json, motor_adv, hippo_adv
                FROM organ_feedback
                WHERE seq > ? AND sensor_schema_version = ?
                ORDER BY seq ASC
                """,
                (self._last_organ_seq, SENSOR_SCHEMA_VERSION),
            ).fetchall()
        finally:
            con.close()

        replayed = 0
        with self._lock:
            for (
                seq,
                surface,
                active_mod,
                arm,
                propensity,
                state_json,
                utility,
                trunc_flag,
                malf_flag,
                latency_ms,
                dq_reason,
            ) in outcome_rows:
                self._last_outcome_seq = max(self._last_outcome_seq, int(seq))
                if not active_mod or dq_reason in ("retrospective_outcome", "cross_boot_outcome", "preempted"):
                    continue
                self._record_arm_stats_locked(
                    surface=str(surface),
                    arm=int(arm),
                    utility=float(utility),
                    trunc_flag=bool(trunc_flag),
                    malf_flag=bool(malf_flag),
                    latency_ms=float(latency_ms),
                )
                if str(dq_reason) == "":
                    vec = np.asarray(json.loads(state_json), dtype=np.float32)
                    if vec.shape == (NEUROMOD_STATE_DIM,) and bool(np.all(np.isfinite(vec))):
                        self._bandit_update_locked(vec, int(arm), float(utility), float(propensity))
                        replayed += 1

            for seq, state_json, applied_m_json, motor_adv, hippo_adv in organ_rows:
                self._last_organ_seq = max(self._last_organ_seq, int(seq))
                vec = np.asarray(json.loads(state_json), dtype=np.float32)
                m_app = np.asarray(json.loads(applied_m_json), dtype=np.float32)
                if vec.shape == (NEUROMOD_STATE_DIM,) and m_app.shape == (3,):
                    self._broadcast_update_locked(vec, m_app, motor_adv, hippo_adv)
                    replayed += 1

            if replayed > 0 and self.is_writer:
                with self._file_lock():
                    self._save_locked()
        return replayed

    def _reload_if_newer_locked(self) -> None:
        """Read-only processes stay synchronized with daemon's latest checkpoint."""
        if self.is_writer or not self.ckpt_path.exists():
            return
        try:
            mtime = self.ckpt_path.stat().st_mtime_ns
            if mtime <= self._loaded_mtime_ns:
                return
            payload = torch.load(self.ckpt_path, map_location="cpu", weights_only=False)
            self.net.load_state_dict(payload["model_state"])
            self.total_bandit_updates = int(payload.get("total_bandit_updates", 0))
            self.total_organ_updates = int(payload.get("total_organ_updates", 0))
            self._last_outcome_seq = int(payload.get("last_outcome_seq", 0))
            self._last_organ_seq = int(payload.get("last_organ_seq", 0))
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
            "broadcast_lr": self.broadcast_lr,
            "model_state": self.net.state_dict(),
            "opt_bandit_state": self.opt_bandit.state_dict(),
            "opt_broadcast_state": self.opt_broadcast.state_dict(),
            "total_bandit_updates": self.total_bandit_updates,
            "total_organ_updates": self.total_organ_updates,
            "last_outcome_seq": self._last_outcome_seq,
            "last_organ_seq": self._last_organ_seq,
            "ema_motor_err": self._ema_motor_err,
            "ema_hippo_gain": self._ema_hippo_gain,
            "arm_stats": self._arm_stats,
        }
        torch.save(payload, tmp)
        tmp.replace(self.ckpt_path)
        self._loaded_mtime_ns = self.ckpt_path.stat().st_mtime_ns
        self._unsaved = 0
        return self.ckpt_path

    def predict_q(self, state_vec: np.ndarray) -> np.ndarray:
        """Pure wordless forward pass returning expected utility per arm."""
        vec = np.asarray(state_vec, dtype=np.float32).reshape(NEUROMOD_STATE_DIM)
        if not bool(np.all(np.isfinite(vec))):
            return np.array([0.0, 0.05, 0.0], dtype=np.float32)
        with self._lock:
            self._reload_if_newer_locked()
            self.net.eval()
            with torch.no_grad():
                q = self.net.forward_q(torch.from_numpy(vec).unsqueeze(0)).squeeze(0).numpy()
        return np.asarray(q, dtype=np.float32)

    def broadcast_signals(
        self,
        state: PreCallState,
        *,
        explore: bool = False,
    ) -> BroadcastSignals:
        """Compute wordless global broadcast gains `[arousal, precision, plasticity]`.

        When `explore=True`, adds small bounded zero-mean Gaussian exploration
        noise so out-of-sample organ feedback can discover whether higher/lower
        plasticity, arousal, or precision actually reduces next-step error.
        """
        if not state.valid:
            return _NEUTRAL_BROADCAST
        with self._lock:
            self._reload_if_newer_locked()
            self.net.eval()
            with torch.no_grad():
                m = self.net.forward_broadcast(
                    torch.from_numpy(state.vector).unsqueeze(0)
                ).squeeze(0).numpy()
            if explore and self.broadcast_explore_std > 0.0:
                noise = self._rng.normal(0.0, self.broadcast_explore_std, size=3).astype(np.float32)
                m = np.clip(m + noise, -0.95, 0.95)
            sig = _broadcast_from_vec(m)
            self._last_broadcast = sig
            return sig

    def eligible_arms(self, surface: str) -> tuple[int, ...]:
        """Return arms passing safety constraint tolerances vs default arm (1)."""
        if surface == "owner_reply":
            return (1,)
        with self._lock:
            surf_stats = self._arm_stats.get(surface)
            if not surf_stats:
                return (0, 1, 2)
            def_s = surf_stats[1]
            def_n = def_s["n"]
            def_trunc = (def_s["trunc_sum"] / def_n) if def_n > 0 else 0.0
            def_malf = (def_s["malformed_sum"] / def_n) if def_n > 0 else 0.0
            def_lat = (def_s["latency_sum"] / def_n) if def_n > 0 else 0.0

            allowed: list[int] = []
            for arm in range(NUM_ARMS):
                if arm == 1:
                    allowed.append(1)
                    continue
                st = surf_stats[arm]
                n = st["n"]
                if n < MIN_CONSTRAINT_SAMPLES:
                    allowed.append(arm)
                    continue
                trunc_rate = st["trunc_sum"] / n
                malf_rate = st["malformed_sum"] / n
                avg_lat = st["latency_sum"] / n
                if trunc_rate > def_trunc + MAX_TRUNC_SLACK:
                    continue
                if malf_rate > def_malf + MAX_MALFORMED_SLACK:
                    continue
                if def_lat > 50.0 and avg_lat > def_lat * MAX_LATENCY_RATIO:
                    continue
                allowed.append(arm)
            return tuple(allowed)

    def _select_arm_locked(
        self,
        surface: str,
        state_vec: np.ndarray,
        forced_arm: int | None = None,
        forced_propensity: float | None = None,
    ) -> tuple[int, float, tuple[float, float, float]]:
        self.net.eval()
        with torch.no_grad():
            q_np = self.net.forward_q(torch.from_numpy(state_vec).unsqueeze(0)).squeeze(0).numpy()
        q_tuple = (float(q_np[0]), float(q_np[1]), float(q_np[2]))

        if forced_arm is not None and 0 <= int(forced_arm) < NUM_ARMS:
            prop = float(forced_propensity) if forced_propensity is not None else 1.0
            return int(forced_arm), max(0.01, min(1.0, prop)), q_tuple

        eligible = self.eligible_arms(surface)
        if len(eligible) <= 1:
            return 1, 1.0, q_tuple

        best_arm = max(eligible, key=lambda a: (q_tuple[a], 1 if a == 1 else 0))
        eps = self.explore_eps
        k = len(eligible)
        probs = {
            a: (1.0 - eps + eps / k) if a == best_arm else (eps / k)
            for a in eligible
        }
        arms_arr = np.array(eligible, dtype=np.int64)
        p_arr = np.array([probs[a] for a in eligible], dtype=np.float64)
        p_arr = p_arr / p_arr.sum()
        chosen = int(self._rng.choice(arms_arr, p=p_arr))
        return chosen, float(probs[chosen]), q_tuple

    def begin_episode(
        self,
        *,
        state: PreCallState,
        base_temperature: float,
        base_max_iters: int = 1,
        allow_active: bool = False,
        forced_arm: int | None = None,
        forced_propensity: float | None = None,
    ) -> EpisodeDecision:
        """Capture one immutable episode decision BEFORE inference starts.

        - `owner_reply` NEVER touches SQLite before inference (zero pre-call fsync)
          and ALWAYS returns exact caller defaults (ADR 0024).
        - Non-writer processes stay observation-only without mutating live weights.
        """
        ep_id = f"nm-{uuid.uuid4().hex[:16]}"
        started_ns = time.monotonic_ns()
        created_ts = time.time()

        # Hard ADR 0024 protection: owner_reply is observation-only, zero pre-call DB stall.
        if state.surface == "owner_reply":
            bcast = self.broadcast_signals(state)
            q_vals = tuple(float(v) for v in self.predict_q(state.vector))
            dec = EpisodeDecision(
                episode_id=ep_id,
                surface="owner_reply",
                boot_id=_BOOT_ID,
                started_mono_ns=started_ns,
                arm=1,
                arm_name=ARM_NAMES[1],
                propensity=1.0,
                policy_version=POLICY_VERSION,
                active_modulation=False,
                base_temperature=float(base_temperature),
                transmitted_temperature=float(base_temperature),
                base_max_iters=int(base_max_iters),
                transmitted_max_iters=int(base_max_iters),
                broadcast=bcast,
                q_values=(q_vals[0], q_vals[1], q_vals[2]),
                persisted=False,
                fallback_reason="observation_only_adr0024",
            )
            with self._lock:
                self._cache_open_episode_locked(dec, state.vector, persisted=False)
            return dec

        if not state.valid:
            dec = EpisodeDecision(
                episode_id=ep_id,
                surface=state.surface,
                boot_id=_BOOT_ID,
                started_mono_ns=started_ns,
                arm=1,
                arm_name=ARM_NAMES[1],
                propensity=1.0,
                policy_version=POLICY_VERSION,
                active_modulation=False,
                base_temperature=float(base_temperature),
                transmitted_temperature=float(base_temperature),
                base_max_iters=int(base_max_iters),
                transmitted_max_iters=int(base_max_iters),
                broadcast=_NEUTRAL_BROADCAST,
                q_values=(0.0, 0.05, 0.0),
                persisted=False,
                fallback_reason=f"invalid_state:{state.invalid_reason}",
            )
            persisted = self._persist_episode(dec, state.vector, created_ts) if self.is_writer else False
            return EpisodeDecision(**{**dec.__dict__, "persisted": persisted})

        with self._lock:
            self._reload_if_newer_locked()
            bcast = self.broadcast_signals(state)
            arm, propensity, q_tuple = self._select_arm_locked(
                state.surface,
                state.vector,
                forced_arm=forced_arm,
                forced_propensity=forced_propensity,
            )

        active = bool(allow_active and self.is_writer)
        if active:
            tx_temp, tx_iters = _apply_surface_envelope(
                state.surface, arm, base_temperature, base_max_iters
            )
        else:
            tx_temp = float(base_temperature)
            tx_iters = int(base_max_iters)

        dec = EpisodeDecision(
            episode_id=ep_id,
            surface=state.surface,
            boot_id=_BOOT_ID,
            started_mono_ns=started_ns,
            arm=arm,
            arm_name=ARM_NAMES[arm],
            propensity=propensity,
            policy_version=POLICY_VERSION,
            active_modulation=active,
            base_temperature=float(base_temperature),
            transmitted_temperature=tx_temp,
            base_max_iters=int(base_max_iters),
            transmitted_max_iters=tx_iters,
            broadcast=bcast,
            q_values=q_tuple,
            persisted=False,
            fallback_reason="" if active else ("non_writer_process" if not self.is_writer else "shadow_mode"),
        )
        # Only active episodes need durable pre-call persistence; shadow episodes defer until finish.
        if active:
            persisted = self._persist_episode(dec, state.vector, created_ts)
            dec = EpisodeDecision(**{**dec.__dict__, "persisted": persisted})
        else:
            with self._lock:
                self._cache_open_episode_locked(dec, state.vector, persisted=False, created_ts=created_ts)
        return dec

    def _cache_open_episode_locked(
        self,
        dec: EpisodeDecision,
        state_vec: np.ndarray,
        *,
        persisted: bool,
        created_ts: float | None = None,
    ) -> None:
        self._open_episodes[dec.episode_id] = {
            "decision": dec,
            "surface": dec.surface,
            "boot_id": dec.boot_id,
            "started_mono_ns": dec.started_mono_ns,
            "created_wall_ts": float(time.time() if created_ts is None else created_ts),
            "active_modulation": dec.active_modulation,
            "arm": dec.arm,
            "propensity": dec.propensity,
            "state_vec": state_vec.copy(),
            "persisted": bool(persisted),
        }
        if len(self._open_episodes) > 256:
            oldest = next(iter(self._open_episodes))
            self._open_episodes.pop(oldest, None)

    def _persist_episode(
        self,
        dec: EpisodeDecision,
        state_vec: np.ndarray,
        created_wall_ts: float,
    ) -> bool:
        state_json = json.dumps([round(float(x), 5) for x in state_vec.tolist()])
        bcast_json = json.dumps(
            {
                "arousal": dec.broadcast.arousal,
                "precision": dec.broadcast.precision,
                "plasticity": dec.broadcast.plasticity,
                "exploration_gain": dec.broadcast.exploration_gain,
                "precision_gain": dec.broadcast.precision_gain,
                "plasticity_gain": dec.broadcast.plasticity_gain,
            }
        )
        persisted = False
        try:
            con = self._connect()
            try:
                con.execute(
                    """
                    INSERT INTO episodes (
                        episode_id, boot_id, started_mono_ns, created_wall_ts,
                        surface, active_modulation, arm, propensity, policy_version,
                        state_json, broadcast_json, base_temp, transmitted_temp,
                        base_max_iters, transmitted_max_iters, sensor_schema_version
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        dec.episode_id,
                        dec.boot_id,
                        dec.started_mono_ns,
                        created_wall_ts,
                        dec.surface,
                        1 if dec.active_modulation else 0,
                        dec.arm,
                        dec.propensity,
                        dec.policy_version,
                        state_json,
                        bcast_json,
                        dec.base_temperature,
                        dec.transmitted_temperature,
                        dec.base_max_iters,
                        dec.transmitted_max_iters,
                        SENSOR_SCHEMA_VERSION,
                    ),
                )
                con.commit()
                persisted = True
            finally:
                con.close()
        except Exception as exc:
            logger.debug("neuromodulator episode persist skipped: %s", exc)
            persisted = False

        with self._lock:
            self._cache_open_episode_locked(dec, state_vec, persisted=persisted, created_ts=created_wall_ts)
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
                           arm, propensity, state_json
                    FROM episodes WHERE episode_id = ?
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
                "arm": int(row[4]),
                "propensity": float(row[5]),
                "state_vec": np.asarray(json.loads(row[6]), dtype=np.float32),
                "persisted": True,
            }
        except Exception:
            return None

    def _record_arm_stats_locked(
        self,
        *,
        surface: str,
        arm: int,
        utility: float,
        trunc_flag: bool,
        malf_flag: bool,
        latency_ms: float,
    ) -> None:
        if surface not in self._arm_stats or not (0 <= arm < NUM_ARMS):
            return
        st = self._arm_stats[surface][arm]
        st["n"] += 1.0
        st["utility_sum"] += float(utility)
        st["trunc_sum"] += 1.0 if trunc_flag else 0.0
        st["malformed_sum"] += 1.0 if malf_flag else 0.0
        st["latency_sum"] += max(0.0, float(latency_ms))

    def _bandit_update_locked(
        self,
        state_vec: np.ndarray,
        arm: int,
        utility: float,
        propensity: float,
    ) -> None:
        """Update ONLY the chosen arm Q(s, a) with clipped IPS weighting."""
        self.net.train()
        x_t = torch.from_numpy(state_vec.astype(np.float32)).unsqueeze(0)
        y_t = torch.tensor(float(utility), dtype=torch.float32)
        ips_w = float(min(4.0, 1.0 / max(0.10, float(propensity))))

        self.opt_bandit.zero_grad(set_to_none=True)
        q_pred = self.net.forward_q(x_t)[0, int(arm)]
        loss = ips_w * F.mse_loss(q_pred, y_t)
        loss.backward()
        q_params = list(self.net.q_trunk.parameters()) + list(self.net.q_head.parameters())
        torch.nn.utils.clip_grad_norm_(q_params, max_norm=2.0)
        self.opt_bandit.step()
        self.total_bandit_updates += 1

    def _broadcast_update_locked(
        self,
        state_vec: np.ndarray,
        applied_m: np.ndarray,
        motor_adv: float | None,
        hippo_adv: float | None,
    ) -> None:
        """Pure out-of-sample advantage policy gradient on `broadcast_net` (zero hardcoded formula!).

        For each channel `i`:
        - If applied gain perturbation reduced NEXT-step out-of-sample error (`adv > 0`),
          nudge mean prediction toward `applied_m[i]` (bounded within `[-0.85, +0.85]`).
        - If applied gain hurt NEXT-step error (`adv < 0`), nudge away from `applied_m[i]`
          back toward neutral / opposite side.
        """
        if motor_adv is None and hippo_adv is None:
            return
        self.net.train()
        x_t = torch.from_numpy(state_vec.astype(np.float32)).unsqueeze(0)
        m_mean = self.net.forward_broadcast(x_t).squeeze(0)  # [3]
        applied_t = torch.from_numpy(np.clip(applied_m, -0.95, 0.95).astype(np.float32))

        losses = []
        if motor_adv is not None and math.isfinite(motor_adv):
            adv_m = float(max(-1.0, min(1.0, motor_adv)))
            # Positive advantage pulls toward applied [arousal, plasticity];
            # negative advantage pulls away toward -applied (clamped).
            target_arousal = torch.clamp(
                m_mean[0].detach() + adv_m * (applied_t[0] - m_mean[0].detach()),
                -0.85,
                0.85,
            )
            target_plast = torch.clamp(
                m_mean[2].detach() + adv_m * (applied_t[2] - m_mean[2].detach()),
                -0.85,
                0.85,
            )
            losses.append(F.smooth_l1_loss(m_mean[0], target_arousal))
            losses.append(F.smooth_l1_loss(m_mean[2], target_plast))

        if hippo_adv is not None and math.isfinite(hippo_adv):
            adv_h = float(max(-1.0, min(1.0, hippo_adv)))
            target_prec = torch.clamp(
                m_mean[1].detach() + adv_h * (applied_t[1] - m_mean[1].detach()),
                -0.85,
                0.85,
            )
            losses.append(F.smooth_l1_loss(m_mean[1], target_prec))

        if not losses:
            return

        self.opt_broadcast.zero_grad(set_to_none=True)
        loss = torch.stack(losses).mean()
        loss.backward()
        torch.nn.utils.clip_grad_norm_(self.net.broadcast_net.parameters(), max_norm=2.0)
        self.opt_broadcast.step()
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
                arm=1,
                primary_utility=0.0,
                truncation_flag=False,
                malformed_flag=False,
                latency_ms=float(latency_ms),
                gpu_temp_delta_c=float(gpu_temp_delta_c),
                disqualified_reason="unknown_episode",
                trained=False,
            )

        surface = ep["surface"]
        arm = int(ep["arm"])
        active = bool(ep["active_modulation"])
        trunc_flag = int(truncations) > 0
        malf_flag = int(parse_errors) > 0

        # Non-writer processes never write to the live shared ledger/checkpoint.
        if not self.is_writer:
            return EpisodeOutcome(
                episode_id=episode_id,
                surface=surface,
                arm=arm,
                primary_utility=0.0,
                truncation_flag=trunc_flag,
                malformed_flag=malf_flag,
                latency_ms=max(0.0, float(latency_ms)),
                gpu_temp_delta_c=float(gpu_temp_delta_c),
                disqualified_reason="non_writer_process",
                trained=False,
            )

        # Deferred episode insert for shadow/owner observation rows (zero pre-call fsync!).
        ep_persisted = bool(ep.get("persisted", False))
        if not ep_persisted and not active and ep.get("decision") is not None:
            ep_persisted = self._persist_episode(
                ep["decision"], ep["state_vec"], float(ep.get("created_wall_ts", time.time()))
            )

        disqualified = ""
        utility = 0.0

        # 1. Cross-boot & temporal causality guards (strictly never patch!)
        if ep["boot_id"] != _BOOT_ID:
            disqualified = "cross_boot_outcome"
        elif end_ns <= int(ep["started_mono_ns"]):
            disqualified = "retrospective_outcome"
        elif preempted:
            disqualified = "preempted"
        elif not ep_persisted:
            disqualified = "episode_not_persisted"
        # 2. ADR 0024 guard: owner_reply is NEVER trained on.
        elif surface == "owner_reply":
            disqualified = "observation_only_adr0024"
        # 3. Shadow observations are recorded cleanly without training the active bandit.
        elif not active:
            if surface == "daemon_cycle":
                utility, _ = score_background_episode(
                    heartbeat_ok=heartbeat_ok,
                    nomination_ok=nomination_ok,
                    truncations=truncations,
                    backend_error=backend_error,
                )
            elif surface == "tool_planner":
                utility, _ = score_planner_episode(
                    tool_total=tool_total,
                    tool_succeeded=tool_succeeded,
                    tool_failed=tool_failed,
                    tool_pending=tool_pending,
                    parse_errors=parse_errors,
                    truncations=truncations,
                    exhausted_iters=exhausted_iters,
                    backend_error=backend_error,
                )
            disqualified = "shadow_observation"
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
        elif surface == "daemon_cycle":
            utility, disqualified = score_background_episode(
                heartbeat_ok=heartbeat_ok,
                nomination_ok=nomination_ok,
                truncations=truncations,
                backend_error=backend_error,
            )
        else:
            disqualified = "unsupported_surface"

        inserted_seq = 0
        if ep_persisted:
            try:
                con = self._connect()
                try:
                    cur = con.execute(
                        """
                        INSERT INTO outcomes (
                            episode_id, boot_id, ended_mono_ns, recorded_wall_ts,
                            primary_utility, truncation_flag, malformed_flag,
                            latency_ms, gpu_temp_delta_c, tool_total, tool_succeeded,
                            tool_failed, tool_pending, heartbeat_ok, exhausted_iters,
                            disqualified_reason
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            episode_id,
                            _BOOT_ID,
                            end_ns,
                            time.time(),
                            float(utility),
                            1 if trunc_flag else 0,
                            1 if malf_flag else 0,
                            max(0.0, float(latency_ms)),
                            float(gpu_temp_delta_c),
                            max(0, int(tool_total)),
                            max(0, int(tool_succeeded)),
                            max(0, int(tool_failed)),
                            max(0, int(tool_pending)),
                            1 if heartbeat_ok else 0,
                            1 if exhausted_iters else 0,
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
                logger.debug("neuromodulator outcome persist skipped: %s", exc)

        trained = False
        if (
            inserted_seq > 0
            and ep_persisted
            and active
            and disqualified not in ("retrospective_outcome", "cross_boot_outcome", "preempted")
        ):
            with self._lock:
                self._last_outcome_seq = max(self._last_outcome_seq, inserted_seq)
                self._record_arm_stats_locked(
                    surface=surface,
                    arm=arm,
                    utility=utility,
                    trunc_flag=trunc_flag,
                    malf_flag=malf_flag,
                    latency_ms=latency_ms,
                )
                if disqualified == "":
                    self._bandit_update_locked(
                        ep["state_vec"], arm, utility, float(ep["propensity"])
                    )
                    trained = True
                self._unsaved += 1
                if self._unsaved >= 3:
                    with self._file_lock():
                        self._save_locked()
        elif inserted_seq > 0:
            with self._lock:
                self._last_outcome_seq = max(self._last_outcome_seq, inserted_seq)

        return EpisodeOutcome(
            episode_id=episode_id,
            surface=surface,
            arm=arm,
            primary_utility=float(utility),
            truncation_flag=trunc_flag,
            malformed_flag=malf_flag,
            latency_ms=max(0.0, float(latency_ms)),
            gpu_temp_delta_c=float(gpu_temp_delta_c),
            disqualified_reason=disqualified,
            trained=trained,
        )

    def observe_organ_feedback(
        self,
        *,
        state: PreCallState,
        applied_broadcast: BroadcastSignals,
        next_motor_pre_rmse: float | None = None,
        hippo_pre_loss_base: float | None = None,
        hippo_pre_loss_mem: float | None = None,
    ) -> BroadcastSignals:
        """Train global broadcast head strictly from OUT-OF-SAMPLE organ errors (Ruling #6 logged).

        - `next_motor_pre_rmse`: pre-update RMSE measured on the SUBSEQUENT real
          transition (never in-sample training `online_loss`!).
        - `hippo_pre_loss_base` / `hippo_pre_loss_mem`: pre-update Hippocampus MSEs
          measured strictly BEFORE any gradient update on the current transition.
        - Every feedback tuple is persisted to the append-only `organ_feedback`
          table so `rebuild_from_ledger()` reconstructs `broadcast_net` identically.
        """
        if not state.valid or not self.is_writer:
            return _NEUTRAL_BROADCAST

        motor_adv: float | None = None
        hippo_adv: float | None = None
        with self._lock:
            if next_motor_pre_rmse is not None and math.isfinite(next_motor_pre_rmse):
                err = float(max(0.0, next_motor_pre_rmse))
                if self._ema_motor_err is None:
                    self._ema_motor_err = err
                    motor_adv = 0.0
                else:
                    # Positive advantage when next-step pre-update error dropped below baseline!
                    motor_adv = float(max(-1.0, min(1.0, self._ema_motor_err - err)))
                    self._ema_motor_err = 0.90 * self._ema_motor_err + 0.10 * err

            if (
                hippo_pre_loss_base is not None
                and hippo_pre_loss_mem is not None
                and math.isfinite(hippo_pre_loss_base)
                and math.isfinite(hippo_pre_loss_mem)
            ):
                h_gain = float(hippo_pre_loss_base - hippo_pre_loss_mem)
                hippo_adv = float(max(-1.0, min(1.0, h_gain - self._ema_hippo_gain)))
                self._ema_hippo_gain = 0.90 * self._ema_hippo_gain + 0.10 * h_gain

        if motor_adv is None and hippo_adv is None:
            return self._last_broadcast

        applied_m = np.array(
            [
                applied_broadcast.arousal,
                applied_broadcast.precision,
                applied_broadcast.plasticity,
            ],
            dtype=np.float32,
        )

        # Persist durably to append-only organ_feedback ledger BEFORE updating weights (Ruling #6).
        inserted_seq = 0
        try:
            con = self._connect()
            try:
                cur = con.execute(
                    """
                    INSERT INTO organ_feedback (
                        boot_id, recorded_wall_ts, state_json, applied_m_json,
                        motor_adv, hippo_adv, sensor_schema_version
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        _BOOT_ID,
                        time.time(),
                        json.dumps([round(float(x), 5) for x in state.vector.tolist()]),
                        json.dumps([round(float(x), 5) for x in applied_m.tolist()]),
                        motor_adv,
                        hippo_adv,
                        SENSOR_SCHEMA_VERSION,
                    ),
                )
                inserted_seq = int(cur.lastrowid or 0)
                con.commit()
            finally:
                con.close()
        except Exception as exc:
            logger.debug("organ_feedback persist skipped: %s", exc)
            return self._last_broadcast

        if inserted_seq <= 0:
            return self._last_broadcast

        with self._lock:
            self._last_organ_seq = max(self._last_organ_seq, inserted_seq)
            self._broadcast_update_locked(state.vector, applied_m, motor_adv, hippo_adv)
            self.net.eval()
            with torch.no_grad():
                m_new = self.net.forward_broadcast(
                    torch.from_numpy(state.vector).unsqueeze(0)
                ).squeeze(0).numpy()
            sig = _broadcast_from_vec(m_new)
            self._last_broadcast = sig
            self._unsaved += 1
            if self._unsaved >= 5:
                with self._file_lock():
                    self._save_locked()
            return sig

    def rebuild_from_ledger(self, *, save_after: bool = True) -> tuple[int, int]:
        """Deterministically rebuild BOTH `q_net` AND `broadcast_net` from append-only DB (Ruling #6)."""
        con = self._connect()
        try:
            outcome_rows = con.execute(
                """
                SELECT o.seq, e.surface, e.active_modulation, e.arm, e.propensity, e.state_json,
                       o.primary_utility, o.truncation_flag, o.malformed_flag,
                       o.latency_ms, o.disqualified_reason
                FROM outcomes o
                JOIN episodes e ON e.episode_id = o.episode_id
                WHERE e.sensor_schema_version = ?
                ORDER BY o.seq ASC
                """,
                (SENSOR_SCHEMA_VERSION,),
            ).fetchall()
            organ_rows = con.execute(
                """
                SELECT seq, state_json, applied_m_json, motor_adv, hippo_adv
                FROM organ_feedback
                WHERE sensor_schema_version = ?
                ORDER BY seq ASC
                """,
                (SENSOR_SCHEMA_VERSION,),
            ).fetchall()
        finally:
            con.close()

        with self._lock:
            self._init_models(self.model_seed)
            self._arm_stats = _arm_stats_empty()
            self.total_bandit_updates = 0
            self.total_organ_updates = 0
            self._last_outcome_seq = 0
            self._last_organ_seq = 0

            for (
                seq,
                surface,
                active_mod,
                arm,
                propensity,
                state_json,
                utility,
                trunc_flag,
                malf_flag,
                latency_ms,
                dq_reason,
            ) in outcome_rows:
                self._last_outcome_seq = max(self._last_outcome_seq, int(seq))
                if not active_mod or dq_reason in ("retrospective_outcome", "cross_boot_outcome", "preempted"):
                    continue
                self._record_arm_stats_locked(
                    surface=str(surface),
                    arm=int(arm),
                    utility=float(utility),
                    trunc_flag=bool(trunc_flag),
                    malf_flag=bool(malf_flag),
                    latency_ms=float(latency_ms),
                )
                if str(dq_reason) == "":
                    vec = np.asarray(json.loads(state_json), dtype=np.float32)
                    if vec.shape == (NEUROMOD_STATE_DIM,) and bool(np.all(np.isfinite(vec))):
                        self._bandit_update_locked(vec, int(arm), float(utility), float(propensity))

            for seq, state_json, applied_m_json, motor_adv, hippo_adv in organ_rows:
                self._last_organ_seq = max(self._last_organ_seq, int(seq))
                vec = np.asarray(json.loads(state_json), dtype=np.float32)
                m_app = np.asarray(json.loads(applied_m_json), dtype=np.float32)
                if vec.shape == (NEUROMOD_STATE_DIM,) and m_app.shape == (3,):
                    self._broadcast_update_locked(vec, m_app, motor_adv, hippo_adv)

            if save_after and self.is_writer:
                with self._file_lock():
                    self._save_locked()
            return self.total_bandit_updates, self.total_organ_updates

    def snapshot_stats(self) -> dict:
        with self._lock:
            b = self._last_broadcast
            planner_arms = {}
            for arm in range(NUM_ARMS):
                st = self._arm_stats["tool_planner"][arm]
                n = int(st["n"])
                planner_arms[ARM_NAMES[arm]] = {
                    "n": n,
                    "mean_utility": round(st["utility_sum"] / n, 4) if n > 0 else None,
                    "trunc_rate": round(st["trunc_sum"] / n, 4) if n > 0 else None,
                    "malformed_rate": round(st["malformed_sum"] / n, 4) if n > 0 else None,
                }
            return {
                "policy_version": POLICY_VERSION,
                "state_dim": NEUROMOD_STATE_DIM,
                "is_writer": self.is_writer,
                "total_bandit_updates": self.total_bandit_updates,
                "total_organ_updates": self.total_organ_updates,
                "last_outcome_seq": self._last_outcome_seq,
                "last_organ_seq": self._last_organ_seq,
                "broadcast": {
                    "arousal": b.arousal,
                    "precision": b.precision,
                    "plasticity": b.plasticity,
                    "exploration_gain": b.exploration_gain,
                    "precision_gain": b.precision_gain,
                    "plasticity_gain": b.plasticity_gain,
                },
                "eligible_planner_arms": [ARM_NAMES[a] for a in self.eligible_arms("tool_planner")],
                "planner_arms": planner_arms,
                "planner_active": os.environ.get("MAEZ_NEUROMOD_PLANNER_ACTIVE", "0").strip() == "1",
                "background_active": os.environ.get("MAEZ_NEUROMOD_BACKGROUND_ACTIVE", "0").strip() == "1",
                "owner_reply_mode": "observation_only_adr0024",
            }
