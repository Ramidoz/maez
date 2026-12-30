"""Learned Attention & Initiative Controller + Open-Threads Desk.

Replaces hardcoded sysadmin-dashboard wake gating ("did CPU or disk change?")
with two minimal developmental primitives:

1. **Open-Threads Desk** (`collect_open_threads`, `format_open_threads_block`):
   Aggregates Maez's *own* unresolved threads — pending private dreams, open
   wonderings (respecting the G2 digestion quarantine), sanitized Workshop
   filenames, non-web-tainted pending wakes, and recent action failures.

2. **AttentionController** (CPU-only `12 -> 24 -> 1` contextual bandit):
   Predicts the expected developmental value of waking `V_wake(s)` and compares
   it against the current physical cost of waking. The cost uses live
   temperature, strain and consolidation pressure plus measured wake costs.
   - Verified productive tool/exploration steps earn +0.75..+1.50.
   - Unverified plain prose (`grounded_reflection`) earns zero.
   - `heartbeat_ok` earns -0.25; errors/failed tools earn -0.30.
   - Preempted cycles are disqualified (no penalty when the owner arrives).
   - Never rewards chatter or owner engagement (ADR 0024 compliant).
   - Hard physical/foreground survival guards fail CLOSED when telemetry is
     missing or stale (`telemetry_fresh=False`).
   - Durably logs every woken decision and its observed outcome to SQLite
     (`synchronous=FULL`) with exact bit-reproducible `rebuild_from_ledger()`.
"""

from __future__ import annotations

import fcntl
import json
import logging
import math
import os
import random
import re
import sqlite3
import stat
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from itertools import zip_longest
from pathlib import Path
from typing import Any, Iterator, Sequence

import torch
import torch.nn as nn
import torch.nn.functional as F

logger = logging.getLogger("maez.plastic.attention")

ATTENTION_SCHEMA_VERSION: int = 2
ATTENTION_FEATURE_DIM: int = 12
MIN_ATTENTION_COOLDOWN_S: float = 45.0
MAX_SAFE_GPU_TEMP_C: float = 80.0
MAX_SAFE_STRAIN: float = 0.75
OPEN_THREADS_CHARS: int = 2200

_SAFE_WORKSHOP_RELPATH_RE = re.compile(r"^[A-Za-z0-9_./-]{1,64}$")

try:
    from core import paths as _paths

    DEFAULT_ATTENTION_DIR: Path = _paths.memory_dir() / "plastic"
    DEFAULT_DREAM_DB: Path = _paths.memory_dir() / "dream_proposals.db"
    DEFAULT_WONDERINGS_DB: Path = _paths.wonderings_db()
    DEFAULT_WORKSHOP_DIR: Path = _paths.memory_dir() / "workshop"
    DEFAULT_WAKES_DB: Path = _paths.memory_dir() / "workshop_wakes.db"
except Exception:
    _ROOT = Path(__file__).resolve().parents[2]
    DEFAULT_ATTENTION_DIR = _ROOT / "memory" / "plastic"
    DEFAULT_DREAM_DB = _ROOT / "memory" / "dream_proposals.db"
    DEFAULT_WONDERINGS_DB = _ROOT / "memory" / "wonderings.db"
    DEFAULT_WORKSHOP_DIR = _ROOT / "memory" / "workshop"
    DEFAULT_WAKES_DB = _ROOT / "memory" / "workshop_wakes.db"

DEFAULT_ATTENTION_DB: Path = DEFAULT_ATTENTION_DIR / "attention_controller.db"
DEFAULT_ATTENTION_CKPT: Path = DEFAULT_ATTENTION_DIR / "attention_controller.pt"


def _clip(value: float, lo: float = 0.0, hi: float = 1.0) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return lo
    if not math.isfinite(v):
        return lo
    return max(lo, min(hi, v))


@dataclass(frozen=True)
class OpenThread:
    kind: str  # "dream" | "wondering" | "workshop" | "wake" | "failure"
    ref_id: str
    summary: str
    age_seconds: float = 0.0
    terminal: bool = False
    wondering_id: int | None = None
    origin: str = ""
    history: str = ""


@dataclass(frozen=True)
class OpenThreadsSnapshot:
    threads: tuple[OpenThread, ...] = ()
    dream_threads: int = 0
    wondering_threads: int = 0
    workshop_files: int = 0
    pending_wakes: int = 0
    failure_threads: int = 0
    oldest_thread_age_s: float = 0.0

    @property
    def open_thread_count(self) -> int:
        return len(self.threads)

    @property
    def dream_ids(self) -> tuple[int, ...]:
        ids: list[int] = []
        for t in self.threads:
            if t.kind == "dream" and t.ref_id.startswith("dream#"):
                try:
                    ids.append(int(t.ref_id.split("#", 1)[1]))
                except ValueError:
                    pass
        return tuple(ids)


