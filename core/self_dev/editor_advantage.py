"""Fixed-target diagnostic Editor Advantage (arXiv:2612.06167, arXiv:2610.29677).

One scratch ledger = one frozen benchmark. The host supplies measured trials,
including failures, under one per-target allocation. This measures those
receipts, never runs an improver or changes its loadout. For either scoring
function g, e_t is the mean paired difference against I_0 on the same B.

Local efficiency convention: a failure earns zero. A solve earns 1/(1+c),
where c is the mean fraction of the three budgets consumed. This rewards a
full-budget solve over a fast failure without mixing unlike resource units.
"""

from __future__ import annotations

import json
import math
import re
import sqlite3
from collections.abc import Iterable
from contextlib import closing
from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path
from statistics import fmean

from core.learning.recognition import paired_bootstrap_ci
from core.self_dev.defect_harvester import canonical, scratch_database

_SCHEMA = """
CREATE TABLE IF NOT EXISTS editor_runs(
    iteration INTEGER PRIMARY KEY CHECK(iteration >= 0),
    loadout TEXT UNIQUE NOT NULL,
    budget TEXT NOT NULL,
    trials TEXT NOT NULL,
    result TEXT,
    CHECK ((iteration=0) = (loadout='I_0') AND (iteration=0) = (result IS NULL))
) WITHOUT ROWID;
CREATE TRIGGER IF NOT EXISTS editor_no_update BEFORE UPDATE ON editor_runs
BEGIN SELECT RAISE(ABORT,'append only'); END;
CREATE TRIGGER IF NOT EXISTS editor_no_delete BEFORE DELETE ON editor_runs
BEGIN SELECT RAISE(ABORT,'append only'); END;
-- REPLACE can bypass DELETE triggers on a new connection.
CREATE TRIGGER IF NOT EXISTS editor_no_replace BEFORE INSERT ON editor_runs
WHEN NEW.iteration != (SELECT COALESCE(MAX(iteration)+1,0) FROM editor_runs)
    OR EXISTS(SELECT 1 FROM editor_runs WHERE loadout=NEW.loadout OR budget!=NEW.budget)
BEGIN SELECT RAISE(ABORT,'frozen benchmark or duplicate run'); END;
"""


@dataclass(frozen=True)
class Budget:
    tokens: int
    wall_ms: int
    steps: int


@dataclass(frozen=True)
class Trial:
    target_id: str
    target_sha256: str
    solved: bool
    tokens: int
    wall_ms: int
    steps: int


@dataclass(frozen=True)
class EditorAdvantage:
    """The legacy ci95 fields report intervals at the frozen 1-alpha level.

    Keep the serialized promotable key for replay of append-only results.
    Both names describe diagnostic loadout eligibility only (Decisions 19–21/40).
    """

    loadout: str
    pairs: int
    wins: int
    losses: int
    solve_lift: float
    efficiency_lift: float
    solve_ci95: tuple[float, float]
    efficiency_ci95: tuple[float, float]
    p_value: float
    monotonic: bool
    promotable: bool

    @property
    def diagnostic_eligible(self) -> bool:
        """No consent, activation or maintenance authority is conveyed."""
        return self.promotable


@dataclass(frozen=True)
class _Bootstrap:
    alpha: float
    seed: int
    resamples: int

    def __post_init__(self):
        if (
            type(self.alpha) is not float
            or not 0 < self.alpha < 1
            or type(self.seed) is not int
            or type(self.resamples) is not int
            or self.resamples < 1
        ):
            raise ValueError("invalid bootstrap settings")


# Pre-existing I_0 rows contain just a trial list. Their exact settings
# remain fixed independently of future recognition or benchmark defaults.
_LEGACY_BOOTSTRAP = _Bootstrap(alpha=0.05, seed=20260903, resamples=10000)


def _resources(row: Budget | Trial) -> tuple[int, int, int]:
    values = row.tokens, row.wall_ms, row.steps
    if any(type(n) is not int or not 0 < n < 2**63 for n in values):
        raise ValueError("positive integer resource measurements required")
    return values


def _normalize(trials: Iterable[Trial], budget: Budget) -> tuple[Trial, ...]:
    if type(budget) is not Budget:
        raise ValueError("explicit budget required")
    caps = _resources(budget)
    identities = set()
    targets = set()
    rows = []
    for row in trials:
        if (
            type(row) is not Trial
            or type(row.solved) is not bool
            or type(row.target_id) is not str
            or not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", row.target_id)
            or type(row.target_sha256) is not str
            or not re.fullmatch(r"[a-f0-9]{64}", row.target_sha256)
            or row.target_id in identities
            or row.target_sha256 in targets
            or any(used > cap for used, cap in zip(_resources(row), caps, strict=True))
        ):
            raise ValueError("invalid, duplicate or over-budget trial")
        identities.add(row.target_id)
        targets.add(row.target_sha256)
        rows.append(row)
    if not rows:
        raise ValueError("empty benchmark")
    return tuple(sorted(rows, key=lambda row: row.target_id))


def _efficiency(row: Trial, budget: Budget) -> float:
    if not row.solved:
        return 0.0
    cost = fmean(x / limit for x, limit in zip(_resources(row), _resources(budget), strict=True))
    return 1 / (1 + cost)


@lru_cache(maxsize=64)
def _interval(differences: tuple, bootstrap: _Bootstrap) -> tuple[float, float]:
    return paired_bootstrap_ci(differences, **asdict(bootstrap))


