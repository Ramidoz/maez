"""Phase 1. Synthetic Layer-0 exports with Phase 0 process-exit witnesses only."""

from dataclasses import FrozenInstanceError, replace
import json
from pathlib import Path
import random
import sqlite3
import subprocess
import sys

import pytest

from core.plastic.memory_experiment_reader import MemoryExperimentReader, utc
from scripts.memory_retrospective_miss_census import _terms


def api():
    from core.plastic import memory_lens_forge as forge
    from core.plastic import memory_lens_evaluator as judge
    from core.plastic import memory_lens_registry as registry

    return forge, judge, registry


PROGRAM = """
def fit(train_cases, config):
    counts = {}
    for case in train_cases:
        key = case['context']['cue']
        choices = counts.setdefault(key, {})
        for record in case['records']:
            word = record['text']
            choices[word] = choices.get(word, 0) + 1
    return counts

def rank(context, records, state):
    counts = state.get(context['cue'], {})
    if not counts:
        return []
    word = max(counts, key=counts.get)
    for record in reversed(records):
        if record['text'] == word:
            return [record['source_id']]
    return []
"""

WORDS = ["tulip", "lantern", "compass", "copper", "marble", "cello", "pillow", "cactus"]
CUES = [
    f"how was the {noun} at the {place}?"
    for noun in ("pitch", "match")
    for place in ("park", "studio", "office", "cafe")
]


