"""Consequence-trained CPU physiology. One choice spans two consecutive daemon ticks.

The append-only WAL is authoritative. The checkpoint accelerates recovery, and
a pending intervention never crosses a restart, missing observation or writer.
No dialogue, task success, approval or model-generated reward enters this path.
"""

from __future__ import annotations

from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass, field, replace
import fcntl
import json
import logging
import math
import os
from pathlib import Path
import random
import sqlite3
import tempfile
import threading
import uuid

import torch
from torch import nn

from core.plastic.host_body import cpu_pool_cores, plastic_thread_cap
from core.plastic.physiology_loop import AUTONOMIC_CONSOLIDATE_PRESSURE

logger = logging.getLogger("maez.plastic.regulator")
VERSION = 2
SIGMA = 0.8
CONTROL_PROB = 0.125
WORKSHOP_CORES = cpu_pool_cores()
THREAD_CAP = plastic_thread_cap()
QUOTA_FLOOR = 0.05  # fraction of the Workshop CPU pool
WATCHDOG_S = 120.0
DTYPE = torch.float64


@dataclass(frozen=True)
class Allocation:
    # Existing physical defaults for randomized controls and unobserved periods.
    target_cycle_s: float = 30.0
    workshop_cpu_quota_pct: float = field(default_factory=lambda: 100.0 * WORKSHOP_CORES)
    plastic_torch_threads: int = field(default_factory=lambda: min(2, THREAD_CAP))
    background_duty: float = 1.0
    bus_poll_s: float = 2.0

    def normalized(self) -> tuple[float, ...]:
        return (
            (self.target_cycle_s - 8) / 52,
            (self.workshop_cpu_quota_pct / (100 * WORKSHOP_CORES) - QUOTA_FLOOR) / (1 - QUOTA_FLOOR),
            (self.plastic_torch_threads - 1) / max(1, THREAD_CAP - 1),
            self.background_duty,
            (self.bus_poll_s - 1) / 7,
        )

    @classmethod
    def from_ledger(cls, allocation: str, pool: int, thread_cap: int | None = None) -> Allocation:
        """Project historical fractions onto this boot's independent limits."""
        # Early V2 shared one scale between the guest pool and daemon workers.
        if thread_cap is None:
            thread_cap = pool
        target = cls(**json.loads(allocation))
        if (
            type(pool) is not int
            or pool < 1
            or type(thread_cap) is not int
            or thread_cap < 1
            or not all(math.isfinite(v) for v in asdict(target).values())
            or not QUOTA_FLOOR * 100 * pool <= target.workshop_cpu_quota_pct <= 100 * pool
            or type(target.plastic_torch_threads) is not int
            or not 1 <= target.plastic_torch_threads <= thread_cap
        ):
            raise ValueError("invalid allocation")
        if pool == WORKSHOP_CORES and thread_cap == THREAD_CAP:
            return target
        threads = (target.plastic_torch_threads - 1) / max(1, thread_cap - 1)
        return replace(
            target,
            workshop_cpu_quota_pct=target.workshop_cpu_quota_pct * (WORKSHOP_CORES / pool),
            plastic_torch_threads=1 + round(threads * (THREAD_CAP - 1)),
        )


