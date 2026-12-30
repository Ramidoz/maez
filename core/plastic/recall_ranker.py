"""Consequence-trained recall (ADR 0012, ADR 0024).

Identity anchors are protected. External text follows internal memories
and cannot earn positive utility from ordinary activity. Source identity
alone contributes no score. Only measured performance distinguishes peers.

The immutable outcome ledger retains original features. Replay projects
older rows onto the current feature schema before fitting the CPU model.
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
import threading
import time
import uuid
from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Sequence

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

from core.infra.env_flags import strict_env_flag
from core.memory.recall_provenance import capture_ranked_batch, external_untrusted
from core.plastic.belief_ledger import BeliefLedger, Calibration

logger = logging.getLogger("maez.plastic.recall_ranker")

# Step 1 (2026-12-23): ConsequenceRecallRanker defaults to SHADOW mode
# (preserves security partitioning & external-untrusted labeling and computes
# shadow rankings/diagnostics without reordering live recall), and body-trained
# PlasticHippocampus text-hash scoring defaults OFF. Opt-in via strict env flags.
# See docs/superpowers/specs/2026-09-10-developmental-nervous-system-architecture-design.md (Ruling 5).
RECALL_RANKER_LIVE_FLAG = "MAEZ_RECALL_RANKER_LIVE"
HIPPOCAMPUS_TEXT_RECALL_FLAG = "MAEZ_HIPPOCAMPUS_TEXT_RECALL"


def recall_ranker_live_enabled() -> bool:
    """Return True iff live recall reordering is explicitly enabled."""
    return strict_env_flag(RECALL_RANKER_LIVE_FLAG)


def hippocampus_text_recall_enabled() -> bool:
    """Return True iff body-trained Hippocampus text-hash scoring is explicitly enabled."""
    return strict_env_flag(HIPPOCAMPUS_TEXT_RECALL_FLAG)

RECALL_RANKER_SCHEMA_VERSION: int = 3
_NEUTRAL_ACCURACY = Calibration().accuracy
RECALL_FEATURE_DIM: int = 8
UTILITY_EMA_ALPHA: float = 0.20
MAX_CACHED_FEATURES: int = 512

_TOKEN_RE = re.compile(r"[a-z0-9_]{2,}")

_ANCHOR_SOURCES = frozenset({"origin_story", "personal_context", "rohit_directive", "face_enrollment"})

# Existing readers use this public name.
is_untrusted_meta = external_untrusted


try:
    from core import paths as _paths

    DEFAULT_RECALL_DIR: Path = _paths.memory_dir() / "plastic"
except Exception:
    DEFAULT_RECALL_DIR = Path(__file__).resolve().parents[2] / "memory" / "plastic"

DEFAULT_RECALL_DB: Path = DEFAULT_RECALL_DIR / "recall_utility.db"
DEFAULT_RECALL_CKPT: Path = DEFAULT_RECALL_DIR / "recall_utility.pt"
DEFAULT_RECALL_SHADOW_LOG: Path = DEFAULT_RECALL_DIR / "recall_ranker_shadow.jsonl"


def _clip(val: float, lo: float = 0.0, hi: float = 1.0) -> float:
    try:
        v = float(val)
    except (TypeError, ValueError):
        return lo
    if not math.isfinite(v):
        return lo
    return max(lo, min(hi, v))


def is_identity_anchor(meta: dict[str, Any] | None) -> bool:
    source = str((meta or {}).get("source") or "").strip().lower()
    return (source in _ANCHOR_SOURCES or source.startswith("owner_preference_")) and not external_untrusted(meta)


def _parse_timestamp(meta: dict[str, Any] | None, fallback_ts: float) -> float:
    m = meta or {}
    raw = m.get("timestamp") or m.get("date")
    if not raw:
        return fallback_ts - 3600.0
    if isinstance(raw, (int, float)):
        return float(raw)
    s = str(raw).strip()
    try:
        if len(s) == 10 and s[4] == "-" and s[7] == "-":
            dt = datetime.fromisoformat(s + "T00:00:00+00:00")
        else:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except Exception:
        return fallback_ts - 3600.0


def text_to_sketch_12(text: str) -> np.ndarray:
    """Fast deterministic 12-D signed token sketch for Organ #3 associative scoring."""
    vec = np.zeros(12, dtype=np.float32)
    tokens = _TOKEN_RE.findall(str(text or "").lower())
    if not tokens:
        return vec
    for tok in tokens[:128]:
        digest = hashlib.blake2b(tok.encode("utf-8"), digest_size=4).digest()
        bucket = digest[0] % 12
        sign = 1.0 if (digest[1] & 1) else -1.0
        vec[bucket] += sign
    norm = float(np.linalg.norm(vec))
    if norm > 1e-6:
        vec /= norm
    return vec


