"""Continuous-Time Predictive Sensory Organism (Slice 1 — Digital Organism Core).

Implements a zero-stopwatch, physical-skull continuous sensory layer designed
with Fable 5.2, Astra 6.3, and audited by Opus 5.5 (ADR 0029 & Decision 12):

1. **SensoryRing (pure physical byte-bounded RAM skull):**
   - ZERO wall-clock deletion timer.
   - Oldest raw ticks fall off strictly when physical byte capacity fills.
   - Coalesces all evicted unattended ticks into a single running gap accumulator
     (flushed ONLY on `drain_gap_markers()`, never per-tick!).
   - `mark_attended_events(mono_timestamps)` marks ONLY the exact events actually
     rendered to Qwen (never falsely marking the whole ring attended).
   - `events_after(mono_ts)` scans from the tail in O(k), never copying the ring.

2. **SensoryWorldModel (CPU-resident Continuous-Time GRU + Point Process):**
   - Collision-free dynamic channel registry (`0..62`, slot `63` overflow) —
     no hash collisions across OS channels.
   - Private `torch.Generator` for deterministic init (never touches global seed).
   - Between events: `lambda_t = softplus(W h_t + b)`,
     `h(t + dt) = h_inf + (h_t - h_inf) * exp(-lambda_t * dt)`.
   - Point-process conditional intensity `r_c(h_t)` integrated strictly over
     observable channels only — absence is naturally informative without fake
     silence tokens; disconnected sensors produce 0.0 NLL.
   - Trained `hipp_proj` (`hidden_dim -> 12`): jointly trained via prospective
     next-event latent reconstruction loss so `project_to_hippocampus_query()`
     produces learned predictive representations, never an untrained random matrix.

3. **Symmetric Prospective Counterfactual Learning-Progress Credit:**
   - At wake start, spawns a live shadow twin `(shadow_net, shadow_opt, shadow_h)`
     with exact identical parameters & state.
   - The twin trains on external events and shared Workshop and dialogue activity.
     A dialogue-blind predictor supplies *all* control and credit after first contact.
     Only independent external events can contribute credit.
   - Strictly AFTER the wake finishes, every subsequent `EXTERNAL` event is
     scored PROSPECTIVELY (pre-update loss on BOTH withheld twin and experienced
     model), BEFORE either trains on that event. Each history decays over its
     true `dt`, but both scores price the same observable interval.
   - With identical experience (no wake), `L_withheld - L_experienced == 0.0`
     identically (zero in-sample leak, zero lopsided survival term!).
"""

from __future__ import annotations

import collections
import copy
import fcntl
import logging
import math
import os
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, replace
from enum import Enum
from pathlib import Path
from typing import Any, Iterator, Sequence

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

logger = logging.getLogger("maez.plastic.sensory_world")

SENSORY_WORLD_SCHEMA_VERSION: int = 2
DEFAULT_HIDDEN_DIM: int = 128
MAX_CHANNELS: int = 64
OVERFLOW_CHANNEL_IDX: int = MAX_CHANNELS - 1
CHANNEL_EMBED_DIM: int = 8
FEATURE_DIM: int = 4
HIPP_QUERY_DIM: int = 12
BPTT_WINDOW: int = 8
DEFAULT_RING_MAX_BYTES: int = 8 * 1024 * 1024  # 8 MiB physical RAM skull
EMPIRICAL_HISTORY_MAX: int = 256

try:
    from core import paths as _paths

    DEFAULT_SENSORY_DIR: Path = _paths.memory_dir() / "plastic"
except Exception:
    DEFAULT_SENSORY_DIR = Path(__file__).resolve().parents[2] / "memory" / "plastic"


class CausalOrigin(str, Enum):
    EXTERNAL = "external"
    SELF_GENERATED = "self_generated"
    UNKNOWN = "unknown"


def _clip(val: float, lo: float = 0.0, hi: float = 1.0) -> float:
    try:
        v = float(val)
    except (TypeError, ValueError):
        return lo
    if not math.isfinite(v):
        return lo
    return max(lo, min(hi, v))


def _pad_tuple(values: Sequence[float], dim: int = FEATURE_DIM, default: float = 0.0) -> tuple[float, ...]:
    out: list[float] = []
    for i in range(dim):
        if i < len(values):
            v = float(values[i])
            out.append(v if math.isfinite(v) else default)
        else:
            out.append(default)
    return tuple(out)


@dataclass(frozen=True)
class SensoryEvent:
    """Content-free structured event on Maez's continuous event medium (ADR 0029 Rule 2)."""

    mono_ts: float
    channel: str
    features: tuple[float, ...]
    validity_mask: tuple[float, ...] = (1.0, 1.0, 1.0, 1.0)
    causal_origin: CausalOrigin = CausalOrigin.UNKNOWN
    summary_tag: str = ""

    def normalized_features(self) -> tuple[float, ...]:
        return _pad_tuple(self.features, FEATURE_DIM, 0.0)

    def normalized_mask(self) -> tuple[float, ...]:
        return tuple(_clip(v, 0.0, 1.0) for v in _pad_tuple(self.validity_mask, FEATURE_DIM, 0.0))

    def estimated_bytes(self) -> int:
        return (
            128
            + len(self.channel.encode("utf-8", errors="ignore"))
            + len(self.summary_tag.encode("utf-8", errors="ignore"))
            + 8 * (len(self.features) + len(self.validity_mask))
        )


@dataclass(frozen=True)
class UnattendedGapMarker:
    """Single coalesced marker emitted ONLY when drained after unattended ticks drop off RAM skull."""

    dropped_count: int
    span_start_mono: float
    span_end_mono: float
    channels: tuple[str, ...] = ()


