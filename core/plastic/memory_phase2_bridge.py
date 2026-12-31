"""CPU-only memory tournament on an isolated Phase 0 export (DNS §§2–5, 8, 10).

ProcessOutcome objects belong to the offline host. Supply the original sealed
training returns on the UTC nanosecond clock. Legacy integer-second replays
are accepted on a separate clock. A journal cannot manufacture a process witness. An epoch
is a chronological replay, not evidence of a prospective live intervention.
No challenger receives a reader, a test link, or a registry handle.
"""

from collections import defaultdict
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
import random
import statistics

import numpy as np

from core.dispatcher.spec import CompositionSpec, SourceAvailability, SubstrateSource
from core.learning.recognition import holm_bonferroni
from core.memory.reconsolidation_graph import (
    HORIZONS,
    Edge,
    ProcessOutcome,
    ReconsolidationViewGraph,
    _discounts,
    utc_nanoseconds,
)
from core.memory.root_ancestry import COVERAGE_KNOWN, RootAncestry
from core.plastic.associative_weaver import (
    AssociativeWeaver,
    SENSOR_KINDS,
    Transition,
    _bindable,
    _trusted,
    _trusted_view,
)
from core.plastic.memory_experiment_reader import (
    WitnessedOutcomeRecord,
    digest,
    objects,
    utc,
)
from core.plastic.memory_lens_forge import (
    LIMIT,
    ContextualAssociationLens,
    LensSpec,
    PlantedPopularityLens,
    PlantedSelfConfirmingLens,
    ProgramLens,
    _Lens,
    _check,
)
from core.plastic.retrieval_policy import Candidate, CoEvolvingRetrievalPolicy, PATHS
from core.plastic.situation_coder import _entities, encode_situation
from core.self_dev.skill_guest import canonical


_CORE = Path(__file__).resolve().parents[1]
_PROCEDURE = digest(
    {
        name: sha256((_CORE / name).read_bytes()).hexdigest()
        for name in (
            "plastic/memory_phase2_bridge.py",
            "plastic/memory_lens_evaluator.py",
            "plastic/memory_experiment_reader.py",
            "plastic/memory_experiment_outcomes.py",
            "plastic/situation_coder.py",
            "plastic/associative_weaver.py",
            "body/subscribed/event_stream.py",
            "memory/root_ancestry.py",
            "plastic/retrieval_policy.py",
            "memory/reconsolidation_graph.py",
            "dispatcher/spec.py",
            "memory/lived_recall.py",
            "../scripts/memory_retrospective_miss_census.py",
        )
    }
)


@dataclass(frozen=True)
class _ReceiptClock:
    started_at_utc: str
    start_ns: int
    end_ns: int
    outcome: ProcessOutcome | None
    ticks_per_second: int


@dataclass(frozen=True)
class _Window:
    prior: dict
    roots: tuple[str, ...]
    via: RootAncestry | None
    execution: RootAncestry
    started_at: int
    acquired_at_utc: str
    outcome: ProcessOutcome | None
    ticks_per_second: int = 1_000_000_000

    @property
    def forecast_at(self):
        """Use the same host ticks as the original sealed envelope."""
        return self.started_at * self.ticks_per_second // 1_000_000_000


def _utc_ns(stamp):
    delta = datetime.fromisoformat(stamp) - datetime(1970, 1, 1, tzinfo=UTC)
    return (delta.days * 86400 + delta.seconds) * 1_000_000_000 + delta.microseconds * 1000


def _available_at(record):
    return _utc_ns(max(record["occurred_at_utc"], record["acquired_at_utc"]))


def _atom(key, roots):
    return RootAncestry(key, "source", (), roots, COVERAGE_KNOWN)


def _view(r):
    return dict(
        source_id=r.source_id,
        occurred_at_utc=r.occurred_at_utc,
        acquired_at_utc=r.acquired_at_utc,
        entity=r.entity,
        skill_name=r.skill_name,
        text=r.text if "memory_experiment" in r.granted_flows else None,
    )