def compute_recall_reward(
    *,
    outcome_kind: str,
    tool_succeeded: bool = False,
) -> float | None:
    """Legacy offline fixture only. These hand-written weights are not evidence.

    Only record_outcome on isolated stores may use this helper. Live credit
    requires a prospective forecast and record_verified_recall_outcome.
    """
    kind = str(outcome_kind or "").strip().lower()
    if kind in {"preempted", "owner_reply", "skipped", "invalid"}:
        return None
    if kind == "productive_tool":
        return 0.60 if tool_succeeded else -0.25
    if kind in {"tool_failed", "error"}:
        return -0.25
    if kind == "heartbeat_ok":
        return -0.08
    if kind == "grounded_reflection":
        return 0.05
    return None


class _RecallMLP(nn.Module):
    def __init__(self, in_dim: int = RECALL_FEATURE_DIM, hidden: int = 16) -> None:
        super().__init__()
        self.fc1 = nn.Linear(in_dim, hidden)
        self.fc2 = nn.Linear(hidden, 1)
        nn.init.zeros_(self.fc2.weight)
        nn.init.zeros_(self.fc2.bias)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.fc2(torch.tanh(self.fc1(x)))


@dataclass(frozen=True)
class RecallForecast:
    """One prospective prediction made by retrieving an attributed claim."""

    memory_id: str
    claim_id: int
    probability: float
    features: tuple[float, ...]