class SensoryRing:
    """Pure physical byte-bounded RAM ring (ZERO wall-clock deletion timer)."""

    def __init__(self, *, max_bytes: int = DEFAULT_RING_MAX_BYTES) -> None:
        self.max_bytes = max(512, int(max_bytes))
        self._lock = threading.Lock()
        self._items: collections.deque[tuple[SensoryEvent, int, bool]] = collections.deque()
        self.current_bytes: int = 0
        self.total_pushed: int = 0
        self.dropped_unattended_count: int = 0
        self.dropped_total_count: int = 0
        # Coalesced running accumulator — flushed ONLY when caller drains!
        self._pending_gap_dropped: int = 0
        self._pending_gap_start: float | None = None
        self._pending_gap_end: float = 0.0
        self._pending_gap_channels: set[str] = set()

    def push(self, event: SensoryEvent, *, attended: bool = False) -> int:
        """Push one event; evict oldest ticks ONLY when physical byte budget fills."""
        sz = event.estimated_bytes()
        evicted_now = 0
        with self._lock:
            self._items.append((event, sz, bool(attended)))
            self.current_bytes += sz
            self.total_pushed += 1
            while self._items and self.current_bytes > self.max_bytes and len(self._items) > 1:
                old_ev, old_sz, was_attended = self._items.popleft()
                self.current_bytes = max(0, self.current_bytes - old_sz)
                self.dropped_total_count += 1
                evicted_now += 1
                if not was_attended:
                    self.dropped_unattended_count += 1
                    self._pending_gap_dropped += 1
                    if self._pending_gap_start is None:
                        self._pending_gap_start = old_ev.mono_ts
                    self._pending_gap_end = max(self._pending_gap_end, old_ev.mono_ts)
                    if len(self._pending_gap_channels) < 16:
                        self._pending_gap_channels.add(old_ev.channel)
        return evicted_now

    def mark_attended_events(self, mono_timestamps: set[float]) -> int:
        """Mark ONLY the exact buffered events that were rendered/attended."""
        if not mono_timestamps:
            return 0
        marked = 0
        with self._lock:
            for idx in range(len(self._items) - 1, -1, -1):
                ev, sz, att = self._items[idx]
                if ev.mono_ts in mono_timestamps and not att:
                    self._items[idx] = (ev, sz, True)
                    marked += 1
                    if marked >= len(mono_timestamps):
                        break
        return marked

    def recent_events(self, *, limit: int | None = None, now_mono: float | None = None) -> list[SensoryEvent]:
        """Return buffered events strictly from RAM capacity (never clock-expired)."""
        _ = now_mono
        with self._lock:
            if limit is not None and limit > 0:
                n = min(int(limit), len(self._items))
                start = len(self._items) - n
                return [self._items[i][0] for i in range(start, len(self._items))]
            return [ev for ev, _sz, _att in self._items]

    def events_after(self, mono_ts: float, *, limit: int = 256) -> list[SensoryEvent]:
        """Scan from tail in O(k) to return events strictly newer than `mono_ts`."""
        out: list[SensoryEvent] = []
        with self._lock:
            for idx in range(len(self._items) - 1, -1, -1):
                ev = self._items[idx][0]
                if ev.mono_ts <= mono_ts:
                    break
                out.append(ev)
                if len(out) >= int(limit):
                    break
        out.reverse()
        return out

    def drain_gap_markers(self) -> list[UnattendedGapMarker]:
        """Return at most ONE coalesced gap marker summarizing all drops since last drain."""
        with self._lock:
            if self._pending_gap_dropped <= 0 or self._pending_gap_start is None:
                return []
            marker = UnattendedGapMarker(
                dropped_count=self._pending_gap_dropped,
                span_start_mono=self._pending_gap_start,
                span_end_mono=self._pending_gap_end,
                channels=tuple(sorted(self._pending_gap_channels)),
            )
            self._pending_gap_dropped = 0
            self._pending_gap_start = None
            self._pending_gap_end = 0.0
            self._pending_gap_channels.clear()
            return [marker]

    def stats(self) -> dict[str, Any]:
        with self._lock:
            return {
                "buffered_events": len(self._items),
                "current_bytes": self.current_bytes,
                "max_bytes": self.max_bytes,
                "total_pushed": self.total_pushed,
                "dropped_total": self.dropped_total_count,
                "dropped_unattended": self.dropped_unattended_count,
            }


@dataclass(frozen=True)
class IngestReceipt:
    channel: str
    dt_seconds: float
    total_loss: float
    arrival_nll: float
    survival_nll: float
    feature_mse: float
    surprise_percentile: float
    control_surprise: float | None = None


@dataclass(frozen=True)
class ElapsedEvaluation:
    dt_seconds: float
    absence_nll: float
    surprise_percentile: float
    most_overdue_channel: str | None


@dataclass(frozen=True)
class CounterfactualCredit:
    episode_id: str
    reward: float | None
    learning_progress: float | None
    loss_withheld: float | None
    loss_experienced: float | None
    resource_cost: float
    external_event_count: int
    settled: bool
    reason: str