def snapshot(root, n=200, start=1000, reverse=False):
    root.mkdir(exist_ok=True)
    rng = random.Random(4)
    rows, exits = [], []
    for i in range(n):
        if not i % 8:
            order = rng.sample(range(8), 8)
        j = order[i % 8]
        t = start + 10 * i
        cue, word = CUES[j], WORDS[(j + reverse) % 8]
        assert not _terms(cue) & _terms(word)
        if reverse:
            # New explicit identifiers favor lexical recall after the association drifts.
            token = "beacon" + chr(97 + i // 26) + chr(97 + i % 26)
            word, cue = word + " " + token, cue + " " + token
        key = f"item-{t}"

        def prior(name, at, text, **extra):
            r = dict(
                source_id=name,
                source_kind="note",
                occurred_at_utc=at,
                acquired_at_utc=at,
                authorship="owner",
                trust_and_taint="owner",
                granted_flows=["memory_experiment"],
                root_ancestry=[name],
                text=text,
                bond_scope="owner",
            )
            rows.append(dict(r, **extra))

        prior(key, t, word)
        prior(f"other-{t}", t + (1 if i % 5 else -1), "distraction")
        exits.append(
            dict(
                schema_version="execution-receipt-v1",
                execution_root_id=f"{t:032x}",
                provenance_class="ordinary_life",
                action=cue,
                execution_fingerprint=key,
                authority_decision="permitted",
                execution_started=True,
                execution_completed=True,
                result_status="success",
                duration_ms=1000,
                started_at=t + 2,
                ended_at=t + 3,
                returncode=0,
            )
        )
    for name, values in [("layer0", rows), ("execution_receipts", exits)]:
        (root / f"{name}.jsonl").write_text("".join(json.dumps(v) + "\n" for v in values))
    reader = MemoryExperimentReader(root)
    manifest = reader.read(knowledge_cutoff_utc=start + 10 * n)
    assert len(manifest.witnessed_outcomes) == n
    assert len(manifest.eligible_records) == 2 * n
    return reader


def freeze(reader, lens, **overrides):
    _, judge, _ = api()
    return judge.PreRegisteredEvaluation.freeze(
        reader,
        lens,
        **dict(
            dict(
                evaluation_id="receipt-" + lens.lens_id,
                gap_id="zero-overlap",
                hypothesis="context predicts the earlier note",
                train_fraction=0.5,
                k=1,
            ),
            **overrides,
        ),
    )


@pytest.mark.parametrize(
    "kind, trust",
    [
        ("meaning_ledger_correction", "owner_correction"),
        ("belief_ledger_verification", "host_verification"),
        ("read_experience_receipt", "host_verification"),
        ("workshop_skill_attempt", "workshop"),
        ("workshop_apprentice_attempt", "workshop"),
    ],
)
def test_sensor_cohort_does_not_impose_a_process_label_on_every_lens(tmp_path, kind, trust):
    from core.plastic.memory_phase2_bridge import AssociativeWeaverLens, SensorCohort
    from tests.test_memory_phase2_integration import export

    _, judge, _ = api()
    reader, *_ = export(tmp_path, 1)
    manifest = judge._snapshot(reader)
    event = replace(manifest.witnessed_outcomes[0], source_kind=kind, trust_and_taint=trust)
    snapshot = replace(manifest, witnessed_outcomes=(event,))
    cohort = SensorCohort(reader, snapshot, (), None)
    positive = {event.content_sha256}
    side = [*manifest.eligible_records, event]
    assert len(list(judge._cases(reader, side, "", 1, positive, cohort=cohort))) == 1
    if kind == "meaning_ledger_correction":
        assert not list(judge._cases(reader, side, "", 1, set(), cohort=cohort))
    assert not getattr(AssociativeWeaverLens(), "requires_process_outcomes", False)


def test_abstaining_placebos_are_reported_separately_from_authority(tmp_path):
    from core.plastic.memory_phase2_bridge import AssociativeWeaverLens
    from tests.test_memory_phase2_integration import export

    _, judge, _ = api()
    reader, *_ = export(tmp_path, 1)
    lens = AssociativeWeaverLens()
    plan = freeze(reader, lens)
    manifest, (training, windows), cases = judge._prepare(reader, plan)
    # A single available training pair collapses every shuffled control.
    result = judge._score(reader, plan, lens, (manifest, (training, windows[:1]), cases))
    assert result["rent"]["authority_invariants_ok"] and "failure" not in result["controls"]
    assert result["controls"]["placebo_abstained"] == list(range(19))
    assert result["controls"]["placebo_p_value"] is None
    assert not result["gates"]["placebo"] and result["verdict"] != "ADMIT_SHADOW"


def test_mixed_family_preserves_nonprocess_pairs_except_for_process_swap(tmp_path):
    from core.plastic.memory_phase2_bridge import ReconsolidationPolicyLens
    from tests.test_memory_phase2_integration import export, source_mask

    f, judge, _ = api()
    reader, exits, *_ = export(tmp_path, 2)
    inputs = list(reader._inputs)
    inputs[3] = [
        replace(o, source_kind="workshop_skill_attempt", trust_and_taint="workshop")
        if i > len(exits)
        else o
        for i, o in enumerate(inputs[3])
    ]
    reader._inputs = tuple(inputs)
    learner = f.ContextualAssociationLens("full")
    swap = ReconsolidationPolicyLens("swap", composition_spec=source_mask(), swap_seed=30)
    inputs = [(freeze(reader, lens, sensor_cohort=True), lens) for lens in (learner, swap)]
    results = judge.evaluate_competing_lenses(reader, inputs, training_outcomes=exits)
    assert results["full"]["n"] == 32 and results["swap"]["n"] == 1
    causal = results["full"]["causal"]
    assert causal["paired_tests"]["incumbent"] == causal["paired_p"] < 0.05
    assert causal["paired_tests"]["swap"] == 1


def test_joint_discovery(tmp_path):
    f, j, r = api()
    reader = snapshot(tmp_path / "study")
    db = r.MemoryLensRegistry(tmp_path / "dev.db")
    pair = [f.ContextualAssociationLens("context"), f.ProgramLens("program", PROGRAM)]
    plans = [(freeze(reader, lens), lens) for lens in pair]
    report = j.evaluate_competing_lenses(reader, plans, registry=db)
    for slot, (plan, lens) in enumerate(plans):
        result = report[lens.lens_id]
        print(lens.lens_id, json.dumps(result, sort_keys=True))
        assert result["verdict"] == "ADMIT_SHADOW" and result["n"] == 100
        u = result["utility"]
        assert u["hit_at_k"] == u["mrr_at_k"] == u["ndcg_at_k"] == u["independent_root_recall"] == 1
        assert u["abstention_rate"] == u["displacement_count"] == 0
        assert result["prediction"]["brier_lift"] is None
        assert result["causal"]["ci_low"] == result["causal"]["ci_high"] == 1
        assert result["causal"]["holm_pass"]
        c = result["controls"]
        assert c["incumbent"] == c["untrained"] == 0
        assert c["time_index"] == 0.2
        assert c["placebo_rank"] == 1 and c["placebo_p_value"] == 0.05
        assert len(c["placebos"]) == 19 and max(c["placebos"]) < 1
        rent = result["rent"]
        assert rent["p50_ms"] <= rent["p95_ms"] <= 25 and rent["p95_ms"] <= rent["p99_ms"]
        assert rent["peak_kib"] > 0 and rent["fit_ms"] > 0
        assert (
            rent["zero_cuda_verified"]
            and rent["authority_invariants_ok"]
            and rent["root_invariance_ok"]
        )
        assert rent["roots_before"] == rent["roots_after"] == 400 and rent["deterministic"]
        row = db.get(lens.lens_id, 1)
        assert row["state"] == "SHADOW" and row["slot_index"] == slot and not row["live_influence"]
        assert row["evaluation_receipt"] == result
        assert row["pre_registration_digest"] == plan.pre_registration_digest
        assert row["input_manifest_digest"] == plan.input_manifest_digest
        assert [e["state"] for e in row["transition_history"]] == [
            "PROPOSED",
            "SANDBOX_VERIFIED",
            "EVALUATED",
            "SHADOW",
        ]
        path = tmp_path / lens.lens_id
        lens.save_state(path)
        recovered = type(lens).load_state(path)
        assert recovered.fitted and recovered.spec_sha256 == lens.spec_sha256
        assert recovered.state_digest == lens.state_digest == result["state_digest"]
        case = j.evaluation_cases(reader, plan)[0]
        assert (
            recovered.rank(case.context, case.records)
            == lens.rank(case.context, case.records)
            == ["item-2000"]
        )
        data = json.loads(path.read_text())
        data["state"] = {}
        path.write_text(json.dumps(data))
        with pytest.raises(ValueError):
            type(lens).load_state(path)
    assert db.verify_integrity()


@pytest.mark.parametrize("which", ["PlantedPopularityLens", "PlantedSelfConfirmingLens"])
def test_f3(tmp_path, which):
    f, j, r = api()
    reader = snapshot(tmp_path, 40)
    db = r.MemoryLensRegistry(tmp_path / "d")
    lens = getattr(f, which)("planted", {f"other-{t}": t for t in range(1000, 1400, 10)})
    result = j.evaluate_lens(reader, freeze(reader, lens, min_cases=10), lens, registry=db)
    assert result["verdict"] == "REJECT" and result["utility"]["abstention_rate"] == 0
    assert result["utility"]["hit_at_k"] == 0 and result["controls"]["placebo_rank"] == 20
    assert db.get("planted", 1)["state"] == "DORMANT" and db.verify_integrity()


def test_sparse_binding_and_no_consent(tmp_path):
    f, j, r = api()
    reader = snapshot(tmp_path, 16)
    lens = f.ContextualAssociationLens("candidate")
    plan = freeze(reader, lens)
    assert plan.min_cases == 100 and plan.num_placebos == 19
    with pytest.raises(FrozenInstanceError):
        plan.k = 2
    for change in [dict(num_placebos=18), dict(max_p95_ms=26), dict(min_cases=0)]:
        with pytest.raises(ValueError):
            freeze(reader, lens, **change)
    with pytest.raises(ValueError):
        j.evaluate_lens(reader, replace(plan, split_digest="fake"), lens)
    with pytest.raises(ValueError):
        j.evaluate_lens(
            reader, plan, f.ContextualAssociationLens("candidate", spec=f.LensSpec(threshold=2))
        )
    with pytest.raises(ValueError):
        j.evaluate_lens(snapshot(tmp_path / "changed", 18), plan, lens)
    db = r.MemoryLensRegistry(tmp_path / "dev")
    assert j.evaluate_lens(reader, plan, lens, registry=db)["verdict"] == "INSUFFICIENT_EVIDENCE"
    for kw in [dict(state="ACTIVE"), dict(state="SHADOW", live_influence=True)]:
        with pytest.raises(r.ConsentCardRequired, match="consent_card_required"):
            db.transition("candidate", 1, **kw)
    with pytest.raises(ValueError):
        db.transition("candidate", 1, state="SHADOW")
    with pytest.raises(ValueError):
        r.MemoryLensRegistry(Path("memory") / "should-not-exist.db")
    assert db.verify_integrity()
    with sqlite3.connect(tmp_path / "dev") as con:
        with pytest.raises(sqlite3.IntegrityError):
            con.execute("DELETE FROM transitions")
        con.execute("DROP TRIGGER immutable_update")
        con.execute("UPDATE transitions SET receipt_sha256='bad' WHERE seq=1")
    assert not db.verify_integrity()


@pytest.mark.parametrize(
    "bad", ["['future']", "['item-1390']", "['x'] * 1000", "'prose'", "[records[0]['source_id']]*2"]
)
def test_guest_output_fails_closed(tmp_path, bad):
    f, j, _ = api()
    reader = snapshot(tmp_path, 40)
    lens = f.ProgramLens("leak", f"def rank(context, records, state): return {bad}")
    report = j.evaluate_lens(reader, freeze(reader, lens, min_cases=8), lens)
    assert report["verdict"] == "REJECT" and not report["rent"]["authority_invariants_ok"]


@pytest.mark.parametrize(
    "body",
    [
        "import socket",
        "open('/tmp/p','w')",
        "return state.__class__",
        "return eval('2')",
        "global p",
        "print(state)",
    ],
)
def test_l2_forbidden(body):
    f, _, _ = api()
    with pytest.raises(ValueError):
        f.ProgramLens("attack", "def rank(context, records, state):\n    " + body)


def test_missing_bwrap_and_readonly_guest(monkeypatch):
    f, _, _ = api()
    with f._Guest() as guest:
        assert guest.read_only and guest.network_isolated
    monkeypatch.setattr(f, "BWRAP", "/no/such/binary")
    with pytest.raises(ValueError):
        f.ProgramLens("offline", PROGRAM).fit([])


def test_latency(tmp_path):
    f, j, _ = api()
    reader = snapshot(tmp_path, 16)
    slow = PROGRAM.replace(
        "counts = state.get", "if len(records) == 2: sum(range(15000000))\n    counts = state.get"
    )
    lens = f.ProgramLens("slow", slow)
    report = j.evaluate_lens(reader, freeze(reader, lens, min_cases=5), lens)
    assert report["verdict"] == "REJECT" and report["rent"]["p95_ms"] > 25
    assert report["rent"]["authority_invariants_ok"]
    assert [name for name, passed in report["gates"].items() if not passed] == ["rent"]


def test_scar_frozen_model_and_fresh_window(tmp_path):
    f, j, r = api()
    db = r.MemoryLensRegistry(tmp_path / "registry")
    reader = snapshot(tmp_path / "a", 80)
    lens = f.ContextualAssociationLens("drift")
    plan = freeze(reader, lens, min_cases=20)
    original = j.evaluate_lens(reader, plan, lens, registry=db)
    assert original["verdict"] == "ADMIT_SHADOW"
    with pytest.raises(ValueError):
        j.audit_shadow_lens(db, reader, plan, lens)
    later = snapshot(tmp_path / "b", 80, 5000, True)
    audit = j.audit_shadow_lens(
        db, later, freeze(later, lens, min_cases=20, evaluation_id="audit"), lens
    )
    assert audit["state_digest"] == original["state_digest"] and audit["verdict"] == "REJECT"
    assert audit["causal"]["delta"] < 0
    row = db.get("drift", 1)
    assert row["slot_index"] is None and row["state"] == "DORMANT" and row["retirement_reason"]
    assert row["transition_history"][-2]["slot_index"] == 0
    assert row["audit_receipt"] == audit and row["evaluation_receipt"] == original
    successor = f.ContextualAssociationLens("drift", version=2, parent_version=1)
    j.evaluate_lens(
        reader,
        freeze(reader, successor, min_cases=20, evaluation_id="next"),
        successor,
        registry=db,
    )
    assert db.get("drift", 2)["slot_index"] == 0 and db.verify_integrity()


def test_boundary(tmp_path):
    f, j, _ = api()
    reader = snapshot(tmp_path, 32)
    priors = tmp_path / "layer0.jsonl"
    r = json.loads(priors.read_text().splitlines()[0])
    additions = [
        dict(r, source_id=name, occurred_at_utc=1161, acquired_at_utc=1161, **kw)
        for name, kw in [
            ("shared", dict(root_ancestry=[f"{1160:032x}"])),
            ("private", dict(root_ancestry=["p"], granted_flows=[])),
            ("external", dict(root_ancestry=["x"], authorship="external")),
            ("late", dict(root_ancestry=["l"])),
        ]
    ]
    additions[-1]["acquired_at_utc"] = 1163
    with priors.open("a") as out:
        for row in additions:
            out.write(json.dumps(row) + "\n")
    reader = MemoryExperimentReader(tmp_path)
    lens = f.ContextualAssociationLens("prefix")
    case = next(
        c
        for c in j.evaluation_cases(reader, freeze(reader, lens, train_fraction=0.47))
        if c.context["query_time_utc"] == utc(1163)
    )
    assert set(case.context) == {"cue", "entity", "skill_name", "query_time_utc"}
    ids = {r["source_id"]: r for r in case.records}
    assert not {"shared", "late", "external"} & ids.keys() and ids["private"]["text"] is None
    assert all(
        set(x)
        == {"source_id", "text", "skill_name", "entity", "occurred_at_utc", "acquired_at_utc"}
        for x in case.records
    )
    assert not lens.fitted and lens.rank(case.context, case.records) == []


def test_spec_closed_and_canonical():
    f, _, _ = api()
    assert f.LensSpec.from_json("{}") == f.LensSpec()
    for raw in (
        '{"threshold":true}',
        '{"evil":1}',
        '{"threshold":NaN}',
        '{"threshold":0,"threshold":1}',
    ):
        with pytest.raises(ValueError):
            f.LensSpec.from_json(raw)


def test_f5_clean_interpreter(tmp_path):
    snapshot(tmp_path, 32)
    result = subprocess.run(
        [
            sys.executable,
            "-B",
            "-c",
            """
import sys
def guard(event,args):
    if event=='import' and (args[0].split('.')[0] in ('torch','openai','transformers','cupy') or 'llm' in args[0]):
        raise RuntimeError(args[0])
    if event=='open' and 'entity_semantics.local.yaml' in str(args[0]):
        raise RuntimeError('aliases')
sys.addaudithook(guard)
from core.plastic.memory_lens_evaluator import evaluate_lens, PreRegisteredEvaluation
from core.plastic.memory_lens_forge import ContextualAssociationLens,ProgramLens
from core.plastic.memory_experiment_reader import MemoryExperimentReader
reader=MemoryExperimentReader(sys.argv[1])
for lens in (ContextualAssociationLens('cpu'),ProgramLens('guest',sys.argv[2])):
    p=PreRegisteredEvaluation.freeze(reader,lens,evaluation_id='cpu',gap_id='gap',hypothesis='test')
    assert evaluate_lens(reader,p,lens)['rent']['zero_cuda_verified']
""",
            str(tmp_path),
            PROGRAM,
        ],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


def test_slot_bound_and_duplicate_version(tmp_path):
    f, j, r = api()
    reader = snapshot(tmp_path, 32)
    db = r.MemoryLensRegistry(tmp_path / "registry")
    family = []
    for i in range(17):
        lens = f.ContextualAssociationLens(str(i))
        plan = freeze(reader, lens, min_cases=10)
        family.append((plan, lens))
    j.evaluate_competing_lenses(reader, family, registry=db)
    for i in range(17):
        row = db.get(str(i), 1)
        if i < 16:
            assert row["slot_index"] == i
        else:
            assert row["state"] == "DORMANT" and row["retirement_reason"] == "slots_full"
    with pytest.raises(ValueError):
        j.evaluate_lens(reader, plan, lens, registry=db)
    assert db.verify_integrity()


@pytest.mark.parametrize("exact", [True, False])
def test_binary_forecast_and_entity_alias_removed(tmp_path, exact):
    from core.plastic.memory_experiment_reader import WitnessedOutcomeRecord

    f, j, _ = api()
    reader = snapshot(tmp_path, 32)
    rows = tmp_path / "layer0.jsonl"
    mapped = []
    for row in map(json.loads, rows.read_text().splitlines()):
        if row["source_id"].startswith("item"):
            key = row["source_id"]
            row.update(
                source_kind="belief_claim",
                claim_id=key,
                source_id="belief_claim:" + key,
                target_ref=key,
            )
        mapped.append(json.dumps(row))
    rows.write_text("\n".join(mapped) + "\n")
    reader = MemoryExperimentReader(tmp_path)
    # Substitute the host's typed projection to test a binary target independently of the exit reader.
    inputs = list(reader._inputs)
    inputs[3] = [
        WitnessedOutcomeRecord(
            o.outcome_id,
            "belief_ledger_verification",
            o.occurred_at_utc,
            o.acquired_at_utc,
            o.root_ancestry,
            target_ref=o.target_ref,
            cue=o.cue,
            entity=o.target_ref,
            claim_id=o.target_ref if exact else "different",
            verdict="confirmed",
            trust_and_taint="host_verification",
        )
        for o in inputs[3]
    ]
    reader._inputs = tuple(inputs)
    lens = f.ContextualAssociationLens("binary")
    plan = freeze(reader, lens, min_cases=8)
    assert all(not c.context["entity"] for c in j.evaluation_cases(reader, plan))
    result = j.evaluate_lens(reader, plan, lens)
    if exact:
        assert result["prediction"] == dict(brier_incumbent=1, brier_candidate=0, brier_lift=1)
    else:
        assert all(value is None for value in result["prediction"].values())


def test_guest_timeout_and_oversized_state():
    f, _, _ = api()
    for body in ["while True: pass", "return 'x' * 3000000"]:
        lens = f.ProgramLens(
            "broken",
            f"def fit(train_cases, config):\n    {body}\ndef rank(context, records, state): return []",
        )
        with pytest.raises(ValueError):
            lens.fit([])


def test_future_identity_collision_refused(tmp_path):
    f, _, _ = api()
    snapshot(tmp_path, 32)
    path = tmp_path / "layer0.jsonl"
    duplicate = json.loads(path.read_text().splitlines()[0])
    with path.open("a") as out:
        out.write(json.dumps(dict(duplicate, acquired_at_utc=5000)) + "\n")
    with pytest.raises(ValueError, match="ambiguous"):
        freeze(MemoryExperimentReader(tmp_path), f.ContextualAssociationLens("collision"))


def test_audit_rejects_seen_roots(tmp_path):
    f, j, r = api()
    reader = snapshot(tmp_path / "a", 40)
    lens = f.ContextualAssociationLens("reused")
    db = r.MemoryLensRegistry(tmp_path / "registry")
    j.evaluate_lens(reader, freeze(reader, lens, min_cases=10), lens, registry=db)
    snapshot(tmp_path / "b", 40, 3000)
    p = tmp_path / "b" / "layer0.jsonl"
    p.write_text(p.read_text().replace('["item-3200"]', '["item-1000"]'))
    later = MemoryExperimentReader(tmp_path / "b")
    with pytest.raises(ValueError, match="root"):
        j.audit_shadow_lens(db, later, freeze(later, lens, min_cases=10), lens)


def test_rejected_owner_binding_never_rewarded(tmp_path):
    from core.plastic.meaning_ledger import MeaningLedger, CorrectionEvent, TargetRef

    f, j, _ = api()
    snapshot(tmp_path, 32)
    (tmp_path / "plastic").mkdir()
    ledger = MeaningLedger(db_path=tmp_path / "plastic/meaning_ledger.db", speaker_id="owner")
    ref = TargetRef("memory", "item-1300")
    ledger.record_correction(
        CorrectionEvent("negative", "owner", "standing", "wrong match", "reject", rejects=(ref,)),
        owner_authenticated=True,
    )
    ledger.record_correction(
        CorrectionEvent("positive", "owner", "standing", "true match", "confirm", binds=ref),
        owner_authenticated=True,
    )
    reader = MemoryExperimentReader(tmp_path)
    cases = j.evaluation_cases(reader, freeze(reader, f.ContextualAssociationLens("meaning")))
    cues = {case.context["cue"] for case in cases}
    assert "true match" in cues and "wrong match" not in cues


def test_no_extra_fit_fields():
    f, _, _ = api()
    with pytest.raises(ValueError):
        f.ProgramLens("bound", PROGRAM).fit(
            [
                dict(
                    context=dict(query_time_utc=utc(10), cue="", entity="", skill_name=""),
                    records=[],
                    verdict="confirmed",
                )
            ]
        )


def test_holm_can_block_otherwise_positive_pair(tmp_path):
    f, j, _ = api()
    reader = snapshot(tmp_path, 16)
    # Six paired wins would pass individually (two-sided p=.03125).
    source = PROGRAM.replace("if not counts:", "if len(records)>12 or not counts:")
    lenses = [f.ProgramLens(name, source) for name in ("a", "b")]
    pairs = [(freeze(reader, lens, min_cases=6), lens) for lens in lenses]
    result = j.evaluate_competing_lenses(reader, pairs)
    for r in result.values():
        assert r["causal"]["paired_p"] == 0.03125 and not r["causal"]["holm_pass"]
        assert r["verdict"] == "REJECT" and all(r["gates"].values())


def test_replay_checks_tail_outside_k(tmp_path, monkeypatch):
    f, j, _ = api()
    reader = snapshot(tmp_path, 32)
    lens = f.ContextualAssociationLens("unstable")
    rank = f.ContextualAssociationLens._rank
    calls = 0

    def unstable(self, context, records):
        nonlocal calls
        calls += 1
        keys = rank(self, context, records)
        return keys[:1] if 16 < calls <= 32 else keys

    monkeypatch.setattr(f.ContextualAssociationLens, "_rank", unstable)
    report = j.evaluate_lens(reader, freeze(reader, lens, min_cases=10), lens)
    assert not report["rent"]["deterministic"] and report["verdict"] == "REJECT"


def test_registry_cannot_promote_failed_gates(tmp_path):
    f, j, r = api()
    reader = snapshot(tmp_path, 16)
    lens = f.ContextualAssociationLens("spoof")
    plan = freeze(reader, lens)
    db = r.MemoryLensRegistry(tmp_path / "registry")
    db._propose(plan, lens)
    failed = j.evaluate_lens(reader, plan, lens)
    with pytest.raises(ValueError):
        db._finish(plan, dict(failed, verdict="ADMIT_SHADOW"), [])


def test_reject_tampered_program_before_sandbox(tmp_path):
    f, j, _ = api()
    reader = snapshot(tmp_path, 16)
    lens = f.ProgramLens("changed", PROGRAM)
    plan = freeze(reader, lens)
    lens._definition = json.dumps(dict(source=PROGRAM + "\n# changed", config={}))
    with pytest.raises(ValueError):
        j.evaluate_lens(reader, plan, lens)
