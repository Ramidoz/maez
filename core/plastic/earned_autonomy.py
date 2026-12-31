"""Prequential shadow evaluation, never an actuator (DNS rulings 2, 3, 5, 6).

Any registered organ may predict the same binary endpoint as the incumbent.
The host owns the execution root and UTC nanosecond clock. Commit a forecast,
then supply the matching ProcessOutcome. Only the witnessed exit is scored.
Root uniqueness cannot establish statistical independence of the host's tasks.

There is one preregistered graduation look at min_trials per organ version.
Keep monitoring after it, including after a failed look. Eligibility reserves
the owner consent card (Decisions 19–21). Even telemetry never acquires live
control. A pullback is an additional, terminal event (Decision 35, ADR 0040).
As in memory_lens_registry, local hashes detect damage, not whole-file swaps.
"""

from __future__ import annotations

from contextlib import closing, contextmanager
from hashlib import sha256
import json
import math
from pathlib import Path
import random
import sqlite3
from time import time_ns

from core.learning.recognition import paired_bootstrap_ci
from core.memory.reconsolidation_graph import ProcessOutcome, _id, _prob
from core.plastic.memory_experiment_reader import _isolated_path

_SCHEMA = """
CREATE TABLE IF NOT EXISTS autonomy_events(
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    payload TEXT NOT NULL,
    receipt_sha256 TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS no_update BEFORE UPDATE ON autonomy_events
    BEGIN SELECT RAISE(ABORT, 'immutable'); END;
CREATE TRIGGER IF NOT EXISTS no_delete BEFORE DELETE ON autonomy_events
    BEGIN SELECT RAISE(ABORT, 'immutable'); END;
CREATE TRIGGER IF NOT EXISTS no_replace BEFORE INSERT ON autonomy_events
    WHEN EXISTS (SELECT 1 FROM autonomy_events WHERE seq=NEW.seq)
    BEGIN SELECT RAISE(ABORT, 'immutable'); END;
"""


def _mean(values):
    return math.fsum(values) / len(values)


