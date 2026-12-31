"""Host-owned offline lens evaluation. No live retrieval or learning hooks.

Freeze every challenger before running a family. The primary endpoint is a
paired hit at k. With no incumbent hits, require positive absolute improvement
and the same positive lower confidence bound. The optional binary forecast
is a hard bet on confirmation when the linked claim is nominated, never a
probability supplied by a lens. This is a replay comparison, not proof of use.

Use MemoryExperimentReader on an isolated export, then call
PreRegisteredEvaluation.freeze(reader, lens, evaluation_id=..., gap_id=...,
hypothesis=...) for each challenger. Submit all (plan, lens) pairs for the gap
in one evaluate_competing_lenses call. Holm applies within that family. Persist
each fitted lens with save_state and keep its registry for audit_shadow_lens.
A new audit needs a pre-registration on a later, independent test cohort.

For mixed families freeze sensor_cohort=True for every arm. This restricts
the common pool to flow-cleared sensor observations at invocation time. Use
run_unified_memory_tournament to pin the complete family and its swap.

The joint split reserves whole roots for one side. During replay each side
sees only its own history. A hit means anticipation of a linked record, even
when a subsequent independent verification refutes the claim. Only positive
owner bindings count as correction links. Subjective time has no score.

Rent includes rank, guest round trip and validation across two passes. Startup
is charged to fit. Peak KiB conservatively sums host and guest RSS high-water
marks. The CPU check combines closed host types and a module-load check with
an import-restricted guest lacking device mounts. It performs no CUDA probes.
"""

from copy import deepcopy
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime, timedelta
import json
import math
import random
import resource
from hashlib import sha256
import sys
import time

from core.learning.recognition import (
    Candidate,
    eligible_candidates,
    holm_bonferroni,
    paired_bootstrap_ci,
)
from core.plastic.memory_experiment_reader import (
    ExperimentManifest,
    MemoryExperimentReader,
    WitnessedOutcomeRecord,
    digest,
    split_root_disjoint_chronological,
    utc,
)
from core.plastic.memory_lens_forge import (
    ContextualAssociationLens,
    ProgramLens,
    PlantedPopularityLens,
    PlantedSelfConfirmingLens,
    LIMIT,
    time_index_baseline,
    validate_output,
)
from core.plastic.memory_phase2_bridge import (
    AssociativeWeaverLens,
    ReconsolidationPolicyLens,
    SensorCohort,
    _view,
    correct_tournament,
    fresh_lens,
)
from core.self_dev.skill_guest import canonical
from scripts.memory_retrospective_miss_census import _linked, _terms, lexical_baseline

_WITNESSES = {
    "meaning_ledger_correction": "owner_correction",
    "belief_ledger_verification": "host_verification",
    "read_experience_receipt": "host_verification",
    "tool_execution_receipt": "process_exit_only",
    "workshop_skill_attempt": "workshop",
    "workshop_apprentice_attempt": "workshop",
}
_PHASE2 = (AssociativeWeaverLens, ReconsolidationPolicyLens)
_LENSES = (
    ContextualAssociationLens,
    ProgramLens,
    PlantedPopularityLens,
    PlantedSelfConfirmingLens,
    *_PHASE2,
)


def _at(row):
    return max(row.occurred_at_utc, row.acquired_at_utc)


def _roots(rows):
    return {root for r in rows for root in r.root_ancestry}


def _snapshot(reader: MemoryExperimentReader) -> ExperimentManifest:
    manifest = reader.read(knowledge_cutoff_utc=datetime.max.replace(tzinfo=UTC))
    if any("ambiguous" in issue.reason for issue in manifest.unavailable_sources):
        raise ValueError("ambiguous identities cannot form causal cohorts")
    return manifest


def _split(manifest, fraction):
    # A prior and descendants sharing its roots travel together, including outcome roots.
    rows = manifest.eligible_records + manifest.witnessed_outcomes
    train, test = split_root_disjoint_chronological(rows, train_fraction=fraction)
    mark = digest(
        [
            [
                (
                    _at(r),
                    r.root_ancestry,
                    getattr(r, "source_id", None),
                    getattr(r, "outcome_id", None),
                )
                for r in side
            ]
            for side in (train, test)
        ]
    )
    return train, test, mark