def _read_pending_dreams(
    dream_db_path: Path,
    *,
    now: float,
) -> list[OpenThread]:
    if not dream_db_path.exists():
        return []
    out: list[OpenThread] = []
    con = None
    try:
        con = sqlite3.connect(f"file:{dream_db_path}?mode=ro", uri=True, timeout=0.5)
        rows = con.execute(
            """
            SELECT id, created_at, insight
            FROM dream_proposals
            WHERE status = 'pending' AND COALESCE(proposal_type, 'append') != 'training_run'
            ORDER BY created_at DESC, id DESC
            """
        )
        for rid, created_at, insight in rows:
            did = int(rid)
            text = " ".join(str(insight or "").split()).strip()
            if not text:
                continue
            age = max(0.0, now - float(created_at or now))
            out.append(
                OpenThread(
                    kind="dream",
                    ref_id=f"dream#{did}",
                    summary=text[:240],
                    age_seconds=age,
                )
            )
    except Exception:
        return []
    finally:
        if con is not None:
            try:
                con.close()
            except Exception:
                pass
    return out


def _read_open_wonderings(wonderings_db_path: Path, *, now: float, curiosity=None,
                           limit: int = 4) -> list[OpenThread]:
    if curiosity is not None:
        from itertools import islice

        return [
            OpenThread(
                kind="wondering", ref_id=f"wondering#{obj.wondering_id}",
                wondering_id=obj.wondering_id, origin=obj.encounter_source,
                summary=" ".join(obj.question.split())[:220],
                age_seconds=max(0.0, now - obj.created_at),
                history=curiosity.history_summary(obj.wondering_id),
            )
            for obj in islice(curiosity.questions(), limit)
        ]
    # Compatibility for pre-drive, opened_at-only local desks. These are
    # never valid web references. Canonical rows require the active producer.
    if not wonderings_db_path.exists():
        return []
    out: list[OpenThread] = []
    con = None
    try:
        con = sqlite3.connect(f"file:{wonderings_db_path}?mode=ro", uri=True, timeout=0.5)
        if "bond_id" in {row[1] for row in con.execute("PRAGMA table_info(wonderings)")}:
            return []
        # Respect the G2 constitutional quarantine on digestion-sourced wonderings.
        rows = con.execute(
            """
            SELECT id, question, opened_at, source
            FROM wonderings
            WHERE status = 'open' AND COALESCE(source, '') != 'digestion'
            ORDER BY COALESCE(last_advanced, opened_at, 0) ASC, id DESC
            LIMIT ?
            """,
            (int(limit),),
        ).fetchall()
        for wid, question, opened_at, source in rows:
            text = " ".join(str(question or "").split()).strip()
            if not text:
                continue
            ref_ts = float(opened_at or now)
            age = max(0.0, now - ref_ts)
            out.append(
                OpenThread(
                    kind="wondering",
                    ref_id=f"wondering#{int(wid)}",
                    summary=text[:220],
                    age_seconds=age,
                    origin=" ".join(str(source or "unknown").split())[:48],
                    history="history unavailable",
                )
            )
    except Exception:
        return []
    finally:
        if con is not None:
            try:
                con.close()
            except Exception:
                pass
    return out


def _read_workshop_files(workshop_dir: Path, *, now: float, limit: int = 5) -> list[OpenThread]:
    if not workshop_dir.exists() or not workshop_dir.is_dir():
        return []
    from core.self_dev.workshop_runtime import WorkshopError, iter_workspace_entries, tainted_names

    entries: list[tuple[float, str]] = []
    try:
        # Keep the prompt preview bounded independently of storage capacity.
        for parts, st in iter_workspace_entries(workshop_dir, limit=OPEN_THREADS_CHARS):
            if st is None or not stat.S_ISREG(st.st_mode):
                continue
            if any(part.startswith(".") or part == "__pycache__" for part in parts):
                continue
            rel = "/".join(parts)
            if _SAFE_WORKSHOP_RELPATH_RE.fullmatch(rel):
                entries.append((float(st.st_mtime), rel))
        # The desk displays complete paths without opening the files. Filter
        # tainted names here just as the default Workshop listing does.
        hidden = tainted_names(workshop_dir)
        if hidden:
            entries = [(mtime, rel) for mtime, rel in entries
                       if rel not in hidden and not any(str(p) in hidden for p in Path(rel).parents if p.parts)]
    except (OSError, WorkshopError):
        return []
    entries.sort(key=lambda item: item[0], reverse=True)
    out: list[OpenThread] = []
    for mtime, rel in entries[: int(limit)]:
        out.append(
            OpenThread(
                kind="workshop",
                ref_id=f"workshop:{rel}",
                summary=f"Workshop file `{rel}` (modified {int(max(0.0, now - mtime) // 60)}m ago)",
                age_seconds=max(0.0, now - mtime),
            )
        )
    return out


