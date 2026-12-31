"""Offline delayed efference-copy hypotheses for a single observed clock interval.

Sept 10 developmental nervous system, Rulings 2 and 4, §G attack #11, and
docs/provenance/WITNESSED_CONSEQUENCE_V1.md apply. Spans and observations
are caller-supplied facts. Even a perfect timing match is only ATTRIBUTED.
No live hooks, store, clock reads, action vocabulary or feedback into Maez.

Supply complete observations in one provenance partition, on one aligned
seconds axis (Decisions 24/29, ADRs 0029/0034). Do not mix raw BOOTTIME,
monotonic and wall clocks, infer roots from aggregate slot occupancy, or
bridge gaps in coverage. Fit once, then query the frozen graph on new events.

Version 2 assumes exchangeable circular rotations under the null. Holm
covers the whole search including potential second hops. A contract with
too few shifts to resolve alpha / family_size admits nothing.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field, replace
from hashlib import sha256
from itertools import pairwise
import json
import math
from random import Random
from typing import ClassVar

import numpy as np

from core.learning.recognition import holm_bonferroni


LAG_BINS = tuple(pairwise((0, 2, 8, 30, 120, 600, 3600)))
_VERSION = "causal_credit_graph.v2"


def _name(value):
    return type(value) is str and bool(value.strip())


def _slot(value):
    return _name(value) or (type(value) is int and value >= 0)


def _time(value):
    # Keep the resolution of a second even with absolute epoch timestamps.
    return type(value) in (int, float) and 0 <= value < 2**52


@dataclass(frozen=True, slots=True)
class JoinRuleContract:
    """Experiment settings for attributed hypotheses. Bins are half-open seconds."""

    rule_id: str = "circular-shift-holm.v2"
    lag_bins: tuple[tuple[float, float], ...] = LAG_BINS
    n_shifts: int = 199
    alpha: float = 0.05
    multiple_testing: str = "holm_bonferroni"
    min_support: int = 12
    min_attributable_fraction: float = 0.0
    hop_attenuation: float = 1.0
    seed: int = 20260910
    lower_bound: float = 0.4
    upper_bound: float = 0.6

    def __post_init__(self):
        fractions = (
            self.alpha,
            self.min_attributable_fraction,
            self.hop_attenuation,
            self.lower_bound,
            self.upper_bound,
        )
        if (
            not _name(self.rule_id)
            or self.multiple_testing != "holm_bonferroni"
            or type(self.seed) is not int
            or type(self.n_shifts) is not int
            or self.n_shifts < 19
            or type(self.min_support) is not int
            or self.min_support < 2
            or any(type(v) not in (int, float) or not 0 <= v <= 1 for v in fractions)
            or not 0 < self.alpha < 1
            or self.lower_bound >= self.upper_bound
            or type(self.lag_bins) is not tuple
            or not self.lag_bins
        ):
            raise ValueError("invalid join rule")
        last = 0
        for bounds in self.lag_bins:
            if (
                type(bounds) is not tuple
                or len(bounds) != 2
                or not all(map(_time, bounds))
                or not last <= bounds[0] < bounds[1]
            ):
                raise ValueError("expected ordered disjoint lag bins")
            last = bounds[1]


@dataclass(frozen=True, slots=True)
class ActionSpan:
    """Lag starts at onset. An effect can arrive during execution."""

    action_type: str | int
    start_s: float
    end_s: float
    execution_root_id: str

    def __post_init__(self):
        if (
            not _slot(self.action_type)
            or not _name(self.execution_root_id)
            or not _time(self.start_s)
            or not _time(self.end_s)
            or self.end_s < self.start_s
        ):
            raise ValueError("invalid action span")


@dataclass(frozen=True, slots=True)
class EffectObservation:
    """One sensor-native event or outcome. Signed magnitude never weights a vote."""

    effect_type: str
    effect_at_s: float
    delta: float | None = None

    def __post_init__(self):
        if not _name(self.effect_type) or not _time(self.effect_at_s):
            raise ValueError("invalid effect")
        if self.delta is not None and (
            type(self.delta) not in (int, float) or not math.isfinite(self.delta)
        ):
            raise ValueError("invalid effect delta")


def _distinct_actions(actions):
    by_root = {}
    for action in actions:
        if by_root.setdefault(action.execution_root_id, action) != action:
            raise ValueError("conflicting execution root")
    return by_root.values()


@dataclass(frozen=True, slots=True)
class CreditEdge:
    """One lag test. A second hop names its specific first edge by index."""

    source_type: str | int
    effect_type: str
    lag_bin: tuple[float, float]
    parent: int | None
    trials: int
    support: int
    placebo_hits: tuple[int, ...]
    inside: int
    outside: int
    duration_s: float
    peak_s: int | None
    peak_events: int

    @property
    def p_effect(self) -> float:
        return self.support / self.trials

    @property
    def p_baseline(self) -> float:
        return sum(self.placebo_hits) / (len(self.placebo_hits) * self.trials)

    @property
    def lift(self) -> float:
        return self.p_effect / self.p_baseline if self.p_baseline else math.inf

    @property
    def p_value(self) -> float:
        """One-sided rotation rank for this edge only, counting ties against it."""
        rank = 1 + sum(hits >= self.support for hits in self.placebo_hits)
        return rank / (len(self.placebo_hits) + 1)

    @property
    def attributable_fraction(self) -> float:
        """Estimated share of individual events above background in this bin."""
        return self.score()

    def score(self, lag_s: float | None = None) -> float:
        """Calibrate on event counts in a certified bin or its dominant second.

        Unlike the binary window test, count every distinct impulse. Estimate
        background intensity from time outside the trial windows, with a half
        event of smoothing. Assumes stationary additive background. Overlap,
        common drivers and changes of regime can violate this assumption.
        """
        lo, hi = self.lag_bin
        width, events = hi - lo, self.inside
        background_rate = (self.outside + 0.5) / (self.duration_s - width * self.trials)
        if lag_s is not None:
            if not lo <= lag_s < hi:
                return 0.0
            if self.peak_s is not None:
                if int(lag_s) == self.peak_s:
                    width, events = 1, self.peak_events
                else:
                    width, events = width - 1, events - self.peak_events
        return max(0.0, 1 - background_rate * width * self.trials / events) if events else 0.0

    def _validate(self, contract, duration):
        minimum = contract.min_support
        counts = (self.trials, self.support, self.inside, self.outside, self.peak_events)
        if (
            not _slot(self.source_type)
            or not _name(self.effect_type)
            or self.source_type == self.effect_type
            or self.lag_bin not in contract.lag_bins
            or not all(map(_time, self.lag_bin))
            or self.duration_s != duration
            or type(self.placebo_hits) is not tuple
            or len(self.placebo_hits) != contract.n_shifts
            or any(type(v) is not int or v < 0 for v in (*counts, *self.placebo_hits))
        ):
            raise ValueError("invalid edge evidence")
        lo, hi = self.lag_bin
        if (
            not minimum <= self.support <= self.trials
            or self.inside < self.support
            or self.trials * (hi - lo) >= duration
            or max(self.placebo_hits) > self.trials
            or self.attributable_fraction <= contract.min_attributable_fraction
        ):
            raise ValueError("uncertified edge")
        if self.peak_s is None:
            if self.peak_events:
                raise ValueError("missing peak")
        elif (
            type(self.peak_s) is not int
            or not all(float(v).is_integer() for v in self.lag_bin)
            or not lo <= self.peak_s < hi
            or not minimum <= self.peak_events <= self.inside < 2 * self.peak_events
        ):
            raise ValueError("invalid delay peak")


@dataclass(frozen=True, slots=True)
class Candidate:
    execution_root_id: str
    path: tuple[str | int, ...]
    lags_s: tuple[float, ...]
    score: float


@dataclass(frozen=True, slots=True)
class Attribution:
    """The unexplained residual includes unknown causes, even at probability one."""

    candidates: tuple[Candidate, ...]
    join_rule_version: str
    graph_digest: str
    lower_bound: float
    upper_bound: float
    provenance: ClassVar[str] = "attributed"

    @property
    def p_reafferent(self) -> float:
        # Competing explanations can share the same evidence. Do not add them.
        return self.candidates[0].score if self.candidates else 0.0

    @property
    def p_exafferent(self) -> float:
        return 1 - self.p_reafferent

    @property
    def status(self) -> str:
        if not self.candidates:
            return "exafferent_unexplained"
        if self.p_reafferent >= self.upper_bound:
            return "reafferent"
        if self.p_reafferent <= self.lower_bound:
            return "exafferent"
        return "ambiguous"


def _windows(starts, lag_bin, duration):
    """Greedy, disjoint, fully observed [lo, hi) windows, selected blind to hits."""
    lo, hi = lag_bin
    last_end = 0
    for t in starts:
        if t + hi > duration:
            break
        if t + lo >= last_end:
            yield t + lo, t + hi
            last_end = t + hi


def _rotations(times, windows, duration, offsets, *, strict_start):
    """Rotate a whole train by each uniform continuous offset.

    Shifting the query windows backwards over two copies is equivalent to
    sorting each rotated train, without allocating shifts x events storage.
    """
    train = np.asarray(times, dtype=float)
    doubled = np.concatenate((train - duration, train))
    lo, hi = np.asarray(windows, dtype=float).T
    side = "right" if strict_start else "left"
    # Bound scratch storage even when the Holm family needs many rotations.
    batch = max(1, 131072 // len(windows))
    for i in range(0, len(offsets), batch):
        shift = offsets[i : i + batch, None]
        left = doubled.searchsorted(lo - shift, side=side)
        right = doubled.searchsorted(hi - shift)
        yield from np.count_nonzero(left < right, axis=1).tolist()


def _phase_collision(times, windows, duration, contract, *, strict_start):
    """Also challenge a unique rotation win with phase-aligned controls.

    Uniform draws can miss a narrow cron phase, especially if coverage
    cuts a cycle short. Rotate by observed recurrence lags with continuous
    jitter inside the tested bin. Try both the observation circle and a
    circle closed by one typical inter-event gap. A different phase that
    reproduces every occupied window vetoes attribution. These targeted
    controls can only veto, never improve the uniform permutation rank.
    """
    train = np.asarray(times, dtype=float)
    lo, hi = np.asarray(windows, dtype=float).T
    side = "right" if strict_start else "left"
    width = hi[0] - lo[0]
    rng = Random(contract.seed)
    # Include the half-turn even when the train is longer than the budget.
    indices = np.linspace(1, len(train) // 2, min(len(train) // 2, contract.n_shifts), dtype=int)
    span = train[-1] - train[0] + np.median(np.diff(train))
    for i in indices:
        lag = train[i] - train[0]
        for circumference in (duration, span):
            if min(lag, circumference - lag) < width:
                continue
            offset = lag + rng.uniform(-width / 2, width / 2)
            origin = 0 if circumference == duration else train[0]
            shifted = np.sort((train - origin + offset) % circumference + origin)
            if np.all(shifted.searchsorted(lo, side=side) < shifted.searchsorted(hi)):
                return True
    return False


def _discover(source, starts, targets, duration, contract, offsets, *, parent=None, root=None):
    minimum = contract.min_support
    for lag_bin in contract.lag_bins:
        windows = list(_windows(starts, lag_bin, duration))
        trials = len(windows)
        if trials < minimum or trials * (lag_bin[1] - lag_bin[0]) >= duration:
            continue
        # Action onset may coincide with an effect. Two co-sensed changes
        # alone supply no order for a second hop (self_chronology.py).
        lower = bisect_right if parent is not None and lag_bin[0] == 0 else bisect_left
        for target, times in targets.items():
            if target in (source, root):
                continue
            hits = []
            occupied = []
            counts = Counter()
            votes = Counter()
            for lo, hi in windows:
                left, right = lower(times, lo), bisect_left(times, hi)
                if left < right:
                    hits.append(times[left])
                    occupied.append((lo, hi))
                    seconds = [int(lag_bin[0]) + int(t - lo) for t in times[left:right]]
                    counts.update(seconds)
                    votes.update(set(seconds))
            if len(hits) < minimum:
                continue
            # Only refine the probability when a majority of the observed
            # mass is in one second and supported by distinct trial windows.
            # No individual second can admit a new edge.
            inside = counts.total()
            peak = max(counts, key=counts.get)
            # Fractional boundaries cannot support whole-second refinement.
            if (
                not all(float(v).is_integer() for v in lag_bin)
                or counts[peak] * 2 <= inside
                or votes[peak] < minimum
            ):
                peak = None

            strict = lower is bisect_right
            edge = CreditEdge(
                source,
                target,
                lag_bin,
                parent,
                trials,
                len(hits),
                (),
                inside,
                len(times) - inside,
                duration,
                peak,
                counts[peak] if peak is not None else 0,
            )
            if edge.attributable_fraction <= contract.min_attributable_fraction:
                continue
            controls = _rotations(times, windows, duration, offsets, strict_start=strict)
            edge = replace(edge, placebo_hits=tuple(controls))
            if edge.p_value <= contract.alpha and not _phase_collision(
                times, occupied, duration, contract, strict_start=strict
            ):
                # One intermediate onset per supporting root, never an invented action.
                yield edge, hits


def _holm(edges, family_size, contract):
    """Conservatively assign p=1 to every omitted test, including untried hops.

    A path needs both links. Using the larger p-value means a child can
    never outrank its parent. Replaying on the survivors with the same
    family size preserves the step-down thresholds.
    """
    if not edges or 1 / (contract.n_shifts + 1) > contract.alpha / family_size:
        return ()
    pvalues = dict.fromkeys(range(family_size), 1.0)
    for i, edge in enumerate(edges):
        p = edge.p_value
        if edge.parent is not None:
            p = max(p, pvalues[edge.parent])
        pvalues[i] = p
    decisions = holm_bonferroni(pvalues, alpha=contract.alpha)
    kept = []
    indices = {}
    for i, edge in enumerate(edges):
        if decisions[i]:
            indices[i] = len(kept)
            if edge.parent is not None:
                edge = replace(edge, parent=indices[edge.parent])
            kept.append(edge)
    return tuple(kept)


@dataclass(frozen=True, slots=True)
class CausalCreditGraph:
    """Batch-only, deterministic shadow model. No live observation or update path."""

    start_s: float
    end_s: float
    contract: JoinRuleContract
    family_size: int
    edges: tuple[CreditEdge, ...]
    graph_digest: str = field(init=False)

    @property
    def join_rule_version(self) -> str:
        return self.contract.rule_id

    @property
    def min_support(self) -> int:
        return self.contract.min_support

    @classmethod
    def fit(
        cls,
        actions: Iterable[ActionSpan],
        effects: Iterable[EffectObservation],
        *,
        start_s: float,
        end_s: float,
        contract: JoinRuleContract | None = None,
        min_support: int | None = None,
    ) -> CausalCreditGraph:
        """Fit on caller-declared continuous coverage [start_s, end_s)."""
        _check_interval(start_s, end_s)
        if contract is None:
            contract = (
                JoinRuleContract()
                if min_support is None
                else JoinRuleContract(min_support=min_support)
            )
        elif not isinstance(contract, JoinRuleContract) or min_support is not None:
            raise ValueError("supply one join rule or a minimum support, not both")
        sources = defaultdict(list)
        for a in _distinct_actions(actions):
            if not start_s <= a.start_s < end_s or a.end_s > end_s:
                raise ValueError("action outside coverage")
            sources[a.action_type].append(a.start_s - start_s)
        observed = defaultdict(set)
        for e in effects:
            if not start_s <= e.effect_at_s < end_s:
                raise ValueError("effect outside coverage")
            observed[e.effect_type].add(e.effect_at_s - start_s)
        targets = {
            name: sorted(times)
            for name, times in sorted(observed.items())
            if len(times) >= contract.min_support
        }
        duration = end_s - start_s
        # Count the search before testing for any effects. Every eligible
        # first hop reserves all its possible continuations, even when its
        # observed support is too low to try them.
        family_size = 0
        for source, starts in sources.items():
            starts.sort()
            n_targets = len(targets.keys() - {source})
            for bounds in contract.lag_bins:
                trials = sum(1 for _ in _windows(starts, bounds, duration))
                if trials >= contract.min_support and trials * (bounds[1] - bounds[0]) < duration:
                    family_size += n_targets * (1 + (n_targets - 1) * len(contract.lag_bins))
        if not family_size or 1 / (contract.n_shifts + 1) > contract.alpha / family_size:
            return cls(start_s, end_s, contract, family_size, ())
        rng = Random(contract.seed)
        offsets = np.array([rng.random() * duration for _ in range(contract.n_shifts)])
        edges = []
        for source in sorted(sources, key=lambda s: (type(s).__name__, s)):
            for first, hits in _discover(
                source, sources[source], targets, duration, contract, offsets
            ):
                parent = len(edges)
                edges.append(first)
                for second, _ in _discover(
                    first.effect_type,
                    hits,
                    targets,
                    duration,
                    contract,
                    offsets,
                    parent=parent,
                    root=source,
                ):
                    edges.append(second)
        return cls(start_s, end_s, contract, family_size, _holm(edges, family_size, contract))

    def attribute_effect(
        self,
        effect: EffectObservation,
        recent_actions: Iterable[ActionSpan],
        *,
        recent_effects: Iterable[EffectObservation] = (),
    ) -> Attribution:
        """Rank actual onset witnesses. No intermediate observation, no second hop."""
        now = effect.effect_at_s
        if now < self.end_s:
            raise ValueError("query precedes the end of training coverage")
        actions = defaultdict(list)
        for a in _distinct_actions(recent_actions):
            if a.start_s <= now:
                actions[a.action_type].append(a)
        intermediates = defaultdict(list)
        for e in recent_effects:
            if e.effect_at_s < now:
                intermediates[e.effect_type].append(e.effect_at_s)
        for times in intermediates.values():
            times.sort()
        matches = []
        for edge in self.edges:
            if edge.effect_type != effect.effect_type:
                continue
            first = edge if edge.parent is None else self.edges[edge.parent]
            for a in actions[first.source_type]:
                path = (a.action_type, first.effect_type)
                if edge.parent is None:
                    lags = (now - a.start_s,)
                    score = first.score(lags[0])
                else:
                    # Use the first onset in the root's window, just as in
                    # training. Never select a later one to fit the outcome.
                    times = intermediates[edge.source_type]
                    i = bisect_left(times, a.start_s + first.lag_bin[0])
                    if i == len(times):
                        continue
                    at = times[i]
                    lags = (at - a.start_s, now - at)
                    path += (edge.effect_type,)
                    score = (
                        first.score(lags[0]) * edge.score(lags[1]) * self.contract.hop_attenuation
                    )
                if score > 0:
                    matches.append(Candidate(a.execution_root_id, path, lags, score))
        matches.sort(key=lambda c: (-c.score, c.execution_root_id, c.path, c.lags_s))
        return Attribution(
            tuple(matches),
            self.join_rule_version,
            self.graph_digest,
            self.contract.lower_bound,
            self.contract.upper_bound,
        )

    def _payload(self) -> bytes:
        return json.dumps(
            dict(
                version=_VERSION,
                start_s=self.start_s,
                end_s=self.end_s,
                contract=asdict(self.contract),
                family_size=self.family_size,
                edges=[asdict(e) for e in self.edges],
            ),
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode()

    def save_state(self) -> bytes:
        """Canonical aggregates only. Caller owns storage. The seal detects damage."""
        return self._payload() + bytes.fromhex(self.graph_digest)

    @classmethod
    def load_state(cls, state: bytes) -> CausalCreditGraph:
        if type(state) is not bytes or sha256(state[:-32]).digest() != state[-32:]:
            raise ValueError("invalid checkpoint digest")
        try:
            packet = json.loads(state[:-32])
            if packet.pop("version") != _VERSION:
                raise ValueError("unknown graph version")
            rule = packet.pop("contract")
            rule["lag_bins"] = tuple(tuple(bounds) for bounds in rule["lag_bins"])
            contract = JoinRuleContract(**rule)
            edges = []
            for row in packet.pop("edges"):
                row["lag_bin"] = tuple(row["lag_bin"])
                row["placebo_hits"] = tuple(row["placebo_hits"])
                edges.append(CreditEdge(**row))
            graph = cls(contract=contract, edges=tuple(edges), **packet)
            if graph.save_state() != state:
                raise ValueError("noncanonical checkpoint")
            return graph
        except (AttributeError, KeyError, TypeError, OverflowError) as exc:
            raise ValueError("invalid checkpoint schema") from exc

    def __post_init__(self):
        _check_interval(self.start_s, self.end_s)
        if (
            type(self.edges) is not tuple
            or not isinstance(self.contract, JoinRuleContract)
            or type(self.family_size) is not int
            or self.family_size < len(self.edges)
        ):
            raise ValueError("invalid graph contract or family")
        seen = set()
        for i, edge in enumerate(self.edges):
            edge._validate(self.contract, self.end_s - self.start_s)
            key = (edge.parent, edge.source_type, edge.effect_type, edge.lag_bin)
            if key in seen:
                raise ValueError("duplicate edge")
            seen.add(key)
            if edge.parent is not None:
                if type(edge.parent) is not int or not 0 <= edge.parent < i:
                    raise ValueError("invalid parent")
                first = self.edges[edge.parent]
                if (
                    first.parent is not None
                    or first.effect_type != edge.source_type
                    or first.source_type == edge.effect_type
                    or edge.trials > first.support
                ):
                    raise ValueError("invalid causal path")
        if _holm(self.edges, self.family_size, self.contract) != self.edges:
            raise ValueError("uncorrected graph edges")
        object.__setattr__(self, "graph_digest", sha256(self._payload()).hexdigest())


def _check_interval(start, end):
    if not (_time(start) and _time(end) and start < end):
        raise ValueError("invalid observation interval")