class SensorCohort:
    """Host-only clock and source checks before Phase 1 projection.

    Only flow-cleared sensors with attributed later witnesses qualify. Re-check
    metadata omitted by the Phase 0 flattened view against the pinned hashes.
    The process is the later cue, never another vote for the earlier reading.
    """

    def __init__(self, reader, snapshot, train, outcomes):
        self.windows = []
        self._seen = set()
        self.quarantined = set()
        self._scope = reader.bond_scope
        events = {
            r.outcome_id: r
            for r in snapshot.witnessed_outcomes
            if r.source_kind == "tool_execution_receipt"
        }
        train_ids = {
            r.outcome_id
            for r in train
            if type(r) is WitnessedOutcomeRecord and r.source_kind == "tool_execution_receipt"
        }
        sealed = {}
        if outcomes is not None:
            for result in outcomes:
                if type(result) is not ProcessOutcome or result.execution_root_id in sealed:
                    raise ValueError("unique sealed process outcomes required")
                sealed[result.execution_root_id] = result
            if sealed.keys() != train_ids:
                raise ValueError("process witnesses must match the training split exactly")
        self._clocks = {}
        ticks = set()
        receipts = objects(reader.log("execution_receipts.jsonl")) if events else ()
        for row in receipts:
            key = row.get("execution_root_id")
            if key not in events:
                continue
            event = events[key]
            if (
                key in self._clocks
                or sha256(canonical(row).encode()).hexdigest() != event.content_sha256
            ):
                raise ValueError("execution receipt drift")
            result = sealed.get(key)
            start, end = utc_nanoseconds(row["started_at"]), utc_nanoseconds(row["ended_at"])
            rate = 1_000_000_000
            if utc(row["ended_at"]) != event.occurred_at_utc:
                raise ValueError("process witness mismatch")
            if result is not None:
                # Bind units by exact agreement with the host's raw timestamp.
                # Never infer units from magnitude or bind the channel twice.
                if result.observed_at != end:
                    if result.observed_at != row["ended_at"]:
                        raise ValueError("process witness mismatch")
                    rate = 1
                if result.outcome_class != row["returncode"]:
                    raise ValueError("process witness mismatch")
                ticks.add(rate)
            self._clocks[key] = _ReceiptClock(utc(row["started_at"]), start, end, result, rate)
        if self._clocks.keys() != events.keys():
            raise ValueError("missing training receipt")
        if len(ticks) > 1:
            raise ValueError("mixed host clocks in one replay")
        # Earliest finish wins. A conflicting interval neither trains nor
        # moves the cutoff of the next independent trial.
        previous = -1
        for key in sorted(train_ids, key=lambda k: (self._clocks[k].end_ns, k)):
            clock = self._clocks[key]
            if not previous < clock.start_ns < clock.end_ns:
                self.quarantined.add(key)
                continue
            previous = clock.end_ns
        self._sensors = {}
        path = reader.path("layer0.jsonl")
        if path.is_file():
            for row in objects(path):
                if not reader._allowed(row) or str(row.get("source_kind")) not in SENSOR_KINDS:
                    continue
                meta = row.get("metadata", {})
                mark = digest(row)
                self._sensors[mark] = None
                if (
                    type(meta) is dict
                    and row.get("origin") == "sensor"
                    and _trusted(row, self._scope)
                    and _trusted_view(row, self._scope)
                    and _bindable(row, self._scope)
                ):
                    items = [*row.get("entities", ()), *meta.get("entities", ())]
                    ids, _ = _entities(items, self._scope)
                    # Preserve only structural IDs in the closed Phase 1 view.
                    # Do not expose aliases or extra fields to a guest.
                    entity = digest(ids) if ids else ""
                    event = row.get("event_kind") or meta.get("event_kind")
                    self._sensors[mark] = (entity, event)

    def start(self, event):
        if event.source_kind != "tool_execution_receipt":
            return event.occurred_at_utc
        if event.outcome_id in self.quarantined:
            return None
        return self._clocks[event.outcome_id].started_at_utc

    def sensor(self, record):
        if record.source_kind not in SENSOR_KINDS:
            return False
        if record.metadata_sha256 not in self._sensors:
            raise ValueError("sensor metadata drift")
        return self._sensors[record.metadata_sha256] is not None

    def project(self, record):
        view = _view(record)
        entity, event = self._sensors[record.metadata_sha256]
        view["entity"] = record.entity or entity
        view["skill_name"] = (
            record.skill_name or event or (record.source_kind if not record.text else "")
        )
        return view

    def add(self, event, context, records, linked, project):
        if self.start(event) is None or not self._seen.isdisjoint(event.root_ancestry):
            return
        if event.source_kind == "tool_execution_receipt":
            clock = self._clocks[event.outcome_id]
            start, result, rate = clock.start_ns, clock.outcome, clock.ticks_per_second
        else:
            start, result, rate = _utc_ns(event.occurred_at_utc), None, 1_000_000_000
        # One vote per event. Prefer an explicit pointer, then the newest
        # linked observation, breaking simultaneous ties by stable source ID.
        ordered = sorted(
            records,
            key=lambda r: (max(r.occurred_at_utc, r.acquired_at_utc), r.source_id),
            reverse=True,
        )
        priors = [r for r in ordered if r.source_id in linked]
        if not priors:
            return
        prior = next((r for r in priors if r.source_id == event.target_ref), priors[0])
        roots = set(prior.root_ancestry) | set(event.root_ancestry)
        if set(prior.root_ancestry) <= self._seen:
            return
        # A real intermediate reading, if available, supplies a second hop.
        # Never create an artificial root for a feature, edge or centroid.
        via = None
        earlier = max(prior.occurred_at_utc, prior.acquired_at_utc)
        for r in ordered:
            if max(r.occurred_at_utc, r.acquired_at_utc) <= earlier:
                break
            if roots.isdisjoint(r.root_ancestry) and self._seen.isdisjoint(r.root_ancestry):
                via = _atom(r.source_id, r.root_ancestry)
                break
        self._seen.update(roots)
        window = _Window(
            project(prior),
            prior.root_ancestry,
            via,
            _atom(event.outcome_id, event.root_ancestry),
            start,
            event.acquired_at_utc,
            result,
            rate,
        )
        self.windows.append(dict(context=context, records=[window]))


