"""Rev 2.1 shadow transition learner and isolated detective hypothesis ledger.

Consumes ActionEngine's own persisted receipts independently of the Stage 1
shadow store. Engineering scores here are not a prospective E1 population.

Evidence boundaries:
1. Strict causal ordering & durability (E1 §2.1, §3):
   - PRAGMA synchronous=FULL; append-only SQLite triggers on predictions, scores,
     exclusions, and hypothesis_evals.
   - Ordering uses monotonic DB sequence `seq` + kernel `boot_id` (reboot-safe).
   - Any retrospective prediction (`pred_mono_ns >= outcome_mono_ns`, different
     boot, or `pred_wall_ns >= started_at_ns`) is DISQUALIFIED and counted in
     `exclusions` (`retrospective_prediction`) — NEVER silently patched.
   - Non-terminal receipts (`pending`, `duplicate_suppressed`, `not_completed`)
     and unknown/unparseable channel fields are explicitly recorded in
     `exclusions` rather than misclassified as errors or witnessed failures.
2. Strict Ruling #2 separation (`lived_witnessed` vs `attempt_only`):
   - Separate count tables, separate same-family `prev_outcome` histories,
     separate marginals, and separate calibration averages (`witnessed` vs `attempt`).
   - Never blurs `lived_witnessed` and `attempt_only` in counts or prompt lines.
3. Strict Ruling #3 & #5 isolation:
   - Qwen's detective hypotheses (`producer='brain'`, `standing='unadjudicated'`)
     live strictly in `hypotheses` / `hypothesis_evals`, NEVER enter `[LIVED ACTION
     PRIORS]`, NEVER update lived predictors, require `created_seq < pred_seq`
     (no concurrent-action leakage), and measure lift above empirical base rate.
   - Surprise stays shadow-only (never auto-recruits Qwen in prompts).
4. Strict Ruling #6 brain independence & reproducibility:
   - Single-writer daemon scope (`maez_daemon.py` only) + advisory flock on `.pt`.
   - Deterministic neural rebuild from append-only `predictions` + `scores` with
     fixed seed, saved atomically on every update.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import logging
import math
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

from core.actions import execution_identity
from core.actions.os_witness import is_sealed_process_witness
from core.infra.env_flags import strict_env_flag

logger = logging.getLogger("maez.transition_learner")

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_STATE_DIR = Path(os.environ.get("MAEZ_HOME") or REPO_ROOT) / "memory" / "plastic"

WITNESSED_CLASSES: tuple[str, ...] = (
    "WITNESSED_CHANGE",
    "WITNESSED_NO_CHANGE",
    "CHANNEL_SUCCESS",
    "CHANNEL_FAILURE",
)
ATTEMPT_CLASSES: tuple[str, ...] = (
    "ATTEMPT_SUCCESS",
    "ATTEMPT_REFUSED",
    "ATTEMPT_ERROR",
)
OUTCOME_CLASSES: tuple[str, ...] = WITNESSED_CLASSES + ATTEMPT_CLASSES
OUTCOME_TO_IDX: dict[str, int] = {name: i for i, name in enumerate(OUTCOME_CLASSES)}
WITNESSED_TO_IDX: dict[str, int] = {name: i for i, name in enumerate(WITNESSED_CLASSES)}
ATTEMPT_TO_IDX: dict[str, int] = {name: i for i, name in enumerate(ATTEMPT_CLASSES)}
NUM_CLASSES = len(OUTCOME_CLASSES)

_NON_TERMINAL_STATUSES = frozenset({"pending", "duplicate_suppressed", "cancelled", "skipped"})
_BODY_DIM = 12
_WITNESSED_IN_DIM = 8 + 1 + (len(WITNESSED_CLASSES) + 1) + 2 + _BODY_DIM  # 28-D
_ATTEMPT_IN_DIM = 8 + 1 + (len(ATTEMPT_CLASSES) + 1) + 2 + _BODY_DIM      # 27-D


def _boot_id() -> str:
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text(encoding="utf-8").strip() or "unknown"
    except OSError:
        return "unknown"


def _process_instance() -> str | None:
    """Use the same pid and kernel start ticks as the independent Stage 1 hook."""
    try:
        ticks = Path("/proc/self/stat").read_text().rsplit(")", 1)[1].split()[19]
    except (OSError, IndexError):
        return None
    return f"{os.getpid()}:{ticks}"


def live_transition_learner_active() -> bool:
    """Single-writer guard: active ONLY in the live maez_daemon process unless explicitly opted in."""
    flag = os.environ.get("MAEZ_TRANSITION_LEARNER_ENABLED")
    if flag is not None:
        return flag.strip().lower() in ("1", "true", "yes", "on")
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return False
    main_mod = sys.modules.get("__main__")
    main_file = str(getattr(main_mod, "__file__", "") or "")
    if "unittest" in main_file or "pytest" in main_file or any(
        "unittest" in arg or "pytest" in arg for arg in sys.argv[:2]
    ):
        return False
    return "maez_daemon.py" in main_file


def lived_priors_prompt_enabled() -> bool:
    """Toggle for surfacing calibrated mechanical priors to Qwen (default OFF / shadow-first per Rev 2.1 Ruling #5)."""
    return strict_env_flag("MAEZ_LIVED_PRIORS_IN_PROMPT")


_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_SPINE_ID = re.compile(r"[0-9a-f]{32}")


def classify_receipt_outcome(
    receipt: dict,
    *,
    process_timed_out: bool = False,
) -> tuple[str | None, str | None, str | None]:
    """Derive closed mechanical (outcome_class, standing, exclusion_reason) strictly from OS-boundary receipt facts.

    Zero hardcoded tool-name allowlists: any permitted started action carrying
    a substrate-minted file state_transition (WC3 with target_path + 64-hex SHA-256)
    or OS process returncode / sealed timeout is classified as lived_witnessed;
    plain returns, lease metadata dicts, non-process timeouts, and refusals stay attempt_only.
    Returns (None, None, exclusion_reason) when a record must be excluded rather than
    misclassified (e.g. pending approval card, duplicate_suppressed, unknown channel field).
    """
    auth = str(receipt.get("authority_decision") or "")
    status = str(receipt.get("result_status") or "")
    started = receipt.get("execution_started")
    completed = receipt.get("execution_completed")
    st = receipt.get("state_transition")
    rc = receipt.get("returncode")

    # Non-terminal / deferred states are NEVER failures or errors.
    if auth == "pending" or status in _NON_TERMINAL_STATUSES:
        return None, None, "not_completed"

    # Explicit refusal before execution boundary is always attempt_only.
    if auth == "refused" or status == "authority_refused":
        return "ATTEMPT_REFUSED", "attempt_only", None
    if type(started) is not bool or type(completed) is not bool:
        return None, None, "unknown_field"

    # WC3: verified OS file state transition on ANY permitted started action.
    # Require non-empty target_path (excluding workspace_lease metadata/read dicts)
    # and validated 64-hex SHA-256 digests matching V2 schema.execution_boundary().
    if auth == "permitted" and started and isinstance(st, dict) and "target_path" in st:
        if st.get("operation") == "read":
            pass  # Read-only lease metadata is never a file mutation witness.
        else:
            target_path = st.get("target_path")
            pre = st.get("pre_sha256")
            post = st.get("post_sha256")
            path_valid = isinstance(target_path, str) and bool(target_path.strip())
            pre_valid = "pre_sha256" in st and (
                pre is None or (isinstance(pre, str) and _HEX64_RE.fullmatch(pre) is not None)
            )
            post_valid = isinstance(post, str) and _HEX64_RE.fullmatch(post) is not None
            if path_valid and pre_valid and post_valid:
                if pre != post:
                    return "WITNESSED_CHANGE", "lived_witnessed", None
                return "WITNESSED_NO_CHANGE", "lived_witnessed", None
            return None, None, "unknown_field"

    # WC1: real OS process channel returncode on ANY permitted started action.
    if auth == "permitted" and started and rc is not None:
        if type(rc) is not int:
            return None, None, "unknown_field"
        # A later handler error does not change the process's own exit code.
        if rc == 0:
            return "CHANNEL_SUCCESS", "lived_witnessed", None
        return "CHANNEL_FAILURE", "lived_witnessed", None

    # WC1: real OS process timeout on ANY permitted started action (strictly sealed process timeout).
    if auth == "permitted" and started and not completed and process_timed_out is True:
        # Called inside ActionEngine's exception handler. A boolean or
        # unrelated exception alone is not a V2 process timeout.
        exc = sys.exc_info()[1]
        channel = getattr(exc, "channel", None)
        if (is_sealed_process_witness(channel) and channel.timed_out
                and subprocess.TimeoutExpired in (type(exc), type(exc.__cause__))):
            return "CHANNEL_FAILURE", "lived_witnessed", None

    if completed and status == "success":
        return "ATTEMPT_SUCCESS", "attempt_only", None
    if not started and status in ("", "unknown"):
        return None, None, "not_completed"
    return "ATTEMPT_ERROR", "attempt_only", None


def _encode_action_hash(action: str) -> np.ndarray:
    digest = hashlib.blake2b(action.encode("utf-8"), digest_size=8).digest()
    return np.array([(b / 127.5) - 1.0 for b in digest], dtype=np.float32)


def _logloss(probs: dict[str, float], actual_cls: str) -> float:
    p = max(1e-6, min(1.0, float(probs.get(actual_cls, 1e-6))))
    return float(-math.log(p))


def _brier(probs: dict[str, float], actual_cls: str, classes: Sequence[str]) -> float:
    total = 0.0
    for c in classes:
        p = float(probs.get(c, 0.0))
        y = 1.0 if c == actual_cls else 0.0
        total += (p - y) ** 2
    return float(total)


def _parse_wall_ns(val) -> int | None:
    if type(val) not in (int, float) or val <= 0:
        return None
    if isinstance(val, float) and not math.isfinite(val):
        return None
    if val >= 10**12:
        return int(val)
    numerator, denominator = val.as_integer_ratio()
    return numerator * 10**9 // denominator


@dataclass
class PreActionPrediction:
    seq: int
    execution_root_id: str
    action: str
    tier: int
    prev_same_action_outcome: str
    recorded_mono_ns: int
    marginal_probs: dict[str, float]
    empirical_probs: dict[str, float]
    neural_probs: dict[str, float]
    predicted_duration_ms: float


@dataclass
class TransitionScore:
    execution_root_id: str
    action: str
    actual_class: str
    standing: str
    pred_seq: int
    pred_mono_ns: int
    outcome_mono_ns: int
    marginal_logloss: float
    empirical_logloss: float
    neural_logloss: float
    marginal_brier: float
    empirical_brier: float
    neural_brier: float
    surprise: float
    duration_ms: float


class _NeuralTransitionHead(nn.Module):
    """Lightweight deterministic-seed residual online classifier + duration head (one per standing)."""

    def __init__(self, in_dim: int, num_classes: int, hidden: int = 48) -> None:
        super().__init__()
        self.skip = nn.Linear(in_dim, num_classes)
        self.mlp = nn.Sequential(
            nn.Linear(in_dim, hidden),
            nn.LayerNorm(hidden),
            nn.SiLU(),
            nn.Linear(hidden, num_classes),
        )
        nn.init.zeros_(self.mlp[-1].weight)
        nn.init.zeros_(self.mlp[-1].bias)
        self.dur_head = nn.Linear(in_dim, 1)

    def forward(self, x: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
        logits = self.skip(x) + 0.5 * self.mlp(x)
        log_dur = F.softplus(self.dur_head(x)).squeeze(-1)
        return logits, log_dur


_DDL = """
CREATE TABLE IF NOT EXISTS predictions (
    seq                 INTEGER PRIMARY KEY AUTOINCREMENT,
    execution_root_id   TEXT NOT NULL UNIQUE,
    action              TEXT NOT NULL,
    tier                INTEGER NOT NULL,
    fingerprint         TEXT NOT NULL,
    prev_outcome        TEXT NOT NULL,
    boot_id             TEXT NOT NULL,
    recorded_wall_ns    INTEGER NOT NULL,
    recorded_mono_ns    INTEGER NOT NULL,
    feature_json        TEXT NOT NULL,
    marginal_json       TEXT NOT NULL,
    empirical_json      TEXT NOT NULL,
    neural_json         TEXT NOT NULL,
    pred_duration_ms    REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS scores (
    seq                 INTEGER PRIMARY KEY AUTOINCREMENT,
    execution_root_id   TEXT NOT NULL UNIQUE,
    pred_seq            INTEGER NOT NULL,
    action              TEXT NOT NULL,
    tier                INTEGER NOT NULL,
    actual_class        TEXT NOT NULL,
    standing            TEXT NOT NULL,
    boot_id             TEXT NOT NULL,
    pred_mono_ns        INTEGER NOT NULL,
    outcome_mono_ns     INTEGER NOT NULL,
    recorded_wall_ns    INTEGER NOT NULL,
    duration_ms         REAL NOT NULL,
    marginal_logloss    REAL NOT NULL,
    empirical_logloss   REAL NOT NULL,
    neural_logloss      REAL NOT NULL,
    marginal_brier      REAL NOT NULL,
    empirical_brier     REAL NOT NULL,
    neural_brier        REAL NOT NULL,
    surprise            REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS exclusions (
    seq                 INTEGER PRIMARY KEY AUTOINCREMENT,
    execution_root_id   TEXT NOT NULL,
    action              TEXT NOT NULL,
    reason              TEXT NOT NULL,
    recorded_wall_ns    INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS hypotheses (
    seq                     INTEGER PRIMARY KEY AUTOINCREMENT,
    hypothesis_id           TEXT NOT NULL UNIQUE,
    created_pred_seq        INTEGER NOT NULL,
    created_wall_ns         INTEGER NOT NULL,
    producer                TEXT NOT NULL,
    standing                TEXT NOT NULL,
    target_action           TEXT NOT NULL,
    predicted_outcome_class TEXT NOT NULL,
    hypothesis_text         TEXT NOT NULL,
    evidence_roots_json     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS hypothesis_evals (
    eval_id             INTEGER PRIMARY KEY AUTOINCREMENT,
    hypothesis_id       TEXT NOT NULL,
    execution_root_id   TEXT NOT NULL,
    actual_class        TEXT NOT NULL,
    empirical_p_pred    REAL NOT NULL,
    confirmed           INTEGER NOT NULL,
    recorded_wall_ns    INTEGER NOT NULL,
    UNIQUE(hypothesis_id, execution_root_id)
);

CREATE INDEX IF NOT EXISTS ix_scores_action ON scores(action, seq);
CREATE INDEX IF NOT EXISTS ix_scores_standing ON scores(standing, seq);
CREATE INDEX IF NOT EXISTS ix_exclusions_root ON exclusions(execution_root_id, reason);
CREATE INDEX IF NOT EXISTS ix_hyp_action ON hypotheses(target_action, seq);
"""

def _score_binding(alias: str) -> str:
    # Same predicate at insertion and on cold read, including databases written
    # before the trigger existed. Both aliases are fixed SQL identifiers here.
    return f"""
        p.seq={alias}.pred_seq AND p.execution_root_id={alias}.execution_root_id
        AND p.action={alias}.action AND p.tier={alias}.tier
        AND p.boot_id={alias}.boot_id AND p.boot_id NOT IN ('', 'unknown')
        AND p.recorded_mono_ns={alias}.pred_mono_ns AND p.recorded_mono_ns < {alias}.outcome_mono_ns
        AND (({alias}.standing='lived_witnessed' AND {alias}.actual_class IN {WITNESSED_CLASSES})
          OR ({alias}.standing='attempt_only' AND {alias}.actual_class IN {ATTEMPT_CLASSES}))
    """


_APPEND_ONLY_TRIGGERS = f"""
CREATE TRIGGER IF NOT EXISTS trg_predictions_no_replace BEFORE INSERT ON predictions
WHEN EXISTS (SELECT 1 FROM predictions WHERE seq=NEW.seq OR execution_root_id=NEW.execution_root_id)
BEGIN SELECT RAISE(ABORT, 'predictions is append-only: REPLACE forbidden'); END;
CREATE TRIGGER IF NOT EXISTS trg_scores_no_replace BEFORE INSERT ON scores
WHEN EXISTS (SELECT 1 FROM scores WHERE seq=NEW.seq OR execution_root_id=NEW.execution_root_id)
BEGIN SELECT RAISE(ABORT, 'scores is append-only: REPLACE forbidden'); END;
CREATE TRIGGER IF NOT EXISTS trg_exclusions_no_replace BEFORE INSERT ON exclusions
WHEN EXISTS (SELECT 1 FROM exclusions WHERE seq=NEW.seq)
BEGIN SELECT RAISE(ABORT, 'exclusions is append-only: REPLACE forbidden'); END;
CREATE TRIGGER IF NOT EXISTS trg_scores_prediction BEFORE INSERT ON scores
WHEN NOT EXISTS (
    SELECT 1 FROM predictions p WHERE {_score_binding("NEW")}
)
BEGIN SELECT RAISE(ABORT, 'score does not reference its prediction'); END;
CREATE TRIGGER IF NOT EXISTS trg_predictions_no_update BEFORE UPDATE ON predictions
BEGIN SELECT RAISE(ABORT, 'predictions is append-only: UPDATE forbidden'); END;
CREATE TRIGGER IF NOT EXISTS trg_predictions_no_delete BEFORE DELETE ON predictions
BEGIN SELECT RAISE(ABORT, 'predictions is append-only: DELETE forbidden'); END;
CREATE TRIGGER IF NOT EXISTS trg_scores_no_update BEFORE UPDATE ON scores
BEGIN SELECT RAISE(ABORT, 'scores is append-only: UPDATE forbidden'); END;
CREATE TRIGGER IF NOT EXISTS trg_scores_no_delete BEFORE DELETE ON scores
BEGIN SELECT RAISE(ABORT, 'scores is append-only: DELETE forbidden'); END;
CREATE TRIGGER IF NOT EXISTS trg_exclusions_no_update BEFORE UPDATE ON exclusions
BEGIN SELECT RAISE(ABORT, 'exclusions is append-only: UPDATE forbidden'); END;
CREATE TRIGGER IF NOT EXISTS trg_exclusions_no_delete BEFORE DELETE ON exclusions
BEGIN SELECT RAISE(ABORT, 'exclusions is append-only: DELETE forbidden'); END;
CREATE TRIGGER IF NOT EXISTS trg_hyp_evals_no_update BEFORE UPDATE ON hypothesis_evals
BEGIN SELECT RAISE(ABORT, 'hypothesis_evals is append-only: UPDATE forbidden'); END;
CREATE TRIGGER IF NOT EXISTS trg_hyp_evals_no_delete BEFORE DELETE ON hypothesis_evals
BEGIN SELECT RAISE(ABORT, 'hypothesis_evals is append-only: DELETE forbidden'); END;
"""


class _StandingPartition:
    """Strictly separate empirical sufficient statistics for ONE standing class
    (`lived_witnessed` OR `attempt_only`), never blurring the two (Ruling #2)."""

    def __init__(self, classes: tuple[str, ...]) -> None:
        self.classes = classes
        self.idx = {c: i for i, c in enumerate(classes)}
        self.k = len(classes)
        self.global_counts = np.zeros(self.k, dtype=np.float64)
        self.action_counts: dict[str, np.ndarray] = {}
        self.ctx_counts: dict[tuple[str, int, str], np.ndarray] = {}
        self.last_action_outcome: dict[str, str] = {}
        self.action_durations: dict[str, list[float]] = {}
        self.total_scored: int = 0

    def marginal(self) -> dict[str, float]:
        counts = self.global_counts + 1.0  # α = 1 Laplace/Dirichlet prior per E1
        probs = counts / counts.sum()
        return {c: float(probs[i]) for i, c in enumerate(self.classes)}

    def empirical(self, action: str, tier: int, prev_same_action: str) -> dict[str, float]:
        glob = self.global_counts + 1.0
        glob_p = glob / glob.sum()

        act_c = self.action_counts.get(action)
        if act_c is None:
            act_p = glob_p
        else:
            act_post = act_c + 2.0 * glob_p
            act_p = act_post / act_post.sum()

        ctx_c = self.ctx_counts.get((action, int(tier), prev_same_action))
        if ctx_c is None:
            final_p = act_p
        else:
            ctx_post = ctx_c + 3.0 * act_p
            final_p = ctx_post / ctx_post.sum()

        return {c: float(final_p[i]) for i, c in enumerate(self.classes)}

    def update(self, action: str, tier: int, prev_same_action: str, actual_cls: str, dur_ms: float) -> None:
        i = self.idx[actual_cls]
        self.global_counts[i] += 1.0
        if action not in self.action_counts:
            self.action_counts[action] = np.zeros(self.k, dtype=np.float64)
        self.action_counts[action][i] += 1.0

        key = (action, int(tier), prev_same_action)
        if key not in self.ctx_counts:
            self.ctx_counts[key] = np.zeros(self.k, dtype=np.float64)
        self.ctx_counts[key][i] += 1.0

        self.last_action_outcome[action] = actual_cls
        durs = self.action_durations.setdefault(action, [])
        durs.append(max(0.0, float(dur_ms)))
        if len(durs) > 64:
            del durs[:-64]
        self.total_scored += 1


class TransitionLearner:
    """Append-only shadow transition predictor + competing neural head + detective ledger."""

    def __init__(
        self,
        *,
        db_path: Path | str | None = None,
        neural_ckpt_path: Path | str | None = None,
        seed: int = 17,
    ) -> None:
        self.db_path = Path(db_path) if db_path is not None else (DEFAULT_STATE_DIR / "transition_learner.db")
        self.neural_ckpt_path = (
            Path(neural_ckpt_path) if neural_ckpt_path is not None else (DEFAULT_STATE_DIR / "transition_neural.pt")
        )
        self.lock_path = self.db_path.with_suffix(".lock")
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.neural_ckpt_path.parent.mkdir(parents=True, exist_ok=True)
        self.seed = int(seed)
        self._lock = threading.RLock()
        self._boot = _boot_id()

        # Strictly partitioned by standing (Rev 2.1 Ruling #2).
        self._witnessed = _StandingPartition(WITNESSED_CLASSES)
        self._attempt = _StandingPartition(ATTEMPT_CLASSES)
        self._all_last_action_outcome: dict[str, str] = {}
        self._total_scored: int = 0

        self._con: sqlite3.Connection | None = None
        self._init_db()

        # Rev 2.1 Ruling #2: TWO completely isolated neural heads with zero shared parameters.
        self._witnessed_net, self._witnessed_opt, self._attempt_net, self._attempt_opt = self._make_fresh_nets()

        self._rebuild_empirical_from_db()
        self._load_or_rebuild_neural()

    def _make_fresh_nets(self):
        torch.manual_seed(self.seed)
        w_net = _NeuralTransitionHead(in_dim=_WITNESSED_IN_DIM, num_classes=len(WITNESSED_CLASSES))
        w_opt = torch.optim.AdamW(w_net.parameters(), lr=8e-3, weight_decay=1e-4)
        torch.manual_seed(self.seed + 1009)
        a_net = _NeuralTransitionHead(in_dim=_ATTEMPT_IN_DIM, num_classes=len(ATTEMPT_CLASSES))
        a_opt = torch.optim.AdamW(a_net.parameters(), lr=8e-3, weight_decay=1e-4)
        return w_net, w_opt, a_net, a_opt

    @contextmanager
    def _file_lock(self):
        fd = os.open(self.lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                os.close(fd)

    def _conn(self) -> sqlite3.Connection:
        if self._con is None:
            con = sqlite3.connect(str(self.db_path), timeout=0.5, isolation_level=None, check_same_thread=False)
            con.execute("PRAGMA journal_mode=WAL")
            con.execute("PRAGMA synchronous=FULL")
            con.execute(f"""
                CREATE TEMP VIEW bound_scores AS
                SELECT s.*, p.feature_json FROM scores s JOIN predictions p ON {_score_binding("s")}
            """)
            self._con = con
        return self._con

    def close(self) -> None:
        with self._lock:
            if self._con is not None:
                try:
                    self._con.close()
                except Exception:
                    pass
                self._con = None

    def _init_db(self) -> None:
        con = self._conn()
        con.executescript(_DDL + _APPEND_ONLY_TRIGGERS)

    def _partition_for_action(self, action: str) -> _StandingPartition:
        w_c = self._witnessed.action_counts.get(action)
        a_c = self._attempt.action_counts.get(action)
        w_n = float(w_c.sum()) if w_c is not None else 0.0
        a_n = float(a_c.sum()) if a_c is not None else 0.0
        return self._witnessed if w_n > a_n else self._attempt

    def _partition_for_standing(self, standing: str) -> _StandingPartition:
        return self._witnessed if standing == "lived_witnessed" else self._attempt

    @staticmethod
    def _previous_at_dispatch(features, partition, standing, action) -> str:
        # Older rows lack per-partition dispatch context. Keep their original fold.
        if isinstance(features, dict) and "previous" in features:
            return features["previous"][standing]
        return partition.last_action_outcome.get(action, "NONE")

    def _bind_training_row(self, *row) -> None:
        """Bind the cache to the ordered training inputs, including episode identity."""
        self._training_hash.update(json.dumps(row, separators=(",", ":")).encode() + b"\n")

    def _rebuild_empirical_from_db(self) -> None:
        """Deterministically rebuild both standing partitions strictly in DB `seq` order (reboot-safe)."""
        self._training_hash = hashlib.sha256()
        rows = self._conn().execute(
            """
            SELECT execution_root_id, pred_seq, action, tier, feature_json, actual_class, standing, duration_ms
            FROM bound_scores ORDER BY seq ASC
            """
        )
        for row in rows:
            self._bind_training_row(*row)
            _, _, action, tier, features, actual_cls, standing, dur_ms = row
            act_s = str(action)
            st_s = str(standing)
            part = self._partition_for_standing(st_s)
            part_prev = self._previous_at_dispatch(json.loads(features), part, st_s, act_s)
            if str(actual_cls) in part.idx:
                part.update(act_s, int(tier), part_prev, str(actual_cls), float(dur_ms))
            self._all_last_action_outcome[act_s] = str(actual_cls)
            self._total_scored += 1
        self._invalid_score_refs = self._conn().execute("SELECT count(*) FROM scores").fetchone()[0] - self._total_scored

    def _load_or_rebuild_neural(self) -> None:
        """Only reuse a cache for the same seed and ordered history (Ruling #6)."""
        with self._file_lock():
            if self.neural_ckpt_path.exists():
                try:
                    data = torch.load(str(self.neural_ckpt_path), map_location="cpu", weights_only=True)
                    if (
                        int(data.get("schema_version", -1)) == 3
                        and data.get("seed") == self.seed
                        and data.get("training_sha256") == self._training_hash.hexdigest()
                        and int(data.get("total_scored", -1)) == self._total_scored
                        and "witnessed_model_state" in data
                        and "attempt_model_state" in data
                    ):
                        self._witnessed_net.load_state_dict(data["witnessed_model_state"])
                        self._witnessed_opt.load_state_dict(data["witnessed_opt_state"])
                        self._attempt_net.load_state_dict(data["attempt_model_state"])
                        self._attempt_opt.load_state_dict(data["attempt_opt_state"])
                        return
                except Exception as exc:
                    quarantine = self.neural_ckpt_path.with_name(
                        f"{self.neural_ckpt_path.name}.corrupt.{int(time.time())}"
                    )
                    try:
                        self.neural_ckpt_path.replace(quarantine)
                        logger.warning("Quarantined unreadable transition_neural checkpoint to %s (%s)", quarantine, exc)
                    except OSError:
                        pass
            # Deterministically replay from immutable predictions + scores (exact reproducibility!).
            self._witnessed_net, self._witnessed_opt, self._attempt_net, self._attempt_opt = self._make_fresh_nets()
            replay_w = _StandingPartition(WITNESSED_CLASSES)
            replay_a = _StandingPartition(ATTEMPT_CLASSES)
            rows = self._conn().execute(
                """
                SELECT action, tier, feature_json, actual_class, standing, duration_ms
                FROM bound_scores ORDER BY seq ASC
                """
            ).fetchall()
            for action, tier, feat_json, actual_cls, standing, dur_ms in rows:
                act_s = str(action)
                st_s = str(standing)
                raw = json.loads(feat_json)
                if isinstance(raw, dict):
                    key = "w" if st_s == "lived_witnessed" else "a"
                    feat_arr = np.asarray(raw[key], dtype=np.float32)
                else:
                    # Legacy schema_version<=2 flat 30-D feature vector: extract tail body_vec
                    # and rebuild partition-pure feature vector without cross-standing leakage.
                    legacy = np.asarray(raw, dtype=np.float32).reshape(-1)
                    b_vec = legacy[-_BODY_DIM:] if legacy.size >= _BODY_DIM else np.zeros(_BODY_DIM, dtype=np.float32)
                    part_r = replay_w if st_s == "lived_witnessed" else replay_a
                    feat_arr = self._build_partition_feature_vec_from(
                        part_r,
                        standing=st_s,
                        action=act_s,
                        tier=int(tier),
                        prev_same_action=part_r.last_action_outcome.get(act_s, "NONE"),
                        body_vec=b_vec,
                    )
                self._neural_step(st_s, feat_arr, str(actual_cls), float(dur_ms))
                part_r = replay_w if st_s == "lived_witnessed" else replay_a
                if str(actual_cls) in part_r.idx:
                    part_r.update(
                        act_s,
                        int(tier),
                        part_r.last_action_outcome.get(act_s, "NONE"),
                        str(actual_cls),
                        float(dur_ms),
                    )
            if rows:
                self._save_neural_locked()

    def _neural_step(self, standing: str, feat_arr: np.ndarray, actual_class: str, dur_ms: float) -> None:
        if standing == "lived_witnessed":
            net, opt, idx_map = self._witnessed_net, self._witnessed_opt, WITNESSED_TO_IDX
        else:
            net, opt, idx_map = self._attempt_net, self._attempt_opt, ATTEMPT_TO_IDX
        if actual_class not in idx_map:
            return
        x_t = torch.from_numpy(feat_arr)
        y_idx = torch.tensor(idx_map[actual_class], dtype=torch.long)
        y_dur = torch.tensor(math.log1p(max(0.0, dur_ms)), dtype=torch.float32)
        opt.zero_grad(set_to_none=True)
        logits, pred_ldur = net(x_t)
        loss = F.cross_entropy(logits.unsqueeze(0), y_idx.unsqueeze(0)) + 0.1 * F.mse_loss(pred_ldur, y_dur)
        loss.backward()
        torch.nn.utils.clip_grad_norm_(net.parameters(), 2.0)
        opt.step()

    def _save_neural_locked(self) -> None:
        payload = {
            "schema_version": 3,
            "seed": self.seed,
            "training_sha256": self._training_hash.hexdigest(),
            "witnessed_model_state": self._witnessed_net.state_dict(),
            "witnessed_opt_state": self._witnessed_opt.state_dict(),
            "attempt_model_state": self._attempt_net.state_dict(),
            "attempt_opt_state": self._attempt_opt.state_dict(),
            "total_scored": self._total_scored,
        }
        fd, tmp = tempfile.mkstemp(prefix=".tneural_", suffix=".pt", dir=str(self.neural_ckpt_path.parent))
        os.close(fd)
        try:
            torch.save(payload, tmp)
            os.replace(tmp, self.neural_ckpt_path)
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def _record_exclusion(self, root: str, action: str, reason: str) -> None:
        try:
            self._conn().execute(
                "INSERT INTO exclusions(execution_root_id, action, reason, recorded_wall_ns) VALUES (?, ?, ?, ?)",
                (str(root), str(action), str(reason), time.time_ns()),
            )
        except Exception:
            logger.debug("transition exclusion log skipped", exc_info=True)

    def _standing_weights(self, action: str) -> tuple[float, float]:
        """Data-driven Bayesian standing split (zero hardcoded tool-name allowlists)."""
        w_c = self._witnessed.action_counts.get(action)
        a_c = self._attempt.action_counts.get(action)
        w_cnt = float(w_c.sum()) if w_c is not None else 0.0
        a_cnt = float(a_c.sum()) if a_c is not None else 0.0
        w_prior = (w_cnt + 0.5) / (w_cnt + a_cnt + 1.0)
        return w_prior, 1.0 - w_prior

    def _combined_probs_for_prediction(
        self,
        action: str,
        tier: int,
    ) -> tuple[dict[str, float], dict[str, float]]:
        """Produce normalized 7-class distributions preserving strict per-standing partitions."""
        w_prior, a_prior = self._standing_weights(action)
        prev_w = self._witnessed.last_action_outcome.get(action, "NONE")
        prev_a = self._attempt.last_action_outcome.get(action, "NONE")

        w_m = self._witnessed.marginal()
        a_m = self._attempt.marginal()
        w_e = self._witnessed.empirical(action, tier, prev_w)
        a_e = self._attempt.empirical(action, tier, prev_a)

        marg_all = {**{c: w_prior * w_m[c] for c in WITNESSED_CLASSES}, **{c: a_prior * a_m[c] for c in ATTEMPT_CLASSES}}
        emp_all = {**{c: w_prior * w_e[c] for c in WITNESSED_CLASSES}, **{c: a_prior * a_e[c] for c in ATTEMPT_CLASSES}}
        return marg_all, emp_all

    @staticmethod
    def _build_partition_feature_vec_from(
        part: _StandingPartition,
        *,
        standing: str,
        action: str,
        tier: int,
        prev_same_action: str,
        body_vec: Sequence[float] | np.ndarray | None = None,
    ) -> np.ndarray:
        ah = _encode_action_hash(action)
        t_feat = np.array([min(1.0, max(0.0, float(tier) / 3.0))], dtype=np.float32)
        prev_oh = np.zeros(part.k + 1, dtype=np.float32)
        if prev_same_action in part.idx:
            prev_oh[part.idx[prev_same_action]] = 1.0
        else:
            prev_oh[-1] = 1.0

        c_arr = part.action_counts.get(action)
        tot = float(c_arr.sum()) if c_arr is not None else 0.0
        if tot > 0 and c_arr is not None:
            if standing == "lived_witnessed":
                r1 = float(c_arr[part.idx["CHANNEL_FAILURE"]] / tot)
                r2 = float(c_arr[part.idx["WITNESSED_CHANGE"]] / tot)
            else:
                r1 = float(c_arr[part.idx["ATTEMPT_REFUSED"]] / tot)
                r2 = float(c_arr[part.idx["ATTEMPT_ERROR"]] / tot)
        else:
            r1 = 0.0
            r2 = 0.0
        rate_feat = np.array([r1, r2], dtype=np.float32)

        if body_vec is not None:
            bv = np.asarray(body_vec, dtype=np.float32).reshape(-1)
            if bv.size >= _BODY_DIM:
                b_arr = np.nan_to_num(bv[:_BODY_DIM], nan=0.0, posinf=0.0, neginf=0.0)
            else:
                b_arr = np.pad(np.nan_to_num(bv, nan=0.0, posinf=0.0, neginf=0.0), (0, _BODY_DIM - bv.size))
        else:
            b_arr = np.zeros(_BODY_DIM, dtype=np.float32)

        return np.concatenate([ah, t_feat, prev_oh, rate_feat, b_arr], axis=0).astype(np.float32)

    @torch.no_grad()
    def _neural_predict(
        self,
        action: str,
        w_feat: np.ndarray,
        a_feat: np.ndarray,
    ) -> tuple[dict[str, float], float]:
        w_prior, a_prior = self._standing_weights(action)
        w_logits, w_ldur = self._witnessed_net(torch.from_numpy(w_feat))
        a_logits, a_ldur = self._attempt_net(torch.from_numpy(a_feat))
        w_probs = torch.softmax(w_logits, dim=-1).numpy()
        a_probs = torch.softmax(a_logits, dim=-1).numpy()
        p_dict = {
            **{c: float(w_prior * w_probs[i]) for i, c in enumerate(WITNESSED_CLASSES)},
            **{c: float(a_prior * a_probs[i]) for i, c in enumerate(ATTEMPT_CLASSES)},
        }
        w_dur = float(math.expm1(max(0.0, min(12.0, float(w_ldur.item())))))
        a_dur = float(math.expm1(max(0.0, min(12.0, float(a_ldur.item())))))
        return p_dict, float(w_prior * w_dur + a_prior * a_dur)

    def predict_before_action(
        self,
        *,
        execution_root_id: str,
        action: str,
        tier: int,
        fingerprint: str = "",
        body_vec: Sequence[float] | np.ndarray | None = None,
    ) -> PreActionPrediction | None:
        """Commit before execution. A second dispatch cannot reuse an earlier forecast."""
        with self._lock:
            act = str(action or "unknown")
            t_int = int(tier)
            root = str(execution_root_id)
            con = self._conn()
            if con.execute("SELECT 1 FROM predictions WHERE execution_root_id=?", (root,)).fetchone():
                self._record_exclusion(root, act, "duplicate_prediction")
                return None
            prev_same = self._all_last_action_outcome.get(act, "NONE")
            prev_w = self._witnessed.last_action_outcome.get(act, "NONE")
            prev_a = self._attempt.last_action_outcome.get(act, "NONE")
            marg, emp = self._combined_probs_for_prediction(act, t_int)
            w_feat = self._build_partition_feature_vec_from(
                self._witnessed, standing="lived_witnessed", action=act, tier=t_int, prev_same_action=prev_w, body_vec=body_vec
            )
            a_feat = self._build_partition_feature_vec_from(
                self._attempt, standing="attempt_only", action=act, tier=t_int, prev_same_action=prev_a, body_vec=body_vec
            )
            neur, neur_dur = self._neural_predict(act, w_feat, a_feat)

            part = self._partition_for_action(act)
            durs = part.action_durations.get(act)
            pred_dur = float(np.median(durs)) if durs else neur_dur
            wall_ns = time.time_ns()
            mono_ns = time.monotonic_ns()

            feat_payload = {
                "w": [round(float(v), 5) for v in w_feat],
                "a": [round(float(v), 5) for v in a_feat],
                "previous": {"lived_witnessed": prev_w, "attempt_only": prev_a},
                "process_instance": _process_instance(),
                "turn_root_id": execution_identity.current_turn_root(),
                "provenance_class": execution_identity.provenance_class(),
            }
            cur = con.execute(
                """
                INSERT INTO predictions (
                    execution_root_id, action, tier, fingerprint, prev_outcome,
                    boot_id, recorded_wall_ns, recorded_mono_ns, feature_json,
                    marginal_json, empirical_json, neural_json, pred_duration_ms
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(execution_root_id),
                    act,
                    t_int,
                    str(fingerprint or ""),
                    prev_same,
                    self._boot,
                    wall_ns,
                    mono_ns,
                    json.dumps(feat_payload, sort_keys=True),
                    json.dumps(marg, sort_keys=True),
                    json.dumps(emp, sort_keys=True),
                    json.dumps(neur, sort_keys=True),
                    float(pred_dur),
                ),
            )
            return PreActionPrediction(
                seq=int(cur.lastrowid),
                execution_root_id=root,
                action=act,
                tier=t_int,
                prev_same_action_outcome=prev_same,
                recorded_mono_ns=mono_ns,
                marginal_probs=marg,
                empirical_probs=emp,
                neural_probs=neur,
                predicted_duration_ms=pred_dur,
            )

    def record_outcome_and_learn(
        self,
        receipt: dict,
        *,
        allow_non_ordinary: bool = False,
        enforce_started_at_wall: bool = True,
        process_timed_out: bool = False,
    ) -> TransitionScore | None:
        """Score pre-execution predictions strictly BEFORE update; disqualify any causal violation."""
        if not isinstance(receipt, dict):
            return None
        root = str(receipt.get("execution_root_id") or "")
        act_raw = str(receipt.get("action") or "unknown")
        if not root:
            return None

        prov = str(receipt.get("provenance_class") or "unknown")
        if not allow_non_ordinary and prov != "ordinary_life":
            self._record_exclusion(root, act_raw, "not_ordinary_life")
            return None

        actual_class, standing, excl = classify_receipt_outcome(receipt, process_timed_out=process_timed_out)
        if excl is not None or actual_class is None or standing is None:
            self._record_exclusion(root, act_raw, excl or "unknown_field")
            return None

        duration = receipt.get("duration_ms", 0.0)
        if type(duration) not in (int, float) or duration < 0 or not math.isfinite(duration):
            self._record_exclusion(root, act_raw, "unknown_field")
            return None
        dur_ms = float(duration)
        outcome_mono_ns = time.monotonic_ns()
        wall_ns = time.time_ns()
        started_wall_ns = _parse_wall_ns(receipt.get("started_at"))

        with self._lock:
            con = self._conn()
            if con.execute("SELECT 1 FROM scores WHERE execution_root_id=?", (root,)).fetchone():
                self._record_exclusion(root, act_raw, "duplicate_root")
                return None
            # A replacement terminal receipt cannot repair a disqualified
            # episode, even after restart. Pending decisions may still finish.
            if con.execute(
                """
                SELECT 1 FROM exclusions WHERE execution_root_id=? AND reason IN (
                    'duplicate_prediction', 'missing_prediction', 'retrospective_prediction',
                    'prediction_mismatch', 'unknown_field', 'not_ordinary_life'
                )
                """,
                (root,),
            ).fetchone():
                return None

            row = con.execute(
                """
                SELECT seq, action, tier, fingerprint, boot_id, recorded_wall_ns,
                       recorded_mono_ns, feature_json, marginal_json, empirical_json, neural_json
                FROM predictions WHERE execution_root_id=?
                """,
                (root,),
            ).fetchone()
            if row is None:
                self._record_exclusion(root, act_raw, "missing_prediction")
                return None

            (
                pred_seq,
                action,
                tier,
                fingerprint,
                pred_boot,
                pred_wall_ns,
                pred_mono_ns,
                feat_json,
                marg_j,
                emp_j,
                neur_j,
            ) = row

            # Strict E1 §2.1/§3 causal ordering: NEVER patch retrospective predictions — disqualify!
            if self._boot in ("", "unknown") or pred_boot != self._boot or pred_mono_ns >= outcome_mono_ns:
                self._record_exclusion(root, str(action), "retrospective_prediction")
                return None
            active = live_transition_learner_active()
            if (active or enforce_started_at_wall) and started_wall_ns is not None and pred_wall_ns >= started_wall_ns:
                self._record_exclusion(root, str(action), "retrospective_prediction")
                return None

            raw_feat = json.loads(feat_json)
            if (action != receipt.get("action") or type(receipt.get("tier")) is not int
                    or tier != receipt["tier"] or (fingerprint and fingerprint != receipt.get("execution_fingerprint"))):
                self._record_exclusion(root, str(action), "prediction_mismatch")
                return None
            # Legacy standalone callers use compact, non-Spine examples with no
            # receipt interval. Never accept this form from an active engine.
            # The historical replay adapter projects archived outcomes without
            # either wall field or a live turn. A full receipt retains its
            # identity obligations even when the clock comparison is disabled.
            archive = not active and not enforce_started_at_wall and not {"started_at", "ended_at"} & receipt.keys()
            if not archive and (active or _SPINE_ID.fullmatch(root) or "ended_at" in receipt):
                ended_wall_ns = _parse_wall_ns(receipt.get("ended_at"))
                if (started_wall_ns is None or ended_wall_ns is None
                        or not started_wall_ns <= ended_wall_ns <= wall_ns):
                    self._record_exclusion(root, str(action), "unknown_field")
                    return None
                if (receipt.get("schema_version") != execution_identity.RECEIPT_SCHEMA
                        or not _SPINE_ID.fullmatch(root) or not _SPINE_ID.fullmatch(fingerprint)
                        or not isinstance(raw_feat, dict)
                        or not raw_feat.get("process_instance")
                        or raw_feat["process_instance"] != _process_instance()
                        or raw_feat.get("turn_root_id") != receipt.get("turn_root_id")
                        or raw_feat.get("provenance_class") != prov):
                    self._record_exclusion(root, str(action), "prediction_mismatch")
                    return None

            marg = json.loads(marg_j)
            emp = json.loads(emp_j)
            neur = json.loads(neur_j)

            # Renormalize within the actual standing partition for strict Ruling #2 scoring!
            part_classes = WITNESSED_CLASSES if standing == "lived_witnessed" else ATTEMPT_CLASSES

            def _renorm(d: dict[str, float]) -> dict[str, float]:
                tot = sum(max(1e-9, float(d.get(c, 0.0))) for c in part_classes)
                return {c: max(1e-9, float(d.get(c, 0.0))) / tot for c in part_classes}

            marg_p = _renorm(marg)
            emp_p = _renorm(emp)
            neur_p = _renorm(neur)

            m_ll = _logloss(marg_p, actual_class)
            e_ll = _logloss(emp_p, actual_class)
            n_ll = _logloss(neur_p, actual_class)
            m_br = _brier(marg_p, actual_class, part_classes)
            e_br = _brier(emp_p, actual_class, part_classes)
            n_br = _brier(neur_p, actual_class, part_classes)
            surprise = e_ll

            con.execute(
                """
                INSERT INTO scores (
                    execution_root_id, pred_seq, action, tier, actual_class, standing,
                    boot_id, pred_mono_ns, outcome_mono_ns, recorded_wall_ns, duration_ms,
                    marginal_logloss, empirical_logloss, neural_logloss,
                    marginal_brier, empirical_brier, neural_brier, surprise
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    root,
                    int(pred_seq),
                    str(action),
                    int(tier),
                    actual_class,
                    standing,
                    self._boot,
                    int(pred_mono_ns),
                    int(outcome_mono_ns),
                    wall_ns,
                    dur_ms,
                    m_ll,
                    e_ll,
                    n_ll,
                    m_br,
                    e_br,
                    n_br,
                    surprise,
                ),
            )

            # Read-only adjudication of at most the 20 most recent open hypotheses whose
            # created_pred_seq < pred_seq (strictly created BEFORE this action was framed!).
            open_hyps = con.execute(
                """
                SELECT hypothesis_id, predicted_outcome_class
                FROM hypotheses
                WHERE target_action = ? AND created_pred_seq < ?
                ORDER BY seq DESC
                LIMIT 20
                """,
                (str(action), int(pred_seq)),
            ).fetchall()
            for hid, pred_cls in open_hyps:
                confirmed = 1 if str(pred_cls) == actual_class else 0
                emp_p_pred = float(emp.get(str(pred_cls), 0.0))
                con.execute(
                    """
                    INSERT OR IGNORE INTO hypothesis_evals (
                        hypothesis_id, execution_root_id, actual_class,
                        empirical_p_pred, confirmed, recorded_wall_ns
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (str(hid), root, actual_class, emp_p_pred, confirmed, wall_ns),
                )

            # ONLY AFTER durable pre-update scoring do we update lived predictors!
            part = self._partition_for_standing(standing)
            part_prev = self._previous_at_dispatch(raw_feat, part, standing, action)
            if isinstance(raw_feat, dict):
                feat_arr = np.asarray(raw_feat["w" if standing == "lived_witnessed" else "a"], dtype=np.float32)
            else:
                legacy = np.asarray(raw_feat, dtype=np.float32).reshape(-1)
                b_vec = legacy[-_BODY_DIM:] if legacy.size >= _BODY_DIM else np.zeros(_BODY_DIM, dtype=np.float32)
                feat_arr = self._build_partition_feature_vec_from(
                    part,
                    standing=standing,
                    action=str(action),
                    tier=int(tier),
                    prev_same_action=part_prev,
                    body_vec=b_vec,
                )
            part.update(str(action), int(tier), part_prev, actual_class, dur_ms)
            self._all_last_action_outcome[str(action)] = actual_class
            self._total_scored += 1

            self._neural_step(standing, feat_arr, actual_class, dur_ms)
            self._bind_training_row(root, pred_seq, action, tier, feat_json, actual_class, standing, dur_ms)
            with self._file_lock():
                try:
                    self._save_neural_locked()
                except Exception:
                    logger.debug("transition neural save skipped", exc_info=True)

            return TransitionScore(
                execution_root_id=root,
                action=str(action),
                actual_class=actual_class,
                standing=standing,
                pred_seq=int(pred_seq),
                pred_mono_ns=int(pred_mono_ns),
                outcome_mono_ns=int(outcome_mono_ns),
                marginal_logloss=m_ll,
                empirical_logloss=e_ll,
                neural_logloss=n_ll,
                marginal_brier=m_br,
                empirical_brier=e_br,
                neural_brier=n_br,
                surprise=surprise,
                duration_ms=dur_ms,
            )

    def record_hypothesis(
        self,
        *,
        target_action: str,
        predicted_outcome_class: str,
        hypothesis_text: str,
        evidence_roots: Sequence[str] = (),
        producer: str = "brain",
    ) -> dict:
        """Record an unadjudicated INFERRED detective hypothesis (Rev 2.1 Ruling #3).

        Strictly isolated from lived predictors and NEVER rendered inside
        `[LIVED ACTION PRIORS]`. Eligible only for predictions framed AFTER creation.
        """
        act = str(target_action or "").strip()
        if not act:
            raise ValueError("target_action must be non-empty")
        pred_cls = str(predicted_outcome_class or "").strip().upper()
        if pred_cls not in OUTCOME_TO_IDX:
            raise ValueError(f"predicted_outcome_class must be one of {OUTCOME_CLASSES}")
        text = " ".join(str(hypothesis_text or "").split()).strip()
        if not text:
            raise ValueError("hypothesis_text must be non-empty")
        if len(text) > 500:
            text = text[:500].rstrip()

        roots = [str(r).strip()[:64] for r in evidence_roots if str(r).strip()][:8]
        hid = f"hyp-{uuid.uuid4().hex[:12]}"
        wall_ns = time.time_ns()

        with self._lock:
            con = self._conn()
            cur_max = con.execute("SELECT COALESCE(MAX(seq), 0) FROM predictions").fetchone()[0]
            con.execute(
                """
                INSERT INTO hypotheses (
                    hypothesis_id, created_pred_seq, created_wall_ns, producer, standing,
                    target_action, predicted_outcome_class, hypothesis_text, evidence_roots_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    hid,
                    int(cur_max),
                    wall_ns,
                    str(producer or "brain"),
                    "unadjudicated",
                    act,
                    pred_cls,
                    text,
                    json.dumps(roots),
                ),
            )

        return {
            "hypothesis_id": hid,
            "producer": str(producer or "brain"),
            "standing": "unadjudicated",
            "created_pred_seq": int(cur_max),
            "target_action": act,
            "predicted_outcome_class": pred_cls,
            "hypothesis_text": text,
            "evidence_roots": roots,
        }

    def list_hypotheses(self, *, limit: int = 10) -> list[dict]:
        """Return hypotheses with read-only future held-out confirmation AND lift over empirical base rate."""
        rows = self._conn().execute(
            """
            SELECT h.hypothesis_id, h.producer, h.standing, h.target_action,
                   h.predicted_outcome_class, h.hypothesis_text, h.evidence_roots_json,
                   COUNT(e.eval_id) AS tested,
                   COALESCE(SUM(e.confirmed), 0) AS confirmed,
                   AVG(e.empirical_p_pred) AS avg_emp_base
            FROM hypotheses h
            LEFT JOIN hypothesis_evals e ON e.hypothesis_id = h.hypothesis_id
            GROUP BY h.hypothesis_id
            ORDER BY h.seq DESC
            LIMIT ?
            """,
            (max(1, int(limit)),),
        ).fetchall()

        out = []
        for hid, prod, standing, act, pred_cls, text, roots_j, tested, confirmed, avg_base in rows:
            t_cnt = int(tested or 0)
            c_cnt = int(confirmed or 0)
            hit_rate = (c_cnt / t_cnt) if t_cnt else None
            base_rate = float(avg_base) if avg_base is not None else None
            lift = round(hit_rate - base_rate, 4) if (hit_rate is not None and base_rate is not None) else None
            out.append(
                {
                    "hypothesis_id": str(hid),
                    "producer": str(prod),
                    "standing": str(standing),
                    "target_action": str(act),
                    "predicted_outcome_class": str(pred_cls),
                    "hypothesis_text": str(text),
                    "evidence_roots": json.loads(roots_j),
                    "tested_count": t_cnt,
                    "confirmed_count": c_cnt,
                    "falsified_count": t_cnt - c_cnt,
                    "empirical_base_rate": round(base_rate, 4) if base_rate is not None else None,
                    "lift_over_empirical": lift,
                }
            )
        return out

    def _partition_calibration(self, standing: str) -> dict:
        row = self._conn().execute(
            """
            SELECT COUNT(*),
                   AVG(marginal_logloss), AVG(empirical_logloss), AVG(neural_logloss),
                   AVG(marginal_brier), AVG(empirical_brier), AVG(neural_brier)
            FROM bound_scores
            WHERE standing = ?
            """,
            (standing,),
        ).fetchone()
        tot = int(row[0] or 0)
        if tot == 0:
            return {
                "count": 0,
                "marginal_mean_logloss": None,
                "empirical_mean_logloss": None,
                "neural_mean_logloss": None,
                "marginal_mean_brier": None,
                "empirical_mean_brier": None,
                "neural_mean_brier": None,
                "empirical_beats_marginal": False,
                "neural_beats_marginal": False,
            }
        m_ll, e_ll, n_ll = float(row[1]), float(row[2]), float(row[3])
        return {
            "count": tot,
            "marginal_mean_logloss": round(m_ll, 4),
            "empirical_mean_logloss": round(e_ll, 4),
            "neural_mean_logloss": round(n_ll, 4),
            "marginal_mean_brier": round(float(row[4]), 4),
            "empirical_mean_brier": round(float(row[5]), 4),
            "neural_mean_brier": round(float(row[6]), 4),
            "empirical_beats_marginal": e_ll < m_ll,
            "neural_beats_marginal": n_ll < m_ll,
        }

    def exclusion_counts(self) -> dict[str, int]:
        rows = self._conn().execute(
            "SELECT reason, COUNT(*) FROM exclusions GROUP BY reason ORDER BY COUNT(*) DESC"
        ).fetchall()
        counts = {str(r[0]): int(r[1]) for r in rows}
        if self._invalid_score_refs:
            counts["invalid_score_reference"] = self._invalid_score_refs
        return counts

    def calibration_summary(self) -> dict:
        """Strictly separated calibration metrics for `lived_witnessed` vs `attempt_only`."""
        wit = self._partition_calibration("lived_witnessed")
        att = self._partition_calibration("attempt_only")
        return {
            "total_scored": wit["count"] + att["count"],
            "lived_witnessed": wit,
            "attempt_only": att,
            "exclusions": self.exclusion_counts(),
        }

    def format_lived_priors_for_planner(
        self,
        *,
        allowed_actions: Iterable[str] | None = None,
        min_samples_per_action: int = 5,
        max_actions: int = 8,
    ) -> str:
        """Compact, purely mechanical historical summary for Qwen's planner (Oracle-V2 seam).

        Strictly obeys Rulings #2, #3, #5:
        - NEVER includes Qwen's own hypothesis text (zero testimony amplification).
        - NEVER includes surprise recruitment targets (Ruling #5).
        - NEVER prints E1 aggregate log-loss scores (prevents E1 §8 peeking).
        - Keeps `lived_witnessed` and `attempt_only` counts explicitly separate.
        - Omits opaque `sha256:` names and actions with < `min_samples_per_action` observations.
        """
        with self._lock:
            if self._total_scored < min_samples_per_action:
                return ""

            allowed_set = set(allowed_actions) if allowed_actions is not None else None
            all_actions = set(self._witnessed.action_counts) | set(self._attempt.action_counts)
            scored_actions = []
            for act in all_actions:
                if act.startswith("sha256:"):
                    continue
                if allowed_set is not None and act not in allowed_set:
                    continue
                wc = self._witnessed.action_counts.get(act)
                ac = self._attempt.action_counts.get(act)
                wn = int(wc.sum()) if wc is not None else 0
                an = int(ac.sum()) if ac is not None else 0
                tot = wn + an
                if tot < min_samples_per_action:
                    continue
                scored_actions.append((tot, act, wn, wc, an, ac))

            if not scored_actions:
                return ""

            scored_actions.sort(key=lambda item: (-item[0], item[1]))
            rows = []
            for _tot, act, wn, wc, an, ac in scored_actions[:max_actions]:
                parts = []
                if wn > 0 and wc is not None:
                    w_top = int(np.argmax(wc))
                    parts.append(f"lived_witnessed n={wn} ({int(wc[w_top])}/{wn} {WITNESSED_CLASSES[w_top]})")
                if an > 0 and ac is not None:
                    a_top = int(np.argmax(ac))
                    parts.append(f"attempt_only n={an} ({int(ac[a_top])}/{an} {ATTEMPT_CLASSES[a_top]})")
                durs = (
                    self._witnessed.action_durations.get(act)
                    or self._attempt.action_durations.get(act)
                    or []
                )
                med = f", median={round(float(np.median(durs)), 1)}ms" if durs else ""
                rows.append(f"- {act}: {' | '.join(parts)}{med}")

            return "\n".join(
                [
                    "[LIVED ACTION PRIORS — mechanical past outcomes only; not rules; unknown actions omitted]",
                    *rows,
                ]
            )


_LIVE_LOCK = threading.Lock()
_LIVE_LEARNER: TransitionLearner | None = None


def get_live_transition_learner(state_dir: Path | str = DEFAULT_STATE_DIR) -> TransitionLearner:
    global _LIVE_LEARNER
    base = Path(state_dir)
    with _LIVE_LOCK:
        if _LIVE_LEARNER is None or _LIVE_LEARNER.db_path.parent != base:
            _LIVE_LEARNER = TransitionLearner(
                db_path=base / "transition_learner.db",
                neural_ckpt_path=base / "transition_neural.pt",
            )
        return _LIVE_LEARNER
