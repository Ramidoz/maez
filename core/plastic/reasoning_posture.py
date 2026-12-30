"""CPU contextual reasoning policy. Only settled background wakes teach it (ADR 0024).

Readers use the last published network, never the writer's working copy. The
append-only ledger owns the measured facts and the exact sampling probability.
A checkpoint is a disposable acceleration of that projection.
"""

from __future__ import annotations

from contextlib import closing, contextmanager
from copy import deepcopy
from dataclasses import asdict, dataclass
import fcntl
import hashlib
import json
import logging
import math
import os
from pathlib import Path
import random
import sqlite3
import tempfile
import threading
import time
import uuid
import weakref

import torch
from torch import nn

logger = logging.getLogger("maez.plastic.reasoning")
_BACKGROUND = ("daemon_cycle", "autonomous_explore")
_CONTROL_PROB = 0.125
_VERSION = 1


def _finite(value):
    return type(value) in (float, int) and math.isfinite(value)


@dataclass(frozen=True)
class _Senses:
    surprise: float
    open_threads: int
    gpu_headroom_c: float
    strain: float
    consolidation_pressure: float


@dataclass(frozen=True)
class ReasoningDecision:
    episode_id: str
    surface: str
    senses: _Senses | None
    prompt_fraction: float
    features: tuple[float, ...]
    self_shift: float | None
    control: bool
    reasoning_drive: float
    think: bool


class _Policy(nn.Module):
    """Local generator keeps initialization independent from all other organs."""

    def __init__(self, seed):
        super().__init__()
        gen = torch.Generator(device="cpu").manual_seed(seed)
        hidden = torch.empty((12, 8), device="cpu", dtype=torch.float64)
        self.hidden = nn.Parameter(hidden.uniform_(-0.5, 0.5, generator=gen))
        self.bias = nn.Parameter(hidden.new_zeros(12))
        self.readout = nn.Parameter(hidden.new_zeros(13))

    def forward(self, features):
        x = self.hidden.new_tensor(features)
        h = (self.hidden @ x + self.bias).tanh()
        return self.readout[:-1] @ h + self.readout[-1]


class _Projection:
    def __init__(self, seed):
        self.net = _Policy(seed)
        self.seq = self.controls = 0
        self.truncation = self.latency = 0.0
        self.episode_id = None

    def digest(self):
        # Detect a readable but damaged checkpoint. Only the ledger is authoritative.
        h = hashlib.sha256(
            json.dumps(
                [self.seq, self.episode_id, self.controls, self.truncation, self.latency]
            ).encode()
        )
        for value in self.net.state_dict().values():
            h.update(value.contiguous().numpy().tobytes())
        return h.hexdigest()

    def apply(self, seq, event):
        decision = event["decision"]
        p = decision["reasoning_drive"]
        # Action-centering at the *sampled* propensity removes the contribution
        # of any action-independent reward. E[(A-p)R] = p(1-p)(Q1-Q0).
        # This also holds for delayed feedback and self-shifted trials. A fully
        # deterministic intervention has zero contrast. Neutral controls keep
        # measuring both actions even when the regular policy strongly prefers one.
        advantage = self.net(decision["features"])
        residual = (decision["think"] - p) * event["reward"] - p * (1 - p) * advantage.item()
        self.net.zero_grad(set_to_none=True)
        # Bound the network derivative before multiplying by the sampled
        # residual. Clipping afterwards would suppress rare actions more.
        advantage.backward()
        nn.utils.clip_grad_norm_(self.net.parameters(), 2.0, error_if_nonfinite=True)
        with torch.no_grad():
            for param in self.net.parameters():
                param.add_(param.grad, alpha=0.08 * residual)
        self.controls += int(decision["control"])
        self.truncation += 0.2 * (event["truncated"] - self.truncation)
        self.latency += 0.2 * (event["elapsed_s"] - self.latency)
        self.seq, self.episode_id = seq, decision["episode_id"]