class ConsequenceRecallRanker:
    """Consequence-trained memory ranker bridging Organ #3 Hippocampus and MemoryManager."""

    def __init__(
        self,
        *,
        db_path: Path | None = None,
        checkpoint_path: Path | None = None,
        shadow_log_path: Path | None = None,
        shadow_rotate_bytes: int = 2_000_000,
        shadow_rotate_keep: int = 2,
        seed: int = 2026,
        lr: float = 0.02,
        belief_ledger: BeliefLedger | None = None,
    ) -> None:
        self.db_path = Path(db_path or DEFAULT_RECALL_DB)
        if checkpoint_path is None and db_path is not None and self.db_path != DEFAULT_RECALL_DB:
            checkpoint_path = self.db_path.with_suffix(".pt")
        self.checkpoint_path = Path(checkpoint_path or DEFAULT_RECALL_CKPT)
        self.shadow_log_path = Path(
            shadow_log_path
            if shadow_log_path is not None
            else (self.db_path.parent / DEFAULT_RECALL_SHADOW_LOG.name)
        )
        self._shadow_rotate_bytes = max(1024, int(shadow_rotate_bytes))
        self._shadow_rotate_keep = max(1, int(shadow_rotate_keep))
        self._lock_path = self.checkpoint_path.with_suffix(".lock")
        self._seed = int(seed)
        self._lr = float(lr)
        self._lock = threading.RLock()
        self._file_lock_local = threading.local()
        self.belief_ledger = belief_ledger
        self._forecasts: OrderedDict[str, RecallForecast] = OrderedDict()

        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.checkpoint_path.parent.mkdir(parents=True, exist_ok=True)

        self.net = self._make_fresh_net()
        self.optimizer = torch.optim.Adam(self.net.parameters(), lr=self._lr)
        self.total_updates: int = 0
        self.last_seq: int = 0
        self._ckpt_mtime: float = 0.0
        # Lock-free atomic read snapshot: {memory_id: (utility_ema, exposure_count)}
        self._utility_cache: dict[str, tuple[float, int]] = {}
        # Bounded LRU of real ranking-time features & untrusted flags observed per memory_id
        self._feat_lock = threading.Lock()
        self._last_features: OrderedDict[str, tuple[list[float], bool, int | None]] = OrderedDict()
        # Non-blocking shadow-mode telemetry (Step 1: quiet practice without live distortion).
        self._shadow_lock = threading.Lock()
        self._shadow_io_lock = threading.Lock()
        self._shadow_dir_ready: bool = False
        self._shadow_calls: int = 0
        self._shadow_top1_disagreements: int = 0
        self._shadow_order_disagreements: int = 0

        self._init_db()
        self._load_or_rebuild_locked(save_if_caught_up=False)

    def _make_fresh_net(self) -> _RecallMLP:
        gen = torch.Generator()
        gen.manual_seed(self._seed)
        net = _RecallMLP(RECALL_FEATURE_DIM, 16)
        with torch.no_grad():
            bound = 1.0 / math.sqrt(RECALL_FEATURE_DIM)
            net.fc1.weight.uniform_(-bound, bound, generator=gen)
            net.fc1.bias.zero_()
            net.fc2.weight.zero_()
            net.fc2.bias.zero_()
        return net

    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(str(self.db_path), timeout=5.0, isolation_level=None)
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA synchronous=FULL")
        con.execute("PRAGMA busy_timeout=5000")
        return con

    @contextmanager
    def _file_lock(self) -> Iterator[None]:
        depth = int(getattr(self._file_lock_local, "depth", 0))
        if depth > 0:
            self._file_lock_local.depth = depth + 1
            try:
                yield
            finally:
                self._file_lock_local.depth = depth
            return
        self._lock_path.parent.mkdir(parents=True, exist_ok=True)
        fh = open(self._lock_path, "a+")
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            self._file_lock_local.depth = 1
            yield
        finally:
            self._file_lock_local.depth = 0
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            finally:
                fh.close()

    def _init_db(self) -> None:
        with self._lock:
            con = self._connect()
            try:
                con.execute("BEGIN IMMEDIATE")
                con.execute(
                    """
                    CREATE TABLE IF NOT EXISTS recall_outcomes (
                        seq INTEGER PRIMARY KEY AUTOINCREMENT,
                        recorded_at REAL NOT NULL,
                        schema_version INTEGER NOT NULL,
                        outcome_kind TEXT NOT NULL,
                        tool_succeeded INTEGER NOT NULL,
                        reward REAL NOT NULL,
                        delivered_ids_json TEXT NOT NULL,
                        features_json TEXT NOT NULL DEFAULT '{}',
                        untrusted_ids_json TEXT NOT NULL DEFAULT '[]'
                    )
                    """
                )
                # Forward-compatible migration if an existing v1 table lacks the new columns.
                cols = {
                    str(r[1])
                    for r in con.execute("PRAGMA table_info(recall_outcomes)").fetchall()
                }
                if "features_json" not in cols:
                    con.execute("ALTER TABLE recall_outcomes ADD COLUMN features_json TEXT NOT NULL DEFAULT '{}'")
                if "untrusted_ids_json" not in cols:
                    con.execute("ALTER TABLE recall_outcomes ADD COLUMN untrusted_ids_json TEXT NOT NULL DEFAULT '[]'")
                # Preserve the v2 attribution index and all original outcomes.
                con.execute("""CREATE TABLE IF NOT EXISTS verified_recall (
                    memory_id TEXT PRIMARY KEY, claim_id INTEGER NOT NULL,
                    verification_seq INTEGER NOT NULL, probability REAL NOT NULL,
                    truth INTEGER NOT NULL, outcome_seq INTEGER NOT NULL UNIQUE)""")
                con.execute("COMMIT")
            finally:
                con.close()

    def _verified_only(self) -> bool:
        return (
            self is _LIVE_RANKER
            or self.db_path.resolve() == DEFAULT_RECALL_DB.resolve()
            or self.checkpoint_path.resolve() == DEFAULT_RECALL_CKPT.resolve()
        )

    def _load_or_rebuild_locked(self, *, save_if_caught_up: bool = False) -> None:
        with self._file_lock():
            if self.checkpoint_path.exists():
                try:
                    data = torch.load(str(self.checkpoint_path), map_location="cpu", weights_only=True)
                    version = int(data.get("schema_version", 0))
                    # Legacy v3 caches can contain fixture credit. Preserve their
                    # bytes and rebuild protected stores from verified rows only.
                    compatible = (
                        version == RECALL_RANKER_SCHEMA_VERSION
                        and data.get("verified_only", False) is self._verified_only()
                    )
                    if compatible:
                        self.net.load_state_dict(data["net"])
                        self.optimizer.load_state_dict(data["opt"])
                        self.total_updates = int(data.get("total_updates", 0))
                        self.last_seq = int(data.get("last_seq", 0))
                        raw_util = data.get("utility_cache") or {}
                        self._utility_cache = {
                            str(k): (float(v[0]), int(v[1])) for k, v in raw_util.items()
                        }
                        self._ckpt_mtime = self.checkpoint_path.stat().st_mtime
                except Exception as exc:
                    logger.warning("Quarantining unreadable recall checkpoint: %s", exc)
                    self.checkpoint_path.rename(
                        self.checkpoint_path.with_suffix(f".corrupt.{uuid.uuid4().hex}.pt")
                    )
                else:
                    if compatible:
                        self._catch_up_from_ledger_locked(save_ckpt=save_if_caught_up)
                        return
                    # Preserve the previous epoch before any new writer can
                    # replace it. A failed archive must prevent overwriting it.
                    self.checkpoint_path.rename(self.checkpoint_path.with_name(
                        f"{self.checkpoint_path.name}.v{version}.archive.{uuid.uuid4().hex}"
                    ))
            self._rebuild_from_ledger_locked(save_ckpt=save_if_caught_up)

    def _save_checkpoint_locked(self) -> None:
        payload = {
            "schema_version": RECALL_RANKER_SCHEMA_VERSION,
            "verified_only": self._verified_only(),
            "net": self.net.state_dict(),
            "opt": self.optimizer.state_dict(),
            "total_updates": self.total_updates,
            "last_seq": self.last_seq,
            "utility_cache": dict(self._utility_cache),
        }
        tmp_path = self.checkpoint_path.with_suffix(f".tmp.{os.getpid()}.{threading.get_ident()}")
        try:
            with self._file_lock():
                torch.save(payload, str(tmp_path))
                os.replace(tmp_path, self.checkpoint_path)
                self._ckpt_mtime = self.checkpoint_path.stat().st_mtime
        finally:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass

    def _apply_outcome_row_locked(
        self,
        delivered_ids: Sequence[str],
        reward: float,
        features_by_id: dict[str, list[float]],
        untrusted_ids: set[str],
    ) -> None:
        clean_ids = [str(mid) for mid in delivered_ids if str(mid).strip()]
        if not clean_ids:
            return
        new_cache = dict(self._utility_cache)
        feats_batch: list[list[float]] = []
        residuals: list[float] = []

        for mid in clean_ids[:32]:
            prev_u, prev_n = new_cache.get(mid, (0.0, 0))
            eff_reward = float(reward)
            # Untrusted web rows can NEVER gain positive utility from cycle outcomes.
            if mid in untrusted_ids and eff_reward > 0.0:
                eff_reward = 0.0
            new_u = (1.0 - UTILITY_EMA_ALPHA) * prev_u + UTILITY_EMA_ALPHA * eff_reward
            if mid in untrusted_ids:
                new_u = min(0.0, new_u)
            new_cache[mid] = (round(new_u, 8), prev_n + 1)

            # Train the MLP ONLY on real ranking-time features (never fake placeholders!)
            # and never train positive targets on untrusted rows.
            real_feats = features_by_id.get(mid)
            if (
                real_feats is not None
                and len(real_feats) == RECALL_FEATURE_DIM
                and mid not in untrusted_ids
            ):
                # Project historical samples too, without rewriting the ledger.
                sample = [float(v) for v in real_feats]
                sample[4] = 0.0
                feats_batch.append(sample)
                # Learn only what the previous empirical utility missed.
                # This prevents a whole outcome getting counted twice.
                residuals.append(eff_reward - prev_u)

        # Atomic reference swap so lock-free readers always see a consistent snapshot.
        self._utility_cache = new_cache

        if feats_batch:
            x = torch.tensor(feats_batch, dtype=torch.float32)
            target = torch.tensor(residuals, dtype=torch.float32).unsqueeze(1)
            self.optimizer.zero_grad()
            pred = self.net(x)
            loss = F.smooth_l1_loss(pred, target)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(self.net.parameters(), 1.0)
            self.optimizer.step()
            self.total_updates += 1

    def _catch_up_from_ledger_locked(self, *, save_ckpt: bool = True) -> None:
        con = self._connect()
        try:
            rows = con.execute(
                """
                SELECT seq, schema_version, reward, delivered_ids_json, features_json,
                       untrusted_ids_json, verified_recall.memory_id
                FROM recall_outcomes LEFT JOIN verified_recall ON outcome_seq = seq
                WHERE seq > ? AND schema_version BETWEEN 1 AND ?
                ORDER BY seq ASC
                """,
                (int(self.last_seq), RECALL_RANKER_SCHEMA_VERSION),
            ).fetchall()
        finally:
            con.close()
        verified_only = self._verified_only()
        for seq, version, reward, ids_json, feats_json, untrusted_json, verified_id in rows:
            ids = json.loads(ids_json or "[]")
            if verified_only and (not verified_id or ids != [verified_id]):
                # An outcome label alone never establishes an independent check.
                self.last_seq = int(seq)
                continue
            feats_map = json.loads(feats_json or "{}")
            if version < 3:
                # v2 used these positions for a trust tier and self-authorship.
                # Neither can stand in for a measured source record. Neutralize
                # both on replay, leaving the on-disk evidence byte-for-byte intact.
                for features in feats_map.values():
                    if len(features) == RECALL_FEATURE_DIM:
                        features[2] = _NEUTRAL_ACCURACY
                        features[7] = 0.0
            untrusted_set = set(json.loads(untrusted_json or "[]"))
            self._apply_outcome_row_locked(ids, float(reward), feats_map, untrusted_set)
            self.last_seq = max(self.last_seq, int(seq))
        if rows and save_ckpt:
            self._save_checkpoint_locked()

    def _rebuild_from_ledger_locked(self, *, save_ckpt: bool = True) -> None:
        self.net = self._make_fresh_net()
        self.optimizer = torch.optim.Adam(self.net.parameters(), lr=self._lr)
        self.total_updates = 0
        self.last_seq = 0
        self._utility_cache = {}
        self._catch_up_from_ledger_locked(save_ckpt=save_ckpt)

    def rebuild_from_ledger(self) -> dict[str, Any]:
        """Reset and deterministically replay all recall outcomes from SQLite."""
        with self._lock:
            self._rebuild_from_ledger_locked(save_ckpt=True)
            return self.status_summary()

    def status_summary(self) -> dict[str, Any]:
        with self._shadow_lock:
            shadow_calls = self._shadow_calls
            shadow_top1 = self._shadow_top1_disagreements
            shadow_order = self._shadow_order_disagreements
        return {
            "schema_version": RECALL_RANKER_SCHEMA_VERSION,
            "mode": "live" if recall_ranker_live_enabled() else "shadow",
            "hippocampus_text_recall": hippocampus_text_recall_enabled(),
            "total_updates": self.total_updates,
            "last_seq": self.last_seq,
            "tracked_memories": len(self._utility_cache),
            "shadow_calls": shadow_calls,
            "shadow_top1_disagreements": shadow_top1,
            "shadow_order_disagreements": shadow_order,
        }

    def utility_of(self, memory_id: str) -> float:
        entry = self._utility_cache.get(str(memory_id))
        return float(entry[0]) if entry is not None else 0.0

    def forecast_recall(self, memory_id: str) -> RecallForecast | None:
        """Predict 'this proposition is true' from its source before any check.

        The no-recall model is blind to the proposition and source (p=1/2).
        This measures the source predictor, not the effect on generated prose.
        """
        if self.belief_ledger is None or not self._feat_lock.acquire(blocking=False):
            return None
        try:
            c = self.belief_ledger.get_memory_epistemic(memory_id)
            saved = self._last_features.get(memory_id)
            if (
                not c
                or not c.forecast_open
                or c.status != "unverified"
                or not saved
                or saved[1]
                or saved[2] != c.claim_id
            ):
                return None
            if memory_id not in self._forecasts:
                self._forecasts[memory_id] = RecallForecast(
                    memory_id, c.claim_id, c.source_accuracy, tuple(saved[0])
                )
                if len(self._forecasts) > MAX_CACHED_FEATURES:
                    self._forecasts.popitem(last=False)
            return self._forecasts[memory_id]
        finally:
            self._feat_lock.release()

    def record_verified_recall_outcome(self, forecast, *, outcome_kind="verified_recall"):
        """No caller-supplied reward, truth, feature vector, or verifier."""
        skipped = {"recorded": False, "reason": "no_independent_result"}
        if (
            outcome_kind != "verified_recall"
            or self.belief_ledger is None
            or not isinstance(forecast, RecallForecast)
        ):
            return skipped
        mid = forecast.memory_id
        with self._feat_lock:
            if self._forecasts.get(mid) is not forecast:
                return skipped
            claim = self.belief_ledger.get_memory_epistemic(mid)
            if (
                not claim
                or claim.claim_id != forecast.claim_id
                or not claim.eligible
                or claim.status not in {"confirmed", "refuted"}
            ):
                return skipped
            self._forecasts.pop(mid)
        truth = int(claim.status == "confirmed")
        reward = 0.25 - (forecast.probability - truth) ** 2
        return self._persist_outcome(
            [mid],
            outcome_kind,
            False,
            reward,
            {mid: list(forecast.features)},
            set(),
            time.time(),
            attribution=(mid, claim.claim_id, claim.verification_seq, forecast.probability, truth),
        )

    def record_outcome(
        self,
        *,
        delivered_ids: Sequence[str],
        outcome_kind: str,
        tool_succeeded: bool = False,
        features_by_id: dict[str, Sequence[float]] | None = None,
        untrusted_ids: Sequence[str] = (),
        now_ts: float | None = None,
    ) -> dict[str, Any]:
        """Legacy offline training only. Live credit requires a verified forecast."""
        if self._verified_only():
            return {"recorded": False, "reason": "verified_recall_required"}
        reward = compute_recall_reward(
            outcome_kind=outcome_kind,
            tool_succeeded=tool_succeeded,
        )
        clean_ids = list(dict.fromkeys(str(m).strip() for m in delivered_ids if str(m).strip()))[
            :32
        ]
        if self.belief_ledger is not None:
            # Generic tool success cannot stand in for factual accuracy.
            bound = self.belief_ledger.snapshot_memory_epistemic()
            clean_ids = [mid for mid in clean_ids if mid not in bound]
        if reward is None or not clean_ids:
            return {"recorded": False, "reason": "disqualified_or_empty"}

        # Snapshot real ranking-time features & untrusted flags observed for these IDs.
        resolved_feats: dict[str, list[float]] = {}
        resolved_untrusted: set[str] = {str(u) for u in untrusted_ids if str(u).strip()}
        with self._feat_lock:
            if self.belief_ledger is not None and reward > 0:
                # Live credit requires provenance from actual retrieval. Neither
                # an evicted row nor a caller's feature vector establishes trust.
                # Legacy v2 callers without a ledger retain ID-only training.
                clean_ids = [mid for mid in clean_ids if mid in self._last_features]
                if not clean_ids:
                    return {"recorded": False, "reason": "no_retrieval_provenance"}
            for mid in clean_ids:
                if mid in self._last_features and self._last_features[mid][1]:
                    resolved_untrusted.add(mid)
                if features_by_id and mid in features_by_id:
                    fv = [round(float(v), 6) for v in features_by_id[mid]]
                    if len(fv) == RECALL_FEATURE_DIM:
                        resolved_feats[mid] = fv
                elif mid in self._last_features:
                    fv, _, _ = self._last_features[mid]
                    resolved_feats[mid] = [round(float(v), 6) for v in fv]

        ts = time.time() if now_ts is None else float(now_ts)
        return self._persist_outcome(
            clean_ids, outcome_kind, tool_succeeded, reward, resolved_feats, resolved_untrusted, ts
        )

    def _persist_outcome(
        self,
        clean_ids,
        outcome_kind,
        tool_succeeded,
        reward,
        resolved_feats,
        resolved_untrusted,
        ts,
        *,
        attribution=None,
    ):
        with self._lock:
            with self._file_lock():
                try:
                    mtime = self.checkpoint_path.stat().st_mtime
                except FileNotFoundError:
                    mtime = None
                if mtime is not None and mtime > self._ckpt_mtime:
                    # Never mistake an archive failure for an absent checkpoint.
                    self._load_or_rebuild_locked(save_if_caught_up=False)
                con = self._connect()
                try:
                    con.execute("BEGIN IMMEDIATE")
                    if (
                        attribution
                        and con.execute(
                            "SELECT 1 FROM verified_recall WHERE memory_id=?", (attribution[0],)
                        ).fetchone()
                    ):
                        return {"recorded": False, "reason": "already_attributed"}
                    cur = con.execute(
                        """
                        INSERT INTO recall_outcomes (
                            recorded_at, schema_version, outcome_kind,
                            tool_succeeded, reward, delivered_ids_json,
                            features_json, untrusted_ids_json
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            ts,
                            RECALL_RANKER_SCHEMA_VERSION,
                            str(outcome_kind),
                            1 if tool_succeeded else 0,
                            float(reward),
                            json.dumps(clean_ids),
                            json.dumps(resolved_feats, sort_keys=True),
                            json.dumps(sorted(resolved_untrusted)),
                        ),
                    )
                    seq = int(cur.lastrowid)
                    if attribution:
                        con.execute(
                            "INSERT INTO verified_recall VALUES (?,?,?,?,?,?)", (*attribution, seq)
                        )
                    con.execute("COMMIT")
                finally:
                    con.close()
                self._catch_up_from_ledger_locked(save_ckpt=True)
                return {
                    "recorded": True,
                    "seq": seq,
                    "reward": reward,
                    "total_updates": self.total_updates,
                }

    def _hippocampus_weights(
        self,
        query: str,
        candidates: Sequence[dict[str, Any]],
        *,
        now_ts: float,
    ) -> dict[str, float]:
        """Query Organ #3 Hippocampus non-blockingly; never stalls live recall."""
        try:
            from core.plastic.bridge import _LIVE_ORGAN, live_plastic_active

            if not live_plastic_active() or _LIVE_ORGAN is None:
                return {}
            organ = _LIVE_ORGAN
            q_vec = text_to_sketch_12(query)
            packed = [
                (
                    str(c.get("id", f"idx-{i}")),
                    text_to_sketch_12(str(c.get("content", ""))),
                    _parse_timestamp(c.get("metadata"), now_ts),
                )
                for i, c in enumerate(candidates)
            ]
            ranked = organ.rank_memory_candidates_nonblocking(q_vec, packed, cached_body=True)
            if not ranked:
                return {}
            return {str(cid): float(w) for cid, w in ranked}
        except Exception:
            return {}

    def _rotate_shadow_log_locked(self) -> None:
        try:
            if not self.shadow_log_path.exists():
                return
            if self.shadow_log_path.stat().st_size < self._shadow_rotate_bytes:
                return
            for idx in range(self._shadow_rotate_keep, 0, -1):
                src = self.shadow_log_path.with_name(self.shadow_log_path.name + f".{idx}")
                dst = self.shadow_log_path.with_name(self.shadow_log_path.name + f".{idx + 1}")
                if idx == self._shadow_rotate_keep:
                    if src.exists():
                        src.unlink()
                    continue
                if src.exists():
                    src.rename(dst)
            self.shadow_log_path.rename(self.shadow_log_path.with_name(self.shadow_log_path.name + ".1"))
        except Exception:
            pass

    def _emit_shadow_telemetry_nonblocking(self, rec: dict[str, Any]) -> None:
        """Append content-light count/mode-only shadow telemetry without stalling live recall."""
        if not self._shadow_io_lock.acquire(blocking=False):
            return
        try:
            if not self._shadow_dir_ready:
                self.shadow_log_path.parent.mkdir(parents=True, exist_ok=True)
                self._shadow_dir_ready = True
            self._rotate_shadow_log_locked()
            with self.shadow_log_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, sort_keys=True, separators=(",", ":")) + "\n")
                fh.flush()
        except Exception:
            logger.debug("Recall ranker shadow telemetry write skipped", exc_info=True)
        finally:
            try:
                self._shadow_io_lock.release()
            except Exception:
                pass

    def rank_candidates(
        self,
        *,
        query: str,
        candidates: Sequence[dict[str, Any]],
        now_ts: float | None = None,
        use_hippocampus: bool | None = None,
        apply_order: bool | None = None,
    ) -> list[dict[str, Any]]:
        """Read-only evidence and learned utility using non-blocking inference.

        By default (``apply_order=None`` with ``MAEZ_RECALL_RANKER_LIVE`` unset),
        runs in **shadow mode**: preserves identity-anchor priority and
        ``external_untrusted`` security partitioning/labeling, computes shadow
        scores & disagreement counters, and returns internal candidates in their
        original upstream order without live reordering.

        By default (``use_hippocampus=None`` with ``MAEZ_HIPPOCAMPUS_TEXT_RECALL``
        unset), skips body-trained ``PlasticHippocampus`` text-hash scoring.
        """
        items = list(candidates)
        if not items:
            return items
        use_hipp = hippocampus_text_recall_enabled() if use_hippocampus is None else bool(use_hippocampus)
        live_order = recall_ranker_live_enabled() if apply_order is None else bool(apply_order)
        epistemic = self.belief_ledger.snapshot_memory_epistemic() if self.belief_ledger else {}
        ts = time.time() if now_ts is None else float(now_ts)
        hipp_map = (
            self._hippocampus_weights(query, items, now_ts=ts)
            if use_hipp and len(items) > 1
            else {}
        )
        util_snap = self._utility_cache  # atomic reference read

        feats_list: list[list[float]] = []
        base_scores: list[float] = []
        is_untrusted_flags: list[bool] = []
        ids_list = [str(mem.get("id", f"idx-{i}")) for i, mem in enumerate(items)]
        # A second delivery of an ID cannot launder the first delivery's
        # external lineage by changing order or dropping its metadata.
        external_ids = {
            mid
            for mid, mem in zip(ids_list, items, strict=True)
            if external_untrusted(mem)
            or external_untrusted(
                mem.get("metadata"),
                source_kind=getattr(epistemic.get(mid), "source_kind", None),
            )
        }
        claims = []
        anchors = []

        for idx, mem in enumerate(items):
            mid = ids_list[idx]
            meta = mem.get("metadata") or {}
            dist = mem.get("distance")
            sem_sim = _clip(1.0 - float(dist)) if isinstance(dist, (int, float)) else 0.5
            mem_ts = _parse_timestamp(meta, ts)
            age_hours = max(0.0, (ts - mem_ts) / 3600.0)
            age_norm = _clip(math.log1p(age_hours) / 8.0)
            c = epistemic.get(mid)
            unt = mid in external_ids
            if unt and meta.get("trust_tier") != "untrusted":
                # The 5x.C renderer emits external-data labels from this field.
                # Never mutate a stored row or the caller's candidate collection.
                items[idx] = {**mem, "metadata": {**meta, "trust_tier": "untrusted"}}
            mismatch = c is not None and not c.matches(mem.get("content"))
            if mismatch:
                c = None  # an ID copied onto different prose conveys no evidence
            anchor = not unt and is_identity_anchor(meta)
            world = c is not None and c.domain == "verifiable_world" and not anchor
            accuracy = c.source_accuracy if world else _NEUTRAL_ACCURACY
            anchors.append(anchor)
            # Even external text can be refuted. This list orders evidence,
            # while the separate external bit forbids forecasts and credit.
            claims.append(c if world else None)
            u_ema = 0.0 if mismatch else util_snap.get(mid, (0.0, 0))[0]
            if unt:
                u_ema = min(0.0, u_ema)
            u_norm = _clip((math.tanh(u_ema) + 1.0) * 0.5)
            hipp_w = _clip(hipp_map.get(mid, 0.0))
            clen_norm = _clip(len(str(mem.get("content", ""))) / 1000.0)

            feats = [
                sem_sim,
                age_norm,
                accuracy,
                u_norm,
                0.0,  # Reserved exposure slot. Keep 8-D checkpoint compatibility.
                hipp_w,
                clen_norm,
                float(world),
            ]
            feats_list.append(feats)
            is_untrusted_flags.append(unt)

            base_scores.append(sem_sim + (accuracy - _NEUTRAL_ACCURACY) + hipp_w + u_ema)

        # A busy writer costs a training opportunity, never a stalled foreground turn.
        if self._feat_lock.acquire(blocking=False):
            try:
                for mid, fv, unt, c in zip(
                    ids_list, feats_list, is_untrusted_flags, claims, strict=True
                ):
                    if unt or c is None:
                        self._forecasts.pop(mid, None)
                    self._last_features[mid] = (fv, unt, c.claim_id if c and not unt else None)
                    self._last_features.move_to_end(mid)
                while len(self._last_features) > MAX_CACHED_FEATURES:
                    self._last_features.popitem(last=False)
            finally:
                self._feat_lock.release()

        # Non-blocking neural residual inference: NEVER stalls live chat on record_outcome().
        neural_adj = [0.0] * len(items)
        if self.total_updates > 0 and self._lock.acquire(blocking=False):
            try:
                with torch.no_grad():
                    x = torch.tensor(feats_list, dtype=torch.float32)
                    preds = self.net(x).squeeze(-1).tolist()
                    if isinstance(preds, float):
                        preds = [preds]
                    neural_adj = [
                        value if math.isfinite(value) and not is_untrusted_flags[i] else 0.0
                        for i, value in enumerate(preds)
                    ]
            except Exception:
                neural_adj = [0.0] * len(items)
            finally:
                self._lock.release()

        order = sorted(
            range(len(items)),
            key=lambda i: (not anchors[i], is_untrusted_flags[i], -base_scores[i] - neural_adj[i]),
        )
        # Within a question, a checked answer beats an estimate even at worse
        # semantic distance. Leave other topics' relevance slots alone.
        slots = {}
        for pos, i in enumerate(order):
            if claims[i]:
                # A verdict can reorder a topic only within its delivery boundary.
                slots.setdefault((claims[i].topic, is_untrusted_flags[i]), []).append(pos)
        for positions in slots.values():
            indices = sorted(
                (order[p] for p in positions),
                key=lambda i: (claims[i].status != "confirmed", claims[i].status == "refuted"),
            )
            for p, i in zip(positions, indices, strict=True):
                order[p] = i

        if live_order:
            ranked = [items[i] for i in order]
        else:
            # Shadow mode: preserve security boundaries (identity anchors first,
            # external_untrusted last & labeled) while keeping internal candidates
            # in their exact upstream semantic/recency order (Timsort is stable).
            safe_order = sorted(
                range(len(items)),
                key=lambda i: (not anchors[i], is_untrusted_flags[i]),
            )
            order_disagreed = order != safe_order
            top1_disagreed = bool(order and safe_order and order[0] != safe_order[0])
            with self._shadow_lock:
                self._shadow_calls += 1
                if order_disagreed:
                    self._shadow_order_disagreements += 1
                if top1_disagreed:
                    self._shadow_top1_disagreements += 1
                telemetry_rec = {
                    "ts": int(ts),
                    "mode": "shadow",
                    "candidate_count": len(items),
                    "anchor_count": sum(1 for a in anchors if a),
                    "untrusted_count": sum(1 for u in is_untrusted_flags if u),
                    "verified_claim_count": sum(1 for c in claims if c is not None),
                    "order_disagreed": order_disagreed,
                    "top1_disagreed": top1_disagreed,
                    "total_updates": self.total_updates,
                    "shadow_calls": self._shadow_calls,
                    "shadow_order_disagreements": self._shadow_order_disagreements,
                    "shadow_top1_disagreements": self._shadow_top1_disagreements,
                }
            self._emit_shadow_telemetry_nonblocking(telemetry_rec)
            ranked = [items[i] for i in safe_order]
        capture_ranked_batch(ranked)
        return ranked