@dataclass(frozen=True)
class Telemetry:
    mono_s: float
    headroom: float
    strain: float
    cpu_load: float
    ram_pressure: float
    foreground_busy: bool
    active_jobs: int
    elapsed_s: float
    period_s: float
    surprise: float
    consolidation_pressure: float
    telemetry_fresh: bool
    polls: int
    missed_s: float
    replayed: int
    crashes: int
    pending: int
    preempted: bool
    quota_applied: bool
    worker_ready: bool

    def valid(self) -> bool:
        fractions = (
            self.headroom,
            self.strain,
            self.cpu_load,
            self.ram_pressure,
            self.surprise,
            self.consolidation_pressure,
        )
        counters = (self.active_jobs, self.polls, self.replayed, self.crashes, self.pending)
        flags = (self.foreground_busy, self.preempted, self.quota_applied, self.worker_ready)
        times = (self.mono_s, self.period_s, self.elapsed_s, self.missed_s)
        return (
            self.telemetry_fresh is True
            and all(type(f) is bool for f in flags)
            and all(type(n) is int and n >= 0 for n in counters)
            and all(type(v) in (int, float) and 0 <= v <= 1 for v in fractions)
            and all(type(v) in (int, float) and math.isfinite(v) and v >= 0 for v in times)
        )

    def features(self, previous: Allocation) -> list[float]:
        return [
            self.headroom,
            self.strain,
            self.cpu_load,
            self.ram_pressure,
            float(self.foreground_busy),
            self.active_jobs / (1 + self.active_jobs),
            min(1.0, self.elapsed_s / WATCHDOG_S),
            self.surprise,
            self.consolidation_pressure,
            self.pending / (1 + self.pending),
            *previous.normalized(),
        ]


def consequence(
    before: Telemetry, after: Telemetry, allocation: Allocation | None = None
) -> float | None:
    """Score the preceding interval. ADR 0024 excludes interrupted episodes entirely."""
    if (
        not before.valid()
        or not after.valid()
        or before.preempted
        or after.preempted
        or before.foreground_busy
        or after.foreground_busy
        or after.mono_s <= before.mono_s
    ):
        return None
    allocation = allocation or Allocation()
    dt = after.mono_s - before.mono_s
    if any(
        getattr(after, k) < getattr(before, k) for k in ("polls", "missed_s", "replayed", "crashes")
    ):
        return None
    # Saturation gets increasingly expensive close to a measured physical ceiling.
    thermal = (1 - after.headroom) ** 4 + max(0.0, before.headroom - after.headroom) ** 2
    strain = after.strain**4 + max(0.0, after.strain - before.strain) ** 2
    squeeze = min(1.0, max(after.period_s, after.elapsed_s) / WATCHDOG_S) ** 4
    # Bus counters accumulate real deadline overshoot in seconds. A deliberately
    # slow schedule can be on time, so price lost responsiveness separately.
    missed = min(1.0, (after.missed_s - before.missed_s) / dt)
    due = min(before.consolidation_pressure, after.consolidation_pressure)
    debt = (
        due**2
        if due >= AUTONOMIC_CONSOLIDATE_PRESSURE and after.replayed == before.replayed
        else 0.0
    )
    # Only pressure actually drained earns credit. Weight it and the opportunity
    # cost of withholding capacity by spare headroom across this interval.
    spare = min(before.headroom, after.headroom) * (1 - max(before.strain, after.strain))
    recovery = max(0.0, before.consolidation_pressure - after.consolidation_pressure)
    withheld = (
        1 - allocation.workshop_cpu_quota_pct / (100 * WORKSHOP_CORES) if before.active_jobs else 0.0
    )
    poll_delay = max(0.0, allocation.bus_poll_s - Allocation.bus_poll_s) / (
        8 - Allocation.bus_poll_s
    )
    cycle_delay = max(0.0, allocation.target_cycle_s - Allocation.target_cycle_s) / (
        60 - Allocation.target_cycle_s
    )
    opportunity = 0.2 * withheld + 0.1 * poll_delay + 0.05 * cycle_delay
    return spare * (recovery - opportunity) - (
        thermal
        + strain
        + after.ram_pressure**6
        + squeeze
        + missed
        + debt
        + after.pending / 256.0
        + (after.crashes - before.crashes)
    )