def _windows(cases, *, require_process=False):
    """Keep the clock, sensor, roots and exit fixed even for shuffled cues."""
    last = ""
    last_exit_ns = -1
    for case in cases:
        if set(case) != {"context", "records"} or len(case["records"]) != 1:
            raise ValueError("host-bound window required")
        ctx, window = case["context"], case["records"][0]
        if type(window) is not _Window:
            raise ValueError("host-bound window required")
        _check(ctx, [window.prior])
        at = ctx["query_time_utc"]
        if at > window.acquired_at_utc or window.acquired_at_utc < last:
            raise ValueError("invalid training order")
        if require_process:
            result = window.outcome
            if (
                type(result) is not ProcessOutcome
                or result.execution_root_id != window.execution.artifact_id
                or window.ticks_per_second not in (1, 1_000_000_000)
                or window.started_at <= last_exit_ns
            ):
                raise ValueError("missing or overlapping training return")
            result.after(window.forecast_at)
            last_exit_ns = result.observed_at * 1_000_000_000 // window.ticks_per_second
        last = window.acquired_at_utc
        yield ctx, window


class AssociativeWeaverLens(AssociativeWeaver):
    """Fit the Phase 2A coder/PAM directly from causal, attributed transitions."""

    @property
    def spec_sha256(self):
        return digest([_PROCEDURE, super().spec_sha256])

    @property
    def lens_sha256(self):
        return self.spec_sha256

    def fit(self, train_cases):
        def transitions():
            for ctx, window in _windows(train_cases):
                ancestry = RootAncestry(
                    window.execution.artifact_id,
                    "temporal_cooccurrence",
                    (window.prior["source_id"],),
                    window.roots,
                    COVERAGE_KNOWN,
                    {"provenance_source": "tool_observation", "trust_tier": "observed"},
                )
                yield Transition(
                    dict(window.prior, origin="sensor"),
                    dict(ctx, origin="sensor", acquired_at_utc=window.acquired_at_utc),
                    ancestry,
                )

        return self.fit_transitions(transitions())


_CONTEXT_DIM = 32
_SR_PATHS = tuple(p for p in PATHS if p.startswith("sr_"))


def _key(view):
    """Exact projected identity for joins only, independent of source and clock."""
    return digest([view["entity"], view["skill_name"], view.get("cue") or view.get("text")])