_LIVE_RANKER_LOCK = threading.Lock()
_LIVE_RANKER: ConsequenceRecallRanker | None = None


def recall_update_count() -> int | None:
    """Return the daemon's in-memory update count without refreshing the ledger."""
    ranker = _LIVE_RANKER
    return ranker.status_summary()["total_updates"] if ranker is not None else None


def recall_shadow_summary() -> dict[str, Any] | None:
    """Return count/mode-only shadow summary for presence telemetry when available."""
    ranker = _LIVE_RANKER
    if ranker is None:
        return None
    summary = ranker.status_summary()
    if not isinstance(summary, dict) or "mode" not in summary or "shadow_calls" not in summary:
        return None
    return {
        "recall_mode": summary["mode"],
        "recall_shadow_calls": summary["shadow_calls"],
        "recall_shadow_disagreements": summary.get("shadow_order_disagreements", 0),
    }


def get_live_recall_ranker() -> ConsequenceRecallRanker | None:
    """Passive hot-path lookup. Construction and replay belong to daemon startup."""
    from core.plastic.bridge import live_plastic_active

    return _LIVE_RANKER if live_plastic_active() else None


def initialize_live_recall_ranker() -> ConsequenceRecallRanker | None:
    """Prime the daemon's reader before entering the background cycle."""
    from core.plastic.bridge import live_plastic_active

    if not live_plastic_active():
        return None
    global _LIVE_RANKER
    with _LIVE_RANKER_LOCK:
        if _LIVE_RANKER is None:
            try:
                ledger = BeliefLedger()
            except Exception as exc:
                logger.warning(
                    "Belief ledger unavailable (%s), continuing with legacy recall",
                    type(exc).__name__,
                )
                ledger = None
            _LIVE_RANKER = ConsequenceRecallRanker(belief_ledger=ledger)
        return _LIVE_RANKER