class _Policy(nn.Module):
    """Small independent actor and value heads with separate hidden units."""

    def __init__(self, seed: int):
        super().__init__()
        gen = torch.Generator(device="cpu").manual_seed(seed)

        def param(*shape, init=False):
            t = torch.zeros(*shape, dtype=DTYPE, device="cpu")
            if init:
                t.uniform_(-0.4, 0.4, generator=gen)
            return nn.Parameter(t)

        self.hidden = param(2, 16, 15, init=True)
        self.bias = param(2, 16)
        self.actor = param(5, 17)
        self.critic = param(17)

    def forward(self, x):
        state = torch.tensor(x, dtype=DTYPE, device="cpu")
        h = (self.hidden @ state + self.bias).tanh()
        h = torch.cat((h, h.new_ones((2, 1))), dim=1)
        # Bound the mean, keep nonzero exploration even after many identical ticks.
        mu = 3 * torch.tanh((self.actor @ h[0]) / 3)
        return mu, self.critic @ h[1]


def _decode(z: torch.Tensor) -> Allocation:
    # Interior defaults use their own logits. At a physical endpoint the
    # logit is infinite, so anchor just inside and rescale each available
    # side. Subtracting the same sigmoid makes zero exactly neutral.
    base = z.new_tensor(Allocation().normalized(), dtype=DTYPE)
    anchor = base.clamp(0.125, 0.875)
    offset = torch.logit(anchor)
    shift = torch.sigmoid(z + offset) - torch.sigmoid(offset)
    scale = torch.where(z < 0, base / anchor, (1 - base) / (1 - anchor))
    p = (base + scale * shift).clamp(0, 1)
    cycle, quota, threads, duty, poll = p.tolist()
    return Allocation(
        8 + 52 * cycle,
        (QUOTA_FLOOR + (1 - QUOTA_FLOOR) * quota) * 100 * WORKSHOP_CORES,
        1 + round((THREAD_CAP - 1) * threads),
        duty,
        1 + 7 * poll,
    )


