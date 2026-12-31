"""Shadow contextual pointer policy (Decisions 23, 27, 32, 42).

Compare control-normalized nominations, never exposure counters. Learn the
conditional Brier lift of including a pathway, independently of the brain.
The caller supplies admitted pre-cutoff nominations and native ledger snapshots.
No default stores, live ranking, testimony-to-transition training or rewards.

Experimental adaptations of CoEvo-Mem (2608.01739) and AdaMem (2612.38351).
Rev 2.1 §4 keeps the learned arm strictly counterfactual.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from hashlib import sha256
import math
from pathlib import Path

import numpy as np

from core.dispatcher.spec import CompositionSpec, SourceAvailability, SubstrateSource
from core.memory.reconsolidation_graph import (
    ProcessOutcome,
    RebuildReceipt,
    ReconsolidationViewGraph,
    _ShadowState,
    _id,
    _mutable,
    _prob,
    _time,
)
from core.plastic.belief_ledger import Claim
from core.plastic.meaning_ledger import MeaningSnapshot, cue_key
from core.plastic.memory_experiment_reader import digest

PATHS = ("sr_short", "sr_medium", "sr_long", "lexical", "recency", "associative_weaver")
_INDEX = {path: i for i, path in enumerate(PATHS)}
_WIDTH = 1024
_PROCEDURE = sha256(Path(__file__).read_bytes()).hexdigest()
_CONTRACT = "v1:binary-exit;equal-budget-LOO;control-z;context-RFF;mean-packet"
# Temporary bandwidth, normalized LMS step and logit temperature.
_BANDWIDTH = 0.5
_STEP = 0.08
_TEMPERATURE = 0.04


@dataclass(frozen=True, slots=True)
class Context:
    situation: float
    body: float
    rhythm: float

    def __post_init__(self):
        if not all(
            math.isfinite(x) and -1 <= x <= 1 for x in (self.situation, self.body, self.rhythm)
        ):
            raise ValueError("expected normalized finite context")


@dataclass(frozen=True, slots=True)
class Candidate:
    atom_id: str
    pathway: str
    z: float
    generation: int
    probability: float
    external_untrusted: bool = False
    source: SubstrateSource = SubstrateSource.LIVED_GRAPH

    def __post_init__(self):
        _id(self.atom_id)
        _time(self.generation)
        _prob(self.probability)
        if (
            self.pathway not in _INDEX
            or not math.isfinite(self.z)
            or type(self.external_untrusted) is not bool
            or not isinstance(self.source, SubstrateSource)
        ):
            raise ValueError("invalid nomination")


@dataclass(frozen=True, slots=True)
class Slot:
    atom_id: str
    pathway: str
    generation: int
    policy_generation: int
    probability: float
    utility: float
    external_untrusted: bool
    source: SubstrateSource


@dataclass(frozen=True, slots=True)
class Forecast:
    at: int
    context: Context
    packet: tuple[Slot, ...]
    probability: float
    without: tuple[float | None, ...]


@dataclass(frozen=True, slots=True)
class Epoch:
    graph_wake: str
    policy_sleep: str
    graph_after: str


class CoEvolvingRetrievalPolicy(_ShadowState):
    """One conservative zero-initialized linear head per contextual pathway.

    Fixed random Fourier features give a small nonlinear contextual bandit.
    Credit measures loss differences on *packets*. Neither visibility nor a
    successful retrieval by itself is a training example.
    """

    def __init__(self, *, seed=0):
        super().__init__(seed)
        rng = np.random.default_rng(seed)
        self._basis = rng.normal(size=(_WIDTH, 3)) / _BANDWIDTH
        self._phase = rng.uniform(0, 2 * math.pi, _WIDTH)
        self._weights = np.zeros((len(PATHS), _WIDTH))
        self._pending = {}
        self._beliefs = {}
        self._as_of = 0
        self._seen = set()
        self._updates = []
        self._corrections = {}
        self._meaning_seq = 0

    @property
    def parameter_count(self):
        return self._weights.size

    @property
    def receipt(self):
        bounds = (self._updates[0][0], self._updates[-1][0]) if self._updates else ()
        return RebuildReceipt(self.generation, _PROCEDURE, bounds, _CONTRACT, self._seed)

    def _features(self, context):
        x = (context.situation, context.body, context.rhythm)
        return np.cos(self._basis @ x + self._phase) * math.sqrt(2 / _WIDTH)

    def rank(
        self,
        context,
        candidates,
        *,
        k,
        spec: CompositionSpec | None = None,
        cue=None,
        scope="standing",
    ):
        """Select and order unique pointers within an optional ADR 0047 source mask.

        Refuse a short budget rather than padding with duplicate or unauthorized
        pointers. Ranking never emits a prediction, grants authority or trains.
        """
        if type(k) is not int or k < 1 or type(context) is not Context:
            raise ValueError("invalid budget or context")
        pool = tuple(candidates)
        tainted = {c.atom_id for c in pool if c.external_untrusted}
        if spec is not None:
            allowed = {
                s
                for s in spec.substrate_sources
                if spec.source_availability.get(s) == SourceAvailability.EXECUTABLE_PRESENT
            }
            pool = tuple(c for c in pool if c.source in allowed)
        with self._lock:
            scores = (self._weights @ self._features(context) / _TEMPERATURE).tolist()
            key = digest([scope, cue_key(cue)]) if cue else None
            _, binding, rejected = self._corrections.get(key, (0, None, ()))
            ranked = []
            for c in pool:
                if c.atom_id in rejected:
                    continue
                untrusted = c.atom_id in tainted
                utility = c.z + scores[_INDEX[c.pathway]]
                if untrusted:
                    utility = min(0.0, utility)
                ranked.append((c.atom_id == binding and not untrusted, utility, c))
            ranked.sort(key=lambda item: item[:2], reverse=True)
            selected = {}
            for _, utility, c in ranked:
                if c.atom_id not in selected:
                    selected[c.atom_id] = Slot(
                        c.atom_id,
                        c.pathway,
                        c.generation,
                        self.generation,
                        c.probability,
                        utility,
                        c.atom_id in tainted,
                        c.source,
                    )
                    if len(selected) == k:
                        return tuple(selected.values())
        raise ValueError("insufficient distinct eligible pointers")

    @_mutable
    def predict(self, root, at, context, candidates, *, k, spec=None, cue=None, scope="standing"):
        """Seal the full and every feasible leave-one-out forecast before the exit."""
        if _time(at) < self._as_of or _id(root) in self._pending or ("exit", root) in self._seen:
            raise ValueError("repeated or backdated execution root")
        pool = tuple(candidates)

        def forecast(items):
            packet = self.rank(context, items, k=k, spec=spec, cue=cue, scope=scope)
            return packet, sum(s.probability for s in packet) / k

        packet, probability = forecast(pool)
        # A withdrawal can remove the only taint marker for a duplicate ID.
        # Do not train on a mixed-source contrast in either direction.
        tainted = {c.atom_id for c in pool if c.external_untrusted}
        blocked = {c.pathway for c in pool if c.atom_id in tainted}
        exposed = (
            {s.pathway for s in packet} if not any(s.external_untrusted for s in packet) else set()
        )
        without = []
        for path in PATHS:
            if path in blocked or path not in exposed:
                without.append(None)
                continue
            try:
                counterfactual, pred = forecast(c for c in pool if c.pathway != path)
                if any(s.atom_id in tainted for s in counterfactual):
                    pred = None
            except ValueError:
                # No equal-budget counterfactual, hence unknown utility.
                pred = None
            without.append(pred)
        ticket = Forecast(at, context, packet, probability, tuple(without))
        self._pending[root] = ticket
        return ticket

    @_mutable
    def update(self, outcome):
        """One witnessed forecast per execution root. No caller-supplied scalar reward."""
        if type(outcome) is not ProcessOutcome or outcome.execution_root_id not in self._pending:
            raise ValueError("missing prospective packet")
        root = outcome.execution_root_id
        ticket = self._pending[root]
        y = outcome.after(ticket.at)
        if outcome.observed_at < self._as_of:
            raise ValueError("backdated exit")
        credit = self._learn(root, "exit", ticket.context, ticket.probability, ticket.without, y)
        self._as_of = outcome.observed_at
        del self._pending[root]
        return credit

    @_mutable
    def predict_belief(self, context, candidate, prior):
        """Bind the contributing nomination before the first verification."""
        if (
            type(prior) is not Claim
            or type(context) is not Context
            or type(candidate) is not Candidate
            or not prior.eligible
            or prior.status != "unverified"
            or prior.verification_seq is not None
            or prior.domain != "verifiable_world"
            or prior.source_kind == "external_web"
            or candidate.atom_id != f"belief_claim:{prior.claim_id}"
            or candidate.probability != prior.prior_confidence
            or candidate.external_untrusted
            or candidate.atom_id in self._beliefs
            or ("belief", candidate.atom_id) in self._seen
        ):
            raise ValueError("requires new unverified claim and matching pointer")
        self._beliefs[candidate.atom_id] = (
            asdict(context),
            candidate.pathway,
            self._claim_identity(prior),
        )

    @staticmethod
    def _claim_identity(claim):
        return digest(
            [
                claim.claim_id,
                claim.topic,
                claim.content_hash,
                claim.domain,
                claim.source_kind,
                claim.predicate,
                claim.memory_id,
                claim.prior_confidence,
            ]
        )

    @_mutable
    def update_belief(self, verified):
        """Use the native first-eligible, non-self-selected verification only."""
        if type(verified) is not Claim:
            raise ValueError("missing verification")
        key = f"belief_claim:{verified.claim_id}"
        if (
            key not in self._beliefs
            or not verified.eligible
            or verified.evidence_class != "independent_observation"
            or verified.verification_seq is None
            or verified.verification_seq <= verified.claim_id
            or self._claim_identity(verified) != self._beliefs[key][2]
        ):
            raise ValueError("requires verified prospective belief")
        ctx, pathway, _ = self._beliefs.pop(key)
        truth = int(verified.status == "confirmed")
        reference = tuple(0.5 if path == pathway else None for path in PATHS)
        return self._learn(
            key, "belief", Context(**ctx), verified.prior_confidence, reference, truth
        )[_INDEX[pathway]]

    @_mutable
    def update_meaning(self, snapshot, cue, *, scope="standing"):
        """Project exact current memory bindings. Rejections never become positive.

        Corrections remain reversible, cue-scoped testimony, separate from the
        transition weights. Only the digest of the cue is kept.
        """
        if type(snapshot) is not MeaningSnapshot or snapshot.speaker_id != "owner":
            raise ValueError("requires owner MeaningLedger snapshot")
        resolution = snapshot.resolve_cue(cue, scope=scope)
        key = digest([scope, cue_key(cue)])
        _, old, negatives = self._corrections.get(key, (0, None, ()))
        if resolution.ledger_seq < self._meaning_seq:
            raise ValueError("stale correction")
        # An empty projection can itself be the result of a retraction.
        self._meaning_seq = resolution.ledger_seq
        target = resolution.target
        bound = target.key if resolution.state == "BOUND" and target.kind == "memory" else None
        rejected = tuple(r.key for r in resolution.rejected if r.kind == "memory")
        if old == bound and tuple(negatives) == rejected:
            return
        self._corrections[key] = (resolution.ledger_seq, bound, rejected)
        self._generation += 1

    def _learn(self, root, kind, context, probability, without, truth):
        if (kind, root) in self._seen:
            raise ValueError("duplicate credit")
        loss = (truth - _prob(probability)) ** 2
        credit = tuple(None if alt is None else (truth - _prob(alt)) ** 2 - loss for alt in without)
        self._seen.add((kind, root))
        if not any(c is not None for c in credit):
            return credit
        x = self._features(context)
        scale = _STEP / float(x @ x)
        for weights, value in zip(self._weights, credit, strict=True):
            if value is not None:
                weights += scale * (value - float(weights @ x)) * x
        self._updates.append((root, kind, asdict(context), probability, without, truth))
        self._generation += 1
        return credit

    def co_evolve_epoch(self, graph: ReconsolidationViewGraph, outcomes, edits, *, as_of):
        """Wake on sealed packets. Sleep on witnessed activations, then refit."""
        with self._lock, graph._lock:
            if _time(as_of) < max(self._as_of, graph.as_of):
                raise ValueError("historical epoch")
            with self._checkpoint(), graph._checkpoint():
                with graph.frozen() as wake:
                    for result in outcomes:
                        if result.observed_at > as_of:
                            raise ValueError("future wake outcome")
                        self.update(result)
                    self._as_of = as_of
                with self.frozen() as sleep:
                    for result, op, left in edits:
                        if result.observed_at > as_of:
                            raise ValueError("future sleep outcome")
                        graph.observe(result, op, left=left)
                    graph.refit(as_of)
            return Epoch(wake, sleep, graph.state_digest)

    def _snapshot(self):
        return dict(
            weights=self._weights.tolist(),
            as_of=self._as_of,
            beliefs=self._beliefs,
            updates=self._updates,
            pending={root: asdict(ticket) for root, ticket in self._pending.items()},
            seen=sorted(self._seen),
            corrections=self._corrections,
            meaning_seq=self._meaning_seq,
        )

    @classmethod
    def _replay(cls, state):
        router = cls(seed=state["seed"])
        for root, kind, ctx, probability, without, truth in state["updates"]:
            router._learn(root, kind, Context(**ctx), probability, tuple(without), truth)
        router._beliefs = state["beliefs"]
        router._as_of = state["as_of"]
        router._seen.update(map(tuple, state["seen"]))
        router._corrections = state["corrections"]
        router._meaning_seq = state["meaning_seq"]
        router._generation = state["receipt"]["generation"]
        for root, f in state["pending"].items():
            packet = tuple(
                Slot(**{**s, "source": SubstrateSource(s["source"])}) for s in f["packet"]
            )
            router._pending[root] = Forecast(
                f["at"], Context(**f["context"]), packet, f["probability"], tuple(f["without"])
            )
        return router
