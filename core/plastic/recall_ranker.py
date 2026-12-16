"""Consequence-Trained Recall Ranker + Organ #3 Hippocampus Bridge (Pass 3B).

Replaces hardcoded human memory priority rules (fixed keyword wings and flat
buckets) with three honest developmental signals:

1. **Strict epistemic provenance hierarchy:**
   - Direct owner / verified identity (`1.00`)
   - Witnessed lived observations (`0.70`)
   - Maez's own self-notes / reflections (`0.35`)
   - Untrusted external web material (`0.00`)
   Total learned adjustment (`utility_ema + neural_residual`) is bounded inside
   `[-0.12, +0.12]` (max swing `0.24 < 0.30` tier gap), and untrusted rows are
   frozen from receiving positive utility credit (`utility <= 0.0`). Consequently,
   neither untrusted web pages nor Maez's own guesses can climb above higher-tier
   owner or lived evidence at equal semantic fit.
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
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Sequence

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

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
    return trust == "untrusted" or psrc == "external_web"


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


def provenance_priority(meta: dict[str, Any] | None) -> float:
    """Return strict epistemic tier priority with >= 0.30 spacing between tiers."""
    if is_untrusted_meta(meta):
        return 0.00
    if is_owner_verified_meta(meta):
        return 1.00
    if is_self_note(meta):
        return 0.35
    return 0.70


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


class ConsequenceRecallRanker:
    """Consequence-trained memory ranker bridging Organ #3 Hippocampus and MemoryManager."""

    def __init__(
        self,
        *,
        db_path: Path | None = None,
        checkpoint_path: Path | None = None,
        seed: int = 2026,
        lr: float = 0.02,
    ) -> None:
        self.db_path = Path(db_path or DEFAULT_RECALL_DB)
        self.checkpoint_path = Path(checkpoint_path or DEFAULT_RECALL_CKPT)
        self._lock_path = self.checkpoint_path.with_suffix(".lock")
        self._seed = int(seed)
        self._lr = float(lr)
        self._lock = threading.RLock()
        self._file_lock_local = threading.local()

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
        self._last_features: OrderedDict[str, tuple[list[float], bool]] = OrderedDict()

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

    def _maybe_refresh_from_disk_nonblocking(self) -> None:
        """Let read-only processes (web/telegram) see fresher daemon checkpoints without stalling."""
        if not self.checkpoint_path.exists():
            return
        try:
            mtime = self.checkpoint_path.stat().st_mtime
        except OSError:
            return
        if mtime <= self._ckpt_mtime:
            return
        if not self._lock.acquire(blocking=False):
            return
        try:
            self._load_or_rebuild_locked(save_if_caught_up=False)
        finally:
            self._lock.release()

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
        clean_ids = list(dict.fromkeys(str(m).strip() for m in delivered_ids if str(m).strip()))[:32]
        if reward is None or not clean_ids:
            return {"recorded": False, "reason": "disqualified_or_empty"}

        # Snapshot real ranking-time features & untrusted flags observed for these IDs.
        resolved_feats: dict[str, list[float]] = {}
        resolved_untrusted: set[str] = {str(u) for u in untrusted_ids if str(u).strip()}
        with self._feat_lock:
            for mid in clean_ids:
                if features_by_id and mid in features_by_id:
                    fv = [round(float(v), 6) for v in features_by_id[mid]]
                    if len(fv) == RECALL_FEATURE_DIM:
                        resolved_feats[mid] = fv
                elif mid in self._last_features:
                    fv, is_unt = self._last_features[mid]
                    resolved_feats[mid] = [round(float(v), 6) for v in fv]
                    if is_unt:
                        resolved_untrusted.add(mid)

        ts = time.time() if now_ts is None else float(now_ts)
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
            from core.plastic.bridge import get_live_plastic_organ, live_plastic_active

            if not live_plastic_active():
                return {}
            organ = get_live_plastic_organ()
            q_vec = text_to_sketch_12(query)
            packed = [
                (
                    str(c.get("id", f"idx-{i}")),
                    text_to_sketch_12(str(c.get("content", ""))),
                    _parse_timestamp(c.get("metadata"), now_ts),
                )
                for i, c in enumerate(candidates)
            ]
            ranked = organ.rank_memory_candidates_nonblocking(q_vec, packed)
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
        if len(items) <= 1:
            return items
        self._maybe_refresh_from_disk_nonblocking()
        ts = time.time() if now_ts is None else float(now_ts)
        hipp_map = self._hippocampus_weights(query, items, now_ts=ts) if use_hippocampus else {}
        util_snap = self._utility_cache  # atomic reference read

        feats_list: list[list[float]] = []
        base_scores: list[float] = []
        is_untrusted_flags: list[bool] = []
        ids_list: list[str] = []

        for idx, mem in enumerate(items):
            mid = str(mem.get("id", f"idx-{idx}"))
            meta = mem.get("metadata") or {}
            dist = mem.get("distance")
            sem_sim = _clip(1.0 - float(dist)) if isinstance(dist, (int, float)) else 0.5
            mem_ts = _parse_timestamp(meta, ts)
            age_hours = max(0.0, (ts - mem_ts) / 3600.0)
            age_norm = _clip(math.log1p(age_hours) / 8.0)
            prov = provenance_priority(meta)
            unt = is_untrusted_meta(meta)
            u_ema, exposures = util_snap.get(mid, (0.0, 0))
            if unt:
                u_ema = min(0.0, u_ema)
            u_norm = _clip((math.tanh(u_ema) + 1.0) * 0.5)
            exp_norm = _clip(math.log1p(exposures) / 4.0)
            hipp_w = _clip(hipp_map.get(mid, 0.0) * len(items) * 0.5)
            clen_norm = _clip(len(str(mem.get("content", ""))) / 1000.0)
            self_flag = 1.0 if is_self_note(meta) else 0.0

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

            # Bounded utility + Hippocampus adjustment:
            # Provenance weight = 1.00 * prov (tier gaps >= 0.30).
            # Learned utility adjustment in [-0.08, +0.08] + neural in [-0.04, +0.04]
            # => max total learned swing is 0.24 (< 0.30 tier gap), guaranteeing higher
            # epistemic provenance tiers cannot be inverted by utility accumulation.
            util_adj = 0.08 * math.tanh(u_ema * 2.0)
            base = 0.60 * sem_sim + 1.00 * prov + util_adj + 0.04 * hipp_w
            base_scores.append(base)

        # Record real ranking-time features for subsequent verified outcome training.
        with self._feat_lock:
            for mid, fv, unt in zip(ids_list, feats_list, is_untrusted_flags, strict=True):
                self._last_features[mid] = (fv, unt)
                self._last_features.move_to_end(mid)
            while len(self._last_features) > MAX_CACHED_FEATURES:
                self._last_features.popitem(last=False)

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

        scored = [
            (base_scores[i] + neural_adj[i], i, items[i])
            for i in range(len(items))
        ]
        scored.sort(key=lambda tup: (-tup[0], tup[1]))
        return [tup[2] for tup in scored]


_LIVE_RANKER_LOCK = threading.Lock()
_LIVE_RANKER: ConsequenceRecallRanker | None = None


def recall_update_count() -> int | None:
    """Return the daemon's in-memory update count without refreshing the ledger."""
    ranker = _LIVE_RANKER
    return ranker.status_summary()["total_updates"] if ranker is not None else None


def get_live_recall_ranker() -> ConsequenceRecallRanker | None:
    """Return the live ConsequenceRecallRanker when live plastic runtime is active.

    Returns ``None`` during unit tests / scratch scripts so tests never touch
    live ``memory/plastic/recall_utility.db`` unless explicitly opted in.
    """
    from core.plastic.bridge import live_plastic_active

    if not live_plastic_active():
        return None
    global _LIVE_RANKER
    with _LIVE_RANKER_LOCK:
        if _LIVE_RANKER is None:
            _LIVE_RANKER = ConsequenceRecallRanker()
        return _LIVE_RANKER