class _ActiveCounterfactualShadow:
    """Live symmetric twin, scored prospectively on independent events only."""

    def __init__(
        self,
        *,
        episode_id: str,
        shadow_net: _CTGRUNet,
        shadow_opt: torch.optim.Optimizer,
        shadow_h: torch.Tensor,
        shadow_anchor_h: torch.Tensor,
        shadow_seq: collections.deque,
        shadow_last_mono: float | None,
        created_mono: float,
    ) -> None:
        self.episode_id = episode_id
        self.net = shadow_net
        self.optimizer = shadow_opt
        self.hidden_state = shadow_h
        self.seq_anchor_h = shadow_anchor_h
        self.seq_window = shadow_seq
        self.last_mono_ts = shadow_last_mono
        self.created_mono = created_mono
        self.wake_finished: bool = False
        self.wake_finished_mono: float = 0.0
        self.resource_cost: float = 0.0
        self.deadline_mono: float = 0.0
        self.losses_withheld: list[float] = []
        self.losses_experienced: list[float] = []


class _CTGRUNet(nn.Module):
    """Continuous-time GRU with learned decay rates, equilibrium, point-process intensity,
    feature prediction, and jointly-trained Organ #3 Hippocampus query projection."""

    def __init__(
        self,
        *,
        hidden_dim: int = DEFAULT_HIDDEN_DIM,
        num_channels: int = MAX_CHANNELS,
        embed_dim: int = CHANNEL_EMBED_DIM,
        feature_dim: int = FEATURE_DIM,
        hipp_dim: int = HIPP_QUERY_DIM,
        seed: int = 2026,
    ) -> None:
        super().__init__()
        self.hidden_dim = int(hidden_dim)
        self.num_channels = int(num_channels)
        self.embed_dim = int(embed_dim)
        self.feature_dim = int(feature_dim)
        self.hipp_dim = int(hipp_dim)

        # Deterministic initialization inside fork_rng so global torch RNG is NEVER altered!
        with torch.random.fork_rng(devices=[]):
            torch.manual_seed(int(seed))
            self.channel_embed = nn.Embedding(self.num_channels, self.embed_dim)
            self.h_inf = nn.Parameter(torch.zeros(self.hidden_dim))
            self.decay_proj = nn.Linear(self.hidden_dim, self.hidden_dim)
            self.gru_cell = nn.GRUCell(self.embed_dim + 2 * self.feature_dim, self.hidden_dim)
            self.rate_head = nn.Linear(self.hidden_dim, self.num_channels)
            self.feat_head = nn.Linear(self.hidden_dim + self.embed_dim, self.feature_dim)
            self.hipp_proj = nn.Linear(self.hidden_dim, self.hipp_dim)

            with torch.no_grad():
                self.channel_embed.weight.normal_(0.0, 0.25)
                self.decay_proj.weight.normal_(0.0, 0.05)
                target_lambdas = torch.logspace(-3.5, 0.0, steps=self.hidden_dim)
                init_bias = torch.log(torch.expm1(target_lambdas).clamp(min=1e-5))
                self.decay_proj.bias.copy_(init_bias)
                self.rate_head.weight.normal_(0.0, 0.03)
                self.rate_head.bias.fill_(-2.5)
                self.feat_head.weight.normal_(0.0, 0.05)
                self.feat_head.bias.zero_()

    def decay_rates(self, h: torch.Tensor) -> torch.Tensor:
        return F.softplus(self.decay_proj(h)).clamp(min=1e-4, max=20.0)

    def decay_state(self, h: torch.Tensor, dt: float) -> tuple[torch.Tensor, torch.Tensor]:
        dt_safe = max(0.0, min(86_400.0, float(dt)))
        lam = self.decay_rates(h)
        factor = torch.exp(-lam * dt_safe)
        h_next = self.h_inf + (h - self.h_inf) * factor
        return h_next, lam

    def rates(self, h: torch.Tensor) -> torch.Tensor:
        return F.softplus(self.rate_head(h)).clamp(min=1e-5, max=10.0)

    def predict_features(self, h: torch.Tensor, chan_idx: int) -> torch.Tensor:
        emb = self.channel_embed(torch.tensor(int(chan_idx), dtype=torch.long))
        return self.feat_head(torch.cat([h, emb], dim=-1))

    def step_arrival(
        self,
        h_decayed: torch.Tensor,
        chan_idx: int,
        features: torch.Tensor,
        mask: torch.Tensor,
    ) -> torch.Tensor:
        emb = self.channel_embed(torch.tensor(int(chan_idx), dtype=torch.long))
        inp = torch.cat([emb, features * mask, mask], dim=-1).unsqueeze(0)
        return self.gru_cell(inp, h_decayed.unsqueeze(0)).squeeze(0)

    def hippocampus_query(self, h: torch.Tensor) -> torch.Tensor:
        return torch.tanh(self.hipp_proj(h))


def _event_target_12d(chan_idx: int, feats: tuple[float, ...], mask: tuple[float, ...], dt: float) -> torch.Tensor:
    """Compact 12-D prospective event target so `hipp_proj` receives real predictive gradients."""
    target = [0.0] * HIPP_QUERY_DIM
    # First 4 dims: masked physical features
    for i in range(FEATURE_DIM):
        target[i] = float(feats[i]) * float(mask[i])
    # Next 4 dims: validity mask
    for i in range(FEATURE_DIM):
        target[4 + i] = float(mask[i])
    # Last 4 dims: log-dt + deterministic sinusoidal channel basis
    target[8] = min(1.0, math.log1p(max(0.0, dt)) / 8.0)
    target[9] = math.sin(float(chan_idx + 1) * 0.7)
    target[10] = math.cos(float(chan_idx + 1) * 0.7)
    target[11] = math.sin(float(chan_idx + 1) * 1.9)
    return torch.tensor(target, dtype=torch.float32)


def _empirical_percentile(history: Sequence[float], value: float) -> float:
    if not history:
        return 0.0
    n = len(history)
    less_or_eq = sum(1 for v in history if v <= value)
    return float(less_or_eq) / float(n)