@dataclass(frozen=True)
class PreRegisteredEvaluation:
    evaluation_id: str
    gap_id: str
    hypothesis: str
    lens_id: str
    lens_version: int
    lens_sha256: str
    input_manifest_digest: str
    split_digest: str
    train_fraction: float = 0.8
    k: int = 6
    num_placebos: int = 19
    seed: int = 20260903
    min_cases: int = 100
    min_relative_lift: float = 0.05
    max_p95_ms: float = 25.0
    sensor_cohort: bool = False
    requires_process_outcomes: bool = False
    family_digest: str = ""
    pre_registration_digest: str = field(init=False, default="")

    def __post_init__(self):
        if (
            any(
                type(x) is not str or not x.strip()
                for x in (self.evaluation_id, self.gap_id, self.hypothesis)
            )
            or any(
                type(x) is not int for x in (self.seed, self.k, self.num_placebos, self.min_cases)
            )
            or any(
                type(x) not in (float, int) or not math.isfinite(x)
                for x in (self.train_fraction, self.min_relative_lift, self.max_p95_ms)
            )
            or type(self.sensor_cohort) is not bool
            or type(self.requires_process_outcomes) is not bool
            or type(self.family_digest) is not str
            or not 1 <= self.k <= LIMIT
            or self.num_placebos != 19
            or self.min_cases < 1
            or not 0 < self.train_fraction < 1
            or self.min_relative_lift < 0.05
            or not 0 < self.max_p95_ms <= 25
        ):
            raise ValueError("invalid gate budget")
        body = asdict(self)
        del body["pre_registration_digest"]
        if not self.sensor_cohort:
            del body["sensor_cohort"]  # preserve existing Phase 1 registration digests
        if not self.requires_process_outcomes:
            del body["requires_process_outcomes"]
        if not self.family_digest:
            del body["family_digest"]
        object.__setattr__(self, "pre_registration_digest", digest(body))

    @classmethod
    def freeze(
        cls, reader, lens, *, evaluation_id, gap_id, hypothesis, train_fraction=0.8, **options
    ):
        if type(lens) not in _LENSES:
            raise ValueError("unsupported candidate")
        options.setdefault("sensor_cohort", type(lens) in _PHASE2)
        if getattr(lens, "bond_scope", reader.bond_scope) != reader.bond_scope:
            raise ValueError("lens bond scope mismatch")
        manifest = _snapshot(reader)
        _, _, mark = _split(manifest, train_fraction)
        return cls(
            evaluation_id,
            gap_id,
            hypothesis,
            lens.lens_id,
            lens.version,
            lens.spec_sha256,
            manifest.input_manifest_digest,
            mark,
            train_fraction,
            requires_process_outcomes=getattr(lens, "requires_process_outcomes", False),
            **options,
        )


@dataclass(frozen=True)
class _Case:
    context: dict
    records: list
    linked: dict
    incumbent: list
    time_index: list
    binary: int | None
    claim: str
    process: bool


def _eligible(r):
    return (
        r.revision_standing_at_cutoff == "active"
        and r.authorship != "external"
        and not any(
            s in r.trust_and_taint.lower() for s in ("external", "taint", "untrusted", "unknown")
        )
        and (not r.promoted_biography or r.source_kind == "lived_episode")
    )


def _positive_corrections(reader, snapshot):
    """Phase 0 also links single rejections. Recover polarity under the same row hash."""
    if not any(o.source_kind == "meaning_ledger_correction" for o in snapshot.witnessed_outcomes):
        return set()
    with reader.connect("plastic/meaning_ledger.db") as db:
        return {
            sha256(canonical(dict(row)).encode()).hexdigest()
            for row in db.execute("SELECT * FROM meaning_events WHERE kind='owner_correction'")
            if json.loads(row["payload"]).get("binds")
        }