def _compare(loadout, genesis, candidate, budget, history, bootstrap) -> EditorAdvantage:
    solves, efficiency = [], []
    for base, trial in zip(genesis, candidate, strict=True):
        if (base.target_id, base.target_sha256) != (trial.target_id, trial.target_sha256):
            raise ValueError("benchmark drift")
        solves.append(int(trial.solved) - int(base.solved))
        efficiency.append(_efficiency(trial, budget) - _efficiency(base, budget))

    # Exact two-sided paired binomial test on discordant solves. A percentile
    # bootstrap alone can give a degenerate positive interval even for n=1.
    wins, losses = solves.count(1), solves.count(-1)
    n = wins + losses
    tail = sum(math.comb(n, i) for i in range(min(wins, losses) + 1))
    p_value = min(1.0, 2 * tail / (1 << n))
    lift, gain = fmean(solves), fmean(efficiency)
    solve_ci = _interval(tuple(solves), bootstrap)
    efficiency_ci = _interval(tuple(efficiency), bootstrap)
    # A setback is retained. Beating that setback cannot lower the last
    # admitted bar. Genesis has zero lift by definition.
    monotonic = (
        lift > 0
        and gain > 0
        and all(
            lift > r.solve_lift and gain > r.efficiency_lift
            for r in history
            if r.diagnostic_eligible or r is history[-1]
        )
    )
    eligible = monotonic and p_value < bootstrap.alpha and solve_ci[0] > 0 and efficiency_ci[0] > 0
    return EditorAdvantage(
        loadout,
        len(solves),
        wins,
        losses,
        lift,
        gain,
        solve_ci,
        efficiency_ci,
        p_value,
        monotonic,
        eligible,
    )


def _read_runs(db: sqlite3.Connection):
    """Re-derive even historic results. Append-only does not validate a new row."""
    results = []
    budget, genesis = None, ()
    bootstrap = _LEGACY_BOOTSTRAP
    query = "SELECT iteration,loadout,budget,trials,result FROM editor_runs ORDER BY iteration"
    for index, (number, name, caps, trials, stored) in enumerate(db.execute(query)):
        if number != index or not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", name):
            raise ValueError("invalid run identity")
        if index == 0:
            budget = Budget(**json.loads(caps))
        if caps != canonical(asdict(budget)):
            raise ValueError("budget drift")
        data = json.loads(trials)
        if index == 0 and isinstance(data, dict):
            try:
                bootstrap = _Bootstrap(**data["bootstrap"])
                data = data["trials"]
            except (TypeError, KeyError) as exc:
                raise ValueError("invalid frozen benchmark") from exc
        rows = _normalize((Trial(**r) for r in data), budget)
        if index == 0:
            genesis = rows
            continue
        derived = _compare(name, genesis, rows, budget, results, bootstrap)
        if canonical(asdict(derived)) != stored:
            raise ValueError("stored verdict disagrees with frozen trials")
        results.append(derived)
    return budget, genesis, tuple(results), bootstrap


class EditorAdvantageLedger:
    """Freeze I_0 once. Record every complete, matched candidate, including losses."""

    def __init__(self, database: Path):
        self.database = scratch_database(database)
        with closing(sqlite3.connect(self.database)) as db:
            db.executescript(_SCHEMA)

    def freeze_benchmark(
        self,
        genesis: Iterable[Trial],
        *,
        budget: Budget,
        alpha: float = _LEGACY_BOOTSTRAP.alpha,
        seed: int = _LEGACY_BOOTSTRAP.seed,
        resamples: int = _LEGACY_BOOTSTRAP.resamples,
    ) -> None:
        bootstrap = _Bootstrap(alpha, seed, resamples)
        rows = _normalize(genesis, budget)
        frozen = {"bootstrap": asdict(bootstrap), "trials": [asdict(r) for r in rows]}
        with closing(sqlite3.connect(scratch_database(self.database))) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM editor_runs LIMIT 1").fetchone():
                raise ValueError("benchmark already frozen")
            db.execute(
                "INSERT INTO editor_runs VALUES(0,'I_0',?,?,NULL)",
                (canonical(asdict(budget)), canonical(frozen)),
            )

    def evaluate(self, loadout: str, trials: Iterable[Trial], *, budget: Budget) -> EditorAdvantage:
        if type(loadout) is not str or not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", loadout):
            raise ValueError("invalid loadout")
        rows = _normalize(trials, budget)
        with closing(sqlite3.connect(scratch_database(self.database))) as db, db:
            db.execute("BEGIN IMMEDIATE")
            frozen, genesis, prior, bootstrap = _read_runs(db)
            if frozen != budget:
                raise ValueError("missing benchmark or mismatched budget")
            if db.execute("SELECT 1 FROM editor_runs WHERE loadout=?", (loadout,)).fetchone():
                raise ValueError("duplicate loadout")
            result = _compare(loadout, genesis, rows, budget, prior, bootstrap)
            db.execute(
                "INSERT INTO editor_runs VALUES(?,?,?,?,?)",
                (
                    len(prior) + 1,
                    loadout,
                    canonical(asdict(frozen)),
                    canonical([asdict(r) for r in rows]),
                    canonical(asdict(result)),
                ),
            )
            return result

    def history(self) -> tuple[EditorAdvantage, ...]:
        with closing(sqlite3.connect(scratch_database(self.database))) as db:
            return _read_runs(db)[2]