def _read_pending_wakes(wakes_db_path: Path, *, now: float, limit: int = 4) -> list[OpenThread]:
    if not wakes_db_path.exists():
        return []
    out: list[OpenThread] = []
    con = None
    try:
        con = sqlite3.connect(f"file:{wakes_db_path}?mode=ro", uri=True, timeout=0.5)
        # Exclude web-tainted wakes from ambient open-threads desk to prevent
        # untrusted web notes from leaking into ordinary introspection prompts.
        rows = con.execute(
            """
            SELECT id, created_at, due_at, note, deliver_to_owner
            FROM wakes
            WHERE status = 'pending' AND COALESCE(web_tainted, 0) = 0
            ORDER BY due_at ASC
            LIMIT ?
            """,
            (int(limit),),
        ).fetchall()
        for wid, created_at, due_at, note, deliver_to_owner in rows:
            rem_s = int(round(float(due_at or now) - now))
            rem_str = f"due in {rem_s}s" if rem_s > 0 else "due now"
            mode = "owner delivery" if deliver_to_owner else "internal wake"
            clean = " ".join(str(note or "").split()).strip()[:160]
            out.append(
                OpenThread(
                    kind="wake",
                    ref_id=str(wid),
                    summary=f"[{mode}, {rem_str}] {clean}",
                    age_seconds=max(0.0, now - float(created_at or now)),
                )
            )
    except Exception:
        return []
    finally:
        if con is not None:
            try:
                con.close()
            except Exception:
                pass
    return out


def collect_open_threads(
    *,
    dream_db_path: Path | None = None,
    wonderings_db_path: Path | None = None,
    curiosity=None,
    workshop_dir: Path | None = None,
    wakes_db_path: Path | None = None,
    recent_failures: Sequence[str] = (),
    surfaced_dreams: dict[int, tuple[int, float]] | None = None,
    now: float | None = None,
) -> OpenThreadsSnapshot:
    """Collect local threads, including process metadata without guest output.

    Legacy callers may supply surfaced_dreams. Only the actual proposal status
    determines eligibility. The shared prompt budget applies when rendering.
    """
    from core.self_dev import living_workshop, workshop_runtime

    now_ts = time.time() if now is None else float(now)
    dreams = _read_pending_dreams(dream_db_path or DEFAULT_DREAM_DB, now=now_ts)
    try:
        wonderings = _read_open_wonderings(
            wonderings_db_path or DEFAULT_WONDERINGS_DB, now=now_ts, curiosity=curiosity,
        )
    except (sqlite3.Error, OSError, ValueError):
        logger.warning("Open curiosity desk unavailable")
        wonderings = []
    root = workshop_dir or DEFAULT_WORKSHOP_DIR
    processes = [
        OpenThread(
            kind="workshop_process", ref_id=row["process_id"],
            summary=f'{row["status"]} ({row["bytes"]} bytes)',
            terminal=row["status"] not in {"starting", "running"},
        )
        for row in living_workshop.SUPERVISOR.snapshot(root, desk=True)
    ]
    workshop = _read_workshop_files(root, now=now_ts)
    if workshop_runtime.shared_taint(root):
        # Guest-selected filenames can themselves contain untrusted instructions.
        workshop = []
    wakes = _read_pending_wakes(wakes_db_path or DEFAULT_WAKES_DB, now=now_ts)

    failures: list[OpenThread] = []
    for idx, raw_fail in enumerate(list(recent_failures)[:3]):
        # Only expose sanitized action names + short bounded error labels (no raw stdout).
        clean = " ".join(str(raw_fail or "").split()).strip()
        if clean:
            failures.append(
                OpenThread(
                    kind="failure",
                    ref_id=f"failure#{idx + 1}",
                    summary=clean[:140],
                    age_seconds=0.0,
                )
            )

    # A long queue of processes or dreams should not consume the entire
    # shared prompt budget before any other source can be represented.
    all_threads = tuple(
        item
        for batch in zip_longest(processes, dreams, wonderings, workshop, wakes, failures)
        for item in batch
        if item is not None
    )
    oldest = max((t.age_seconds for t in all_threads), default=0.0)
    return OpenThreadsSnapshot(
        threads=all_threads,
        dream_threads=len(dreams),
        wondering_threads=len(wonderings),
        workshop_files=len(workshop),
        pending_wakes=len(wakes),
        failure_threads=len(failures),
        oldest_thread_age_s=oldest,
    )