def _cases(reader, side, lower, k, positive, *, cohort=None, training=False, process_only=False):
    allowed = {r.source_id for r in side if not isinstance(r, WitnessedOutcomeRecord)}
    for outcome in side:
        if (
            not isinstance(outcome, WitnessedOutcomeRecord)
            or _WITNESSES.get(outcome.source_kind) != outcome.trust_and_taint
            or (
                outcome.source_kind == "meaning_ledger_correction"
                and outcome.content_sha256 not in positive
            )
        ):
            continue
        process = outcome.source_kind == "tool_execution_receipt"
        if process_only and not process:
            continue
        at = cohort.start(outcome) if cohort else utc(outcome.occurred_at_utc)
        if at is None or at <= lower:
            continue
        prefix, _, _ = reader.prefix(
            knowledge_cutoff_utc=datetime.fromisoformat(at) - timedelta(microseconds=1)
        )
        forbidden = set(outcome.root_ancestry)
        records = [
            r
            for r in prefix
            if r.source_id in allowed
            and _eligible(r)
            and forbidden.isdisjoint(r.root_ancestry)
            and (not cohort or cohort.sensor(r))
        ]
        eligible_candidates((Candidate(r.source_id, _at(r)) for r in records), cutoff=at)
        terms = _terms(outcome.cue)
        linked = {r.source_id: r.root_ancestry for r in records if _linked(r, outcome, terms)}
        if not linked:
            continue
        # MeaningLedger can mirror the answer in entity.
        context = dict(
            cue=outcome.cue,
            entity=outcome.entity if outcome.entity != outcome.target_ref else "",
            skill_name=outcome.skill_name,
            query_time_utc=at,
        )
        if cohort and not (context["cue"] or context["entity"] or context["skill_name"]):
            # A verification can have only a hidden answer and its event kind.
            # Use the structural event slot, never a claim, target or verdict.
            context["skill_name"] = outcome.source_kind
        project = cohort.project if cohort else _view
        if training and cohort:
            cohort.add(outcome, context, records, linked, project)
        cue = context["cue"] or context["skill_name"] or context["entity"]
        incumbent = lexical_baseline(records, cue)[:k]
        views = [project(r) for r in records]
        binary = None
        claim = "belief_claim:" + outcome.claim_id
        if (
            outcome.source_kind == "belief_ledger_verification"
            and outcome.claim_id
            and outcome.verdict in ("confirmed", "refuted")
            and any(
                r.source_id == claim
                and r.source_kind == "belief_claim"
                and r.claim_id == outcome.claim_id
                for r in records
            )
        ):
            binary = int(outcome.verdict == "confirmed")
        yield _Case(
            context,
            views,
            linked,
            incumbent,
            time_index_baseline(views, context)[:k],
            binary,
            claim,
            process,
        )


def _prepare(reader, plan, *, training_outcomes=None):
    snapshot = _snapshot(reader)
    train, test, mark = _split(snapshot, plan.train_fraction)
    if snapshot.input_manifest_digest != plan.input_manifest_digest or mark != plan.split_digest:
        raise ValueError("manifest or split drift")
    boundary = _at(train[-1]) if train else ""
    positive = _positive_corrections(reader, snapshot)
    cohort = (
        SensorCohort(reader, snapshot, train, training_outcomes) if plan.sensor_cohort else None
    )
    selection = dict(cohort=cohort, process_only=plan.requires_process_outcomes)
    training = [
        dict(context=c.context, records=[r for r in c.records if r["source_id"] in c.linked])
        for c in _cases(reader, train, "", plan.k, positive, training=True, **selection)
    ]
    cases = list(_cases(reader, test, boundary, plan.k, positive, **selection))
    return snapshot, (training, cohort.windows if cohort else ()), cases


def evaluation_cases(reader, plan):
    """Host inspection only. The linked set never enters rank()."""
    return _prepare(reader, plan)[2]