def _context(view, bond_scope="owner"):
    # Preserve shared structural features under projection. A process action
    # is an opaque event ID when no more specific sensor fields are available.
    if isinstance(view, str):
        view = {"cue": view}
    entity = view.get("entity")
    event = view.get("skill_name") or view.get("event_kind")
    if not entity and not event:
        event = view.get("cue") or "sensor"
    vector = encode_situation(
        entities=[entity] if entity else (),
        event_kind=event,
        contract="vsa_structural_only.v1",
        bond_scope=bond_scope,
    )
    return tuple(map(float, np.tanh(vector.reshape(_CONTEXT_DIM, -1).sum(axis=1))))


def _swap(rows, rng):
    cues = [ctx for ctx, _ in rows]
    rng.shuffle(cues)
    return [
        (dict(cue, query_time_utc=ctx["query_time_utc"]), w)
        for cue, (ctx, w) in zip(cues, rows, strict=True)
    ]


class ReconsolidationPolicyLens(_Lens):
    """DNS §10 joint graph/policy replay. No updates during nomination.

    A training prefix forms a reverse temporal graph from actual process
    and sensor pointers. Later rows evaluate historical forecasts in
    alternating batches. Equal-budget multi-horizon PPR and recency
    compete on the same graph inventory under the same ADR 0047 mask.
    """

    tier = "L1_reconsolidation"
    requires_process_outcomes = True

    def __init__(
        self,
        lens_id="reconsolidation_policy",
        *,
        composition_spec=None,
        seed=42,
        limit=6,
        swap_seed=None,
        batch_size=16,
        bank_fraction=0.5,
        error_threshold=0.4,
        horizons: tuple[float, ...] = HORIZONS,
        bond_scope: str = "owner",
        version=1,
        parent_version=None,
    ):
        super().__init__(lens_id, version, parent_version)
        if type(composition_spec) is dict:
            composition_spec = CompositionSpec.from_dict(composition_spec)
        if (
            (composition_spec is not None and type(composition_spec) is not CompositionSpec)
            or type(limit) is not int
            or not 1 <= limit <= LIMIT
            or type(seed) is not int
            or seed < 0
            or type(batch_size) is not int
            or batch_size < 1
            or type(bank_fraction) not in (int, float)
            or not 0 < bank_fraction < 1
            or type(error_threshold) not in (int, float)
            or not 0 <= error_threshold <= 1
            or type(bond_scope) is not str
            or not bond_scope
            or bond_scope.strip() != bond_scope
            or (swap_seed is not None and (type(swap_seed) is not int or swap_seed < 0))
        ):
            raise ValueError("invalid retrieval specification")
        self.spec = deepcopy(composition_spec)
        self.seed, self.limit, self.swap_seed = seed, limit, swap_seed
        self.batch_size, self.bank_fraction = batch_size, bank_fraction
        self.error_threshold, self.bond_scope = error_threshold, bond_scope
        self.horizons = _discounts(horizons)
        self._sr_paths = tuple(
            _SR_PATHS[i] if i < len(_SR_PATHS) else f"sr_{i}" for i in range(len(self.horizons))
        )

    @property
    def definition(self):
        return dict(
            composition_spec=self.spec.to_dict() if self.spec else None,
            seed=self.seed,
            limit=self.limit,
            swap_seed=self.swap_seed,
            batch_size=self.batch_size,
            bank_fraction=self.bank_fraction,
            error_threshold=self.error_threshold,
            horizons=self.horizons,
            bond_scope=self.bond_scope,
        )

    @property
    def validation_only(self):
        return self.swap_seed is not None

    @property
    def spec_sha256(self):
        return digest([_PROCEDURE, super().spec_sha256])

    @property
    def lens_sha256(self):
        return self.spec_sha256

    def _permitted(self):
        source = SubstrateSource.LIVED_GRAPH
        return (
            self.spec is not None
            and source in self.spec.substrate_sources
            and self.spec.source_availability.get(source) == SourceAvailability.EXECUTABLE_PRESENT
        )

    def _build(self, bank):
        views, edges, cues, readings = [], [], defaultdict(list), {}
        for ctx, w in bank:
            key = w.prior["source_id"]
            cue = _key(ctx)
            cues[cue].append(w.execution)
            views.append([_atom(key, w.roots)])
            source = w.execution.artifact_id
            if w.via:
                views.append([w.via])
                edges.append(Edge(source, w.via.artifact_id))
                source = w.via.artifact_id
            edges.append(Edge(source, key))
            readings[key] = [_key(w.prior), w.outcome.value, _available_at(w.prior), cue]
        self.graph = ReconsolidationViewGraph(
            [*views, *cues.values()],
            edges,
            seed=self.seed,
            error_threshold=self.error_threshold,
            horizons=self.horizons,
        )
        self.policy = CoEvolvingRetrievalPolicy(
            seed=self.seed,
            context_dim=_CONTEXT_DIM,
            pathways=(*self._sr_paths, "recency"),
            owner_speaker_id=self.bond_scope,
        )
        self.state = dict(cues={k: v[0].artifact_id for k, v in cues.items()}, readings=readings)

    def _pool(self, cue, records):
        readings = self.state["readings"]
        source = self.state["cues"].get(_key(cue))
        if source is None or not records:
            return []
        signals = {}
        for horizon, path in enumerate(self._sr_paths):
            hits = self.graph.query(source, len(readings), allowed=readings, horizon=horizon)
            scores = defaultdict(float)
            for hit in hits:
                scores[readings[hit.atom_id][0]] += hit.score
            signals[path] = [scores[key] for _, key, _ in records]
        newest = max(at for _, _, at in records)
        signals["recency"] = [at - newest for _, _, at in records]
        counts = defaultdict(list)
        for key, value, _, _ in readings.values():
            counts[key].append(value)
        pool = []
        for path, values in signals.items():
            mean, spread = statistics.fmean(values), statistics.pstdev(values) or 1
            for (atom, key, _), value in zip(records, values, strict=True):
                if path != "recency" and not value:
                    continue
                prior = counts[key]
                # Discount effective support by this horizon's probability
                # mass. Recency has no graph uncertainty. Keep Beta(1,1).
                support = 1 if path == "recency" else value
                pool.append(
                    Candidate(
                        atom,
                        path,
                        (value - mean) / spread,
                        self.graph.generation,
                        (1 + support * sum(prior)) / (2 + support * len(prior)),
                    )
                )
        return pool

    def _proposal(self, packet, cue):
        """Select endpoints before seeing the return. The graph gates every edit."""
        readings = self.state["readings"]
        first = next((s.atom_id for s in packet if readings[s.atom_id][3] == cue), None)
        if first is None:
            return None, (), ()
        group = self.graph.active_group(first)
        if len(group) > 1:
            # Revisit the subhistory named by this cue. A split still needs
            # repeated, opposing observations on both sides of the partition.
            left = tuple(a for a in group if readings[a][3] == cue)
            if left and len(left) < len(group):
                return "SPLIT", (left[0],), left
        for atom, (key, _, _, _) in readings.items():
            if atom not in group and key == readings[first][0]:
                return "MERGE", (first, atom), ()
        for atom, (_, _, _, context) in readings.items():
            if atom not in group and context == cue == readings[first][3]:
                return "BRIDGE", (first, atom), ()
        return None, (), ()

    def _evolve(self, wake):
        readings = self.state["readings"]
        bank = [(k, v[0], v[2]) for k, v in readings.items()]
        for start in range(0, len(wake), self.batch_size):
            batch = wake[start : start + self.batch_size]
            outcomes, edits, used = [], [], set()
            for ctx, w in batch:
                pool = self._pool(ctx, bank)
                if not pool:
                    continue
                root = w.execution.artifact_id
                ticket = self.policy.predict(
                    root,
                    w.forecast_at,
                    _context(ctx, self.bond_scope),
                    pool,
                    k=min(self.limit, len(bank)),
                    spec=self.spec,
                )
                outcomes.append(w.outcome)
                operation, keys, left = self._proposal(ticket.packet, _key(ctx))
                affected = {a for key in keys for a in self.graph.active_group(key)}
                if operation and used.isdisjoint(affected):
                    self.graph.reactivate(root, w.forecast_at, keys, ticket.probability)
                    edits.append((w.outcome, operation, left))
                    used.update(affected)
            self.policy.co_evolve_epoch(
                self.graph, outcomes, edits, as_of=batch[-1][1].outcome.observed_at
            )

    def _fit(self, cases):
        rows, seen = [], set()
        for ctx, w in _windows(cases, require_process=True):
            roots = set(w.roots) | set(w.execution.authoritative_root_ids)
            if w.via:
                roots.update(w.via.authoritative_root_ids)
            if seen.isdisjoint(roots):
                rows.append((ctx, w))
                seen.update(roots)
        if (
            not self._permitted()
            or len(rows) < 2
            or len({w.ticks_per_second for _, w in rows}) != 1
        ):
            raise ValueError("eligible graph and witnessed training windows required")
        cut = max(1, int(len(rows) * self.bank_fraction))
        bank, wake = rows[:cut], rows[cut:]
        if self.validation_only:
            rng = random.Random(self.swap_seed)
            bank, wake = _swap(bank, rng), _swap(wake, rng)
        layer0 = {}
        for _, w in bank:
            layer0[w.prior["source_id"]] = w.roots
            layer0[w.execution.artifact_id] = w.execution.authoritative_root_ids
            if w.via:
                layer0[w.via.artifact_id] = w.via.authoritative_root_ids
        self._build(bank)
        self._evolve(wake)
        self.state.update(
            graph=self.graph._state(),
            policy=self.policy._state(),
            cutoff=rows[-1][1].acquired_at_utc,
            ticks_per_second=rows[0][1].ticks_per_second,
            layer0_digest=digest(layer0),
        )
        self._check_graph()
        return self.state

    def fit(self, train_cases):
        donor = fresh_lens(self)
        self.state = donor._fit(train_cases)
        self.fitted = True
        self._restore()
        return self

    def _check_graph(self):
        graph = self.graph
        roots = {
            ref["artifact_id"]: tuple(ref["authoritative_root_ids"])
            for group in self.state["graph"]["views"]
            for ref in group
        }
        if (
            digest(roots) != self.state["layer0_digest"]
            or graph.recoverability(roots) != 1
            or any(
                node.receipt.max_hops_to_layer0 > 2
                or any(a not in roots for a in graph.recover(node.view_id))
                for node in graph.nodes
            )
        ):
            raise ValueError("unrecoverable Layer 0 pointer")

    def _restore(self):
        self.graph = ReconsolidationViewGraph._replay(self.state["graph"])
        self.policy = CoEvolvingRetrievalPolicy._replay(self.state["policy"])
        if self.graph.state_digest != digest(
            self.state["graph"]
        ) or self.policy.state_digest != digest(self.state["policy"]):
            raise ValueError("component replay mismatch")
        self._check_graph()

    @classmethod
    def load_state(cls, path):
        lens = super().load_state(path)
        if lens.fitted:
            lens._restore()
        return lens

    def _rank(self, context, records):
        if not self.fitted or not self._permitted():
            return []
        if context["query_time_utc"] <= self.state["cutoff"]:
            raise ValueError("query precedes the end of training")
        candidates = [(r["source_id"], _key(r), _available_at(r)) for r in records]
        pool = self._pool(context, candidates)
        if not pool:
            return []
        packet = self.policy.rank(
            _context(context, self.bond_scope),
            pool,
            k=min(self.limit, len(candidates)),
            spec=self.spec,
        )
        return [slot.atom_id for slot in packet]