def _placebo_losses(pairs):
    """Permute contiguous blocks of shadow forecasts, keeping baselines and exits fixed."""
    width = min(4, len(pairs) // 4)
    blocks = [pairs[i : i + width] for i in range(0, len(pairs), width)]
    order = list(range(len(blocks)))
    seen = {tuple(order)}
    rng = random.Random(20260910)
    while len(seen) <= 19:
        rng.shuffle(order)
        permutation = tuple(order)
        if permutation in seen:
            continue
        seen.add(permutation)
        predictions = (row["shadow"] for i in permutation for row in blocks[i])
        yield math.fsum((p - row["truth"]) ** 2 for p, row in zip(predictions, pairs, strict=True))


def _graduation(pairs, violations):
    diffs = [p["lift"] for p in pairs]
    baseline = math.fsum((p["incumbent"] - p["truth"]) ** 2 for p in pairs)
    loss = math.fsum((p["shadow"] - p["truth"]) ** 2 for p in pairs)
    lift = (baseline - loss) / len(pairs)
    ci = list(paired_bootstrap_ci(diffs))
    controls = list(_placebo_losses(pairs))
    # The incumbent never moves. Rank shadow losses directly so rounding
    # individual paired differences cannot turn a tie into a win.
    p = (1 + sum(other <= loss for other in controls)) / 20
    return dict(
        lift=lift,
        ci95=ci,
        placebo_lifts=[(baseline - other) / len(pairs) for other in controls],
        placebo_p=p,
        passed=violations == 0 and lift > 0 and ci[0] > 0 and p <= 0.05,
    )


def _rolling(pairs, window):
    diffs = [p["lift"] for p in pairs[-window:]]
    lift = _mean(diffs)
    # Only a full window with a negative mean can have a negative upper bound.
    ci = (
        list(paired_bootstrap_ci(diffs, resamples=2000))
        if len(diffs) == window and lift < 0
        else None
    )
    return dict(n=len(diffs), lift=lift, ci95=ci)


def _pullback(append, reason, **evidence):
    return append(
        "pullback",
        state="DORMANT",
        reason=reason,
        violations=int(reason != "rolling_regression"),
        **evidence,
    )


class EarnedAutonomyRegistry:
    """One dedicated offline SQLite file, no default path or production writer."""

    def __init__(self, db_path: str | Path):
        self.path = _isolated_path(db_path)
        if self.path.suffix not in {".db", ".sqlite", ".sqlite3"}:
            raise ValueError("dedicated SQLite file required")
        with self._db() as db:
            if db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' "
                "AND name NOT IN ('autonomy_events','sqlite_sequence')"
            ).fetchone():
                raise ValueError("foreign database")
            db.executescript(_SCHEMA)

    @contextmanager
    def _db(self):
        for suffix in ("", "-wal", "-shm", "-journal"):
            path = _isolated_path(str(self.path) + suffix)
            if path.exists() and (not path.is_file() or path.stat().st_nlink != 1):
                raise ValueError("isolated regular file required")
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA synchronous=FULL")
            yield db

    @staticmethod
    def _read(db, organ):
        events, previous, count = [], "", 0
        seen = {}
        for seq, payload, mark in db.execute("SELECT * FROM autonomy_events ORDER BY seq"):
            count += 1
            event = json.loads(payload)
            if (
                seq != count
                or event["previous"] != previous
                or sha256(payload.encode()).hexdigest() != mark
                or event["live_influence"] is not False
            ):
                raise ValueError("autonomy receipt mismatch")
            previous = mark
            if event["kind"] == "witness":
                seen[event["root_id"]] = (event["observed_at_ns"], event["truth"])
            if event["organ"] == organ:
                events.append(dict(event, receipt_sha256=mark))
        high = db.execute("SELECT seq FROM sqlite_sequence WHERE name='autonomy_events'").fetchone()
        if high and high[0] != count:
            raise ValueError("truncated registry")
        return events, previous, seen

    def history(self, organ: str) -> tuple[dict, ...]:
        with self._db() as db:
            db.execute("BEGIN")
            events, _, _ = self._read(db, _id(organ))
            return tuple(events)

    @contextmanager
    def _writer(self, organ, *, registering=False):
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            events, previous, seen = self._read(db, _id(organ))
            if registering == bool(events):
                raise ValueError("duplicate registration" if registering else "unregistered organ")
            if events and events[-1]["state"] == "DORMANT":
                raise ValueError("dormant organ version")

            def append(kind, **fields):
                nonlocal previous
                last = events[-1] if events else {}
                event = dict(
                    organ=organ,
                    kind=kind,
                    previous=previous,
                    recorded_at_ns=time_ns(),
                    state=last.get("state", "SHADOW"),
                    n=last.get("n", 0),
                    violations=last.get("violations", 0),
                    live_influence=False,
                )
                event.update(fields)
                payload = json.dumps(event, sort_keys=True, separators=(",", ":"), allow_nan=False)
                previous = sha256(payload.encode()).hexdigest()
                db.execute(
                    "INSERT INTO autonomy_events(payload,receipt_sha256) VALUES(?,?)",
                    (payload, previous),
                )
                event["receipt_sha256"] = previous
                events.append(event)
                return event

            yield events, seen, append

    def register(self, organ: str, *, covenant_touch=True, min_trials=200, window=32):
        """Freeze scope and budgets. Four or more blocks allow 19 distinct permutations."""
        if (
            type(covenant_touch) is not bool
            or type(min_trials) is not int
            or min_trials < 8
            or type(window) is not int
            or window < 2
        ):
            raise ValueError("invalid graduation or monitoring configuration")
        with self._writer(organ, registering=True) as (_, _, append):
            return append(
                "registration", covenant_touch=covenant_touch, min_trials=min_trials, window=window
            )

    def forecast(self, organ: str, root_id: str, *, incumbent: float, shadow: float):
        """Exactly one outstanding pair. No replacing forecasts or skipping bad returns."""
        _id(root_id)
        incumbent, shadow = float(_prob(incumbent)), float(_prob(shadow))
        with self._writer(organ) as (events, seen, append):
            if root_id in seen or events[-1]["kind"] == "forecast":
                return _pullback(append, "provenance", root_id=root_id)
            return append("forecast", root_id=root_id, incumbent=incumbent, shadow=shadow)

    def observe(self, organ: str, outcome: ProcessOutcome):
        """Atomically score, test survival and record any state change before returning."""
        with self._writer(organ) as (events, seen, append):
            config, pending = events[0], events[-1]
            if (
                pending["kind"] != "forecast"
                or type(outcome) is not ProcessOutcome
                or outcome.execution_root_id != pending["root_id"]
                or not pending["recorded_at_ns"] < outcome.observed_at <= time_ns()
            ):
                return _pullback(append, "provenance")
            try:
                y = outcome.after(pending["recorded_at_ns"])
            except ValueError:
                return _pullback(append, "provenance")
            # Multiple organs can precommit before the same exit. Once any
            # settles, every other precommit must match that exact observation.
            prior = seen.get(pending["root_id"])
            if prior is not None and prior != (outcome.observed_at, y):
                return _pullback(append, "provenance", root_id=pending["root_id"])
            incumbent, shadow = pending["incumbent"], pending["shadow"]
            pair = dict(
                root_id=pending["root_id"],
                observed_at_ns=outcome.observed_at,
                incumbent=incumbent,
                shadow=shadow,
                truth=y,
                lift=(incumbent - y) ** 2 - (shadow - y) ** 2,
            )
            pairs = [event for event in events if event["kind"] == "witness"]
            pairs.append(pair)
            rolling = _rolling(pairs, config["window"])
            result = append("witness", n=len(pairs), rolling=rolling, **pair)
            if rolling["ci95"] and rolling["ci95"][1] < 0:
                return _pullback(append, "rolling_regression", rolling=rolling)
            if len(pairs) == config["min_trials"]:
                gate = _graduation(pairs, result["violations"])
                state = "SHADOW"
                if gate["passed"]:
                    state = (
                        "ELIGIBLE_FOR_CONSENT" if config["covenant_touch"] else "SHADOW_GRADUATED"
                    )
                return append("evaluation", gate=gate, state=state)
            return result

    def record_violation(self, organ: str, reason: str):
        """Immediate withdrawal does not require waiting for the next witnessed trial."""
        if reason not in ("provenance", "covenant"):
            raise ValueError("expected provenance or covenant violation")
        with self._writer(organ) as (_, _, append):
            return _pullback(append, reason)

    def activate(self, organ: str, *, consent_receipt=None):
        raise PermissionError("owner consent verification and live activation are outside shadow")