class BodyRegulator:
    def __init__(self, state_dir: Path, *, seed: int = 3721):
        self.root = Path(state_dir).resolve()
        if self.root == Path(__file__).resolve().parents[2] / "memory" / "plastic":
            from core.plastic.bridge import live_plastic_active

            if not live_plastic_active():
                raise RuntimeError("live regulator disabled")
        self.root.mkdir(parents=True, exist_ok=True)
        self.db_path = self.root / "body_regulator.db"
        self.checkpoint_path = self.root / "body_regulator.pt"
        self._lock = threading.RLock()
        self._depth = 0
        self._seed = seed
        self._pending = None
        self._closed = False
        self._actuator_bus = None
        self._snapshot = {}
        with self._file_lock(), closing(self._connect()) as db:
            self._prepare_epoch(db)
            self._reset()
            self._restore(db)
            self._catch_up(db)
            self._cache("fallback", Allocation(), None)

    def _prepare_epoch(self, db):
        # V1 fitted a one-core intervention. Preserve the entire old epoch
        # (including its score references) in the same durable SQLite file.
        with db:
            db.execute("BEGIN IMMEDIATE")
            columns = {column[1] for column in db.execute("PRAGMA table_info(ticks)")}
            if columns and "pool_cores" not in columns:
                # V1 could stop after creating both tables, before its singleton.
                version = db.execute("SELECT version FROM identity").fetchone()
                if version not in (None, (1,)):
                    raise ValueError("incompatible body regulator ticks")
                db.execute("ALTER TABLE identity RENAME TO identity_v1")
                db.execute("ALTER TABLE ticks RENAME TO ticks_v1")
                if self.checkpoint_path.exists():
                    archive = f"body_regulator.pt.v1.archive.{uuid.uuid4().hex}"
                    self.checkpoint_path.rename(self.root / archive)
            elif columns and "thread_cap" not in columns:
                # Keep V2 policy weights and recorded training features bit-exact.
                db.execute("ALTER TABLE ticks ADD COLUMN thread_cap INTEGER CHECK(thread_cap > 0)")
            db.execute("""
                CREATE TABLE IF NOT EXISTS identity (
                    singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                    version INTEGER, seed INTEGER, uid TEXT)
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS ticks (
                    seq INTEGER PRIMARY KEY, mode TEXT NOT NULL,
                    observation TEXT, features TEXT, latent TEXT, allocation TEXT NOT NULL,
                    scored_seq INTEGER UNIQUE REFERENCES ticks(seq), reward REAL, mask TEXT,
                    pool_cores INTEGER NOT NULL CHECK(pool_cores > 0),
                    thread_cap INTEGER CHECK(thread_cap > 0))
            """)
            db.execute(
                "INSERT OR IGNORE INTO identity VALUES (1,?,?,?)",
                (VERSION, self._seed, uuid.uuid4().hex),
            )
            version, saved_seed, self._uid = db.execute(
                "SELECT version,seed,uid FROM identity"
            ).fetchone()
            if (version, saved_seed) != (VERSION, self._seed):
                raise ValueError("incompatible body regulator ledger")

    @contextmanager
    def _file_lock(self):
        with self._lock:
            if self._depth:
                yield
                return
            with (self.root / "body_regulator.lock").open("a+b") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                self._depth = 1
                try:
                    yield
                finally:
                    self._depth = 0
                    fcntl.flock(lock, fcntl.LOCK_UN)

    def _connect(self):
        db = sqlite3.connect(self.db_path, timeout=2.0, isolation_level=None)
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=FULL")
        db.execute("PRAGMA foreign_keys=ON")
        return db

    def _reset(self):
        self.net = _Policy(self._seed)
        self._seq = self._steps = self._controls = 0

    def _restore(self, db):
        if not self.checkpoint_path.exists():
            return
        try:
            state = torch.load(self.checkpoint_path, map_location="cpu", weights_only=True)
            if (state["uid"], state["version"]) != (self._uid, VERSION):
                raise ValueError("foreign checkpoint")
            if (
                not 0
                <= state["seq"]
                <= db.execute("SELECT coalesce(max(seq),0) FROM ticks").fetchone()[0]
            ):
                raise ValueError("checkpoint ahead of ledger")
            self.net.load_state_dict(state["net"])
            if not all(torch.isfinite(p).all() for p in self.net.parameters()):
                raise ValueError("nonfinite model")
            self._seq, self._steps, self._controls = state["seq"], state["steps"], state["controls"]
        except Exception:
            self.checkpoint_path.rename(self.root / f"body_regulator.pt.corrupt.{uuid.uuid4().hex}")
            self._reset()

    def _save_locked(self):
        fd, tmp = tempfile.mkstemp(dir=self.root, prefix=".regulator-")
        try:
            with os.fdopen(fd, "wb") as fh:
                torch.save(
                    dict(
                        version=VERSION,
                        uid=self._uid,
                        seq=self._seq,
                        steps=self._steps,
                        controls=self._controls,
                        net=self.net.state_dict(),
                    ),
                    fh,
                )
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

    def save(self):
        with self._file_lock(), closing(self._connect()) as db:
            self._catch_up(db)
            self._save_locked()

    def _learn(self, features, latent, reward, mask):
        mu, value = self.net(features)
        advantage = reward - value.detach()
        loss = 0.5 * (value - reward).square()
        if latent is not None:
            # Score the sampled pre-sigmoid action, including thread quantization.
            # Control trials fit the critic only. Inactive outputs receive no score.
            logp = -0.5 * ((mu.new_tensor(latent) - mu) / SIGMA).square()
            loss = loss - advantage * (logp * mu.new_tensor(mask)).sum()
        self.net.zero_grad(set_to_none=True)
        loss.backward()
        nn.utils.clip_grad_norm_(self.net.parameters(), 2.0, error_if_nonfinite=True)
        with torch.no_grad():
            for p in self.net.parameters():
                if p.grad is not None:
                    p.add_(p.grad, alpha=-0.035)
        self._steps += 1

    @staticmethod
    def _read_update(mode, x, z, reward, mask):
        # Validate the entire update before touching either head. SQLite can
        # store infinity as REAL and Python's JSON decoder accepts NaN.
        def finite(v):
            return type(v) in (int, float) and math.isfinite(v)

        def vector(raw, size):
            values = json.loads(raw)
            if not isinstance(values, list) or len(values) != size or not all(map(finite, values)):
                raise ValueError("invalid regulator vector")
            return values

        flags = json.loads(mask)
        if (
            not finite(reward)
            or not isinstance(flags, list)
            or len(flags) != 5
            or not all(type(flag) is bool for flag in flags)
            or mode not in ("policy", "control")
            or (mode == "control") != (z is None)
        ):
            raise ValueError("invalid regulator update")
        return vector(x, 15), vector(z, 5) if z is not None else None, reward, flags

    def _catch_up(self, db):
        # The same ordered update code runs during normal operation and full replay.
        last_reward = None
        for seq, mode, scored, reward, mask, prior_mode, x, z in db.execute(
            """
            SELECT t.seq,t.mode,t.scored_seq,t.reward,t.mask,p.mode,p.features,p.latent FROM ticks t
            LEFT JOIN ticks p ON p.seq=t.scored_seq WHERE t.seq>? ORDER BY t.seq
        """,
            (self._seq,),
        ):
            last_reward = None
            if scored is not None or reward is not None:
                try:
                    update = self._read_update(prior_mode, x, z, reward, mask)
                except (ValueError, TypeError, OverflowError):
                    logger.warning("Skipped invalid regulator update seq=%d", seq)
                else:
                    self._learn(*update)
                    last_reward = reward
            self._controls += int(mode == "control")
            self._seq = seq
        return last_reward

    def _cache(self, mode, action, reward):
        self._snapshot = dict(
            seq=self._seq,
            steps=self._steps,
            controls=self._controls,
            workshop_capacity_pct=100 * WORKSHOP_CORES,
            thread_cap=THREAD_CAP,
            mode=mode,
            reward=reward,
            **asdict(action),
        )

    def snapshot(self):
        return dict(self._snapshot)

    def rebuild_from_ledger(self):
        with self._file_lock(), closing(self._connect()) as db:
            self._reset()
            last_reward = self._catch_up(db)
            self._save_locked()
            # Rebuild the latest reported target too. This never reissues a
            # physical command or resurrects a pending episode across boots.
            row = db.execute(
                "SELECT mode,allocation,pool_cores,thread_cap FROM ticks WHERE seq=?", (self._seq,)
            ).fetchone()
            if row is None:
                self._cache("fallback", Allocation(), None)
            else:
                try:
                    target = Allocation.from_ledger(row[1], row[2], row[3])
                except (ValueError, TypeError, OverflowError):
                    logger.warning("Invalid regulator target seq=%d", self._seq)
                    self._cache("fallback", Allocation(), last_reward)
                else:
                    self._cache(row[0], target, last_reward)
            return self.snapshot()

    def expected_allocation(self, t: Telemetry, previous=None):
        if not t.valid() or t.foreground_busy or t.preempted:
            return Allocation()
        with self._lock, torch.no_grad():
            mu, _ = self.net(t.features(previous or Allocation()))
            return _decode(mu)

    @contextmanager
    def _transaction(self):
        with self._file_lock(), closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
                db.commit()
            except Exception:
                db.rollback()
                self._pending = None
                self._reset()
                self._restore(db)
                self._catch_up(db)
                self._cache("fallback", Allocation(), None)
                raise

    def step(self, t: Telemetry | None) -> Allocation:
        with self._file_lock():
            action = self._step_locked(t)
            if self._seq % 16 == 0 and not self._closed:
                try:
                    self._save_locked()
                except OSError:
                    logger.warning("Regulator checkpoint deferred; committed ledger retained")
            return action

    def _step_locked(self, t):
        with self._transaction() as db:
            if self._closed:
                return Allocation()
            self._catch_up(db)
            prev = self._pending
            self._pending = None
            seq = self._seq + 1
            valid = t is not None and t.valid()
            previous = Allocation()
            scored = reward = mask = None
            if prev and prev[0] == self._seq and valid:
                _, last, previous, prior_x, prior_z = prev
                reward = consequence(last, t, previous)
                if reward is None:
                    # Interruptions and telemetry gaps also break the next pairing.
                    valid = False
                else:
                    scored = self._seq
                    # Intention-to-treat. Use only pre-action feasibility. Excluding
                    # a failed scope or a short sampled interval would bias the score.
                    # Actual quota and thread readbacks remain in the ledger.
                    mask = [last.elapsed_s < 60.0, last.active_jobs > 0, THREAD_CAP > 1, True, True]
                    # Score under the exact policy that sampled this latent.
                    self._learn(prior_x, prior_z, reward, mask)
            rng = random.Random(self._seed + seq * 1000003)
            action = Allocation()
            mode = "fallback"
            x = z = None
            if valid and not t.foreground_busy and not t.preempted:
                x = t.features(previous)
                if rng.random() < CONTROL_PROB:
                    mode = "control"
                else:
                    mode = "policy"
                    with torch.no_grad():
                        mu, _ = self.net(x)
                        sample = mu + mu.new_tensor([rng.gauss(0, SIGMA) for _ in range(5)])
                        z = sample.tolist()
                        action = _decode(sample)
            # Commit the consequence and the next decision in one WAL transaction.
            db.execute(
                "INSERT INTO ticks VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    seq,
                    mode,
                    json.dumps(asdict(t), allow_nan=False) if valid else None,
                    json.dumps(x) if x else None,
                    json.dumps(z) if z else None,
                    json.dumps(asdict(action)),
                    scored,
                    reward,
                    json.dumps(mask) if mask else None,
                    WORKSHOP_CORES,
                    THREAD_CAP,
                ),
            )
        self._seq = seq
        self._controls += int(mode == "control")
        if mode != "fallback":
            self._pending = (seq, t, action, x, z)
        self._cache(mode, action, reward)
        return action

    def regulate(
        self, organ, bus, supervisor, *, mono_s, elapsed_s, period_s, foreground_busy, preempted
    ):
        """Settle the preceding allocation and apply bounded targets for the next interval."""
        t = None
        if bus is not None:
            self._actuator_bus = bus
        if bus is not None and organ is not None:
            try:
                sampling = bus.regulation_snapshot()
                last_poll = sampling.pop("mono_s")
                if sampling["polls"] and 0 <= mono_s - last_poll < 30.0:
                    t = Telemetry(
                        mono_s=mono_s,
                        elapsed_s=elapsed_s,
                        period_s=period_s,
                        foreground_busy=foreground_busy,
                        preempted=preempted,
                        **sampling,
                        **organ.regulation_snapshot(),
                        **supervisor.regulation_snapshot(),
                    )
            except Exception:
                logger.debug("Incomplete physical telemetry", exc_info=True)
        try:
            action = self.step(t)
            mode = self._snapshot["mode"]
        except Exception:
            self.reset_episode()
            logger.warning("Regulator unavailable, restoring neutral allocation", exc_info=True)
            action, mode = Allocation(), "fallback"
            self._cache(mode, action, None)
        if organ is not None:
            organ.apply_regulation(action, mode=mode)
        supervisor.apply_cpu_quota_pct(action.workshop_cpu_quota_pct)
        if self._actuator_bus is not None:
            self._actuator_bus.set_poll_interval_s(action.bus_poll_s)
            self._actuator_bus.publish_regulation(action)
        return action

    def reset_episode(self):
        with self._lock:
            self._pending = None

    def close(self):
        with self._lock:
            self._closed = True
            self._actuator_bus = None
            self._pending = None
            self.save()


_LIVE = None
_LIVE_LOCK = threading.Lock()


def get_live_body_regulator() -> BodyRegulator | None:
    from core.plastic.bridge import live_plastic_active, DEFAULT_STATE_DIR

    if not live_plastic_active():
        return None
    global _LIVE
    with _LIVE_LOCK:
        if _LIVE is None:
            _LIVE = BodyRegulator(DEFAULT_STATE_DIR)
        return _LIVE
