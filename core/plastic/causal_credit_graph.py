"""Offline delayed efference-copy hypotheses for a single observed clock interval.

Sept 10 developmental nervous system, Ruling 2 and §G attack #11, and
docs/provenance/WITNESSED_CONSEQUENCE_V1.md apply. Spans and observations
are caller-supplied facts. Even a perfect timing match is only ATTRIBUTED.
No live hooks, store, clock reads, action vocabulary or feedback into Maez.

Supply complete observations in one provenance partition, on one aligned
seconds axis (Decisions 24/29, ADRs 0029/0034). Do not mix raw BOOTTIME,
monotonic and wall clocks, infer roots from aggregate slot occupancy, or
bridge gaps in coverage. Fit once, then query the frozen graph on new events.

Version 1 uses six half-open bins and a fixed 20-way circular rank test.
The per-edge rank assumes exchangeable rotations under the null. It does
not control the chance of any false discovery over an entire graph.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from hashlib import sha256
from itertools import pairwise
import json
import math
from typing import ClassVar


LAG_BINS = tuple(pairwise((0, 2, 8, 30, 120, 600, 3600)))
_SHIFTS = 19
_ATTENUATION = 0.75
_VERSION = "causal_credit_graph.v1"


def _name(value):
    return type(value) is str and bool(value.strip())


def _slot(value):
    return _name(value) or (type(value) is int and value >= 0)


def _time(value):
    # Keep the resolution of a second even with absolute epoch timestamps.
    return type(value) in (int, float) and 0 <= value < 2**52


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
    lag_bin: tuple[int, int]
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
        return sum(self.placebo_hits) / (_SHIFTS * self.trials)

    @property
    def lift(self) -> float:
        return self.p_effect / self.p_baseline if self.p_baseline else math.inf

    @property
    def p_value(self) -> float:
        """One-sided rotation rank for this edge only, counting ties against it."""
        rank = 1 + sum(hits >= self.support for hits in self.placebo_hits)
        return rank / (_SHIFTS + 1)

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

    def _passes(self, minimum):
        # Rank alone can select a tiny fluctuation when scanning many bins.
        # Require at least twice the shifted hit rate as well as replication.
        return (
            self.support >= minimum
            and self.p_value <= 0.05
            and self.lift >= 2
            and self.attributable_fraction > 0
        )

    def _validate(self, minimum, duration):
        counts = (self.trials, self.support, self.inside, self.outside, self.peak_events)
        if (
            not _slot(self.source_type)
            or not _name(self.effect_type)
            or self.source_type == self.effect_type
            or self.lag_bin not in LAG_BINS
            or any(type(v) is not int for v in self.lag_bin)
            or self.duration_s != duration
            or type(self.placebo_hits) is not tuple
            or len(self.placebo_hits) != _SHIFTS
            or any(type(v) is not int or v < 0 for v in (*counts, *self.placebo_hits))
        ):
            raise ValueError("invalid edge evidence")
        lo, hi = self.lag_bin
        if (
            not minimum <= self.support <= self.trials
            or self.inside < self.support
            or self.trials * (hi - lo) >= duration
            or not self._passes(minimum)
        ):
            raise ValueError("uncertified edge")
        if self.peak_s is None:
            if self.peak_events:
                raise ValueError("missing peak")
        elif (
            type(self.peak_s) is not int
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
        return "reafferent" if self.p_reafferent >= 0.5 else "exafferent"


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


def _periodic(times, end_s):
    # Even a partial final cycle can produce a unique rotation winner.
    # Allow for the rounding of both ends of each interarrival interval.
    period = (times[-1] - times[0]) / (len(times) - 1)
    tolerance = 2 * math.ulp(end_s)
    return all(abs(b - a - period) <= tolerance for a, b in pairwise(times))


def _discover(source, starts, targets, duration, minimum, *, parent=None, root=None):
    for lag_bin in LAG_BINS:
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
            counts = Counter()
            votes = Counter()
            for lo, hi in windows:
                left, right = lower(times, lo), bisect_left(times, hi)
                if left < right:
                    hits.append(times[left])
                    seconds = [lag_bin[0] + int(t - lo) for t in times[left:right]]
                    counts.update(seconds)
                    votes.update(set(seconds))
            if len(hits) < minimum:
                continue
            # Only refine the probability when a majority of the observed
            # mass is in one second and supported by distinct trial windows.
            # No individual second can admit a new edge.
            inside = counts.total()
            peak = max(counts, key=counts.get)
            if counts[peak] * 2 <= inside or votes[peak] < minimum:
                peak = None

            # Rotate one intact target train by k/20 turns. Only controls
            # wrap. Use the exact same windows, censoring and denominator.
            controls = []
            for k in range(1, _SHIFTS + 1):
                offset = k * duration / (_SHIFTS + 1)
                shifted = sorted((t + offset) % duration for t in times)
                controls.append(
                    sum(lower(shifted, lo) < bisect_left(shifted, hi) for lo, hi in windows)
                )
            edge = CreditEdge(
                source,
                target,
                lag_bin,
                parent,
                trials,
                len(hits),
                tuple(controls),
                inside,
                len(times) - inside,
                duration,
                peak,
                counts[peak] if peak is not None else 0,
            )
            if edge._passes(minimum):
                # One intermediate onset per supporting root, never an invented action.
                yield edge, hits


@dataclass(frozen=True, slots=True)
class CausalCreditGraph:
    """Batch-only, deterministic shadow model. No live observation or update path."""

    start_s: float
    end_s: float
    min_support: int
    edges: tuple[CreditEdge, ...]

    @classmethod
    def fit(
        cls,
        actions: Iterable[ActionSpan],
        effects: Iterable[EffectObservation],
        *,
        start_s: float,
        end_s: float,
        min_support: int = 12,
    ) -> CausalCreditGraph:
        """Fit on caller-declared continuous coverage [start_s, end_s)."""
        _check_interval(start_s, end_s, min_support)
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
        targets = {}
        for name, times in sorted(observed.items()):
            ordered = sorted(times)
            if len(ordered) >= min_support and not _periodic(ordered, end_s):
                targets[name] = ordered
        duration = end_s - start_s
        edges = []
        for source in sorted(sources, key=lambda s: (type(s).__name__, s)):
            for first, hits in _discover(
                source, sorted(sources[source]), targets, duration, min_support
            ):
                parent = len(edges)
                edges.append(first)
                for second, _ in _discover(
                    first.effect_type,
                    hits,
                    targets,
                    duration,
                    min_support,
                    parent=parent,
                    root=source,
                ):
                    edges.append(second)
        return cls(start_s, end_s, min_support, tuple(edges))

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
                    score = first.score(lags[0]) * edge.score(lags[1]) * _ATTENUATION
                if score > 0:
                    matches.append(Candidate(a.execution_root_id, path, lags, score))
        matches.sort(key=lambda c: (-c.score, c.execution_root_id, c.path, c.lags_s))
        return Attribution(tuple(matches))

    def save_state(self) -> bytes:
        """Canonical aggregates only. Caller owns storage. The seal detects damage."""
        data = json.dumps(
            {"version": _VERSION, **asdict(self)},
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
        return data + sha256(data).digest()

    @classmethod
    def load_state(cls, state: bytes) -> CausalCreditGraph:
        if type(state) is not bytes or sha256(state[:-32]).digest() != state[-32:]:
            raise ValueError("invalid checkpoint digest")
        try:
            packet = json.loads(state[:-32])
            if packet.pop("version") != _VERSION:
                raise ValueError("unknown graph version")
            edges = []
            for row in packet.pop("edges"):
                row["lag_bin"] = tuple(row["lag_bin"])
                row["placebo_hits"] = tuple(row["placebo_hits"])
                edges.append(CreditEdge(**row))
            graph = cls(edges=tuple(edges), **packet)
            if graph.save_state() != state:
                raise ValueError("noncanonical checkpoint")
            return graph
        except (AttributeError, KeyError, TypeError, OverflowError) as exc:
            raise ValueError("invalid checkpoint schema") from exc

    def __post_init__(self):
        _check_interval(self.start_s, self.end_s, self.min_support)
        if type(self.edges) is not tuple:
            raise ValueError("expected immutable edges")
        seen = set()
        for i, edge in enumerate(self.edges):
            edge._validate(self.min_support, self.end_s - self.start_s)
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


def _check_interval(start, end, minimum):
    if not (_time(start) and _time(end) and start < end):
        raise ValueError("invalid observation interval")
    if type(minimum) is not int or minimum < 2:
        raise ValueError("invalid minimum support")
