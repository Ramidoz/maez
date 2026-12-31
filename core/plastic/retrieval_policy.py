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
from numbers import Real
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
_WIDTH = 1024
_PROCEDURE = sha256(Path(__file__).read_bytes()).hexdigest()
_CONTRACT = "v2:binary-exit;equal-budget-LOO;control-z;context-RFF;mean-packet;separate-belief"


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
        _id(self.pathway)  # Membership belongs to the receiving policy's inventory.
        _time(self.generation)
        _prob(self.probability)
        if (
            not math.isfinite(self.z)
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
    context: tuple[float, ...]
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

    def __init__(
        self,
        *,
        seed=0,
        bandwidth: float = 0.5,
        step_size: float = 0.08,
        temperature: float = 0.04,
        pathways: tuple[str, ...] = PATHS,
        context_dim: int = 3,
        owner_speaker_id: str = "owner",
    ):
        super().__init__(seed)
        if (
            type(context_dim) is not int
            or context_dim < 1
            or not isinstance(pathways, (list, tuple))
            or not pathways
            or len(set(map(_id, pathways))) != len(pathways)
            or any(
                type(x) not in (int, float) or not 0 < x < math.inf
                for x in (bandwidth, step_size, temperature)
            )
        ):
            raise ValueError("invalid retrieval policy configuration")
        self._index = {path: i for i, path in enumerate(pathways)}
        self._config = dict(
            bandwidth=bandwidth,
            step_size=step_size,
            temperature=temperature,
            pathways=tuple(pathways),
            context_dim=context_dim,
            owner_speaker_id=_id(owner_speaker_id),
        )
        self._procedure = digest([_PROCEDURE, self._config])
        rng = np.random.default_rng(seed)
        self._basis = rng.normal(size=(_WIDTH, context_dim)) / bandwidth
        self._phase = rng.uniform(0, 2 * math.pi, _WIDTH)
        self._weights = np.zeros((len(pathways), _WIDTH))
        self._belief_weights = np.zeros_like(self._weights)
        self._confirmed = self._verified = 0
        self._pending = {}
        self._beliefs = {}
        self._as_of = 0
        self._seen = set()
        self._updates = []
        self._corrections = {}
        self._meaning_seq = 0

    @property
    def parameter_count(self):
        return self._weights.size + self._belief_weights.size

    @property
    def receipt(self):
        bounds = (self._updates[0][0], self._updates[-1][0]) if self._updates else ()
        return RebuildReceipt(self.generation, self._procedure, bounds, _CONTRACT, self._seed)

    def _vector(self, context):
        if type(context) is Context:
            context = (context.situation, context.body, context.rhythm)
        if not isinstance(context, (tuple, list, np.ndarray)) or (
            isinstance(context, np.ndarray) and context.ndim != 1
        ):
            raise ValueError("expected a numeric context vector")
        if len(context) != self._config["context_dim"] or any(
            isinstance(x, bool) or not isinstance(x, Real) or not -1 <= x <= 1 for x in context
        ):
            raise ValueError("invalid context dimensions or values")
        return tuple(map(float, context))

    def _features(self, context):
        return np.cos(self._basis @ context + self._phase) * math.sqrt(2 / _WIDTH)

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
        key = digest([scope, cue_key(cue)]) if cue else None
        return self._rank(self._vector(context), candidates, k, spec, read_time=True, key=key)

    def _rank(self, context, candidates, k, spec, *, read_time=False, key=None):
        if type(k) is not int or k < 1:
            raise ValueError("invalid budget")
        pool = tuple(candidates)
        if any(c.pathway not in self._index for c in pool):
            raise ValueError("pathway outside registered inventory")
        tainted = {c.atom_id for c in pool if c.external_untrusted}
        if spec is not None:
            allowed = {
                s
                for s in spec.substrate_sources
                if spec.source_availability.get(s) == SourceAvailability.EXECUTABLE_PRESENT
            }
            pool = tuple(c for c in pool if c.source in allowed)
        with self._lock:
            x = self._features(context)
            scores = self._weights @ x / self._config["temperature"]
            belief_scores = None
            binding, rejected = None, ()
            if read_time:
                _, binding, rejected = self._corrections.get(key, (0, None, ()))
            ranked = []
            for c in pool:
                if c.atom_id in rejected:
                    continue
                untrusted = c.atom_id in tainted
                index = self._index[c.pathway]
                if read_time and c.atom_id.startswith("belief_claim:"):
                    if belief_scores is None:
                        belief_scores = self._belief_weights @ x / self._config["temperature"]
                    utility = c.z + float(belief_scores[index])
                else:
                    utility = c.z + float(scores[index])
                if untrusted:
                    utility = min(0.0, utility)
                ranked.append((c.atom_id == binding and not untrusted, not untrusted, utility, c))
            ranked.sort(key=lambda item: item[:3], reverse=True)
            selected = {}
            for _, _, utility, c in ranked:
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
        context = self._vector(context)
        pool = tuple(c for c in candidates if not c.atom_id.startswith("belief_claim:"))

        def forecast(items):
            # DNS ruling 3. Neither half of the contrast sees testimony.
            packet = self._rank(context, items, k, spec)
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
        for path in self._index:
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
            or type(candidate) is not Candidate
            or candidate.pathway not in self._index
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
        # Freeze the Beta(1,1) posterior before this trial. Later, concurrent
        # verifications cannot improve the already committed counterfactual.
        self._beliefs[candidate.atom_id] = (
            self._vector(context),
            candidate.pathway,
            self._claim_identity(prior),
            (1 + self._confirmed) / (2 + self._verified),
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
        ctx, pathway, _, marginal = self._beliefs.pop(key)
        truth = int(verified.status == "confirmed")
        reference = tuple(marginal if path == pathway else None for path in self._index)
        return self._learn(key, "belief", tuple(ctx), verified.prior_confidence, reference, truth)[
            self._index[pathway]
        ]

    @_mutable
    def update_meaning(self, snapshot, cue, *, scope="standing"):
        """Project exact current memory bindings. Rejections never become positive.

        Corrections remain reversible, cue-scoped testimony, separate from the
        transition weights. Only the digest of the cue is kept.
        """
        if (
            type(snapshot) is not MeaningSnapshot
            or snapshot.speaker_id != self._config["owner_speaker_id"]
        ):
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
        scale = self._config["step_size"] / float(x @ x)
        if kind == "belief":
            self._confirmed += truth
            self._verified += 1
            table = self._belief_weights
        else:
            table = self._weights
        for weights, value in zip(table, credit, strict=True):
            if value is not None:
                weights += scale * (value - float(weights @ x)) * x
        self._updates.append((root, kind, context, probability, without, truth))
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
            **self._config,
            weights=self._weights.tolist(),
            belief_weights=self._belief_weights.tolist(),
            confirmed=self._confirmed,
            verified=self._verified,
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
        router = cls(
            **{
                k: state[k]
                for k in (
                    "seed",
                    "bandwidth",
                    "step_size",
                    "temperature",
                    "pathways",
                    "context_dim",
                    "owner_speaker_id",
                )
            }
        )
        for root, kind, ctx, probability, without, truth in state["updates"]:
            router._learn(root, kind, router._vector(ctx), probability, tuple(without), truth)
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
                f["at"], router._vector(f["context"]), packet, f["probability"], tuple(f["without"])
            )
        return router