def _reward(verified, truncated, elapsed_s, heat_rise_c, learning_progress):
    if (
        type(truncated) is not bool
        or (verified is not None and type(verified) is not bool)
        or (learning_progress is not None and not _finite(learning_progress))
        or not _finite(elapsed_s)
        or elapsed_s < 0
        or not _finite(heat_rise_c)
        or (verified is None and learning_progress is None and not truncated)
    ):
        return None
    # Prefer prospective evidence. Successful tool use alone cannot turn a
    # measured failure to learn into a benefit. Quiet earns no completion bonus.
    benefit = 0.0 if verified is None else (1.0 if verified else -1.0)
    if learning_progress is not None:
        benefit = min(1.0, max(-1.0, learning_progress))
    heat = max(0.0, heat_rise_c)
    cost = elapsed_s / (30.0 + elapsed_s) + heat / (10.0 + heat)
    return max(-1.0, benefit - float(truncated) - cost)


class ReasoningPostureController:
    def __init__(self, root: Path, *, seed: int = 8024):
        from core.plastic.bridge import DEFAULT_STATE_DIR

        self.root = Path(root).resolve()
        actual = Path(__file__).resolve().parents[2] / "memory" / "plastic"
        self._live_root = (
            self.root.is_relative_to(actual) or self.root == DEFAULT_STATE_DIR.absolute()
        )
        if not self._enabled():
            raise RuntimeError("live reasoning posture disabled")
        self.root.mkdir(parents=True, exist_ok=True)
        self.db_path = self.root / "reasoning_posture.db"
        self.checkpoint_path = self.root / "reasoning_posture.pt"
        self._seed = seed
        self._lock = threading.RLock()
        self._held = self._closed = False
        self._senses = None
        self._last = None
        self._issued = weakref.WeakValueDictionary()
        with self._file_lock(), closing(self._connect()) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS posture_events(
                    seq INTEGER PRIMARY KEY AUTOINCREMENT, episode_id TEXT UNIQUE NOT NULL,
                    recorded_at REAL NOT NULL, payload TEXT NOT NULL
                );
                CREATE TRIGGER IF NOT EXISTS posture_no_update BEFORE UPDATE ON posture_events
                    BEGIN SELECT RAISE(ABORT,'append only'); END;
                CREATE TRIGGER IF NOT EXISTS posture_no_delete BEFORE DELETE ON posture_events
                    BEGIN SELECT RAISE(ABORT,'append only'); END;
                CREATE TRIGGER IF NOT EXISTS posture_no_replace BEFORE INSERT ON posture_events
                    WHEN EXISTS(SELECT 1 FROM posture_events
                                WHERE seq=NEW.seq OR episode_id=NEW.episode_id)
                    BEGIN SELECT RAISE(ABORT,'append only'); END;
            """)
            self._state = self._restore(db)
            checkpoint_seq = self._state.seq
            self._replay(db, self._state)
            if checkpoint_seq != self._state.seq:
                self._save_committed()
        self._rng = random.Random(seed + self._state.seq)
        self._read_rng = random.Random(seed + 1)

    @property
    def net(self):
        return self._state.net

    def _enabled(self):
        from core.plastic.bridge import live_plastic_active

        return not self._live_root or live_plastic_active()

    def update_senses(
        self, *, surprise, open_threads, gpu_headroom_c, strain, consolidation_pressure
    ):
        if (
            all(map(_finite, (surprise, gpu_headroom_c, strain, consolidation_pressure)))
            and type(open_threads) is int
            and open_threads >= 0
            and surprise >= 0
            and 0 <= strain <= 1
            and 0 <= consolidation_pressure <= 1
        ):
            self._senses = _Senses(
                surprise, open_threads, gpu_headroom_c, strain, consolidation_pressure
            )
        else:
            self._senses = None

    def choose(
        self, *, surface: str, prompt_fraction: float, self_shift: float | None = None
    ) -> ReasoningDecision:
        state, senses = self._state, self._senses
        valid = _finite(prompt_fraction) and 0 <= prompt_fraction <= 1
        if self_shift is not None and (not _finite(self_shift) or not -1 <= self_shift <= 1):
            valid, self_shift = False, None
        background = surface in _BACKGROUND and not self._closed and self._enabled()
        rng = self._rng if background else self._read_rng
        control = background and rng.random() < _CONTROL_PROB
        features = ()
        drive = 0.5
        if valid and senses is not None:
            features = (
                math.tanh(senses.surprise),
                senses.open_threads / (1 + senses.open_threads),
                math.tanh(senses.gpu_headroom_c / 20),
                senses.strain,
                senses.consolidation_pressure,
                prompt_fraction,
                state.truncation,
                state.latency / (30 + state.latency),
            )
            if not control:
                with torch.no_grad():
                    drive = float(state.net(features).sigmoid())
        if not control and self_shift is not None:
            drive += self_shift * ((1 - drive) if self_shift > 0 else drive)
        d = ReasoningDecision(
            uuid.uuid4().hex,
            surface,
            senses,
            prompt_fraction,
            features,
            self_shift,
            control,
            drive,
            rng.random() < drive,
        )
        if background and features:
            self._issued[d.episode_id] = d
        if surface not in ("tool_planner", "owner_reply"):
            self._last = d
        return d

    def snapshot(self):
        state, last = self._state, self._last
        return dict(
            steps=state.seq,
            controls=state.controls,
            reasoning_drive=last.reasoning_drive if last else None,
            think_enabled=last.think if last else None,
        )

    def observe(
        self,
        decision: ReasoningDecision,
        *,
        verified: bool | None = None,
        truncated=False,
        elapsed_s=None,
        heat_rise_c=None,
        learning_progress: float | None = None,
        preempted=False,
    ) -> bool:
        if decision.surface not in _BACKGROUND or self._closed:
            return False
        # Consume once, including disqualified observations. Dropping a decision
        # without settling it also drops its eligibility via the weak reference.
        if self._issued.pop(decision.episode_id, None) is not decision or preempted is not False:
            return False
        reward = _reward(verified, truncated, elapsed_s, heat_rise_c, learning_progress)
        if reward is None or not self._enabled():
            return False
        payload = json.dumps(
            dict(
                version=_VERSION,
                seed=self._seed,
                decision=asdict(decision),
                preempted=preempted,
                verified=verified,
                truncated=truncated,
                elapsed_s=elapsed_s,
                heat_rise_c=heat_rise_c,
                learning_progress=learning_progress,
                reward=reward,
            ),
            allow_nan=False,
        )
        with self._file_lock(), closing(self._connect()) as db:
            if self._closed:
                return False
            with db:
                db.execute("BEGIN IMMEDIATE")
                db.execute(
                    "INSERT INTO posture_events(episode_id,recorded_at,payload) VALUES(?,?,?)",
                    (decision.episode_id, time.time(), payload),
                )
                state = self._replay(db, deepcopy(self._state))
            self._state = state
            self._save_committed()
            return True

    @contextmanager
    def _file_lock(self):
        with self._lock:
            if self._held:
                yield
                return
            with self.db_path.with_suffix(".lock").open("a+b") as handle:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                self._held = True
                try:
                    yield
                finally:
                    self._held = False
                    fcntl.flock(handle, fcntl.LOCK_UN)

    def _connect(self):
        db = sqlite3.connect(self.db_path, timeout=2, isolation_level=None)
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=FULL")
        return db

    @torch.enable_grad()
    def _replay(self, db, state):
        for seq, episode_id, payload in db.execute(
            "SELECT seq,episode_id,payload FROM posture_events WHERE seq>? ORDER BY seq",
            (state.seq,),
        ):
            event = json.loads(payload)
            if (event["version"], event["seed"]) != (_VERSION, self._seed):
                raise ValueError("incompatible reasoning posture ledger")
            decision = event["decision"]
            expected = _reward(
                event["verified"],
                event["truncated"],
                event["elapsed_s"],
                event["heat_rise_c"],
                event["learning_progress"],
            )
            if (
                event["preempted"] is not False
                or decision["surface"] not in _BACKGROUND
                or decision["episode_id"] != episode_id
                or expected is None
                or event["reward"] != expected
                or type(decision["think"]) is not bool
                or not 0 <= decision["reasoning_drive"] <= 1
                or len(decision["features"]) != 8
                or not all(map(_finite, decision["features"]))
            ):
                raise ValueError(f"ineligible posture event {seq}")
            state.apply(seq, event)
        return state

    def rebuild_from_ledger(self):
        if self._closed or not self._enabled():
            raise RuntimeError("reasoning posture disabled")
        with self._file_lock(), closing(self._connect()) as db:
            self._state = self._replay(db, _Projection(self._seed))
            self._save()
            return self.snapshot()

    def _restore(self, db):
        state = _Projection(self._seed)
        if self.checkpoint_path.exists():
            try:
                saved = torch.load(self.checkpoint_path, map_location="cpu", weights_only=True)
                row = db.execute(
                    "SELECT episode_id FROM posture_events WHERE seq=?", (saved["seq"],)
                ).fetchone()
                if (saved["version"], saved["seed"]) != (_VERSION, self._seed) or row != (
                    saved["episode_id"],
                ):
                    raise ValueError("foreign posture checkpoint")
                state.net.load_state_dict(saved["net"])
                if (
                    not all(torch.isfinite(p).all() for p in state.net.parameters())
                    or not 0 <= saved["truncation"] <= 1
                    or not _finite(saved["latency"])
                    or saved["latency"] < 0
                    or not 0 <= saved["controls"] <= saved["seq"]
                ):
                    raise ValueError("invalid posture network")
                state.seq, state.episode_id = saved["seq"], saved["episode_id"]
                state.controls = saved["controls"]
                state.truncation, state.latency = saved["truncation"], saved["latency"]
                if saved.get("digest") != state.digest():
                    raise ValueError("damaged reasoning posture checkpoint")
            except Exception:
                logger.warning("Invalid reasoning posture checkpoint, replaying ledger")
                state = _Projection(self._seed)
        return state

    def _save_committed(self):
        try:
            self._save()
        except (OSError, RuntimeError):
            logger.warning("Posture checkpoint deferred, committed ledger retained", exc_info=True)

    def _save(self):
        state = self._state
        payload = dict(
            version=_VERSION,
            seed=self._seed,
            seq=state.seq,
            episode_id=state.episode_id,
            controls=state.controls,
            net=state.net.state_dict(),
            digest=state.digest(),
            truncation=state.truncation,
            latency=state.latency,
        )
        fd, tmp = tempfile.mkstemp(dir=self.root, prefix=".posture-")
        try:
            with os.fdopen(fd, "wb") as fh:
                torch.save(payload, fh)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self.checkpoint_path)
            directory = os.open(self.root, os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            Path(tmp).unlink(missing_ok=True)

    def close(self):
        with self._lock:
            self._closed = True
            self._issued.clear()


_LIVE = None
_LIVE_LOCK = threading.Lock()


def get_live_reasoning_posture() -> ReasoningPostureController | None:
    from core.plastic.bridge import live_plastic_active

    controller = _LIVE
    return controller if controller and not controller._closed and live_plastic_active() else None


def initialize_live_reasoning_posture() -> ReasoningPostureController | None:
    from core.plastic.bridge import DEFAULT_STATE_DIR, live_plastic_active

    if not live_plastic_active():
        return None
    global _LIVE
    with _LIVE_LOCK:
        if _LIVE is None or _LIVE._closed:
            _LIVE = ReasoningPostureController(DEFAULT_STATE_DIR)
        return _LIVE
