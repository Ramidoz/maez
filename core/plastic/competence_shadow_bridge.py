# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""Precommit forecasts and score them in shadow. No dispatch or live store.

Sept 10 developmental nervous system, rulings 3–5 and §9. A NULL stream in
the ledger commits a pair of forecasts. Each later score names exactly one
stream. Only structural measurements, opaque turn IDs and verdicts belong
here. The host owns the association of its witnesses with a turn.
"""

from __future__ import annotations

from base64 import b64decode, b64encode
from collections.abc import Mapping
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import stat
from threading import Lock
from time import time_ns

from core.cognition.self_chronology import ApertureCoverage
from core.infra.env_flags import TRUTHY
from core.plastic.competence_proprioceptor import (
    _BINS,
    Calibration,
    CognitiveOutcome,
    CompetenceProprioceptor,
    Prediction,
    Stream,
    StructuralFeatures,
)

_STREAMS = ("mechanical", "testimony")
_VERSION = "competence-shadow-v1"


@dataclass(frozen=True, slots=True)
class ShadowTurnTicket:
    turn_id: str
    observed_at_ns: int  # Unix nanoseconds, UTC. Ledger sequence establishes order.
    features: StructuralFeatures
    mechanical: Prediction
    testimony: Prediction
    live_influence: bool = field(default=False, init=False)


@dataclass(frozen=True, slots=True)
class ShadowCalibration(Calibration):
    brier_skill_vs_marginal: float | None = None


@dataclass
class _Head:
    """Fit in feedback order, report only *issued* predictions.

    CompetenceProprioceptor.observe forecasts again before learning. With
    overlapping turns that forecast and its marginal can already have seen
    intervening labels. Keep the issued forecast's sufficient statistics
    separately, using the organ's same equal-width calibration bins.
    """

    model: CompetenceProprioceptor
    errors: int = 0
    loss: float = 0.0
    marginal_loss: float = 0.0
    residuals: list[float] = field(default_factory=lambda: [0.0] * _BINS)

    def marginal(self, prediction: Prediction) -> float:
        n = self.model.calibration.trials
        return self.errors / n if n else prediction.p_error

    def score(self, features, outcome, prediction, marginal):
        n = self.model.calibration.trials
        self.model.observe(features, outcome, seq=n + 1)
        y = int(outcome.error)
        p = prediction.p_error
        self.errors += y
        self.loss += (y - p) ** 2
        self.marginal_loss += (y - marginal) ** 2
        self.residuals[min(int(p * _BINS), _BINS - 1)] += y - p

    def summary(self) -> ShadowCalibration:
        n = self.model.calibration.trials
        if not n:
            return ShadowCalibration(0, None, None, None, False)
        return ShadowCalibration(
            n,
            self.loss / n,
            sum(map(abs, self.residuals)) / n,
            self.marginal_loss / n,
            self.model.calibrated,
            1 - self.loss / self.marginal_loss if self.marginal_loss else None,
        )

    def packet(self) -> dict:
        return dict(
            model=b64encode(self.model.save_state()).decode("ascii"),
            errors=self.errors,
            loss=self.loss,
            marginal_loss=self.marginal_loss,
            residuals=self.residuals,
        )

    @classmethod
    def restore(cls, stream, packet):
        model = CompetenceProprioceptor.load_state(
            b64decode(packet.pop("model"), validate=True), stream=stream
        )
        head = cls(model, **packet)
        n = model.calibration.trials
        if (
            type(head.errors) is not int
            or not 0 <= head.errors <= n
            or not 0 <= head.loss <= n
            or not 0 <= head.marginal_loss <= n
            or len(head.residuals) != _BINS
            or any(type(v) is not float or not abs(v) <= n for v in head.residuals)
        ):
            raise ValueError("invalid issued forecast statistics")
        return head


def _canonical(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _checkpoint(heads) -> bytes:
    body = _canonical(dict(version=_VERSION, heads={k: v.packet() for k, v in heads.items()}))
    return body + sha256(body).digest()


def _restore(state: bytes) -> dict[Stream, _Head]:
    if type(state) is not bytes or sha256(state[:-32]).digest() != state[-32:]:
        raise ValueError("damaged shadow checkpoint")
    try:
        data = json.loads(state[:-32])
        heads = {s: _Head.restore(s, data["heads"][s]) for s in _STREAMS}
        if len({h.model.feature_contract_id for h in heads.values()}) != 1:
            raise ValueError("inconsistent feature contracts")
        if _checkpoint(heads) != state:
            raise ValueError("unsupported or noncanonical shadow checkpoint")
        return heads
    except (KeyError, TypeError, AttributeError, OverflowError) as exc:
        raise ValueError("invalid shadow checkpoint") from exc


def _isolated_database(path: Path) -> Path:
    path = Path(path).absolute()
    if {"memory", "logs", ".."}.intersection(path.parts) or any(
        parent.is_symlink() for parent in reversed(path.parents)
    ):
        raise ValueError("isolated shadow database required")
    existing = False
    for suffix in ("", "-journal", "-wal", "-shm"):
        try:
            info = Path(str(path) + suffix).lstat()
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError("aliased shadow database or sidecar")
        if not suffix:
            existing = info.st_size > 0
        elif not existing:
            raise ValueError("orphan SQLite sidecar")
    return path


# The singleton is a replaceable projection. Its digest is bound into the
# append-only history in the same transaction as each update.
_SCHEMA = (
    """CREATE TABLE competence_shadow_state(
        id INTEGER PRIMARY KEY CHECK(id=1), checkpoint BLOB NOT NULL) STRICT""",
    """CREATE TABLE competence_shadow_events(
        seq INTEGER PRIMARY KEY AUTOINCREMENT, turn_id TEXT NOT NULL,
        stream TEXT CHECK(stream IN ('mechanical','testimony')),
        observed_at_ns INTEGER NOT NULL, payload TEXT NOT NULL,
        live_influence INTEGER NOT NULL CHECK(live_influence=0),
        state_sha256 TEXT NOT NULL, prev_sha256 TEXT NOT NULL, row_sha256 TEXT NOT NULL) STRICT""",
    """CREATE UNIQUE INDEX competence_turn_stream
        ON competence_shadow_events(turn_id, ifnull(stream,''))""",
    """CREATE TRIGGER competence_no_update BEFORE UPDATE ON competence_shadow_events
        BEGIN SELECT RAISE(ABORT,'append only'); END""",
    """CREATE TRIGGER competence_no_delete BEFORE DELETE ON competence_shadow_events
        BEGIN SELECT RAISE(ABORT,'append only'); END""",
    # REPLACE can bypass DELETE triggers when recursive triggers are disabled.
    """CREATE TRIGGER competence_no_replace BEFORE INSERT ON competence_shadow_events
        WHEN EXISTS(SELECT 1 FROM competence_shadow_events WHERE seq=NEW.seq OR
            (turn_id=NEW.turn_id AND ifnull(stream,'')=ifnull(NEW.stream,'')))
        BEGIN SELECT RAISE(ABORT,'append only'); END""",
)


def _schema(db):
    return {
        sql for (sql,) in db.execute("SELECT sql FROM sqlite_master WHERE name!='sqlite_sequence'")
    }


def _state(db) -> bytes:
    row = db.execute("SELECT checkpoint FROM competence_shadow_state WHERE id=1").fetchone()
    if not row:
        raise ValueError("missing shadow checkpoint")
    return row[0]


def _verify(db) -> dict[Stream, _Head]:
    if _schema(db) != set(_SCHEMA):
        raise ValueError("foreign database or damaged shadow schema")
    state = _state(db)
    heads = _restore(state)
    previous = ""
    count = 0
    for row in db.execute("SELECT * FROM competence_shadow_events ORDER BY seq"):
        count += 1
        seq, _, _, _, _, influence, digest, prev, mark = row
        if (
            seq != count
            or influence != 0
            or prev != previous
            or (sha256(_canonical(row[:-1])).hexdigest() != mark)
        ):
            raise ValueError("corrupt shadow event chain")
        previous = mark
    high = db.execute(
        "SELECT seq FROM sqlite_sequence WHERE name='competence_shadow_events'"
    ).fetchone()
    if (high[0] if high else 0) != count or (count and digest != sha256(state).hexdigest()):
        raise ValueError("truncated shadow history or mismatched checkpoint")
    return heads


def _append(db, turn_id, stream, stamp, payload, state):
    tail = db.execute(
        "SELECT seq,row_sha256 FROM competence_shadow_events ORDER BY seq DESC LIMIT 1"
    ).fetchone()
    seq, previous = tail or (0, "")
    row = (
        seq + 1,
        turn_id,
        stream,
        stamp,
        _canonical(payload).decode(),
        0,
        sha256(state).hexdigest(),
        previous,
    )
    db.execute(
        "INSERT INTO competence_shadow_events VALUES (?,?,?,?,?,?,?,?,?)",
        (*row, sha256(_canonical(row)).hexdigest()),
    )


def _event(db, turn_id, stream):
    return db.execute(
        "SELECT payload FROM competence_shadow_events WHERE turn_id=? AND ifnull(stream,'')=?",
        (turn_id, stream or ""),
    ).fetchone()


def _validate_turn_id(turn_id: str) -> None:
    # SQLite TEXT affinity would otherwise join integers and booleans to text IDs.
    if type(turn_id) is not str or not turn_id or turn_id.strip() != turn_id or "\0" in turn_id:
        raise ValueError("expected a nonempty opaque turn ID")


class CompetenceShadowBridge:
    """Explicit MAEZ_COMPETENCE_SHADOW opt-in. No path means a private in-memory ledger.

    Pass the organ's min_calibration_trials, decision_threshold, ema_window,
    learning_rate, min_learning_rate or feature_contract_id to configure both
    independent heads. Reopening a ledger restores its own settings. Use an
    isolated host-owned directory and close the bridge when finished.

    The hash chain detects corruption, not a wholesale rewrite by the file
    owner. Pre-turn commitments and uniqueness belong to the ledger. Portable
    checkpoints contain only the learned state and calibration aggregates.
    """

    def __init__(
        self,
        db_path: Path | None = None,
        *,
        env: Mapping[str, str] | None = None,
        _checkpoint_bytes: bytes | None = None,
        **head_settings,
    ):
        source = os.environ if env is None else env
        self.enabled = source.get("MAEZ_COMPETENCE_SHADOW", "").strip().lower() in TRUTHY
        self._lock = Lock()
        self._db = None
        if not self.enabled:
            return
        if _checkpoint_bytes is not None:
            _restore(_checkpoint_bytes)
            initial = _checkpoint_bytes
        else:
            initial = _checkpoint(
                {s: _Head(CompetenceProprioceptor(stream=s, **head_settings)) for s in _STREAMS}
            )
        self._path = None if db_path is None else _isolated_database(db_path)
        db = self._db = sqlite3.connect(
            self._path or ":memory:", timeout=0, check_same_thread=False
        )
        try:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA synchronous=FULL")
            with db:
                db.execute("BEGIN IMMEDIATE")
                if not _schema(db):
                    for statement in _SCHEMA:
                        db.execute(statement)
                    db.execute("INSERT INTO competence_shadow_state VALUES(1,?)", (initial,))
                heads = _verify(db)
                if _checkpoint_bytes is not None and _state(db) != initial:
                    raise ValueError("checkpoint conflicts with existing ledger")
                if any(
                    getattr(head.model._settings, name) != value
                    for head in heads.values()
                    for name, value in head_settings.items()
                ):
                    raise ValueError("settings conflict with existing ledger")
                self._version = db.execute("PRAGMA data_version").fetchone()
        except BaseException:
            db.close()
            raise

    def close(self) -> None:
        with self._lock:
            if self._db is not None:
                self._db.close()
                self._db = None

    @contextmanager
    def _transaction(self, *, write=False):
        with self._lock:
            db = self._db
            if db is None:
                raise RuntimeError("shadow bridge disabled or closed")
            if self._path is not None:
                _isolated_database(self._path)
            with db:
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                # Other connections may have appended or bypassed the guards.
                # Avoid a quadratic rescan on the ordinary single-writer path.
                version = db.execute("PRAGMA data_version").fetchone()
                if version != self._version:
                    _verify(db)
                    self._version = version
                yield db

    def pre_turn(self, turn_id: str, features: StructuralFeatures) -> ShadowTurnTicket | None:
        if not self.enabled:
            return None
        _validate_turn_id(turn_id)
        # Subclasses may introduce unreviewed fields into the durable projection.
        if (
            type(features) is not StructuralFeatures
            or type(features.aperture) is not ApertureCoverage
        ):
            raise TypeError("expected structural features and aperture counts")
        with self._transaction(write=True) as db:
            if _event(db, turn_id, None):
                raise ValueError("duplicate turn ID")
            state = _state(db)
            heads = _restore(state)
            predictions = {s: h.model.predict(features) for s, h in heads.items()}
            ticket = ShadowTurnTicket(turn_id, time_ns(), features, **predictions)
            payload = dict(
                features=asdict(features),
                predictions={s: asdict(p) for s, p in predictions.items()},
                marginal={s: heads[s].marginal(p) for s, p in predictions.items()},
            )
            _append(db, turn_id, None, ticket.observed_at_ns, payload, state)
        return ticket

    def observe_mechanical(self, turn_id: str, outcome: CognitiveOutcome) -> Prediction | None:
        return self._observe(turn_id, outcome, "mechanical")

    def observe_testimony(self, turn_id: str, outcome: CognitiveOutcome) -> Prediction | None:
        return self._observe(turn_id, outcome, "testimony")

    def post_turn(self, turn_id: str, outcome: CognitiveOutcome) -> Prediction | None:
        """Dispatch one unmixed witness to its own head. Missing evidence stays unscored."""
        return self._observe(turn_id, outcome, None)

    def _observe(self, turn_id, outcome, expected: Stream | None):
        if not self.enabled:
            return None
        _validate_turn_id(turn_id)
        if type(outcome) is not CognitiveOutcome:
            raise TypeError("expected a cognitive outcome")
        # The organ owns provenance, including authenticated pick corrections.
        stream, label = outcome._evidence()
        if stream is None:
            return None
        if expected is not None and expected != stream:
            raise ValueError("wrong evidence stream")
        with self._transaction(write=True) as db:
            row = _event(db, turn_id, None)
            if not row:
                raise ValueError("no committed pre-turn ticket")
            if _event(db, turn_id, stream):
                raise ValueError("turn already scored for this stream")
            ticket = json.loads(row[0])
            fields = ticket["features"]
            fields["aperture"] = ApertureCoverage(**fields["aperture"])
            prediction = Prediction(**ticket["predictions"][stream])
            marginal = ticket["marginal"][stream]
            # Only detached state is updated. A failed INSERT or COMMIT rolls back
            # both the model and its score, leaving the ticket available.
            heads = _restore(_state(db))
            heads[stream].score(StructuralFeatures(**fields), outcome, prediction, marginal)
            state = _checkpoint(heads)
            db.execute("UPDATE competence_shadow_state SET checkpoint=? WHERE id=1", (state,))
            payload = dict(error=label, prediction=asdict(prediction), marginal=marginal)
            _append(db, turn_id, stream, time_ns(), payload, state)
        return prediction

    def verify_integrity(self) -> bool:
        try:
            with self._transaction() as db:
                _verify(db)
            return True
        except (ValueError, TypeError, RuntimeError, OSError, sqlite3.Error):
            return False

    def summary(self) -> dict[Stream, ShadowCalibration]:
        if not self.enabled:
            return {}
        return {s: head.summary() for s, head in _restore(self.save_state()).items()}

    def save_state(self) -> bytes:
        """Deterministic, SHA-256 suffixed aggregate. No turn identifiers or timestamps."""
        with self._transaction() as db:
            return _state(db)

    @classmethod
    def load_state(
        cls, state: bytes, *, env: Mapping[str, str] | None = None, db_path: Path | None = None
    ) -> CompetenceShadowBridge:
        """Restore with the same explicit opt-in. Never rewind an existing ledger."""
        return cls(db_path, env=env, _checkpoint_bytes=state)
