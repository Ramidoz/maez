"""Offline pointer proposals for Decision 42 / ADR 0047. Default off.

The host supplies a pre-cut incumbent order, trusted pins, a dispatcher mask
and, optionally, already admitted Phase 2B snapshots. In particular, graph
admission covers intermediate atoms: query(allowed=...) limits endpoints only.
No live activation socket, renderer, default store, model or training path.

DNS rev 2.1 §§4,10: the assigned packet is counterfactual. Score all three
equal-budget packets against the same later exit, never against exposure.
Trial registration and durable SQLite operations stay outside propose().
"""

from __future__ import annotations

from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from enum import Enum
from hashlib import sha256
from itertools import chain
import math
from statistics import fmean, pstdev
from time import time_ns
from typing import get_args

from core.cognition.self_chronology import (
    ApertureCoverage,
    EventKind,
    SelfChronologySpine,
    SelfEvent,
)
from core.dispatcher.spec import (
    CompositionHint,
    CompositionSpec,
    ExternalSource,
    SourceAvailability,
    SubstrateSource,
)
from core.memory.recall_provenance import external_untrusted
from core.memory.reconsolidation_graph import (
    HORIZONS,
    ProcessOutcome,
    ReconsolidationViewGraph,
    _id,
    _prob,
    _time,
)
from core.plastic.earned_autonomy import EarnedAutonomyRegistry
from core.plastic.retrieval_policy import PATHS, Candidate, CoEvolvingRetrievalPolicy, Context

_EVENT_KINDS = get_args(EventKind)
_ARMS = ("control", "treatment", "shuffled_layer1")
_NEUTRAL = Context(0, 0, 0)
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_MICROSECOND = timedelta(microseconds=1)
_SR_PATHS = tuple(path for path in PATHS if path.startswith("sr_"))
# memory.memory_manager.TrustTier values, without importing the live manager.
_LEGACY_TIERS = {"owner": "lived", "verified": "observed"}
_UNTRUSTED_KINDS = frozenset(source.value.lower() for source in ExternalSource) | {
    SubstrateSource.REDDIT_SOURCE.value.lower(),
    "web_tainted",
    "self_authored",
    "self_observed",
    "introspection",
    "maez_remember",
    "maez_self",
    "maez_reflection",
    "untrusted",
    "external_untrusted",
    "self_web_claim",
    "claude_tier_response",
}


