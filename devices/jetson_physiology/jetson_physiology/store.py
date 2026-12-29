"""Quarantined limb evidence. Atomic ticks and snapshots, independent probe events.

SHA-256 detects accidental corruption. It is not a substitute for wire HMAC.
No pickle, no host data paths, no replay of imaginary intermediate samples.
"""

import fcntl
import hashlib
import json
import sqlite3
import uuid
from pathlib import Path

from .aurora_witness import DEFAULT_TICK_S, AdaptiveWitness, transition
from .learner import Learner, LifelongBodyCore
from .wire import ALIVE, CHANNELS, SCHEMA_VERSION

_SCHEMA = """
CREATE TABLE IF NOT EXISTS ticks(seq INTEGER PRIMARY KEY, data BLOB NOT NULL, digest BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY, data BLOB NOT NULL, digest BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS checkpoint(id INTEGER PRIMARY KEY CHECK(id=1), meta BLOB NOT NULL,
                                      data BLOB NOT NULL, digest BLOB NOT NULL);
"""


def encode(obj):
    return json.dumps(obj, allow_nan=False, separators=(",", ":"), sort_keys=True).encode()


def packed(obj):
    data = encode(obj)
    return data, hashlib.sha256(data).digest()


def unpack(row):
    seq, data, digest = row
    if hashlib.sha256(data).digest() != digest:
        raise ValueError("corrupt journal row")
    obj = json.loads(data)
    if obj["seq"] != seq:
        raise ValueError("wrong journal sequence")
    return obj


def last_tick(db):
    row = db.execute("SELECT * FROM ticks ORDER BY seq DESC LIMIT 1").fetchone()
    return unpack(row) if row else None


def _snapshot(db):
    snapshot = db.execute("SELECT meta,data,digest FROM checkpoint").fetchone()
    if snapshot:
        meta, data, digest = snapshot
        if hashlib.sha256(meta + data).digest() != digest:
            raise ValueError("checkpoint hash mismatch")
        info = json.loads(meta)
        if info["channels"] != list(CHANNELS) or info["schema"] != SCHEMA_VERSION:
            raise ValueError("checkpoint schema mismatch")
        return info, data


def diagnostics(db):
    """Read a consistent snapshot. Only the uncheckpointed error sums need folding."""
    with db:
        db.execute("BEGIN")
        return _diagnostics(db)


def _diagnostics(db):
    tick = last_tick(db)
    snapshot = _snapshot(db)
    if tick is None:
        state = snapshot[0].get("witness_model") if snapshot else None
        return {"witness_model": AdaptiveWitness(state).summary()}
    aggregate = Learner()
    seq = 0
    if snapshot:
        info, _ = snapshot
        seq = info["seq"]
        aggregate.totals = info["totals"]
    for row in db.execute("SELECT * FROM ticks WHERE seq>? ORDER BY seq", (seq,)):
        aggregate.accumulate(unpack(row)["scores"])
    # The horizon belongs to the observation on this tick. A later outage
    # between ticks must not extend the validity of an older alive reading.
    if "witness_model" not in tick:
        tick["witness_model"] = AdaptiveWitness().summary() | {"stale_after_s": None}
    tick.pop("witness_updates", None)
    return tick | {"paired_errors": aggregate.summary()}