def mark_processes_surfaced(snapshot: OpenThreadsSnapshot, prompt: str, *alternates: str) -> bool:
    """Acknowledge only completed jobs whose exact terminal row survived prompt selection."""
    from core.self_dev.living_workshop import SUPERVISOR

    ids = {
        row.ref_id for row in snapshot.threads
        if row.kind == "workshop_process" and row.terminal
        and all(f"[Workshop process | {row.ref_id}] {row.summary}" in text for text in (prompt, *alternates))
    }
    if ids:
        SUPERVISOR.mark_surfaced(ids)
    return bool(ids)


def _curiosity_line(thread: OpenThread) -> str:
    label = "Open public question" if thread.wondering_id is not None else "Local question"
    return (f"  • [{label} | {thread.ref_id} | {thread.origin or 'unknown'} "
            f"age={int(thread.age_seconds)}s | {thread.history or 'history unavailable'}] {thread.summary}")


def offered_wonderings(snapshot, prompt: str) -> frozenset[int]:
    """A candidate omitted by the prompt budget is not an available reference."""
    return frozenset(
        t.wondering_id for t in getattr(snapshot, "threads", ())
        if getattr(t, "wondering_id", None) is not None and _curiosity_line(t).strip() in prompt
    )


def format_open_threads_block(snapshot: OpenThreadsSnapshot, *, max_chars: int = OPEN_THREADS_CHARS) -> str:
    """Render Maez's own open threads neutrally with honest per-item provenance labels."""
    if not snapshot.threads:
        return ""
    lines = [
        "OPEN THREADS (prior self-notes, open questions, workshop files, and pending wakes — verify before acting):"
    ]
    kind_labels = {
        "dream": "Prior reflection (unverified self-note)",
        "workshop": "Workshop file",
        "workshop_process": "Workshop process",
        "wake": "Pending wake",
        "failure": "Recent action error",
    }
    if any(t.wondering_id is not None for t in snapshot.threads):
        lines.append("Optional: params.wondering_id links a web_search or fetch_url to that number. "
                     "Choose public terms separately. Local thought, deferral and quiet are valid.")
    used = len("\n".join(lines))
    if used > max_chars:
        return ""
    for thread in snapshot.threads:
        label = kind_labels.get(thread.kind, thread.kind)
        line = (_curiosity_line(thread) if thread.kind == "wondering"
                else f"  • [{label} | {thread.ref_id}] {thread.summary}")
        if used + len(line) + 1 > max_chars:
            break
        lines.append(line)
        used += len(line) + 1
    return "\n".join(lines)


@dataclass(frozen=True)
class AttentionState:
    open_thread_count: int = 0
    oldest_thread_age_s: float = 0.0
    dream_threads: int = 0
    wondering_threads: int = 0
    workshop_files: int = 0
    plastic_surprise: float = 0.0
    plastic_curiosity: float = 0.0
    plastic_strain: float = 0.0
    consolidation_pressure: float = 0.0
    seconds_since_last_wake: float = 0.0
    recent_heartbeat_ok_rate: float = 0.0
    recent_productive_rate: float = 0.0
    gpu_temp_c: float = 0.0
    foreground_busy: bool = False
    telemetry_fresh: bool = True
    gpu_temp_limit_c: float = MAX_SAFE_GPU_TEMP_C


def _wake_cost(state: AttentionState, recent_cost: float) -> float | None:
    """Mean squared fraction of each available margin consumed.

    Historical rewards already include resource use. Use recent measured
    cost only to scale the marginal pressure of another wake, so there is
    no fixed second charge for time spent reasoning.
    """
    temp, limit = state.gpu_temp_c, state.gpu_temp_limit_c
    strain, pressure = state.plastic_strain, state.consolidation_pressure
    if not state.telemetry_fresh or not all(
        isinstance(v, (int, float)) and math.isfinite(v) for v in (temp, limit, strain, pressure)
    ):
        return None
    if temp <= 0 or limit <= 0 or strain < 0 or pressure < 0:
        return None
    burdens = (_clip(temp / limit), _clip(strain / MAX_SAFE_STRAIN), _clip(pressure))
    return sum(v * v for v in burdens) / len(burdens) * (1.0 + _clip(recent_cost))


def build_attention_features(state: AttentionState) -> list[float]:
    """Convert AttentionState into a bounded 12-D numeric vector."""
    return [
        _clip(math.log1p(max(0, int(state.open_thread_count))) / 3.0),
        _clip(float(state.oldest_thread_age_s) / 7200.0),
        _clip(float(state.dream_threads) / 4.0),
        _clip(float(state.wondering_threads) / 4.0),
        _clip(float(state.workshop_files) / 6.0),
        _clip(float(state.plastic_surprise) / 3.0),
        _clip(float(state.plastic_curiosity)),
        _clip(state.plastic_strain),
        _clip(state.consolidation_pressure),
        _clip(float(state.seconds_since_last_wake) / 1800.0),
        _clip(float(state.recent_heartbeat_ok_rate)),
        _clip(float(state.recent_productive_rate)),
    ]