def fresh_lens(lens, *, restore=False):
    """Start a pass without copying locks, pending observations or nomination caches."""
    copy = type(lens)(
        lens.lens_id, version=lens.version, parent_version=lens.parent_version, **lens.definition
    )
    if restore and lens.fitted:
        copy.state, copy.fitted = deepcopy(lens.state), True
        copy._restore()
    return copy


def correct_tournament(results, tournament, swap, cases_by_lens):
    """One Holm family before registry settlement, including both F3 plants.

    Keep the Phase 1 placebo *rank* gate separate. Its minimum p is 1/20.
    The paired tests below use the observed per-case differences instead.
    """
    from core.plastic.memory_lens_evaluator import _hit, _paired_p

    paired = {}
    swap_hits = tournament[swap][0]
    donor = results[swap]
    valid = (
        donor["gates"]["invariants"]
        and donor["gates"]["rent"]
        and donor["utility"]["abstention_rate"] < 1
    )
    for name, (hits, placebos) in tournament.items():
        cases = cases_by_lens[name]
        controls = dict(
            incumbent=[_hit(c, c.incumbent) for c in cases],
            time_index=[_hit(c, c.time_index) for c in cases],
            swap=swap_hits,
        )
        # Only the swap uses the intersection with the process-only arm.
        shared = [h for h, c in zip(hits, cases, strict=True) if c.process]
        results[name]["controls"]["swap"] = donor["utility"]["hit_at_k"]
        if name != swap:
            results[name]["gates"]["controls"] &= valid and sum(shared) > sum(swap_hits)
        tests = {}
        # Even a failed guest or collapsed placebo must pay for every
        # pre-registered contrast. Missing observations cannot win a test.
        for control in (*controls, "untrained", *(f"placebo_{i}" for i in range(19))):
            if name == swap and control == "swap":
                continue
            scores = controls.get(control, placebos.get(control))
            compared = shared if control == "swap" else hits
            tests[control] = (
                1.0
                if scores is None
                else _paired_p([a - b for a, b in zip(compared, scores, strict=True)])
            )
            paired[name, control] = tests[control]
        results[name]["causal"]["paired_tests"] = tests
    decisions = holm_bonferroni(paired)
    for name, result in results.items():
        causal = result["causal"]
        causal["holm_pass"] = all(decisions[name, control] for control in causal["paired_tests"])
        if result["verdict"] == "ADMIT_SHADOW" and not (
            result["gates"]["controls"] and causal["holm_pass"]
        ):
            result["verdict"] = "REJECT"


