"""Consequence-Trained Recall Ranker + Organ #3 Hippocampus Bridge (Pass 3B).

Replaces hardcoded human memory priority rules (fixed keyword wings and flat
buckets) with three honest developmental signals:

1. **Evidence standing (ADR 0012, ADR 0024):** legacy provenance is the fallback.
   Personal anchors stay protected. For world claims, an independent verdict
   and prequential source accuracy govern recall. Untrusted data always ranks
   last, even if an identical proposition has been independently established.
2. **Consequence-trained memory utility (`utility_ema` + real-feature `8 -> 16 -> 1` MLP):**
   Memories actually delivered in background/tool prompts earn utility updates
   from independently verified downstream outcomes (`productive_tool`,
   `tool_failed`, `heartbeat_ok`). Strictly excludes `owner_reply` / owner praise
   (ADR 0024) and disqualifies preempted turns. The MLP trains ONLY on real 8-D
   ranking-time features logged in SQLite (`features_json`), never fake
   placeholder vectors.
3. **Lock-free hot path & Organ #3 (Plastic Hippocampus) bridge:**
   Ranking never blocks on training or SQLite locks (uses atomic utility snapshots
   and non-blocking lock acquisition for both MLP inference and Organ #3).

Durably records every qualified recall outcome in SQLite (`synchronous=FULL`)
with bit-exact `rebuild_from_ledger()`.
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

from core.plastic.belief_ledger import BeliefLedger

logger = logging.getLogger("maez.plastic.recall_ranker")

RECALL_RANKER_SCHEMA_VERSION: int = 2
RECALL_FEATURE_DIM: int = 8
UTILITY_EMA_ALPHA: float = 0.20
MAX_CACHED_FEATURES: int = 512

_TOKEN_RE = re.compile(r"[a-z0-9_]{2,}")

_OWNER_VERIFIED_SOURCES = frozenset({
    "origin_story",
    "personal_context",
    "rohit_directive",
    "face_enrollment",
    "owner_chat_fact",
})
_SELF_NOTE_SOURCES = frozenset({
    "maez_remember",
    "reflection_journal",
    "nightly_journal",
    "self_digest",
})

try:
    from core import paths as _paths

    DEFAULT_RECALL_DIR: Path = _paths.memory_dir() / "plastic"
except Exception:
    DEFAULT_RECALL_DIR = Path(__file__).resolve().parents[2] / "memory" / "plastic"

DEFAULT_RECALL_DB: Path = DEFAULT_RECALL_DIR / "recall_utility.db"
DEFAULT_RECALL_CKPT: Path = DEFAULT_RECALL_DIR / "recall_utility.pt"


def _clip(val: float, lo: float = 0.0, hi: float = 1.0) -> float:
    try:
        v = float(val)
    except (TypeError, ValueError):
        return lo
    if not math.isfinite(v):
        return lo
    return max(lo, min(hi, v))


def is_untrusted_meta(meta: dict[str, Any] | None) -> bool:
    m = meta or {}
    trust = str(m.get("trust_tier") or "").strip().lower()
    psrc = str(m.get("provenance_source") or "").strip().lower()
    source = str(m.get("source") or "").strip().lower()
    return bool(
        trust == "untrusted"
        or psrc in {"external_web", "self_web_claim", "claude_tier_response"}
        or m.get("web_tainted")
        or source.startswith("reddit/r/")
        or source in {"external_web", "web_fetch", "web_search", "fetch_url"}
        or m.get("type") == "reddit_post"
        or m.get("egress_origin_class") == "untrusted_external_output"
    )


def is_owner_verified_meta(meta: dict[str, Any] | None) -> bool:
    if is_untrusted_meta(meta):
        return False
    m = meta or {}
    src = str(m.get("source") or "").strip().lower()
    psrc = str(m.get("provenance_source") or "").strip().lower()
    return (
        src in _OWNER_VERIFIED_SOURCES
        or src.startswith("owner_preference_")
        or psrc == "user_utterance"
    )


def _anchor(meta):
    source = str((meta or {}).get("source") or "").strip().lower()
    return source in _OWNER_VERIFIED_SOURCES - {"owner_chat_fact"} or source.startswith(
        "owner_preference_"
    )


def _self_origin(meta, claim):
    return (claim is not None and claim.source_kind == "maez_self") or is_self_note(meta)


def provenance_priority(meta: dict[str, Any] | None, claim=None) -> float:
    """Status comes exclusively from the host ledger. Prose cannot certify itself."""
    if is_untrusted_meta(meta) or (claim is not None and claim.source_kind == "external_web"):
        return 0.00
    if _anchor(meta):
        return 1.00
    # Source accuracy can discount a prediction. Only evidence about that
    # particular prediction can raise it above its original provenance.
    if _self_origin(meta, claim):
        tier = 0.35
    elif is_owner_verified_meta(meta):
        tier = 1.00
    else:
        tier = 0.70
    if claim is not None and claim.domain == "verifiable_world":
        if claim.status == "refuted":
            return 0.0
        if claim.status == "confirmed":
            return 1.0
        return min(claim.source_accuracy, tier)
    if (meta or {}).get("claim_domain") == "verifiable_world":
        return min(0.50, tier)
    return tier


def is_self_note(meta: dict[str, Any] | None) -> bool:
    m = meta or {}
    src = str(m.get("source") or "").strip().lower()
    psrc = str(m.get("provenance_source") or "").strip().lower()
    return (
        src in _SELF_NOTE_SOURCES
        or src.startswith("developmental_heartbeat")
        or psrc == "introspection"
    )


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
    """Consequence-only recall utility update signal (ADR 0024 compliant)."""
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
        seed: int = 2026,
        lr: float = 0.02,
        belief_ledger: BeliefLedger | None = None,
    ) -> None:
        self.db_path = Path(db_path or DEFAULT_RECALL_DB)
        self.checkpoint_path = Path(checkpoint_path or DEFAULT_RECALL_CKPT)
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
                # Keep old outcome rows and v2 replay byte compatible.
                con.execute("""CREATE TABLE IF NOT EXISTS verified_recall (
                    memory_id TEXT PRIMARY KEY, claim_id INTEGER NOT NULL,
                    verification_seq INTEGER NOT NULL, probability REAL NOT NULL,
                    truth INTEGER NOT NULL, outcome_seq INTEGER NOT NULL UNIQUE)""")
                con.execute("COMMIT")
            finally:
                con.close()

    def _load_or_rebuild_locked(self, *, save_if_caught_up: bool = False) -> None:
        if self.checkpoint_path.exists():
            try:
                with self._file_lock():
                    data = torch.load(str(self.checkpoint_path), map_location="cpu", weights_only=True)
                    if int(data.get("schema_version", 0)) == RECALL_RANKER_SCHEMA_VERSION:
                        self.net.load_state_dict(data["net"])
                        self.optimizer.load_state_dict(data["opt"])
                        self.total_updates = int(data.get("total_updates", 0))
                        self.last_seq = int(data.get("last_seq", 0))
                        raw_util = data.get("utility_cache") or {}
                        self._utility_cache = {
                            str(k): (float(v[0]), int(v[1])) for k, v in raw_util.items()
                        }
                        self._ckpt_mtime = self.checkpoint_path.stat().st_mtime
                        self._catch_up_from_ledger_locked(save_ckpt=save_if_caught_up)
                        return
            except Exception as exc:
                logger.warning("Recall ranker checkpoint unreadable; quarantining and rebuilding: %s", exc)
                try:
                    quarantine = self.checkpoint_path.with_suffix(f".corrupt.{int(time.time())}.pt")
                    os.replace(self.checkpoint_path, quarantine)
                except OSError:
                    pass
        self._rebuild_from_ledger_locked(save_ckpt=save_if_caught_up)

    def _save_checkpoint_locked(self) -> None:
        payload = {
            "schema_version": RECALL_RANKER_SCHEMA_VERSION,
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
                feats_batch.append([float(v) for v in real_feats])

        # Atomic reference swap so lock-free readers always see a consistent snapshot.
        self._utility_cache = new_cache

        if feats_batch:
            x = torch.tensor(feats_batch, dtype=torch.float32)
            target = torch.full((len(feats_batch), 1), float(reward), dtype=torch.float32)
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
                SELECT seq, reward, delivered_ids_json, features_json, untrusted_ids_json
                FROM recall_outcomes
                WHERE seq > ? AND schema_version = ?
                ORDER BY seq ASC
                """,
                (int(self.last_seq), RECALL_RANKER_SCHEMA_VERSION),
            ).fetchall()
        finally:
            con.close()
        for seq, reward, ids_json, feats_json, untrusted_json in rows:
            ids = json.loads(ids_json or "[]")
            feats_map = json.loads(feats_json or "{}")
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
        return {
            "schema_version": RECALL_RANKER_SCHEMA_VERSION,
            "total_updates": self.total_updates,
            "last_seq": self.last_seq,
            "tracked_memories": len(self._utility_cache),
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
        """Durably record verified downstream outcome for actually delivered memories."""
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
                if self.checkpoint_path.exists():
                    try:
                        mtime = self.checkpoint_path.stat().st_mtime
                        if mtime > self._ckpt_mtime:
                            self._load_or_rebuild_locked(save_if_caught_up=False)
                    except OSError:
                        pass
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

    def rank_candidates(
        self,
        *,
        query: str,
        candidates: Sequence[dict[str, Any]],
        now_ts: float | None = None,
        use_hippocampus: bool = True,
    ) -> list[dict[str, Any]]:
        """Lock-free candidate ranking by semantic fit, strict provenance, learned utility, and Organ #3."""
        items = list(candidates)
        if not items:
            return items
        epistemic = self.belief_ledger.snapshot_memory_epistemic() if self.belief_ledger else {}
        ts = time.time() if now_ts is None else float(now_ts)
        hipp_map = (
            self._hippocampus_weights(query, items, now_ts=ts)
            if use_hippocampus and len(items) > 1
            else {}
        )
        util_snap = self._utility_cache  # atomic reference read

        feats_list: list[list[float]] = []
        base_scores: list[float] = []
        is_untrusted_flags: list[bool] = []
        ids_list: list[str] = []
        claims = []
        partitions = []

        for idx, mem in enumerate(items):
            mid = str(mem.get("id", f"idx-{idx}"))
            meta = mem.get("metadata") or {}
            dist = mem.get("distance")
            sem_sim = _clip(1.0 - float(dist)) if isinstance(dist, (int, float)) else 0.5
            mem_ts = _parse_timestamp(meta, ts)
            age_hours = max(0.0, (ts - mem_ts) / 3600.0)
            age_norm = _clip(math.log1p(age_hours) / 8.0)
            c = epistemic.get(mid)
            unt = (
                is_untrusted_meta(meta)
                or bool(mem.get("web_tainted"))
                or (c is not None and c.source_kind == "external_web")
            )
            mismatch = c is not None and not c.matches(mem.get("content"))
            if mismatch:
                c = None  # an ID copied onto different prose conveys no evidence
            domain = c.domain if c else meta.get("claim_domain")
            anchor = _anchor(meta)
            world = c is not None and domain == "verifiable_world" and not anchor
            protected = anchor or (domain == "personal_testimony" and is_owner_verified_meta(meta))
            prov = 0.0 if unt else provenance_priority(meta, c)
            # Security first, then relevance within each class. Neither an
            # embedding distance nor a learned residual may cross these lines.
            if unt:
                partitions.append(4)
            elif protected:
                partitions.append(0)
            elif world and c.status == "refuted":
                partitions.append(3)
            elif (
                domain == "verifiable_world"
                and (c is None or c.status == "unverified")
                and _self_origin(meta, c)
            ):
                # A close text match must not undo the unchecked self-note cap.
                partitions.append(2)
            else:
                partitions.append(1)
            claims.append(c if world and not unt else None)
            u_ema, exposures = (0.0, 0) if mismatch else util_snap.get(mid, (0.0, 0))
            if unt:
                u_ema = min(0.0, u_ema)
            u_norm = _clip((math.tanh(u_ema) + 1.0) * 0.5)
            exp_norm = _clip(math.log1p(exposures) / 4.0)
            hipp_w = _clip(hipp_map.get(mid, 0.0) * len(items) * 0.5)
            clen_norm = _clip(len(str(mem.get("content", ""))) / 1000.0)
            self_flag = 1.0 if not world and is_self_note(meta) else 0.0

            feats = [
                sem_sim,
                age_norm,
                prov,
                u_norm,
                exp_norm,
                hipp_w,
                clen_norm,
                self_flag,
            ]
            feats_list.append(feats)
            is_untrusted_flags.append(unt)
            ids_list.append(mid)

            util_adj = 0.08 * math.tanh(u_ema * 2.0)
            base = 0.60 * sem_sim + prov + util_adj + 0.04 * hipp_w
            if world and not unt and c.status == "confirmed":
                base += 0.04 * c.source_accuracy
            base_scores.append(base)

        # A busy writer costs a training opportunity, never a stalled foreground turn.
        if self._feat_lock.acquire(blocking=False):
            try:
                for mid, fv, unt, c in zip(
                    ids_list, feats_list, is_untrusted_flags, claims, strict=True
                ):
                    if unt or c is None:
                        self._forecasts.pop(mid, None)
                    self._last_features[mid] = (fv, unt, c.claim_id if c else None)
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
                        0.0 if is_untrusted_flags[i] else 0.04 * math.tanh(float(preds[i]))
                        for i in range(len(items))
                    ]
            except Exception:
                neural_adj = [0.0] * len(items)
            finally:
                self._lock.release()

        order = sorted(
            range(len(items)), key=lambda i: (partitions[i], -base_scores[i] - neural_adj[i])
        )
        # Within a question, a checked answer beats an estimate even at worse
        # semantic distance. Leave other topics' relevance slots alone.
        slots = {}
        for pos, i in enumerate(order):
            if claims[i] and partitions[i] == 1:
                slots.setdefault(claims[i].topic, []).append(pos)
        for positions in slots.values():
            indices = sorted(
                (order[p] for p in positions), key=lambda i: claims[i].status != "confirmed"
            )
            for p, i in zip(positions, indices, strict=True):
                order[p] = i
        return [items[i] for i in order]


_LIVE_RANKER_LOCK = threading.Lock()
_LIVE_RANKER: ConsequenceRecallRanker | None = None


def recall_update_count() -> int | None:
    """Return the daemon's in-memory update count without refreshing the ledger."""
    ranker = _LIVE_RANKER
    return ranker.status_summary()["total_updates"] if ranker is not None else None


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