@dataclass(frozen=True)
class AttentionDecision:
    episode_id: str
    wake: bool
    reason: str
    wake_value: float
    rest_value: float
    explored: bool
    features: tuple[float, ...] = field(default_factory=tuple)


def compute_attention_reward(
    *,
    outcome_kind: str,
    tool_succeeded: bool = False,
    uncertainty_delta: float = 0.0,
    learning_progress: float | None = None,
    resource_cost: float = 0.0,
) -> float | None:
    """Consequence-only developmental reward. Physical wake cost is evaluated at decision time.

    - A failed tool or error costs -0.30 even if a progress estimate is present.
    - Otherwise, when `learning_progress` is supplied (withheld vs. experienced
      loss delta on subsequent independent external observations), credit is purely
      `clip(learning_progress - resource_cost, -1.0, 1.5)` — NO free guaranteed
      tool-count bonus (closes the 84x `body_probe` farming loophole!).
    - When `outcome_kind == "learning_progress"` and `learning_progress is None`,
      returns `None` (preserves unknown credit when external evidence is insufficient).
    - Legacy fallback when counterfactual `learning_progress` is not supplied:
      verified tool/exploration success can earn credit. Prose alone cannot.
      `heartbeat_ok` (-0.25) and errors (-0.30) carry negative cost.
    - Preempted cycles are disqualified; never reads owner approval (ADR 0024).
    """
    kind = str(outcome_kind or "").strip().lower()
    # Only recognized background outcomes may train or price another wake.
    # Unknown kinds (including foreground feedback) have no credit.
    if kind not in {
        "learning_progress", "productive_tool", "grounded_reflection",
        "heartbeat_ok", "tool_failed", "error",
    }:
        return None
    if kind in {"tool_failed", "error"}:
        return -0.30
    if kind == "learning_progress":
        if learning_progress is None or not math.isfinite(float(learning_progress)):
            return None
        return round(_clip(float(learning_progress) - max(0.0, float(resource_cost)), -1.0, 1.5), 6)
    if learning_progress is not None:
        if not math.isfinite(float(learning_progress)):
            return None
        return round(_clip(float(learning_progress) - max(0.0, float(resource_cost)), -1.0, 1.5), 6)
    if kind == "productive_tool":
        if tool_succeeded:
            return round(min(1.5, 0.75 + 0.75 * _clip(uncertainty_delta, 0.0, 1.0)), 6)
        return -0.25
    if kind == "grounded_reflection":
        return 0.0
    return -0.25  # heartbeat_ok


class _AttentionMLP(nn.Module):
    def __init__(self, in_dim: int = ATTENTION_FEATURE_DIM, hidden: int = 24) -> None:
        super().__init__()
        self.fc1 = nn.Linear(in_dim, hidden)
        self.fc2 = nn.Linear(hidden, 1)
        nn.init.zeros_(self.fc2.weight)
        nn.init.zeros_(self.fc2.bias)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        h = torch.tanh(self.fc1(x))
        return self.fc2(h)