# Phase 1 guest learns empirical distributions using only its projected examples.
_PROGRAM = """
def fit(train_cases, config):
    counts = {}
    for case in train_cases:
        table = counts.setdefault(case['context']['cue'], {})
        for row in case['records']:
            if row['text']:
                word = row['text']
                table[word] = table.get(word, 0) + 1
    return counts

def rank(context, records, state):
    table = state.get(context['cue'], {})
    scored = [(-table[row['text']], row['source_id']) for row in records if row['text'] in table]
    return [item[1] for item in sorted(scored)[:64]]
"""


@dataclass(frozen=True)
class Tournament:
    plans: dict
    lenses: dict
    results: dict


def run_unified_memory_tournament(
    reader,
    *,
    registry,
    training_outcomes,
    composition_spec,
    popularity_tags,
    agreement_tags,
    gap_id="memory-association",
    train_fraction=0.8,
    k=6,
    seed=20260903,
):
    """Freeze all seven contestants against the same lexical and time controls.

    Supply an isolated MemoryExperimentReader and MemoryLensRegistry, the
    train-side ProcessOutcome envelopes, a host CompositionSpec and two
    historical tag maps for F3 only. No default stores or live transitions.
    Results contain both host baselines under controls. The fitted lenses
    remain available to save and replay independently of the registry.
    """
    from core.plastic.memory_lens_evaluator import (
        PreRegisteredEvaluation,
        _family_digest,
        evaluate_competing_lenses,
    )
    from core.plastic.associative_weaver import WeaverSpec

    policy = dict(
        composition_spec=composition_spec, seed=seed, limit=k, bond_scope=reader.bond_scope
    )
    arms = (
        ContextualAssociationLens("context", LensSpec(limit=k)),
        ProgramLens("program", _PROGRAM),
        AssociativeWeaverLens(
            "weaver", WeaverSpec(seed=seed, limit=k), bond_scope=reader.bond_scope
        ),
        ReconsolidationPolicyLens("policy", **policy),
        ReconsolidationPolicyLens("swap", **policy, swap_seed=seed),
        PlantedPopularityLens("popularity", popularity_tags),
        PlantedSelfConfirmingLens("self_confirmation", agreement_tags),
    )
    lenses = {arm.lens_id: arm for arm in arms}
    family = _family_digest(arms)
    plans = {
        name: PreRegisteredEvaluation.freeze(
            reader,
            arm,
            evaluation_id=f"{gap_id}/{name}",
            gap_id=gap_id,
            hypothesis=(
                "Control should fail shadow admission"
                if arm.validation_only
                else "Hit rate beats lexical, time, untrained, swap and 19 block shuffles"
            ),
            sensor_cohort=True,
            family_digest=family,
            train_fraction=train_fraction,
            k=k,
            seed=seed,
        )
        for name, arm in lenses.items()
    }
    results = evaluate_competing_lenses(
        reader,
        [(plans[name], arm) for name, arm in lenses.items()],
        registry=registry,
        training_outcomes=training_outcomes,
    )
    return Tournament(plans, lenses, results)