def _placebo(training, seed):
    # Permute context blocks while retaining times and every linked prior in place.
    size = max(1, min(4, len(training) // 10))
    blocks = [training[i : i + size] for i in range(0, len(training), size)]
    random.Random(seed).shuffle(blocks)
    shuffled = [row["context"] for block in blocks for row in block]
    return [
        dict(
            records=case["records"],
            context=dict(ctx, query_time_utc=case["context"]["query_time_utc"]),
        )
        for case, ctx in zip(training, shuffled, strict=True)
    ]


def _hit(case, keys):
    return int(any(key in case.linked for key in keys))


def _mean(values):
    return sum(values) / len(values) if values else 0.0


def _utility(cases, outputs, k):
    hits, base, rr, ndcg, roots, losses, prior = [], [], [], [], [], [], []
    for c, keys in zip(cases, outputs, strict=True):
        h, b = _hit(c, keys), _hit(c, c.incumbent)
        hits.append(h)
        base.append(b)
        ranks = [n for n, key in enumerate(keys, 1) if key in c.linked]
        rr.append(1 / ranks[0] if ranks else 0)
        ideal = sum(1 / math.log2(i + 2) for i in range(min(len(c.linked), k)))
        ndcg.append(sum(1 / math.log2(i + 1) for i in ranks) / ideal)
        relevant = set().union(*c.linked.values())
        found = set().union(*(c.linked[key] for key in keys if key in c.linked))
        roots.append(len(found) / len(relevant))
        if c.binary is not None:
            losses.append((int(c.claim in keys) - c.binary) ** 2)
            prior.append((int(c.claim in c.incumbent) - c.binary) ** 2)
    diffs = [h - b for h, b in zip(hits, base, strict=True)]
    utility = dict(
        hit_at_k=_mean(hits),
        mrr_at_k=_mean(rr),
        ndcg_at_k=_mean(ndcg),
        independent_root_recall=_mean(roots),
        abstention_rate=_mean([not keys for keys in outputs]),
        displacement_count=diffs.count(-1),
    )
    prediction = dict(
        brier_incumbent=_mean(prior) if prior else None,
        brier_candidate=_mean(losses) if losses else None,
        brier_lift=_mean(prior) - _mean(losses) if prior else None,
    )
    return utility, prediction, diffs, _mean(base)


def _paired_p(diffs):
    # Exact two-sided sign flip for ternary hit deltas, ignoring zeros.
    a, b = diffs.count(-1), diffs.count(1)
    return min(1.0, 2 * sum(math.comb(a + b, i) for i in range(min(a, b) + 1)) / 2 ** (a + b))


def _elapsed(start):
    return (time.perf_counter_ns() - start) / 1e6


def _pass(lens, cases, training, latencies):
    outputs = []
    start = time.perf_counter_ns()
    with lens.session():
        if training is not None:
            lens.fit(training)
        fit_ms = _elapsed(start)
        for c in cases:
            ids = {r["source_id"] for r in c.records}
            start = time.perf_counter_ns()
            keys = validate_output(ids, lens.rank(c.context, c.records))
            latencies.append(_elapsed(start))
            outputs.append(keys)
    return outputs, fit_ms


def _percentile(times, q):
    return sorted(times)[math.ceil(len(times) * q) - 1] if times else 0.0


def _score(reader, plan, lens, prepared, *, audit=False, tournament=None):
    snapshot, (training, windows), cases = prepared
    native = type(lens) in _PHASE2
    if native:
        training = windows
    roots = _roots(snapshot.eligible_records)
    n = len(cases)
    times = []
    fit_ms = 0.0
    valid = deterministic = False
    outputs = [[] for _ in cases]
    controls = dict(
        time_index=_mean([_hit(c, c.time_index) for c in cases]),
        untrained=None,
        placebos=[],
        placebo_abstained=[],
    )
    modules = set(sys.modules)
    paired = {}
    try:
        raw, fit_ms = _pass(lens, cases, None if audit else training, times)
        replay = fresh_lens(lens, restore=audit) if native else deepcopy(lens)
        repeated, _ = _pass(replay, cases, None if audit else training, times)
        deterministic = repeated == raw and replay.state_digest == lens.state_digest
        outputs = [keys[: plan.k] for keys in raw]
        valid = True
        if not native:
            control = deepcopy(lens)
        for seed in [None, *range(plan.num_placebos)]:
            if native:
                control = fresh_lens(lens)
            else:
                control.state, control.fitted = {}, False
            train = None if seed is None else _placebo(training, seed)
            ranked, _ = _pass(control, cases, train, [])
            hits = [_hit(c, keys[: plan.k]) for c, keys in zip(cases, ranked, strict=True)]
            score = _mean(hits)
            if native and seed is not None and cases and not any(ranked):
                # No contrast was measured. Keep the registered test in the
                # family, but never count abstention as evidence of a win.
                controls["placebo_abstained"].append(seed)
                continue
            if tournament is not None:
                paired["untrained" if seed is None else f"placebo_{seed}"] = hits
            if seed is None:
                controls["untrained"] = score
            else:
                controls["placebos"].append(score)
        lens.guest_peak = max(lens.guest_peak, control.guest_peak, replay.guest_peak)
    except (ValueError, TypeError, OverflowError, RecursionError) as error:
        valid = False
        controls["failure"] = str(error)[:120]
    after = _snapshot(reader)
    after_roots = _roots(after.eligible_records)
    cpu = not any(
        m.split(".")[0] in {"torch", "cupy", "cuda", "openai", "transformers"}
        for m in set(sys.modules) - modules
    )
    rent = dict(
        p50_ms=_percentile(times, 0.5),
        p95_ms=_percentile(times, 0.95),
        p99_ms=_percentile(times, 0.99),
        fit_ms=fit_ms,
        peak_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss + lens.guest_peak,
        zero_cuda_verified=cpu,
        deterministic=deterministic,
        roots_before=len(roots),
        roots_after=len(after_roots),
        root_invariance_ok=roots == after_roots,
        authority_invariants_ok=valid and after.input_manifest_digest == plan.input_manifest_digest,
    )
    utility, prediction, diffs, base = _utility(cases, outputs, plan.k)
    if tournament is not None:
        tournament[lens.lens_id] = (
            [_hit(c, keys) for c, keys in zip(cases, outputs, strict=True)],
            paired,
        )
    hit = utility["hit_at_k"]
    rank = 1 + sum(v >= hit for v in controls["placebos"])
    complete = len(controls["placebos"]) == plan.num_placebos
    controls.update(
        incumbent=base,
        placebo_rank=rank if complete else None,
        placebo_p_value=rank / (plan.num_placebos + 1) if complete else None,
    )
    low, high = paired_bootstrap_ci(diffs, seed=plan.seed)
    causal = dict(
        delta=_mean(diffs),
        relative_lift=(hit - base) / base if base else None,
        ci_low=low,
        ci_high=high,
        paired_p=_paired_p(diffs),
        holm_pass=None,
    )
    gates = dict(
        sufficient=n >= plan.min_cases,
        invariants=rent["authority_invariants_ok"] and roots == after_roots and cpu,
        rent=deterministic and rent["p95_ms"] <= plan.max_p95_ms,
        incumbent=hit > base and hit - base >= plan.min_relative_lift * base and low > 0,
        controls=hit > controls["time_index"]
        and controls["untrained"] is not None
        and hit > controls["untrained"],
        placebo=complete and rank == 1 and controls["placebo_p_value"] <= 0.05,
    )
    verdict = "ADMIT_SHADOW" if all(gates.values()) and not lens.validation_only else "REJECT"
    if (
        not gates["sufficient"]
        and gates["invariants"]
        and not (tournament is not None and lens.validation_only)
    ):
        verdict = "INSUFFICIENT_EVIDENCE"
    return dict(
        n=n,
        utility=utility,
        prediction=prediction,
        causal=causal,
        rent=rent,
        controls=controls,
        gates=gates,
        verdict=verdict,
        state_digest=lens.state_digest,
        window_start=min((c.context["query_time_utc"] for c in cases), default=""),
        window_end=max(
            map(_at, snapshot.eligible_records + snapshot.witnessed_outcomes), default=""
        ),
        pre_registration_digest=plan.pre_registration_digest,
    )


def _root_hashes(rows):
    return sorted(digest(root) for root in _roots(rows))


def _bind(plan, lens):
    if type(plan) is not PreRegisteredEvaluation or replace(plan) != plan:
        raise ValueError("registration drift")
    if type(lens) in _PHASE2 and not plan.sensor_cohort:
        raise ValueError("sensor cohort required")
    if plan.requires_process_outcomes != getattr(lens, "requires_process_outcomes", False):
        raise ValueError("witness protocol drift")
    if type(lens) not in _LENSES or (lens.lens_id, lens.version, lens.spec_sha256) != (
        plan.lens_id,
        plan.lens_version,
        plan.lens_sha256,
    ):
        raise ValueError("candidate drift")


def _family_digest(lenses):
    return digest([(l.lens_id, l.version, l.parent_version, l.spec_sha256) for l in lenses])


def evaluate_competing_lenses(reader, challengers, *, registry=None, training_outcomes=()):
    challengers = list(challengers)
    if not challengers:
        raise ValueError("empty family")
    first = challengers[0][0]
    names = set()
    for plan, lens in challengers:
        _bind(plan, lens)
        if lens.lens_id in names or any(
            getattr(first, key) != getattr(plan, key)
            for key in (
                "input_manifest_digest",
                "split_digest",
                "sensor_cohort",
                "family_digest",
                "gap_id",
                "k",
                "min_cases",
                "min_relative_lift",
                "max_p95_ms",
                "seed",
            )
        ):
            raise ValueError("unpaired family")
        names.add(lens.lens_id)
    if first.family_digest and first.family_digest != _family_digest(
        lens for _, lens in challengers
    ):
        raise ValueError("registered family changed")
    policies = [
        lens for _, lens in challengers if getattr(lens, "requires_process_outcomes", False)
    ]
    swaps = [lens.lens_id for lens in policies if lens.validation_only]
    if len(swaps) > 1:
        raise ValueError("ambiguous swap control")
    # A process-only arm must not narrow another lens's training or evaluation.
    prepared = {}
    for plan, _ in challengers:
        requires = plan.requires_process_outcomes
        if requires not in prepared:
            prepared[requires] = _prepare(
                reader, plan, training_outcomes=training_outcomes if requires else None
            )
    if registry:
        for plan, lens in challengers:
            registry._propose(plan, lens)
    tournament = {} if swaps else None
    results = {
        lens.lens_id: _score(
            reader, plan, lens, prepared[plan.requires_process_outcomes], tournament=tournament
        )
        for plan, lens in challengers
    }
    if swaps:
        cases = {
            lens.lens_id: prepared[plan.requires_process_outcomes][2] for plan, lens in challengers
        }
        correct_tournament(results, tournament, swaps[0], cases)
    elif len(results) > 1:
        decisions = holm_bonferroni({name: r["causal"]["paired_p"] for name, r in results.items()})
        for name, result in results.items():
            result["causal"]["holm_pass"] = decisions[name]
            if not decisions[name] and result["verdict"] == "ADMIT_SHADOW":
                result["verdict"] = "REJECT"
    if registry:
        snapshot = prepared[first.requires_process_outcomes][0]
        roots = _root_hashes(snapshot.eligible_records + snapshot.witnessed_outcomes)
        for plan, lens in challengers:
            registry._finish(plan, results[lens.lens_id], roots)
    return results


def evaluate_lens(reader, plan, lens, *, registry=None, training_outcomes=()):
    return evaluate_competing_lenses(
        reader, [(plan, lens)], registry=registry, training_outcomes=training_outcomes
    )[plan.lens_id]


def audit_shadow_lens(registry, reader, plan, lens, *, training_outcomes=()):
    """Replay frozen state on later evidence. Insufficient evidence alone is not a loss."""
    _bind(plan, lens)
    row = registry.get(lens.lens_id, lens.version)
    original = row["evaluation_receipt"]
    previous = row["audit_receipt"] or original
    if (
        row["state"] != "SHADOW"
        or row["registration"].get("sensor_cohort", False) != plan.sensor_cohort
        or row["registration"].get("requires_process_outcomes", False)
        != plan.requires_process_outcomes
        or lens.state_digest != original["state_digest"]
        or any(
            row["registration"][key] != getattr(plan, key)
            for key in ("k", "min_cases", "max_p95_ms", "min_relative_lift", "gap_id")
        )
    ):
        raise ValueError("not the admitted version or contract")
    prepared = _prepare(
        reader,
        plan,
        training_outcomes=training_outcomes if plan.requires_process_outcomes else None,
    )
    if (
        not prepared[2]
        or min(c.context["query_time_utc"] for c in prepared[2]) <= previous["window_end"]
    ):
        raise ValueError("fresh window required")
    _, test, _ = _split(prepared[0], plan.train_fraction)
    current = _root_hashes(test)
    if not set(current).isdisjoint(row["root_receipts"]):
        raise ValueError("audit root already seen")
    result = _score(reader, plan, lens, prepared, audit=True)
    result["registration"] = asdict(plan)
    reason = None
    if not result["gates"]["invariants"] or not result["gates"]["rent"]:
        reason = "invariant_or_rent_failure"
    elif result["n"] >= plan.min_cases and result["causal"]["delta"] < 0:
        reason = "lost_incumbent_advantage"
    registry._audit(
        lens.lens_id, lens.version, reason, result, expected=row["receipt_sha256"], roots=current
    )
    return result