class Journal:
    def __init__(self, path, *, max_rows=86400):
        if max_rows < 1:
            raise ValueError("positive retention required")
        self.path = Path(path)
        self.max_rows = max_rows

    def __enter__(self):
        self.lock = self.path.with_suffix(".lock").open("a")
        self.db = None
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.db = sqlite3.connect(self.path)
            self.db.execute("PRAGMA journal_mode=WAL")
            # Keep append-only evidence even if a flapping link exhausts
            # the local budget. SQLite refuses new pages at the cap.
            page = self.db.execute("PRAGMA page_size").fetchone()[0]
            self.db.execute(f"PRAGMA max_page_count={512 * 1024**2 // page}")
            self.db.executescript(_SCHEMA)
            self.session = uuid.uuid4().hex
            self.witness = self.probe_mono = self.probe_boot_id = None
            self.session_tick = None
            self._restore()
            return self
        except BaseException:
            self.__exit__()
            raise

    def __exit__(self, *exc):
        if self.db is not None:
            self.db.close()
        self.lock.close()

    def _restore(self):
        self.learner = Learner()
        self.witness_model = AdaptiveWitness()
        self.pending_probes = []
        self.last = None
        self.saved = 0
        self.publish_seq = 0
        event = self.db.execute("SELECT * FROM events ORDER BY seq DESC LIMIT 1").fetchone()
        self.event = unpack(event) if event else None
        snapshot = _snapshot(self.db)
        if snapshot:
            info, data = snapshot
            self.learner = Learner(LifelongBodyCore.from_state_bytes(data))
            self.witness_model = AdaptiveWitness(info.get("witness_model"))
            self.saved = info["seq"]
            self.publish_seq = info.get("publish_seq", 0)
            if type(self.publish_seq) is not int or not 0 <= self.publish_seq < 2**63:
                raise ValueError("invalid publish sequence")
            self.learner.previous = info["previous"]
            self.learner.totals = info["totals"]
        seq = self.saved
        for row in self.db.execute("SELECT * FROM ticks WHERE seq>? ORDER BY seq", (seq,)):
            tick = unpack(row)
            if tick["seq"] != seq + 1:
                raise ValueError("incomplete checkpoint tail")
            seq += 1
            for update in tick.get("witness_updates", ()):
                self.witness_model.observe(update)
            if tick["clock"] == "reset":
                self._reset()
            self.learner.step(tick["physiology"], tick["u"], tick["dt"])
        self.last = last_tick(self.db)
        if seq != (self.last or {}).get("seq", 0):
            raise ValueError("checkpoint ahead of journal")

    def _reset(self):
        self.learner.core.begin_new_regime()
        self.learner.previous = None

    def _save(self):
        data = self.learner.core.state_bytes()
        seq = self.last["seq"] if self.last else 0
        meta = encode(
            dict(
                seq=seq,
                publish_seq=self.publish_seq,
                previous=self.learner.previous,
                witness_model=self.witness_model.snapshot(),
                totals=self.learner.totals,
                channels=CHANNELS,
                schema=SCHEMA_VERSION,
            )
        )
        self.db.execute(
            "INSERT OR REPLACE INTO checkpoint VALUES(1,?,?,?)",
            (meta, data, hashlib.sha256(meta + data).digest()),
        )
        self.saved = seq

    def reserve_publish_seq(self):
        """Commit before sending. A crash may skip a number but cannot reuse it."""
        if self.publish_seq >= 2**63 - 1:
            raise ValueError("publish sequence exhausted")
        self.publish_seq += 1
        with self.db:
            self._save()
        self.pending_probes.clear()
        return self.publish_seq

    def checkpoint(self):
        if self.pending_probes or (self.last and self.saved != self.last["seq"]):
            with self.db:
                self._save()
            self.pending_probes.clear()

    def probed(self, witness, mono, boot_id):
        """Commit transitions at probe completion, even between slow sensor ticks."""
        event = transition(self.event, witness, mono=mono, boot_id=boot_id)
        if event:
            previous = self.event or {}
            event["seq"] = previous.get("seq", 0) + 1
            # The endpoint span stays measurable across a process restart
            # on one boot. Preserve the interruption in observation separately.
            if previous and previous["state"] != ALIVE:
                event["start_session"] = previous["start_session"]
            else:
                event["start_session"] = self.session
            event["crossed_session"] = event["start_session"] != self.session
            with self.db:
                self.db.execute("INSERT INTO events VALUES(?,?,?)", (event["seq"], *packed(event)))
            self.event = event
        self.witness, self.probe_mono, self.probe_boot_id = witness, mono, boot_id
        self.witness_model.observe(witness)
        # Replay only actual probe completions since the preceding tick.
        # Repeated witness fields on faster sensor ticks are not new samples.
        self.pending_probes.append(dict(state=witness["state"], rtt_ms=witness.get("rtt_ms")))
        if len(self.pending_probes) >= self.witness_model.WINDOW:
            self.checkpoint()  # Bound replay storage even for very sparse sensor ticks.

    def record(self, values, u, ts, mono, boot_id, *, initial_dt, publication_s=DEFAULT_TICK_S):
        prev = self.last or {}
        seq = prev.get("seq", 0) + 1
        dt, clock = initial_dt, "initial"
        if prev:
            if boot_id == prev["boot_id"]:
                dt, clock = mono - prev["mono"], "monotonic"
            else:
                dt, clock = ts - prev["ts"], "wall"
            if dt <= 0:
                # No comparable elapsed time. Start from this measured interval.
                self._reset()
                dt, clock = initial_dt, "reset"
        scores = self.learner.step(values, u, dt)
        tick = dict(
            seq=seq,
            ts=ts,
            mono=mono,
            boot_id=boot_id,
            clock=clock,
            dt=dt,
            u=u,
            physiology=values,
            scores=scores,
            witness=self.witness,
            probe_mono=self.probe_mono,
            witness_model=self.witness_model.summary(publication_s),
            witness_updates=self.pending_probes,
        )
        with self.db:
            self.db.execute("INSERT INTO ticks VALUES(?,?,?)", (seq, *packed(tick)))
            self.last = tick
            if seq - self.saved >= min(300, self.max_rows):
                self._save()
            self.db.execute("DELETE FROM ticks WHERE seq<=?", (seq - self.max_rows,))
        self.pending_probes = []
        self.session_tick = tick
        return tick