def _event_ns(instant: datetime) -> int:
    """SelfEvent normalizes to aware UTC. Avoid a lossy float epoch round trip."""
    return ((instant - _EPOCH) // _MICROSECOND) * 1000


class ConsentCardRequired(PermissionError):
    """Decisions 19–21 reserve live influence even after both gates pass."""


def _shadow_only(live_applied):
    if live_applied is not False:
        raise ConsentCardRequired("consent_card_required: no live path in this bridge")


@dataclass(frozen=True, slots=True)
class ActivationCandidate:
    """One admitted pointer. No text, inferred roots, or implicit pin detection.

    As in Phase 2B, score is a control-normalized pathway z, independent
    of the optional historical exit probability. Roots are the per-atom
    authoritative_root_ids, never a view's union. () means unknown.
    occurred_at is integer UTC epoch nanoseconds, like this bridge's
    ProcessOutcome.observed_at and the registry's recorded_at_ns.
    """

    candidate_id: str
    trust_tier: str
    source_kind: str
    root_ancestry: tuple[str, ...]
    occurred_at: int
    score: float
    source: SubstrateSource = SubstrateSource.LIVED_GRAPH
    pathway: str = "lexical"
    probability: float | None = None
    pinned: bool = False
    self_event: SelfEvent | None = None
    external_untrusted: bool = False

    def __post_init__(self):
        _id(self.candidate_id)
        tier = self.trust_tier
        if isinstance(tier, str) and isinstance(tier, Enum):
            tier = tier.value
        _id(tier)
        object.__setattr__(self, "trust_tier", _LEGACY_TIERS.get(tier, tier))
        _time(self.occurred_at)
        _id(self.source_kind)
        if type(self.root_ancestry) is not tuple:
            raise ValueError("expected per-atom root tuple")
        for root in self.root_ancestry:
            _id(root)
        if (
            type(self.source) is not SubstrateSource
            or self.pathway not in PATHS
            or type(self.pinned) is not bool
            or type(self.external_untrusted) is not bool
            or (self.pinned and not self.trusted)
            or type(self.score) not in (int, float)
            or not math.isfinite(self.score)
        ):
            raise ValueError("invalid shadow candidate or identity pin")
        if self.probability is not None:
            _prob(self.probability)
        event = self.self_event
        if event is not None or self.source_kind in (*_EVENT_KINDS, "self_event"):
            if (
                type(event) is not SelfEvent
                or _event_ns(event.at) != self.occurred_at
                or (self.source_kind in _EVENT_KINDS and self.source_kind != event.kind)
            ):
                raise ValueError("missing or mismatched self-event")

    @property
    def trusted(self):
        kind = self.source_kind.lower()
        return (
            self.trust_tier in ("lived", "observed", "covenant")
            and self.source != SubstrateSource.REDDIT_SOURCE
            and kind not in _UNTRUSTED_KINDS
            and not external_untrusted(
                {
                    "source": kind,
                    "type": kind,
                    "egress_origin_class": kind,
                    "external_untrusted": self.external_untrusted,
                },
                source_kind=kind,
            )
        )

    @property
    def partition(self):
        return self.trust_tier, self.source_kind


@dataclass(frozen=True, slots=True)
class ChronologyWitness:
    trust_tier: str
    source_kind: str
    events: tuple[SelfEvent, ...]


@dataclass(frozen=True, slots=True)
class Arm:
    ids: tuple[str, ...]
    probability: float | None


@dataclass(frozen=True, slots=True)
class ActivationProposalPacket:
    control: Arm
    treatment: Arm
    coverage: ApertureCoverage
    chronology: tuple[ChronologyWitness, ...]
    distinct_root_count: int
    episode_id: str | None = None
    arm: str = "treatment"
    shuffled_layer1: Arm | None = None
    precommitted: bool = False
    paired_brier_lift: float | None = None
    swap_brier_lift: float | None = None
    state: str = "SHADOW"
    live_applied: bool = False

    def __post_init__(self):
        _shadow_only(self.live_applied)

    @property
    def selected(self) -> Arm:
        return getattr(self, self.arm)


def _arm(rows):
    votes = [c.probability for c in rows]
    p = None if None in votes else math.fsum(votes) / len(rows)
    return Arm(tuple(c.candidate_id for c in rows), p)


def _roots(rows):
    return {root for c in rows for root in c.root_ancestry}


def _chronology(rows):
    groups = {}
    for c in rows:
        if c.self_event is not None:
            groups.setdefault(c.partition, []).append(c.self_event)
    return tuple(
        ChronologyWitness(*key, SelfChronologySpine(events).events)
        for key, events in groups.items()
    )


def _graph_nominations(graph, cue_pair, allowed, movable):
    """Standardize paired mass differences within each successor horizon.

    Include unreachable and control-only endpoints in the population. A flat
    contrast has no ranking information. Only positive evidence can nominate.
    """
    horizons = getattr(graph, "horizons", HORIZONS)
    if len(horizons) > len(_SR_PATHS):
        raise ValueError("missing retrieval pathway for graph horizon")
    for horizon in range(len(horizons)):
        pathway = _SR_PATHS[horizon]
        cue, matched = (
            graph.query(key, len(allowed), allowed=allowed, horizon=horizon) for key in cue_pair
        )
        margins = dict.fromkeys(allowed, 0.0)
        for hit in matched:
            margins[hit.atom_id] = -hit.score
        for hit in cue:
            margins[hit.atom_id] += hit.score
        spread = pstdev(margins.values())
        if not spread:
            continue
        mean = fmean(margins.values())
        for hit in cue:
            margin = margins[hit.atom_id]
            if margin > 0:
                c = movable[hit.atom_id]
                yield Candidate(
                    hit.atom_id,
                    pathway,
                    (margin - mean) / spread,
                    hit.generation,
                    0.5 if c.probability is None else c.probability,
                    source=c.source,
                )


def _aperture(candidates, spec, k, coverage):
    if type(k) is not int or k < 1 or type(spec) is not CompositionSpec:
        raise ValueError("positive K and a dispatcher CompositionSpec required")
    allowed = {
        s
        for s in spec.substrate_sources
        if spec.composition_hint != CompositionHint.FRESH_ONLY
        and spec.source_availability.get(s) == SourceAvailability.EXECUTABLE_PRESENT
    }
    seen, rows = set(), []
    for c in candidates:
        if type(c) is not ActivationCandidate or c.candidate_id in seen:
            raise ValueError("one unambiguous incumbent per ID required before masking")
        seen.add(c.candidate_id)
        if c.pinned and (c.source not in allowed or len(rows) >= k):
            raise ValueError("mask or budget would drop a pinned anchor")
        if c.source in allowed:
            rows.append(c)
    # Without an upstream scan witness the only denominator we know is
    # the supplied query list. Never extrapolate that to a lifetime claim.
    if coverage is None:
        coverage = ApertureCoverage(len(seen), len(seen), len(rows))
    elif (
        type(coverage) is not ApertureCoverage
        or coverage.observed_count < len(seen)
        or (coverage.match_count is not None and coverage.match_count < len(rows))
    ):
        raise ValueError("upstream scan cannot account for these candidates")
    return rows, coverage


@dataclass(frozen=True, slots=True)
class ShadowActivationBridge:
    enabled: bool = False
    policy: CoEvolvingRetrievalPolicy | None = None
    graph: ReconsolidationViewGraph | None = None
    coder_contract: str | None = None

    def activate_live(self, *, consent_receipt=None):
        _shadow_only(True)

    def _utilities(self, rows, spec, context, cue_pair):
        movable = {
            c.candidate_id: c for c in rows if not c.pinned and c.root_ancestry and c.trusted
        }
        if len(movable) < 2:
            return {}
        if self.graph is None and self.policy is None:
            return {key: c.score for key, c in movable.items()}
        # rank() uses utility only. A missing vote abstains here and stays
        # unknown in _arm(), which prevents trial registration of that pair.
        nominations = [
            Candidate(
                key,
                c.pathway,
                c.score,
                0,
                0.5 if c.probability is None else c.probability,
                source=c.source,
            )
            for key, c in movable.items()
        ]
        if self.graph is not None:
            allowed = {key for key, c in movable.items() if c.source == SubstrateSource.LIVED_GRAPH}
            if allowed:
                if (
                    type(cue_pair) is not tuple
                    or len(cue_pair) != 2
                    or _id(cue_pair[0]) == _id(cue_pair[1])
                    or not all(self.graph.is_active(a) for a in chain(cue_pair, allowed))
                ):
                    raise ValueError("active matched cues and graph atoms required")
                nominations.extend(_graph_nominations(self.graph, cue_pair, allowed, movable))
        if self.policy is None:
            scores = {}
            for n in nominations:
                scores[n.atom_id] = max(n.z, scores.get(n.atom_id, -math.inf))
            return scores
        slots = self.policy.rank(context, nominations, k=len(movable), spec=spec)
        return {s.atom_id: s.utility for s in slots}

    def propose(
        self,
        candidates,
        spec: CompositionSpec,
        *,
        k: int,
        context: Context = _NEUTRAL,
        cue_pair=None,
        coverage: ApertureCoverage | None = None,
        live_applied=False,
    ) -> ActivationProposalPacket | None:
        """One adjacent inversion at most, testing the K boundary first.

        Scores never allocate slots across partitions. Pins and unknown
        ancestry are immovable. A short mask abstains instead of padding.
        """
        _shadow_only(live_applied)
        if self.enabled is not True:
            return None
        rows, coverage = _aperture(candidates, spec, k, coverage)
        if len(rows) < k:
            return None
        selected = rows[:k]
        control = _arm(selected)
        distinct = len(_roots(selected))
        scores = self._utilities(rows[: k + 1], spec, context, cue_pair)
        boundary = (k - 1,) if len(rows) > k else ()
        for i in chain(boundary, range(k - 1)):
            left, right = rows[i : i + 2]
            if (
                left.partition != right.partition
                or left.candidate_id not in scores
                or right.candidate_id not in scores
                or scores[left.candidate_id] >= scores[right.candidate_id]
            ):
                continue
            if i + 1 == k:
                if len(_roots([*selected[:-1], right])) != distinct:
                    continue
                selected[i] = right
            else:
                selected[i : i + 2] = right, left
            break
        return ActivationProposalPacket(
            control, _arm(selected), coverage, _chronology(rows), distinct
        )

    @contextmanager
    def trial(
        self,
        registry: EarnedAutonomyRegistry,
        version: str,
        *,
        shuffled_layer1: ShadowActivationBridge,
        k: int,
        seed: int,
        min_trials: int = 200,
        window: int = 32,
    ):
        """Preregister a serial, frozen comparison in a caller-owned registry.

        The host supplies both pre-cut histories and attests the same encoder
        and coder contract. Distinct snapshots alone cannot establish that the
        donor was actually trained on a shuffle. See the held-out fixture.
        """
        other = shuffled_layer1
        if (
            type(registry) is not EarnedAutonomyRegistry
            or type(k) is not int
            or k < 1
            or type(other) is not ShadowActivationBridge
            or any(
                b.enabled is not True
                or type(b.policy) is not CoEvolvingRetrievalPolicy
                or type(b.graph) is not ReconsolidationViewGraph
                for b in (self, other)
            )
            or self.graph is other.graph
            or self.policy is other.policy
            or _id(self.coder_contract) != other.coder_contract
        ):
            raise ValueError("two enabled, contract-matched Layer 1 snapshots required")
        prefix = f"{_id(version)}/k={k}/seed={_time(seed)}"
        with ExitStack() as locks:
            for left, right in ((self.policy, other.policy), (self.graph, other.graph)):
                a = locks.enter_context(left.frozen())
                b = locks.enter_context(right.frozen())
                if (
                    a == b
                    or left.receipt.procedure_sha256 != right.receipt.procedure_sha256
                    or left.receipt.seed != right.receipt.seed
                ):
                    raise ValueError("ineffective or incompatible Layer 1 swap")
            if self.graph.as_of != other.graph.as_of or {
                a for n in self.graph.nodes for a in n.atom_ids
            } != {a for n in other.graph.nodes for a in n.atom_ids}:
                raise ValueError("different graph cutoffs or atom pools")
            organs = (f"{prefix}/vs-control", f"{prefix}/vs-shuffled_layer1")
            for name in organs:
                registry.register(name, covenant_touch=True, min_trials=min_trials, window=window)
            experiment = _Trial(registry, organs, self, other, k, seed)
            try:
                yield experiment
            finally:
                experiment.close()


class _Trial:
    """Two native paired gates. One forecast outstanding across both or neither."""

    def __init__(self, registry, organs, real, swap, k, seed):
        self.organs = organs
        self._registry = registry
        self._layers = real, swap
        self._k = k
        self._seed = seed
        self._pending = None
        self._closed = False

    def close(self):
        self._closed = True
        if self._pending is not None:
            self._withdraw()

    def _withdraw(self):
        self._closed = True
        self._pending = None
        for name in self.organs:
            if self._registry.history(name)[-1]["state"] != "DORMANT":
                self._registry.record_violation(name, "provenance")

    @contextmanager
    def _paired_write(self):
        # Native commits are per organ. Preserve any first receipt and
        # withdraw its standing if its partner cannot commit.
        try:
            yield
        except Exception:
            self._withdraw()
            raise

    def propose(self, episode_id, candidates, spec, *, context, cue_pair, coverage=None):
        """Compute all three packets without I/O. A preview cannot be settled."""
        if self._closed:
            raise ValueError("closed or dormant trial")
        key = f"{self._seed}:{_id(episode_id)}".encode()
        arm = _ARMS[int.from_bytes(sha256(key).digest()) % len(_ARMS)]
        pool = tuple(candidates)
        # The registry knows its own witnesses only. Read the two frozen
        # Phase 2B root indices to exclude prior and outstanding training.
        if any(
            ("exit", episode_id) in layer.policy._seen
            or episode_id in layer.policy._pending
            or episode_id in layer.graph._seen
            or episode_id in layer.graph._pending
            for layer in self._layers
        ):
            raise ValueError("training execution cannot be a holdout")
        cutoff = time_ns()
        for c in pool:
            if type(c) is not ActivationCandidate:
                raise ValueError("expected incumbent candidate")
            event = c.self_event
            if (
                c.occurred_at >= cutoff
                or episode_id in c.root_ancestry
                or event is not None
                and (
                    _event_ns(event.end_at) >= cutoff
                    or event.kind == "tool_receipt"
                    and event.id == episode_id
                )
            ):
                raise ValueError("requires a pre-execution prefix")
        real, swap = (
            layer.propose(
                pool, spec, k=self._k, context=context, cue_pair=cue_pair, coverage=coverage
            )
            for layer in self._layers
        )
        if real is None or swap is None or real.control != swap.control:
            raise ValueError("no comparable masked packets")
        packet = replace(real, episode_id=episode_id, arm=arm, shuffled_layer1=swap.treatment)
        if any(getattr(packet, a).probability is None for a in _ARMS):
            raise ValueError("historical probabilities required for all three packets")
        return packet

    def forecast(self, episode_id, candidates, spec, *, context, cue_pair, coverage=None):
        """Commit both comparisons before returning any settleable forecast."""
        if self._pending is not None:
            self.close()
            raise ValueError("unsettled forecast")
        packet = self.propose(
            episode_id, candidates, spec, context=context, cue_pair=cue_pair, coverage=coverage
        )
        with self._paired_write():
            records = [
                self._registry.forecast(
                    name,
                    episode_id,
                    incumbent=baseline.probability,
                    shadow=packet.treatment.probability,
                )
                for name, baseline in zip(
                    self.organs, (packet.control, packet.shuffled_layer1), strict=True
                )
            ]
            if any(r["kind"] != "forecast" for r in records):
                raise ValueError("registry refused forecast")
        packet = replace(packet, precommitted=True, state=_joint_state(records))
        self._pending = packet, max(r["recorded_at_ns"] for r in records)
        return packet

    def observe(self, outcome: ProcessOutcome) -> ActivationProposalPacket:
        """Only a later, matching, sealed process exit can produce paired lift."""
        if self._closed or self._pending is None:
            raise ValueError("no outstanding shadow forecast")
        packet, cutoff = self._pending
        if (
            type(outcome) is not ProcessOutcome
            or outcome.execution_root_id != packet.episode_id
            or not cutoff < outcome.observed_at <= time_ns()
        ):
            self.close()
            raise ValueError("invalid prospective outcome")
        with self._paired_write():
            results = [self._registry.observe(name, outcome) for name in self.organs]
            if any(r.get("reason") == "provenance" for r in results):
                raise ValueError("registry refused outcome")
        self._pending = None
        state = _joint_state(results)
        self._closed = state == "DORMANT"
        # At graduation or pullback the final event is not the witness.
        # Compute the same per-exit metric from our immutable precommit.
        y = outcome.after(cutoff)
        loss = (packet.treatment.probability - y) ** 2
        return replace(
            packet,
            paired_brier_lift=(packet.control.probability - y) ** 2 - loss,
            swap_brier_lift=(packet.shuffled_layer1.probability - y) ** 2 - loss,
            state=state,
        )


def _joint_state(records):
    states = {r["state"] for r in records}
    if "DORMANT" in states:
        return "DORMANT"
    return "ELIGIBLE_FOR_CONSENT" if states == {"ELIGIBLE_FOR_CONSENT"} else "SHADOW"