class AttentionController:
    """CPU-only learned wake/attention value controller with durable SQLite ledger."""

    def __init__(
        self,
        *,
        db_path: Path | None = None,
        checkpoint_path: Path | None = None,
        seed: int = 1337,
        lr: float = 0.03,
        min_cooldown_s: float = MIN_ATTENTION_COOLDOWN_S,
    ) -> None:
        self.db_path = Path(db_path or DEFAULT_ATTENTION_DB)
        self.checkpoint_path = Path(checkpoint_path or DEFAULT_ATTENTION_CKPT)
        self._lock_path = self.checkpoint_path.with_suffix(".lock")
        self._seed = int(seed)
        self._lr = float(lr)
        self._min_cooldown_s = float(min_cooldown_s)
        self._recent_resource_cost = 0.0
        self._lock = threading.RLock()
        self._file_lock_local = threading.local()
        self._rng = random.Random(self._seed)

        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.checkpoint_path.parent.mkdir(parents=True, exist_ok=True)

        self.net = self._make_fresh_net()
        self.optimizer = torch.optim.Adam(self.net.parameters(), lr=self._lr)
        self.total_updates: int = 0
        self.last_outcome_seq: int = 0
        self._last_wake_ts: float = 0.0
        self._ckpt_mtime: float = 0.0
        self._recent_outcomes: list[str] = []
        self._cached_summary: dict[str, Any] = {}

        self._init_db()
        self._load_or_rebuild_locked()
        self._refresh_cached_summary_locked()

    def _make_fresh_net(self) -> _AttentionMLP:
        gen = torch.Generator()
        gen.manual_seed(self._seed)
        net = _AttentionMLP(ATTENTION_FEATURE_DIM, 24)
        with torch.no_grad():
            bound = 1.0 / math.sqrt(ATTENTION_FEATURE_DIM)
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
                    CREATE TABLE IF NOT EXISTS attention_decisions (
                        episode_id TEXT PRIMARY KEY,
                        created_at REAL NOT NULL,
                        schema_version INTEGER NOT NULL,
                        features_json TEXT NOT NULL,
                        action TEXT NOT NULL,
                        wake INTEGER NOT NULL,
                        reason TEXT NOT NULL,
                        explored INTEGER NOT NULL,
                        wake_value REAL NOT NULL,
                        rest_value REAL NOT NULL
                    )
                    """
                )
                con.execute(
                    """
                    CREATE TABLE IF NOT EXISTS attention_outcomes (
                        seq INTEGER PRIMARY KEY AUTOINCREMENT,
                        episode_id TEXT NOT NULL UNIQUE,
                        recorded_at REAL NOT NULL,
                        outcome_kind TEXT NOT NULL,
                        tool_succeeded INTEGER NOT NULL,
                        uncertainty_delta REAL NOT NULL,
                        reward REAL,
                        disqualified_reason TEXT NOT NULL DEFAULT ''
                    )
                    """
                )
                # Additive v2 extension. Preserve historical rewards, the
                # 12-feature checkpoint and any old surfaced_dreams table.
                columns = {row[1] for row in con.execute("PRAGMA table_info(attention_outcomes)")}
                if "resource_cost" not in columns:
                    con.execute("ALTER TABLE attention_outcomes ADD COLUMN resource_cost REAL")
                con.execute("COMMIT")
            finally:
                con.close()

    def _load_or_rebuild_locked(self) -> None:
        if self.checkpoint_path.exists():
            try:
                with self._file_lock():
                    data = torch.load(str(self.checkpoint_path), map_location="cpu", weights_only=True)
                    if int(data.get("schema_version", 0)) == ATTENTION_SCHEMA_VERSION:
                        self.net.load_state_dict(data["net"])
                        self.optimizer.load_state_dict(data["opt"])
                        self.total_updates = int(data.get("total_updates", 0))
                        self.last_outcome_seq = int(data.get("last_outcome_seq", 0))
                        self._ckpt_mtime = self.checkpoint_path.stat().st_mtime
                        self._catch_up_from_ledger_locked()
                        return
            except Exception as exc:
                logger.warning("Attention checkpoint unreadable; quarantining and rebuilding: %s", exc)
                try:
                    quarantine = self.checkpoint_path.with_suffix(
                        f".corrupt.{int(time.time())}.pt"
                    )
                    os.replace(self.checkpoint_path, quarantine)
                except OSError:
                    pass
        self._rebuild_from_ledger_locked()

    def _save_checkpoint_locked(self) -> None:
        payload = {
            "schema_version": ATTENTION_SCHEMA_VERSION,
            "net": self.net.state_dict(),
            "opt": self.optimizer.state_dict(),
            "total_updates": self.total_updates,
            "last_outcome_seq": self.last_outcome_seq,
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

    def _apply_step_locked(self, features: Sequence[float], reward: float) -> None:
        x = torch.tensor([list(features)], dtype=torch.float32)
        self.optimizer.zero_grad()
        pred = self.net(x)[0, 0]
        target = torch.tensor(float(reward), dtype=torch.float32)
        loss = F.smooth_l1_loss(pred, target)
        loss.backward()
        torch.nn.utils.clip_grad_norm_(self.net.parameters(), 1.0)
        self.optimizer.step()
        self.total_updates += 1

    def _catch_up_from_ledger_locked(self) -> None:
        con = self._connect()
        try:
            rows = con.execute(
                """
                SELECT o.seq, d.features_json, o.outcome_kind, o.reward
                FROM attention_outcomes o
                JOIN attention_decisions d ON d.episode_id = o.episode_id
                WHERE o.seq > ? AND d.schema_version = ?
                ORDER BY o.seq ASC
                """,
                (int(self.last_outcome_seq), ATTENTION_SCHEMA_VERSION),
            ).fetchall()
            recent_rows = con.execute(
                "SELECT outcome_kind, resource_cost FROM attention_outcomes "
                "WHERE reward IS NOT NULL ORDER BY seq DESC LIMIT 20"
            ).fetchall()
            self._recent_outcomes = [str(r[0]) for r in reversed(recent_rows)]
            measured = [r[1] for r in recent_rows if r[1] is not None]
            self._recent_resource_cost = sum(measured) / len(measured) if measured else 0.0
        finally:
            con.close()
        for seq, feats_json, _kind, reward in rows:
            if reward is not None:
                feats = json.loads(feats_json)
                self._apply_step_locked(feats, float(reward))
            self.last_outcome_seq = max(self.last_outcome_seq, int(seq))
        if rows:
            self._save_checkpoint_locked()

    def _rebuild_from_ledger_locked(self) -> None:
        self.net = self._make_fresh_net()
        self.optimizer = torch.optim.Adam(self.net.parameters(), lr=self._lr)
        self.total_updates = 0
        self.last_outcome_seq = 0
        self._recent_outcomes = []
        self._catch_up_from_ledger_locked()

    def rebuild_from_ledger(self) -> dict[str, Any]:
        """Reset and deterministically replay all qualified woken outcomes from SQLite."""
        with self._lock:
            self._rebuild_from_ledger_locked()
            self._refresh_cached_summary_locked()
            return dict(self._cached_summary)

    def _refresh_cached_summary_locked(self) -> None:
        recent = list(self._recent_outcomes[-20:])
        n_rec = len(recent)
        hb_rate = (sum(1 for k in recent if k == "heartbeat_ok") / n_rec) if n_rec else 0.0
        prod_rate = (
            sum(1 for k in recent if k == "productive_tool") / n_rec
            if n_rec
            else 0.0
        )
        self._cached_summary = {
            "schema_version": ATTENTION_SCHEMA_VERSION,
            "total_updates": self.total_updates,
            "last_outcome_seq": self.last_outcome_seq,
            "recent_resource_cost": self._recent_resource_cost,
            "recent_heartbeat_ok_rate": round(hb_rate, 4),
            "recent_productive_rate": round(prod_rate, 4),
            "recent_count": n_rec,
        }

    def status_summary(self) -> dict[str, Any]:
        """Lock-free cached summary for hot-path callers."""
        return dict(self._cached_summary)

    def predict_values(self, state: AttentionState) -> dict[str, float]:
        feats = build_attention_features(state)
        with self._lock:
            cost = _wake_cost(state, self._recent_resource_cost)
            with torch.no_grad():
                wake_val = float(self.net(torch.tensor([feats], dtype=torch.float32))[0, 0].item())
                return {
                    "rest_value": 1.0 if cost is None else cost,
                    "wake_value": wake_val,
                }

    def decide(
        self,
        state: AttentionState,
        *,
        now_ts: float | None = None,
        explore: bool = True,
        force_action: str | None = None,
    ) -> AttentionDecision:
        """Choose whether Maez's learned attention controller opens the wake gate.

        Only woken decisions are persisted to `attention_decisions` (rest turns
        consume no reasoning budget and do not accumulate ledger rows).
        """
        ts = time.time() if now_ts is None else float(now_ts)
        feats = build_attention_features(state)
        ep_id = f"att-{uuid.uuid4().hex[:12]}"
        with self._lock:
            cost = _wake_cost(state, self._recent_resource_cost)
            rest_val = 1.0 if cost is None else cost
            with torch.no_grad():
                wake_val = float(self.net(torch.tensor([feats], dtype=torch.float32))[0, 0].item())

            # Hard physical & foreground boundaries fail closed when telemetry is missing/stale.
            if force_action is None:
                if state.foreground_busy:
                    return AttentionDecision(ep_id, False, "foreground_busy", wake_val, rest_val, False, tuple(feats))
                if cost is None:
                    return AttentionDecision(ep_id, False, "telemetry_unavailable", wake_val, rest_val, False, tuple(feats))
                if state.gpu_temp_c >= min(MAX_SAFE_GPU_TEMP_C, state.gpu_temp_limit_c):
                    return AttentionDecision(ep_id, False, "thermal_guard", wake_val, rest_val, False, tuple(feats))
                if float(state.plastic_strain) >= MAX_SAFE_STRAIN:
                    return AttentionDecision(ep_id, False, "strain_guard", wake_val, rest_val, False, tuple(feats))
                if self._last_wake_ts > 0.0 and (ts - self._last_wake_ts) < self._min_cooldown_s:
                    return AttentionDecision(ep_id, False, "cooldown", wake_val, rest_val, False, tuple(feats))

            explored = False
            if force_action in {"wake", "rest"}:
                wake = force_action == "wake"
                reason = f"forced_{force_action}"
            else:
                # A parked thread is a value feature, not fresh sensory evidence
                # for an additional exploration bonus on every tick.
                curious = float(state.plastic_curiosity) >= 0.35 or float(state.plastic_surprise) >= 0.75
                eps = 0.15 if curious else 0.02
                if explore and self._rng.random() < eps:
                    explored = True
                    wake = curious or self._rng.random() < 0.25
                    reason = "explore_wake" if wake else "explore_rest"
                else:
                    wake = wake_val > rest_val
                    reason = "learned_wake" if wake else "learned_rest"

            if wake:
                self._last_wake_ts = ts
                con = self._connect()
                try:
                    con.execute("BEGIN IMMEDIATE")
                    con.execute(
                        """
                        INSERT INTO attention_decisions (
                            episode_id, created_at, schema_version, features_json,
                            action, wake, reason, explored, wake_value, rest_value
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            ep_id,
                            ts,
                            ATTENTION_SCHEMA_VERSION,
                            json.dumps(feats),
                            "wake",
                            1,
                            reason,
                            1 if explored else 0,
                            wake_val,
                            rest_val,
                        ),
                    )
                    con.execute("COMMIT")
                finally:
                    con.close()

            return AttentionDecision(
                episode_id=ep_id,
                wake=wake,
                reason=reason,
                wake_value=wake_val,
                rest_value=rest_val,
                explored=explored,
                features=tuple(feats),
            )

    def record_outcome(
        self,
        *,
        episode_id: str,
        outcome_kind: str,
        tool_succeeded: bool = False,
        uncertainty_delta: float = 0.0,
        learning_progress: float | None = None,
        resource_cost: float | None = None,
        now_ts: float | None = None,
    ) -> dict[str, Any]:
        """Durably record an observed wake consequence and apply one serialized gradient step."""
        ts = time.time() if now_ts is None else float(now_ts)
        reward = compute_attention_reward(
            outcome_kind=outcome_kind,
            tool_succeeded=tool_succeeded,
            uncertainty_delta=uncertainty_delta,
            learning_progress=learning_progress,
            resource_cost=0.0 if resource_cost is None else resource_cost,
        )
        disqualified = "" if reward is not None else str(outcome_kind or "disqualified")
        measured = None
        if reward is not None and resource_cost is not None and math.isfinite(resource_cost):
            measured = max(0.0, float(resource_cost))

        with self._lock:
            with self._file_lock():
                if self.checkpoint_path.exists():
                    try:
                        mtime = self.checkpoint_path.stat().st_mtime
                        if mtime > self._ckpt_mtime:
                            data = torch.load(str(self.checkpoint_path), map_location="cpu", weights_only=True)
                            if int(data.get("schema_version", 0)) == ATTENTION_SCHEMA_VERSION:
                                self.net.load_state_dict(data["net"])
                                self.optimizer.load_state_dict(data["opt"])
                                self.total_updates = int(data.get("total_updates", 0))
                                self.last_outcome_seq = int(data.get("last_outcome_seq", 0))
                                self._ckpt_mtime = mtime
                    except Exception:
                        pass

                con = self._connect()
                try:
                    con.execute("BEGIN IMMEDIATE")
                    dec_row = con.execute(
                        "SELECT features_json, wake FROM attention_decisions WHERE episode_id = ?",
                        (str(episode_id),),
                    ).fetchone()
                    if dec_row is None:
                        con.execute("ROLLBACK")
                        return {"recorded": False, "reason": "unknown_episode"}
                    cur = con.execute(
                        """
                        INSERT OR IGNORE INTO attention_outcomes (
                            episode_id, recorded_at, outcome_kind, tool_succeeded,
                            uncertainty_delta, reward, disqualified_reason, resource_cost
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            str(episode_id),
                            ts,
                            str(outcome_kind),
                            1 if tool_succeeded else 0,
                            float(uncertainty_delta),
                            reward,
                            disqualified,
                            measured,
                        ),
                    )
                    if cur.rowcount == 0:
                        con.execute("COMMIT")
                        return {"recorded": False, "reason": "duplicate_outcome"}
                    seq = int(cur.lastrowid)
                    con.execute("COMMIT")
                finally:
                    con.close()

                # Catch up any earlier unapplied seqs in exact ledger order so multi-process
                # updates stay deterministic and never skip a sequence number.
                self._catch_up_from_ledger_locked()
                self._refresh_cached_summary_locked()
                return {
                    "recorded": True,
                    "seq": seq,
                    "reward": reward,
                    "total_updates": self.total_updates,
                }


_LIVE_CONTROLLER_LOCK = threading.Lock()
_LIVE_CONTROLLER: AttentionController | None = None


def attention_update_count() -> int | None:
    """Observe only an existing controller. A cold ledger stays cold."""
    controller = _LIVE_CONTROLLER
    return controller.status_summary()["total_updates"] if controller is not None else None


def get_live_attention_controller() -> AttentionController:
    global _LIVE_CONTROLLER
    with _LIVE_CONTROLLER_LOCK:
        if _LIVE_CONTROLLER is None:
            _LIVE_CONTROLLER = AttentionController()
        return _LIVE_CONTROLLER