class SensoryWorldModel:
    """Always-on CPU predictive organism learning continuous temporal & feature structure."""

    def __init__(
        self,
        *,
        state_dir: Path | None = None,
        hidden_dim: int = DEFAULT_HIDDEN_DIM,
        ring_max_bytes: int = DEFAULT_RING_MAX_BYTES,
        seed: int = 2026,
        lr: float = 0.015,
        _control_only: bool = False,
    ) -> None:
        self.state_dir = Path(state_dir or DEFAULT_SENSORY_DIR)
        if not _control_only:
            self.state_dir.mkdir(parents=True, exist_ok=True)
        self.checkpoint_path = self.state_dir / "sensory_world.pt"
        self._lock_path = self.checkpoint_path.with_suffix(".lock")
        self.hidden_dim = int(hidden_dim)
        self._seed = int(seed)
        self._lr = float(lr)
        self._lock = threading.RLock()
        self._file_lock_local = threading.local()

        self.net = _CTGRUNet(hidden_dim=self.hidden_dim, seed=self._seed)
        self.optimizer = torch.optim.Adam(self.net.parameters(), lr=self._lr)
        self.hidden_state: torch.Tensor = torch.zeros(self.hidden_dim, dtype=torch.float32)
        self.last_mono_ts: float | None = None
        self.total_steps: int = 0
        self.ring = SensoryRing(max_bytes=ring_max_bytes)

        # Collision-free dynamic channel registry (persisted across restarts)
        self._channel_to_idx: dict[str, int] = {}
        self._idx_to_channel: dict[int, str] = {}

        # Short BPTT sequence buffer: (dt, chan_idx, feats, mask, obs_indices)
        self._seq_window: collections.deque[
            tuple[float, int, tuple[float, ...], tuple[float, ...], frozenset[int]]
        ] = collections.deque(maxlen=BPTT_WINDOW)
        self._seq_anchor_h: torch.Tensor = torch.zeros(self.hidden_dim, dtype=torch.float32)

        # Empirical error histories per channel index + survival NLL history
        self._channel_err_hist: dict[int, collections.deque[float]] = {}
        self._survival_hist: collections.deque[float] = collections.deque(maxlen=EMPIRICAL_HISTORY_MAX)
        self._observable_indices: set[int] = set()

        # Active symmetric counterfactual shadow (None when no wake is being evaluated)
        self._shadow: _ActiveCounterfactualShadow | None = None

        # Lock-free cached snapshot for hot-path callers
        self._cached_snapshot: dict[str, Any] = {}
        self._control_only = _control_only
        self._control: SensoryWorldModel | None = None
        if not _control_only:
            self._load_if_exists_locked()
        self._refresh_snapshot_locked(last_receipt=None)

    @property
    def control_world(self) -> SensoryWorldModel:
        """The predictor for wake, credit and regulation. Identical until first contact."""
        return self._control or self

    def control_snapshot(self) -> dict[str, Any]:
        # Sample first, then check the fork. Even a concurrent first arrival
        # cannot substitute a mixed snapshot after we read the control pointer.
        before = self.snapshot()
        control = self._control
        return control.snapshot() if control is not None else before

    def _fork_control_locked(self) -> SensoryWorldModel:
        # score=False alone still changes the *next* physical score through dt,
        # gradients, channel numbering and BPTT. Fork before registering dialogue,
        # including any in-flight experiment, then evolve on physical inputs only.
        control = SensoryWorldModel(
            state_dir=self.state_dir, hidden_dim=self.hidden_dim, seed=self._seed,
            lr=self._lr, _control_only=True,
        )
        control._restore_predictor(copy.deepcopy(self._predictor_state()))
        control.last_mono_ts = self.last_mono_ts
        control._seq_anchor_h = self._seq_anchor_h.clone()
        control._seq_window = self._seq_window.copy()
        control._channel_err_hist = copy.deepcopy(self._channel_err_hist)
        control._observable_indices = self._observable_indices.copy()
        control._shadow = copy.deepcopy(self._shadow)
        control._cached_snapshot = self.snapshot()
        return control

    def channel_index(self, channel: str) -> int:
        """Collision-free dynamic channel ID assignment (persisted in checkpoint)."""
        key = str(channel or "unknown").strip().lower()
        with self._lock:
            existing = self._channel_to_idx.get(key)
            if existing is not None:
                return existing
            if key == "dialogue" and self._control is None and not self._control_only:
                self._control = self._fork_control_locked()
            if len(self._channel_to_idx) < OVERFLOW_CHANNEL_IDX:
                idx = len(self._channel_to_idx)
            else:
                idx = OVERFLOW_CHANNEL_IDX
            self._channel_to_idx[key] = idx
            self._idx_to_channel[idx] = key
            return idx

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

    def _load_if_exists_locked(self) -> None:
        if not self.checkpoint_path.exists():
            return
        try:
            with self._file_lock():
                data = torch.load(str(self.checkpoint_path), map_location="cpu", weights_only=True)
                if (
                    int(data.get("schema_version", 0)) == SENSORY_WORLD_SCHEMA_VERSION
                    and int(data.get("hidden_dim", 0)) == self.hidden_dim
                ):
                    # Existing v2 files have only one predictor and no dialogue.
                    if "control" in data or "dialogue" in (data.get("channel_registry") or {}):
                        # A rollback to a v2 writer can strip the extra key.
                        # Preserve lived weights but never seed control from them.
                        self._control = SensoryWorldModel(
                            state_dir=self.state_dir, hidden_dim=self.hidden_dim, seed=self._seed,
                            lr=self._lr, _control_only=True,
                        )
                        control = data.get("control")
                        if control and "dialogue" not in (control.get("channel_registry") or {}):
                            self._control._restore_predictor(control)
                        else:
                            logger.warning("Missing isolated predictor, starting physical control cold")
                        self._control._refresh_snapshot_locked(last_receipt=None)
                    self._restore_predictor(data)
                    return
        except Exception as exc:
            logger.warning("SensoryWorld checkpoint unreadable; quarantining: %s", exc)
            try:
                q = self.checkpoint_path.with_suffix(f".corrupt.{int(time.time())}.pt")
                os.replace(self.checkpoint_path, q)
            except OSError:
                pass

    def _restore_predictor(self, data: dict) -> None:
        self.net.load_state_dict(data["net"])
        self.optimizer.load_state_dict(data["opt"])
        self.hidden_state = data["hidden_state"].detach().clone().float()
        self._seq_anchor_h = self.hidden_state.detach().clone()
        self.total_steps = int(data.get("total_steps", 0))
        self._channel_to_idx = {str(k): int(v) for k, v in (data.get("channel_registry") or {}).items()}
        self._idx_to_channel = {v: k for k, v in self._channel_to_idx.items()}
        self._survival_hist = collections.deque(
            (float(v) for v in data.get("survival_hist") or ()), maxlen=EMPIRICAL_HISTORY_MAX,
        )

    def _predictor_state(self) -> dict:
        return dict(
            net=self.net.state_dict(), opt=self.optimizer.state_dict(),
            hidden_state=self.hidden_state.detach().cpu(), total_steps=self.total_steps,
            channel_registry=dict(self._channel_to_idx), survival_hist=list(self._survival_hist),
        )

    def save(self) -> None:
        if self._control_only:
            raise RuntimeError("The control predictor is persisted only with its parent")
        with self._lock:
            payload = {
                "schema_version": SENSORY_WORLD_SCHEMA_VERSION,
                "hidden_dim": self.hidden_dim,
                **self._predictor_state(),
            }
            if self._control is not None:
                payload["control"] = self._control._predictor_state()
            tmp = self.checkpoint_path.with_suffix(f".tmp.{os.getpid()}.{threading.get_ident()}")
            try:
                with self._file_lock():
                    torch.save(payload, str(tmp))
                    os.replace(tmp, self.checkpoint_path)
            finally:
                if tmp.exists():
                    try:
                        tmp.unlink()
                    except OSError:
                        pass

    def _compute_step_loss(
        self,
        net: _CTGRUNet,
        h_prev: torch.Tensor,
        *,
        dt: float,
        chan_idx: int,
        feats: tuple[float, ...],
        mask: tuple[float, ...],
        obs_indices: frozenset[int],
        target_dt: float | None = None,
    ) -> tuple[torch.Tensor, torch.Tensor, float, float, float]:
        # Withholding a wake changes the time since the twin's last input.
        # Decay over that full gap, but don't charge it extra silence or
        # give it a different next-event target in the paired comparison.
        if target_dt is None:
            target_dt = dt
        h_dec, lam = net.decay_state(h_prev, dt)
        h_start = net.decay_state(h_prev, dt - target_dt)[0] if dt > target_dt else h_prev
        r_prev = net.rates(h_start)
        r_dec = net.rates(h_dec)

        if obs_indices:
            idx_t = torch.tensor(sorted(obs_indices), dtype=torch.long)
            surv_rate = 0.5 * (r_prev[idx_t].sum() + r_dec[idx_t].sum())
            survival_nll = surv_rate * max(0.0, min(3600.0, float(target_dt)))
        else:
            survival_nll = torch.tensor(0.0, dtype=torch.float32)

        arrival_nll = -torch.log(r_dec[chan_idx] + 1e-6)

        x_t = torch.tensor(feats, dtype=torch.float32)
        m_t = torch.tensor(mask, dtype=torch.float32)
        x_hat = net.predict_features(h_dec, chan_idx)
        denom = m_t.sum().clamp(min=1.0)
        feat_mse = (((x_hat - x_t) * m_t) ** 2).sum() / denom

        # Train hipp_proj prospectively to predict incoming event 12-D representation
        hipp_pred = net.hippocampus_query(h_dec)
        hipp_target = _event_target_12d(chan_idx, feats, mask, target_dt)
        hipp_mse = F.mse_loss(hipp_pred, hipp_target)

        log_lam = torch.log(lam + 1e-6)
        rate_reg = 1e-3 * torch.mean((log_lam + 3.0) ** 2)

        total_loss = survival_nll + arrival_nll + 2.0 * feat_mse + 0.5 * hipp_mse + rate_reg
        h_next = net.step_arrival(h_dec, chan_idx, x_t, m_t)
        return (
            total_loss,
            h_next,
            float(arrival_nll.item()),
            float(survival_nll.item()),
            float(feat_mse.item()),
        )

    def _step_shadow_locked(
        self,
        *,
        mono_ts: float,
        chan_idx: int,
        feats: tuple[float, ...],
        mask: tuple[float, ...],
        obs_indices: frozenset[int],
        exp_pre_loss: float,
        exp_dt: float,
        score: bool,
        train: bool,
    ) -> None:
        """Advance the twin on shared observations, optionally scoring before training."""
        sh = self._shadow
        # Retain the completed measurements for the next poll without
        # stepping or training the twin outside its evaluation window.
        if sh is None or (sh.wake_finished and mono_ts > sh.deadline_mono):
            return
        sh_dt = 0.0 if sh.last_mono_ts is None else max(0.0, mono_ts - sh.last_mono_ts)
        sh.last_mono_ts = mono_ts

        with torch.no_grad():
            sh_loss_t, sh_h_next, _, _, _ = self._compute_step_loss(
                sh.net,
                sh.hidden_state,
                dt=sh_dt,
                target_dt=exp_dt,
                chan_idx=chan_idx,
                feats=feats,
                mask=mask,
                obs_indices=obs_indices,
            )
            sh_pre_loss = float(sh_loss_t.item())

        # Record prospective PRE-UPDATE losses strictly AFTER the wake has finished!
        if score and sh.wake_finished and sh.wake_finished_mono < mono_ts <= sh.deadline_mono:
            sh.losses_withheld.append(sh_pre_loss)
            sh.losses_experienced.append(exp_pre_loss)

        # Keep shadow twin training identically on shared events so the comparison
        # isolates ONLY the wake's additional experience (zero frozen-vs-live bias!).
        if len(sh.seq_window) == BPTT_WINDOW:
            o_dt, o_c, o_f, o_m, _ = sh.seq_window[0]
            with torch.no_grad():
                hd, _ = sh.net.decay_state(sh.seq_anchor_h, o_dt)
                sh.seq_anchor_h = sh.net.step_arrival(
                    hd, o_c, torch.tensor(o_f, dtype=torch.float32), torch.tensor(o_m, dtype=torch.float32)
                ).detach()
        sh.seq_window.append((sh_dt, chan_idx, feats, mask, obs_indices))

        if train:
            sh.optimizer.zero_grad()
            h_r = sh.seq_anchor_h.detach()
            s_losses = []
            for s_dt, s_c, s_f, s_m, s_obs in sh.seq_window:
                sl, h_r, _, _, _ = self._compute_step_loss(
                    sh.net, h_r, dt=s_dt, chan_idx=s_c, feats=s_f, mask=s_m, obs_indices=s_obs
                )
                s_losses.append(sl)
            ml = torch.stack(s_losses).mean()
            if torch.isfinite(ml):
                ml.backward()
                torch.nn.utils.clip_grad_norm_(sh.net.parameters(), 2.0)
                sh.optimizer.step()
            sh.hidden_state = h_r.detach()
        else:
            sh.hidden_state = sh_h_next.detach()

    def ingest(
        self,
        event: SensoryEvent,
        *,
        observable_channels: set[str] | None = None,
        train: bool = True,
    ) -> IngestReceipt:
        """Ingest one real event, score pre-update surprise, advance shadow twin, and train CT-GRU."""
        feats = event.normalized_features()
        mask = event.normalized_mask()

        with self._lock:
            is_dialogue = event.channel.strip().lower() == "dialogue"
            if self._control_only and is_dialogue:
                raise ValueError("Dialogue cannot be a control input")
            chan_idx = self.channel_index(event.channel)
            if observable_channels is not None:
                if is_dialogue:
                    observable_channels = observable_channels | {"dialogue"}
                self._observable_indices = {self.channel_index(c) for c in sorted(observable_channels)}
            elif any(v > 0.0 for v in mask):
                self._observable_indices.add(chan_idx)
            obs_indices = frozenset(self._observable_indices)

            physical = None
            if self._control is not None and not is_dialogue:
                physical = self._control.ingest(
                    event, train=train,
                    observable_channels=None if observable_channels is None else observable_channels - {"dialogue"},
                )
            # A queued arrival can predate a synchronous regulation event. Never
            # rewind the point-process clock and then charge the interval twice.
            mono_ts = float(event.mono_ts)
            if self.last_mono_ts is not None:
                mono_ts = max(mono_ts, self.last_mono_ts)
            if not self._control_only:
                # events_after() scans the tail until the first older row.
                self.ring.push(event if mono_ts == event.mono_ts else replace(event, mono_ts=mono_ts))
            dt = 0.0 if self.last_mono_ts is None else mono_ts - self.last_mono_ts
            self.last_mono_ts = mono_ts

            # 1. Pre-update prospective surprise measurement (zero in-sample leakage!)
            with torch.no_grad():
                pre_loss, h_next_eval, arr_nll, surv_nll, feat_mse = self._compute_step_loss(
                    self.net,
                    self.hidden_state,
                    dt=dt,
                    chan_idx=chan_idx,
                    feats=feats,
                    mask=mask,
                    obs_indices=obs_indices,
                )
                pre_loss_val = float(pre_loss.item())

            # Resource allocation and Workshop traffic are shared context. Simply withholding it would change
            # the elapsed-time loss at the next external observation and manufacture credit.
            shared = is_dialogue or event.channel in {"workshop_proc", "body_regulation"} or event.summary_tag == "workshop_activity"
            independent = event.causal_origin == CausalOrigin.EXTERNAL and not shared
            if self._shadow is not None and (independent or shared):
                self._step_shadow_locked(
                    # Clamping a queued event to the model clock cannot turn
                    # it into new prospective evidence.
                    score=independent and self._control is None and event.mono_ts == mono_ts,
                    mono_ts=mono_ts,
                    chan_idx=chan_idx,
                    feats=feats,
                    mask=mask,
                    obs_indices=obs_indices,
                    exp_pre_loss=pre_loss_val,
                    exp_dt=dt,
                    train=train,
                )

            hist = self._channel_err_hist.setdefault(
                chan_idx, collections.deque(maxlen=EMPIRICAL_HISTORY_MAX)
            )
            surprise_pct = _empirical_percentile(hist, pre_loss_val)
            hist.append(pre_loss_val)
            if dt > 0.0 and obs_indices:
                self._survival_hist.append(surv_nll)

            # 3. Sequence-level BPTT training on live experienced model
            if len(self._seq_window) == BPTT_WINDOW:
                old_dt, old_c, old_f, old_m, _ = self._seq_window[0]
                with torch.no_grad():
                    h_d, _ = self.net.decay_state(self._seq_anchor_h, old_dt)
                    self._seq_anchor_h = self.net.step_arrival(
                        h_d,
                        old_c,
                        torch.tensor(old_f, dtype=torch.float32),
                        torch.tensor(old_m, dtype=torch.float32),
                    ).detach()
            self._seq_window.append((dt, chan_idx, feats, mask, obs_indices))

            if train:
                self.optimizer.zero_grad()
                h_roll = self._seq_anchor_h.detach()
                losses: list[torch.Tensor] = []
                for s_dt, s_c, s_f, s_m, s_obs in self._seq_window:
                    s_loss, h_roll, _, _, _ = self._compute_step_loss(
                        self.net,
                        h_roll,
                        dt=s_dt,
                        chan_idx=s_c,
                        feats=s_f,
                        mask=s_m,
                        obs_indices=s_obs,
                    )
                    losses.append(s_loss)
                mean_loss = torch.stack(losses).mean()
                if torch.isfinite(mean_loss):
                    mean_loss.backward()
                    torch.nn.utils.clip_grad_norm_(self.net.parameters(), 2.0)
                    self.optimizer.step()
                    self.total_steps += 1
                self.hidden_state = h_roll.detach()
            else:
                self.hidden_state = h_next_eval.detach()

            receipt = IngestReceipt(
                channel=event.channel,
                dt_seconds=dt,
                total_loss=pre_loss_val,
                arrival_nll=arr_nll,
                survival_nll=surv_nll,
                feature_mse=feat_mse,
                surprise_percentile=surprise_pct,
                control_surprise=None if is_dialogue else (
                    physical.surprise_percentile if physical else surprise_pct
                ),
            )
            self._refresh_snapshot_locked(last_receipt=receipt)
            return receipt

    def start_counterfactual_episode(self, episode_id: str, *, now_mono: float | None = None) -> bool:
        """Spawn a symmetric withheld shadow twin if none is currently unsettled."""
        with self._lock:
            if self._shadow is not None:
                return False
            if self._control is not None and not self._control.start_counterfactual_episode(
                episode_id, now_mono=now_mono
            ):
                return False
            sh_net = _CTGRUNet(hidden_dim=self.hidden_dim, seed=self._seed)
            sh_net.load_state_dict({k: v.detach().clone() for k, v in self.net.state_dict().items()})
            sh_opt = torch.optim.Adam(sh_net.parameters(), lr=self._lr)
            sh_opt.load_state_dict(copy.deepcopy(self.optimizer.state_dict()))
            self._shadow = _ActiveCounterfactualShadow(
                episode_id=str(episode_id),
                shadow_net=sh_net,
                shadow_opt=sh_opt,
                shadow_h=self.hidden_state.detach().clone(),
                shadow_anchor_h=self._seq_anchor_h.detach().clone(),
                shadow_seq=collections.deque(self._seq_window, maxlen=BPTT_WINDOW),
                shadow_last_mono=self.last_mono_ts,
                created_mono=time.monotonic() if now_mono is None else float(now_mono),
            )
            return True

    def finish_counterfactual_wake(
        self,
        episode_id: str,
        *,
        resource_cost: float = 0.02,
        now_mono: float | None = None,
        eval_window_s: float = 180.0,
    ) -> bool:
        """Mark the wake window closed so subsequent EXTERNAL events are scored prospectively."""
        ts = time.monotonic() if now_mono is None else float(now_mono)
        with self._lock:
            if self._shadow is None or self._shadow.episode_id != str(episode_id):
                return False
            if self._control is not None:
                self._control.finish_counterfactual_wake(
                    episode_id, resource_cost=resource_cost, now_mono=ts, eval_window_s=eval_window_s,
                )
            self._shadow.wake_finished = True
            self._shadow.wake_finished_mono = ts
            self._shadow.resource_cost = max(0.0, float(resource_cost))
            self._shadow.deadline_mono = ts + max(1.0, float(eval_window_s))
            return True

    def cancel_counterfactual_episode(self, episode_id: str | None = None) -> None:
        with self._lock:
            if self._shadow is not None and (episode_id is None or self._shadow.episode_id == str(episode_id)):
                if self._control is not None:
                    self._control.cancel_counterfactual_episode(episode_id)
                self._shadow = None

    def poll_counterfactual_credit(
        self,
        *,
        min_external_events: int = 4,
        now_mono: float | None = None,
    ) -> CounterfactualCredit | None:
        """Check whether the active counterfactual episode has enough prospective external evidence."""
        ts = time.monotonic() if now_mono is None else float(now_mono)
        with self._lock:
            sh = self._shadow
            if sh is None or not sh.wake_finished:
                return None
            if self._control is not None:
                result = self._control.poll_counterfactual_credit(
                    min_external_events=min_external_events, now_mono=ts,
                )
                if result is not None and result.settled:
                    self._shadow = None
                return result
            n = len(sh.losses_withheld)
            expired = ts >= sh.deadline_mono
            if n < int(min_external_events) and not expired:
                return CounterfactualCredit(
                    episode_id=sh.episode_id,
                    reward=None,
                    learning_progress=None,
                    loss_withheld=None,
                    loss_experienced=None,
                    resource_cost=sh.resource_cost,
                    external_event_count=n,
                    settled=False,
                    reason="awaiting_external_events",
                )
            self._shadow = None
            if n < int(min_external_events):
                return CounterfactualCredit(
                    episode_id=sh.episode_id,
                    reward=None,
                    learning_progress=None,
                    loss_withheld=None,
                    loss_experienced=None,
                    resource_cost=sh.resource_cost,
                    external_event_count=n,
                    settled=True,
                    reason="insufficient_external_evidence",
                )
            mean_w = sum(sh.losses_withheld) / n
            mean_e = sum(sh.losses_experienced) / n
            lp = mean_w - mean_e
            reward = lp - sh.resource_cost
            return CounterfactualCredit(
                episode_id=sh.episode_id,
                reward=round(reward, 6),
                learning_progress=round(lp, 6),
                loss_withheld=round(mean_w, 6),
                loss_experienced=round(mean_e, 6),
                resource_cost=sh.resource_cost,
                external_event_count=n,
                settled=True,
                reason="counterfactual_prospective_evaluated",
            )

    def evaluate_elapsed(
        self,
        *,
        now_mono: float,
        observable_channels: set[str] | None = None,
    ) -> ElapsedEvaluation:
        """Evaluate elapsed silence WITHOUT creating synthetic silence events."""
        with self._lock:
            if self.last_mono_ts is None:
                return ElapsedEvaluation(0.0, 0.0, 0.0, None)
            dt = max(0.0, float(now_mono) - self.last_mono_ts)
            if observable_channels is not None:
                obs_indices = sorted({self.channel_index(c) for c in sorted(observable_channels)})
            else:
                obs_indices = sorted(self._observable_indices)
            if not obs_indices or dt <= 0.0:
                return ElapsedEvaluation(dt, 0.0, 0.0, None)

            with torch.no_grad():
                h_dec, _ = self.net.decay_state(self.hidden_state, dt)
                r_prev = self.net.rates(self.hidden_state)
                r_dec = self.net.rates(h_dec)
                idx_t = torch.tensor(obs_indices, dtype=torch.long)
                per_chan = 0.5 * (r_prev[idx_t] + r_dec[idx_t]) * min(dt, 3600.0)
                total_nll = float(per_chan.sum().item())
                top_pos = int(torch.argmax(per_chan).item())
                overdue_idx = obs_indices[top_pos]
            pct = _empirical_percentile(self._survival_hist, total_nll)
            return ElapsedEvaluation(
                dt_seconds=dt,
                absence_nll=total_nll,
                surprise_percentile=pct,
                most_overdue_channel=self._idx_to_channel.get(overdue_idx),
            )

    def current_decay_rates(self) -> torch.Tensor:
        with self._lock, torch.no_grad():
            return self.net.decay_rates(self.hidden_state).detach().clone()

    def project_to_hippocampus_query(self) -> np.ndarray:
        """Project continuous latent state h_t into trained Organ #3 12-D query space."""
        with self._lock, torch.no_grad():
            return self.net.hippocampus_query(self.hidden_state).cpu().numpy().astype(np.float32)

    def _refresh_snapshot_locked(self, *, last_receipt: IngestReceipt | None) -> None:
        self._cached_snapshot = {
            "total_steps": self.total_steps,
            "last_mono_ts": self.last_mono_ts,
            "last_channel": last_receipt.channel if last_receipt else "",
            "last_surprise_pct": round(last_receipt.surprise_percentile, 4) if last_receipt else 0.0,
            "last_loss": round(last_receipt.total_loss, 4) if last_receipt else 0.0,
            "ring": self.ring.stats(),
            "observable_channels": len(self._observable_indices),
            "registered_channels": len(self._channel_to_idx),
        }
        if self._control_only:
            return
        # Publish the tail and the learned query from the same completed step.
        # A foreground reader never evaluates time, takes a lock or attends a tick.
        self._cached_felt = (
            self._cached_snapshot,
            tuple(self.ring.recent_events(limit=4)),
            self.project_to_hippocampus_query() if last_receipt else None,
        )

    def cached_felt(self):
        snap, events, query = self._cached_felt
        return dict(snap), events, query.copy() if query is not None else None

    def snapshot(self) -> dict[str, Any]:
        """Lock-free cached snapshot for hot-path callers."""
        return dict(self._cached_snapshot)

    def format_felt_present(
        self,
        *,
        max_chars: int = 1200,
        now_mono: float | None = None,
    ) -> tuple[str, set[float]]:
        """Render raw recent sensory material and return exact rendered event timestamps."""
        ts_now = time.monotonic() if now_mono is None else float(now_mono)
        events = self.ring.recent_events(limit=12)
        if not events:
            return "", set()
        ev_eval = self.evaluate_elapsed(now_mono=ts_now)
        lines = [
            f"FELT SENSORY STREAM (steps={self.total_steps}, "
            f"elapsed_since_last={ev_eval.dt_seconds:.1f}s, "
            f"absence_pct={ev_eval.surprise_percentile:.2f}, "
            f"dropped_unattended={self.ring.dropped_unattended_count}):"
        ]
        used = len(lines[0])
        rendered_ts: set[float] = set()
        for ev in reversed(events):
            age_s = max(0.0, ts_now - ev.mono_ts)
            tag = f" {ev.summary_tag}" if ev.summary_tag else ""
            f_str = ",".join(f"{v:.2f}" for v in ev.normalized_features())
            line = f"  - {age_s:5.1f}s ago [{ev.channel}/{ev.causal_origin.value}] ({f_str}){tag}"
            if used + len(line) + 1 > max_chars:
                break
            lines.append(line)
            used += len(line) + 1
            rendered_ts.add(ev.mono_ts)
        return "\n".join(lines), rendered_ts
