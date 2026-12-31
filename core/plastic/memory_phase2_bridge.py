"""CPU-only memory tournament on an isolated Phase 0 export (DNS §§2–5, 8, 10).

ProcessOutcome objects belong to the offline host. Supply the original sealed
training returns, in integer UTC seconds, for the execution receipts on that
side of the split. A journal cannot manufacture a process witness. An epoch
is a chronological replay, not evidence of a prospective live intervention.
No challenger receives a reader, a test link, or a registry handle.
"""

from collections import defaultdict
from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import random
import statistics

from core.dispatcher.spec import CompositionSpec, SourceAvailability, SubstrateSource
from core.learning.recognition import holm_bonferroni
from core.memory.reconsolidation_graph import Edge, ProcessOutcome, ReconsolidationViewGraph
from core.memory.root_ancestry import COVERAGE_KNOWN, RootAncestry
from core.plastic.associative_weaver import (
    AssociativeWeaver,
    Transition,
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
from core.plastic.retrieval_policy import Candidate, CoEvolvingRetrievalPolicy, Context
from core.plastic.situation_coder import _text_allowed
from core.self_dev.skill_guest import canonical
from scripts.memory_retrospective_miss_census import _terms


_CORE = Path(__file__).resolve().parents[1]
_PROCEDURE = digest(
    {
        name: sha256((_CORE / name).read_bytes()).hexdigest()
        for name in (
            "plastic/memory_phase2_bridge.py",
            "plastic/memory_lens_evaluator.py",
            "plastic/memory_experiment_reader.py",
            "plastic/memory_experiment_outcomes.py",
            "plastic/retrieval_policy.py",
            "memory/reconsolidation_graph.py",
            "dispatcher/spec.py",
            "memory/lived_recall.py",
            "../scripts/memory_retrospective_miss_census.py",
        )
    }
)


@dataclass(frozen=True)
class _Window:
    prior: dict
    roots: tuple[str, ...]
    via: RootAncestry | None
    execution: RootAncestry
    started_at: int
    acquired_at_utc: str
    outcome: ProcessOutcome | None


def _atom(key, roots):
    return RootAncestry(key, "source", (), roots, COVERAGE_KNOWN)


class SensorCohort:
    """Host-only clock and source checks before Phase 1 projection.

    Only unambiguous, flow-cleared sensor → process windows qualify. Re-check
    metadata omitted by the Phase 0 flattened view against the pinned hashes.
    The process is the later cue, never another vote for the earlier reading.
    """

    def __init__(self, reader, snapshot, train, outcomes):
        self.windows = []
        self._seen = set()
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
        if not events:
            return
        for row in objects(reader.log("execution_receipts.jsonl")):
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
            start = row["started_at"]
            if result is not None and (
                int(start) != start
                or result.channel.returncode != row["returncode"]
                or utc(result.observed_at) != event.occurred_at_utc
                or result.after(int(start)) != int(row["returncode"] == 0)
            ):
                raise ValueError("process witness mismatch")
            self._clocks[key] = (start, result)
        if self._clocks.keys() != events.keys():
            raise ValueError("missing training receipt")
        previous = ""
        for key, event in events.items():
            if key in train_ids:
                if self.start(event) <= previous:
                    raise ValueError("overlapping training periods")
                previous = event.acquired_at_utc
        self._sensors = {}
        path = reader.path("layer0.jsonl")
        if path.is_file():
            for row in objects(path):
                if row.get("source_kind") not in (
                    "sensor",
                    "tool_observation",
                    "screen_observation",
                ):
                    continue
                meta = row.get("metadata", {})
                self._sensors[digest(row)] = (
                    type(meta) is dict
                    and row.get("origin") == "sensor"
                    and not row.get("entities")
                    and not meta.get("entities")
                    and _trusted(row)
                    and _trusted_view(row)
                    and _text_allowed(row)
                    and _text_allowed(meta)
                )

    def start(self, event):
        return utc(self._clocks[event.outcome_id][0])

    def sensor(self, record):
        if record.source_kind not in ("sensor", "tool_observation", "screen_observation"):
            return False
        if record.metadata_sha256 not in self._sensors:
            raise ValueError("sensor metadata drift")
        return self._sensors[record.metadata_sha256] and bool(record.text)

    def add(self, event, context, records, linked, project):
        if event.source_kind != "tool_execution_receipt" or not event.cue:
            return
        start, result = self._clocks[event.outcome_id]
        priors = [r for r in records if r.source_id in linked]
        if len(priors) != 1:
            return
        prior = priors[0]
        roots = set(prior.root_ancestry) | set(event.root_ancestry)
        if set(prior.root_ancestry) <= self._seen or not self._seen.isdisjoint(event.root_ancestry):
            return
        # A real intermediate reading, if available, supplies a second hop.
        # Never create an artificial root for a feature, edge or centroid.
        via = None
        earlier = max(prior.occurred_at_utc, prior.acquired_at_utc)
        for r in reversed(records):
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
            int(start),
            event.acquired_at_utc,
            result,
        )
        self.windows.append(dict(context=context, records=[window]))


