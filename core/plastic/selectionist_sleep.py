"""Offline selectionist sleep over detached Layer 1 projections.

Experimental RRR adaptation of Haber & Tononi, arXiv:2611.02216. The scoring
rule and scale below are engineering choices. Nothing applies these weights.
Decisions 12, 13, 23 and DNS rulings 1–6 reserve the raw history, pin trusted
identity anchors and keep prediction error separate from lived salience.

The host supplies already admitted IDs, pins from recall_ranker.is_identity_anchor
after the trust partition, and historical, situation-specific probabilities
frozen before the process ran. The measured outcome is only its witnessed exit.
No text, live ranker, Layer 0 handle or write capability enters the sleep pass.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Mapping
from dataclasses import InitVar, dataclass, field
from fractions import Fraction
from hashlib import sha256
import math
import random
import struct
from types import MappingProxyType

from core.memory.reconsolidation_graph import ProcessOutcome, _id, _prob, _time
from core.plastic.memory_experiment_reader import digest

_PROCEDURE = "rrr-v1:weighted-brier;abstain=.5;exact-twins;scale=.01"


@dataclass(frozen=True, slots=True)
class ReplayTrace:
    """One pre-outcome packet and its independent, mechanically bound return."""

    situation: str
    recalled_ids: tuple[str, ...]
    probabilities: tuple[float, ...]
    root_id: str
    predicted_at: int
    outcome: InitVar[ProcessOutcome]
    observed_at: int = field(init=False)
    truth: int = field(init=False)

    def __post_init__(self, outcome):
        _id(self.situation)
        _id(self.root_id)
        if type(outcome) is not ProcessOutcome or outcome.execution_root_id != self.root_id:
            raise ValueError("mismatched witness")
        # Project the sealed return once. Never retain its stdout or stderr.
        object.__setattr__(self, "truth", outcome.after(_time(self.predicted_at)))
        object.__setattr__(self, "observed_at", outcome.observed_at)
        ids = tuple(_id(k) for k in self.recalled_ids)
        votes = tuple(float(_prob(p)) for p in self.probabilities)
        if not ids or len(set(ids)) != len(ids) or len(ids) != len(votes):
            raise ValueError("one probability per distinct recalled ID required")
        object.__setattr__(self, "recalled_ids", ids)
        object.__setattr__(self, "probabilities", votes)


@dataclass(frozen=True, slots=True)
class SleepSnapshot:
    """Copy and seal once before scheduling preemptible replay.

    Exact substitutes have the same vote on precisely the same set of roots.
    Index them at snapshot time so the last useful copy can survive even if
    every individual ablation is neutral. No grouping by prose or similarity.
    """

    weights: Mapping[str, float]
    traces: tuple[ReplayTrace, ...]
    identity_anchors: frozenset[str]
    superseded: frozenset[str] = frozenset()
    snapshot_digest: str = field(init=False)
    _representative: Mapping[str, str] = field(init=False, repr=False)
    _group_mass: Mapping[str, Fraction] = field(init=False, repr=False)

    def __post_init__(self):
        weights = {}
        for key, weight in self.weights.items():
            if type(weight) not in (float, int) or not math.isfinite(weight) or weight <= 0:
                raise ValueError("expected positive finite projection weight")
            weights[_id(key)] = float(weight)
        weights = dict(sorted(weights.items()))
        pins = frozenset(_id(k) for k in self.identity_anchors)
        retired = frozenset(_id(k) for k in self.superseded)
        if not (pins | retired) <= weights.keys():
            raise ValueError("unbound pin or supersession")
        traces = tuple(self.traces)
        roots = set()
        signatures = defaultdict(list)
        seal = sha256(digest([_PROCEDURE, weights, sorted(pins), sorted(retired)]).encode())
        for i, row in enumerate(traces):
            if type(row) is not ReplayTrace or row.root_id in roots:
                raise ValueError("requires distinct witnessed trajectories")
            roots.add(row.root_id)
            for key, p in zip(row.recalled_ids, row.probabilities, strict=True):
                if key not in weights:
                    raise ValueError("recall outside projection")
                signatures[key].append((i, p))
            seal.update(
                digest(
                    [
                        row.situation,
                        row.recalled_ids,
                        row.probabilities,
                        row.predicted_at,
                        row.root_id,
                        row.observed_at,
                        row.truth,
                    ]
                ).encode()
            )

        groups = defaultdict(list)
        for key, signature in signatures.items():
            groups[tuple(signature)].append(key)
        representatives, masses = {}, {}
        for group in groups.values():
            if len(group) > 1:
                leader = min(group, key=lambda k: (k not in pins, k in retired, -weights[k], k))
                representatives.update(dict.fromkeys(group, leader))
                masses[leader] = sum(Fraction(weights[k]) for k in group)

        object.__setattr__(self, "weights", MappingProxyType(weights))
        object.__setattr__(self, "identity_anchors", pins)
        object.__setattr__(self, "superseded", retired)
        object.__setattr__(self, "traces", traces)
        object.__setattr__(self, "_representative", MappingProxyType(representatives))
        object.__setattr__(self, "_group_mass", MappingProxyType(masses))
        object.__setattr__(self, "snapshot_digest", seal.hexdigest())


@dataclass(frozen=True, slots=True)
class SleepRenormalizationReceipt:
    archive_size: int
    identity_anchors_preserved: int
    suppressed_count: int
    distractor_suppression_ratio: float
    preempted: bool
    seed: int
    snapshot_digest: str
    replay_digest: str


@dataclass(frozen=True, slots=True)
class SleepResult:
    weights: Mapping[str, float]
    resonance: Mapping[str, float]
    receipt: SleepRenormalizationReceipt


def _ring(count, seed):
    """Lazy seeded Fisher-Yates. No uninterruptible copy or shuffle of the archive."""
    rng = random.Random(seed)
    swaps = {}
    for last in range(count - 1, -1, -1):
        index = rng.randrange(last + 1)
        chosen = swaps.get(index, index)
        swaps[index] = swaps.get(last, last)
        yield chosen


def _lift(mass, vote, weight, probability, truth, loss):
    # Keep exact binary input ratios up to the loss difference. A dominant
    # weight can otherwise round all remaining mass away during ablation.
    remaining = mass - weight
    without = (vote - weight * Fraction(probability)) / remaining if remaining else Fraction(1, 2)
    return (without - truth) ** 2 - loss


def renormalize(
    snapshot: SleepSnapshot,
    *,
    seed: int = 20260910,
    should_preempt: Callable[[], bool] = lambda: False,
) -> SleepResult:
    """Return a shadow proposal or the original snapshot and no partial scores.

    Positive resonance is the mean Brier loss *avoided* by including an ID.
    Unknown IDs retain their weights. Suppression is the fraction of mass lost
    within the inferred distractor set, excluding pins. The digest covers the
    frozen inputs, replay permutation and ordered binary64 scores and weights.
    """
    if type(snapshot) is not SleepSnapshot or type(seed) is not int:
        raise ValueError("expected sealed snapshot and integer seed")
    weights = snapshot.weights
    seal = sha256(digest([snapshot.snapshot_digest, seed]).encode())

    def finish(preempted, proposal, scores, count, ratio):
        seal.update(struct.pack("!?Qd", preempted, count, ratio))
        receipt = SleepRenormalizationReceipt(
            len(weights),
            len(snapshot.identity_anchors),
            count,
            ratio,
            preempted,
            seed,
            snapshot.snapshot_digest,
            seal.hexdigest(),
        )
        return SleepResult(proposal, MappingProxyType(scores), receipt)

    def abort():
        return finish(True, weights, {}, 0, 0.0)

    # The decision is about the sign of the total. Rounding each loss first
    # can erase small positive residuals when favorable and adverse trials cancel.
    totals, exposures, grouped = defaultdict(Fraction), defaultdict(int), defaultdict(Fraction)
    for index in _ring(len(snapshot.traces), seed):
        if should_preempt():
            return abort()
        row = snapshot.traces[index]
        seal.update(struct.pack("!Q", index))
        mass = vote = Fraction()
        for key, p in zip(row.recalled_ids, row.probabilities, strict=True):
            if should_preempt():
                return abort()
            weight = Fraction(weights[key])
            mass += weight
            vote += weight * Fraction(p)
        truth = row.truth
        loss = (vote / mass - truth) ** 2
        for key, p in zip(row.recalled_ids, row.probabilities, strict=True):
            if should_preempt():
                return abort()
            totals[key] += _lift(mass, vote, Fraction(weights[key]), p, truth, loss)
            exposures[key] += 1
            if key in snapshot._group_mass:
                grouped[key] += _lift(mass, vote, snapshot._group_mass[key], p, truth, loss)

    proposal, scores = {}, {}
    initial = kept = Fraction()
    count = 0
    for key, weight in weights.items():
        if should_preempt():
            return abort()
        if key in exposures:
            scores[key] = float(totals[key] / exposures[key])
        leader = snapshot._representative.get(key, key)
        suppress = key in snapshot.superseded or key != leader
        if key in exposures and grouped.get(key, totals[key]) <= 0:
            suppress = True
        if suppress and key not in snapshot.identity_anchors and weight > math.ulp(0.0):
            initial += Fraction(weight)
            weight = max(weight * 0.01, math.ulp(0.0))
            kept += Fraction(weight)
            count += 1
        proposal[key] = weight
        seal.update(struct.pack("!?dd", key in scores, scores.get(key, 0.0), weight))
    if should_preempt():
        return abort()
    return finish(
        False,
        MappingProxyType(proposal),
        scores,
        count,
        float(1 - kept / initial) if count else 0.0,
    )