def _windows(cases):
    """Keep the clock, sensor, roots and exit fixed even for shuffled cues."""
    last = ""
    for case in cases:
        if set(case) != {"context", "records"} or len(case["records"]) != 1:
            raise ValueError("host-bound window required")
        ctx, window = case["context"], case["records"][0]
        if type(window) is not _Window:
            raise ValueError("host-bound window required")
        _check(ctx, [window.prior])
        at = ctx["query_time_utc"]
        if at <= last or at > window.acquired_at_utc:
            raise ValueError("invalid training order")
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


def _key(text):
    # A stable projection joins previously unseen source IDs to learned
    # transitions. Keep neither surface prose nor the held-out identities.
    return digest(sorted(_terms(text)))


def _context(cue):
    # Fixed scalar situation feature. No body or rhythm telemetry in this export.
    return Context(int(_key(cue)[:8], 16) / 2**31 - 1, 0, 0)


def _swap(rows, rng):
    cues = [ctx for ctx, _ in rows]
    rng.shuffle(cues)
    return [
        (dict(cue, query_time_utc=ctx["query_time_utc"]), w)
        for cue, (ctx, w) in zip(cues, rows, strict=True)
    ]


class ReconsolidationPolicyLens(_Lens):
    """DNS §10 joint graph/policy replay. No updates during nomination.

    The earlier half of training forms a reverse temporal graph from actual
    process and sensor pointers. The later half evaluates historical forecasts
    in alternating batches. Equal-budget medium-horizon PPR and recency
    compete on the same graph inventory under the same ADR 0047 mask.
    """

    tier = "L1_reconsolidation"

    def __init__(
        self,
        lens_id="reconsolidation_policy",
        *,
        composition_spec=None,
        seed=42,
        limit=6,
        swap_seed=None,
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
            or (swap_seed is not None and (type(swap_seed) is not int or swap_seed < 0))
        ):
            raise ValueError("invalid retrieval specification")
        self.spec = deepcopy(composition_spec)
        self.seed, self.limit, self.swap_seed = seed, limit, swap_seed

    @property
    def definition(self):
        return dict(
            composition_spec=self.spec.to_dict() if self.spec else None,
            seed=self.seed,
            limit=self.limit,
            swap_seed=self.swap_seed,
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
            cues[_key(ctx["cue"])].append(w.execution)
            views.append([_atom(key, w.roots)])
            source = w.execution.artifact_id
            if w.via:
                views.append([w.via])
                edges.append(Edge(source, w.via.artifact_id))
                source = w.via.artifact_id
            edges.append(Edge(source, key))
            readings[key] = [_key(w.prior["text"]), w.outcome.value]
        self.graph = ReconsolidationViewGraph([*views, *cues.values()], edges, seed=self.seed)
        self.policy = CoEvolvingRetrievalPolicy(seed=self.seed)
        self.state = dict(cues={k: v[0].artifact_id for k, v in cues.items()}, readings=readings)

    def _pool(self, cue, records):
        readings = self.state["readings"]
        source = self.state["cues"].get(_key(cue))
        if source is None or not records:
            return []
        hits = self.graph.query(source, len(readings), allowed=readings, horizon=1)
        scores = defaultdict(float)
        for hit in hits:
            scores[readings[hit.atom_id][0]] += hit.score
        # Beta(1,1) posterior mean over earlier independent process returns.
        counts = defaultdict(list)
        for key, value in readings.values():
            counts[key].append(value)
        pool = []
        for path, values in (
            ("sr_medium", [scores[key] for _, key in records]),
            ("recency", list(range(len(records)))),
        ):
            mean, spread = statistics.fmean(values), statistics.pstdev(values) or 1
            for (atom, key), value in zip(records, values, strict=True):
                if path == "sr_medium" and not value:
                    continue
                prior = counts[key]
                pool.append(
                    Candidate(
                        atom,
                        path,
                        (value - mean) / spread,
                        self.graph.generation,
                        (1 + sum(prior)) / (2 + len(prior)),
                    )
                )
        return pool

    def _evolve(self, wake):
        readings = self.state["readings"]
        bank = [(k, v[0]) for k, v in readings.items()]
        for start in range(0, len(wake), 16):
            batch = wake[start : start + 16]
            outcomes, edits, used = [], [], set()
            for ctx, w in batch:
                cue = ctx["cue"]
                pool = self._pool(cue, bank)
                if not pool:
                    continue
                root = w.execution.artifact_id
                ticket = self.policy.predict(
                    root,
                    w.started_at,
                    _context(cue),
                    pool,
                    k=min(self.limit, len(bank)),
                    spec=self.spec,
                )
                outcomes.append(w.outcome)
                # Propose joining equivalent historical readings only. The
                # graph decides using the sealed error and independent roots.
                first = ticket.packet[0].atom_id
                matching = [a for a, key in bank if key == readings[first][0]]
                pair = tuple(matching[:2])
                if len(pair) == 2 and used.isdisjoint(pair):
                    self.graph.reactivate(root, w.started_at, pair, ticket.probability)
                    edits.append((w.outcome, "MERGE", ()))
                    used.update(pair)
            self.policy.co_evolve_epoch(
                self.graph, outcomes, edits, as_of=batch[-1][1].outcome.observed_at
            )

    def _fit(self, cases):
        rows, seen = [], set()
        for ctx, w in _windows(cases):
            roots = set(w.roots) | set(w.execution.authoritative_root_ids)
            if w.via:
                roots.update(w.via.authoritative_root_ids)
            if seen.isdisjoint(roots):
                rows.append((ctx, w))
                seen.update(roots)
        if (
            not self._permitted()
            or len(rows) < 2
            or any(type(w.outcome) is not ProcessOutcome for _, w in rows)
        ):
            raise ValueError("eligible graph and witnessed training windows required")
        cut = len(rows) // 2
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
        roots = {a: tuple(r) for group in self.state["graph"]["views"] for a, r in group}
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
        cue = context["cue"]
        candidates = [(r["source_id"], _key(r["text"])) for r in records if r["text"]]
        pool = self._pool(cue, candidates)
        if not pool:
            return []
        packet = self.policy.rank(
            _context(cue), pool, k=min(self.limit, len(candidates)), spec=self.spec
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


def correct_tournament(results, tournament, swap, cases):
    """One Holm family before registry settlement, including both F3 plants.

    Keep the Phase 1 placebo *rank* gate separate. Its minimum p is 1/20.
    The paired tests below use the observed per-case differences instead.
    """
    from core.plastic.memory_lens_evaluator import _hit, _paired_p

    paired = {}
    controls = dict(
        incumbent=[_hit(c, c.incumbent) for c in cases],
        time_index=[_hit(c, c.time_index) for c in cases],
        swap=tournament[swap][0],
    )
    donor = results[swap]
    valid = (
        donor["gates"]["invariants"]
        and donor["gates"]["rent"]
        and donor["utility"]["abstention_rate"] < 1
    )
    for name, (hits, placebos) in tournament.items():
        tests = {}
        # Even a failed guest or collapsed placebo must pay for every
        # pre-registered contrast. Missing observations cannot win a test.
        for control in (*controls, "untrained", *(f"placebo_{i}" for i in range(19))):
            if name == swap and control == "swap":
                continue
            scores = controls.get(control, placebos.get(control))
            tests[control] = (
                1.0
                if scores is None
                else _paired_p([a - b for a, b in zip(hits, scores, strict=True)])
            )
            paired[name, control] = tests[control]
        results[name]["causal"]["paired_tests"] = tests
    decisions = holm_bonferroni(paired)
    for name, result in results.items():
        causal = result["causal"]
        causal["holm_pass"] = all(decisions[name, control] for control in causal["paired_tests"])
        result["controls"]["swap"] = donor["utility"]["hit_at_k"]
        if name != swap:
            result["gates"]["controls"] &= (
                valid and result["utility"]["hit_at_k"] > result["controls"]["swap"]
            )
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

    policy = dict(composition_spec=composition_spec, seed=seed, limit=k)
    arms = (
        ContextualAssociationLens("context", LensSpec(limit=k)),
        ProgramLens("program", _PROGRAM),
        AssociativeWeaverLens("weaver", WeaverSpec(seed=seed, limit=k)),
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
