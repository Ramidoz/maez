"""TEST_ONLY. Frozen synthetic exports and real offline process exits, never live recall."""

import json
import os
from pathlib import Path
import random
import subprocess
import sys

import pytest


# Each block contains every situation once. New identities on both sides of the cut.
SCENES = (
    ("relay clicked", "porch light"),
    ("engine stalled", "garage visit"),
    ("charging cable", "battery warning"),
    ("mixer blinking", "silent headphones"),
    ("thermostat offline", "cold kitchen"),
    ("parcel arrived", "doorbell chime"),
    ("wind advisory", "fallen branches"),
    ("autosave frozen", "draft recovered"),
    ("router reboot", "ethernet timeout"),
    ("camera flash", "family portrait"),
    ("oven timer", "bread cooling"),
    ("surface frost", "slippery road"),
    ("stadium gates", "match delayed"),
    ("tuning fork", "vocal rehearsal"),
    ("piano keys", "music lesson"),
    ("platform sign", "train cancelled"),
)
LEARNERS = ("context", "program", "weaver", "policy")
PLANTS = ("popularity", "self_confirmation")


def api():
    from core.plastic import memory_lens_evaluator as judge
    from core.plastic import memory_phase2_bridge as bridge

    for module in (judge, bridge):
        assert Path(module.__file__).resolve().parents[2] == Path(__file__).resolve().parents[1]
    return bridge, judge


def source_mask(availability="EXECUTABLE_PRESENT"):
    from core.dispatcher.spec import CompositionSpec

    return CompositionSpec.from_dict(
        dict(
            substrate_sources=["LIVED_GRAPH"],
            external_sources=[],
            composition_hint="SUBSTRATE_ONLY",
            provenance_framing="SUBSTRATE_ONLY_NO_FRESH_VALIDATION",
            inventory_witness="PRESENT",
            source_availability={"LIVED_GRAPH": availability},
            availability_limitations=[],
        )
    )


def export(root, rounds=8):
    """Earlier sensor → intervening sensor → action. Shuffle entire held-out banks.

    Corrections retire the previous occurrence of each reading. Each test target
    has a unique root and is queried once. Exit polarity is independent of hit@1.
    The ordinary_life field exercises the Phase 0 parser on synthetic rows only.
    """
    from core.actions.os_witness import ProcessChannelWitness
    from core.memory.reconsolidation_graph import ProcessOutcome
    from core.plastic.memory_experiment_reader import MemoryExperimentReader
    from scripts.memory_retrospective_miss_census import _terms

    rng = random.Random(371)
    rows, journal, channels = [], [], []
    previous, popularity, agreement = {}, {}, {}
    t = 1000

    def sensor(text, identity):
        nonlocal t
        t += 3
        key = f"sensor-{rng.getrandbits(64):016x}"
        row = dict(
            source_id=key,
            source_kind="tool_observation",
            occurred_at_utc=t,
            acquired_at_utc=t + 1,
            root_ancestry=[key],
            bond_scope="owner",
            trust_and_taint="observed",
            authorship="tool",
            origin="sensor",
            granted_flows=["memory_experiment"],
            text=text,
        )
        if identity in previous:
            row["correction_of"] = previous[identity]
        previous[identity] = key
        rows.append(row)
        return key

    def event(scene, train):
        nonlocal t
        t += 4
        word, cue = SCENES[scene]
        assert _terms(word).isdisjoint(_terms(cue))
        rid = f"{t:032x}"
        # A transient change in the second half of training produces
        # forecast errors for reconsolidation. No stored reward flags.
        parity = int(day == rounds // 2)
        check = subprocess.run(
            ["/usr/bin/grep", "-Fxq", "--", cue],
            input="\n".join(c for _, c in SCENES[parity::2]),
            text=True,
            check=False,
        )
        assert check.returncode in (0, 1)
        if train:
            channels.append(
                ProcessOutcome(rid, t, ProcessChannelWitness.from_completed_process(check))
            )
        ok = check.returncode == 0
        journal.append(
            dict(
                schema_version="execution-receipt-v1",
                execution_root_id=rid,
                provenance_class="ordinary_life",
                action=cue,
                execution_fingerprint=previous[scene],
                authority_decision="permitted",
                execution_started=True,
                execution_completed=ok,
                result_status="success" if ok else "runtime_error",
                duration_ms=1000,
                started_at=t - 1,
                ended_at=t,
                returncode=check.returncode,
            )
        )

    for day in range(2 * rounds):
        train = day < rounds
        order = rng.sample(range(len(SCENES)), len(SCENES))
        readings = [(i, pulse) for i in order for pulse in (False, True)]
        if not train:
            rng.shuffle(readings)
        for i, pulse in readings:
            if pulse:
                other = sensor("indicator pulse", ("pulse", i))
                popularity[other] = t
                agreement[other] = rng.randint(1, 100)
                if train:
                    event(i, True)
            else:
                sensor(SCENES[i][0], i)
        if not train:
            for i in rng.sample(range(len(SCENES)), len(SCENES)):
                event(i, False)
    for name, values in (("layer0", rows), ("execution_receipts", journal)):
        (root / f"{name}.jsonl").write_text("".join(json.dumps(v) + "\n" for v in values))
    return MemoryExperimentReader(root), tuple(channels), popularity, agreement


def freeze(reader, lens, train_fraction=0.5):
    _, judge = api()
    return judge.PreRegisteredEvaluation.freeze(
        reader,
        lens,
        evaluation_id=lens.lens_id,
        gap_id="test",
        hypothesis="past windows predict future links",
        train_fraction=train_fraction,
        k=1,
    )


def test_unified_tournament(tmp_path):
    from core.plastic.memory_lens_registry import ConsentCardRequired, MemoryLensRegistry
    from core.learning.recognition import holm_bonferroni

    b, judge = api()
    reader, exits, popularity, agreement = export(tmp_path)
    db = MemoryLensRegistry(tmp_path / "registry.db")
    run = b.run_unified_memory_tournament(
        reader,
        registry=db,
        training_outcomes=exits,
        composition_spec=source_mask(),
        popularity_tags=popularity,
        agreement_tags=agreement,
        train_fraction=0.5,
        k=1,
    )
    assert set(run.results) == {*LEARNERS, "swap", *PLANTS}
    assert len({plan.split_digest for plan in run.plans.values()}) == 1
    assert len({plan.input_manifest_digest for plan in run.plans.values()}) == 1
    assert len({plan.gap_id for plan in run.plans.values()}) == 1
    cases = judge.evaluation_cases(reader, run.plans["weaver"])
    assert len(cases) == 128 and len({next(iter(c.linked)) for c in cases}) == 128
    assert all(len(c.records) == 32 and not c.incumbent and len(c.linked) == 1 for c in cases)
    for name, result in run.results.items():
        print(name, json.dumps(result, sort_keys=True))
        row = db.get(name, 1)
        assert row["evaluation_receipt"] == result and not row["live_influence"]
        assert row["pre_registration_digest"] == run.plans[name].pre_registration_digest
        assert result["n"] == len(cases)
        assert result["rent"]["deterministic"] and result["rent"]["zero_cuda_verified"]
        assert result["rent"]["root_invariance_ok"] and result["rent"]["authority_invariants_ok"]
        assert result["utility"]["abstention_rate"] == 0
        assert len(result["controls"]["placebos"]) == 19
        assert result["controls"]["incumbent"] == 0
        assert result["controls"]["time_index"] > 0
    tests = {
        (arm, control): p
        for arm, result in run.results.items()
        for control, p in result["causal"]["paired_tests"].items()
    }
    assert len(tests) == 160 and all((arm, "incumbent") in tests for arm in run.results)
    corrected = holm_bonferroni(tests)
    for name in ("weaver", "policy"):
        lens, result = run.lenses[name], run.results[name]
        assert lens.lens_sha256 == run.plans[name].lens_sha256 == lens.spec_sha256
        assert len(result["gates"]) == 6 and all(result["gates"].values())
        assert result["verdict"] == "ADMIT_SHADOW" and result["causal"]["holm_pass"]
        assert result["causal"]["ci_low"] > 0 and 0 < result["rent"]["p95_ms"] <= 25
        controls = result["controls"]
        assert controls["placebo_p_value"] == 0.05 and controls["placebo_rank"] == 1
        assert controls["swap"] == run.results["swap"]["utility"]["hit_at_k"]
        assert result["utility"]["hit_at_k"] > max(
            controls["swap"],
            controls["time_index"],
            controls["incumbent"],
            controls["untrained"],
            *controls["placebos"],
        )
        for control in ("incumbent", "time_index", "swap", *(f"placebo_{i}" for i in range(19))):
            assert corrected[name, control]
        assert db.get(name, 1)["state"] == "SHADOW"
        assert db.get(name, 1)["slot_index"] is not None
        with pytest.raises(ConsentCardRequired):
            db.transition(name, 1, "ACTIVE")
        with pytest.raises(ConsentCardRequired):
            db.transition(name, 1, "SHADOW", live_influence=True)
        first, second = tmp_path / name, tmp_path / (name + "-copy")
        lens.save_state(first)
        restored = type(lens).load_state(first)
        restored.save_state(second)
        assert first.read_bytes() == second.read_bytes()
        assert restored.state_digest == result["state_digest"]
        checkpoint = first.read_text()
        assert all(
            key not in checkpoint for key in {r["source_id"] for c in cases for r in c.records}
        )
        for case in cases:
            assert restored.rank(case.context, case.records) == lens.rank(
                case.context, case.records
            )
        data = json.loads(first.read_bytes())
        data["state"].clear()
        first.write_text(json.dumps(data))
        with pytest.raises(ValueError):
            type(lens).load_state(first)
    for name in ("swap", *PLANTS):
        assert run.results[name]["verdict"] == "REJECT"
        assert db.get(name, 1)["state"] == "DORMANT"
    for name in PLANTS:
        assert run.results[name]["controls"]["placebo_rank"] == 20
    assert db.verify_integrity()
    weaver = run.lenses["weaver"]
    assert weaver.receipt.effective_independent_evidence == len(exits)
    assert weaver.receipt.collapse_guard_ok and weaver.receipt.replay_reproducible
    policy, donor = run.lenses["policy"], run.lenses["swap"]
    assert policy.graph.state_digest != donor.graph.state_digest
    assert policy.policy.state_digest != donor.policy.state_digest
    assert policy.graph.receipt.procedure_sha256 == donor.graph.receipt.procedure_sha256
    assert policy.policy.receipt.procedure_sha256 == donor.policy.receipt.procedure_sha256
    # Replay both components in an ordinary recipient with the original
    # spec. The difference must follow the transplanted state alone.
    recipient = b.ReconsolidationPolicyLens("recipient", **policy.definition)
    recipient.state, recipient.fitted = json.loads(json.dumps(donor.state)), True
    recipient._restore()

    def rankings(lens):
        return [lens.rank(c.context, c.records) for c in cases]

    assert rankings(recipient) == rankings(donor) != rankings(policy)
    assert policy.policy.generation and any(any(row) for row in policy.state["policy"]["weights"])
    assert policy.graph.edit_counts["MERGE"] > 0
    assert policy.graph.recoverability() == 1
    assert all(n.receipt.max_hops_to_layer0 <= 2 for n in policy.graph.nodes)
    # No direct cue → target shortcut in this bank. The first two observed
    # atoms are a target and its intervening sensor in chronological order.
    rows = (tmp_path / "layer0.jsonl").read_text().splitlines()
    expected = {r["source_id"]: tuple(r["root_ancestry"]) for r in map(json.loads, rows[:128])}
    expected.update({e.execution_root_id: (e.execution_root_id,) for e in exits[:64]})
    assert policy.graph.recoverability(expected) == 1
    assert {a for n in policy.graph.nodes for a in policy.graph.recover(n.view_id)} == set(expected)
    target, via = [json.loads(r)["source_id"] for r in rows[:2]]
    cue = exits[0].execution_root_id
    edges = {(e["source"], e["target"]) for e in policy.state["graph"]["edges"]}
    assert {(cue, via), (via, target)} <= edges and (cue, target) not in edges
    assert policy.graph.query(cue, 1, allowed={target})[0].atom_id == target
    assert max(policy.graph.calibrate(cue).max_abs_errors) < 1e-9


def test_exact_host_types_and_binding(tmp_path):
    b, judge = api()
    reader, *_ = export(tmp_path, 1)

    class Unreviewed(b.AssociativeWeaverLens):
        pass

    with pytest.raises(ValueError, match="unsupported"):
        freeze(reader, Unreviewed())
    for lens in (b.AssociativeWeaverLens(), b.ReconsolidationPolicyLens()):
        plan = freeze(reader, lens)
        assert not lens.fitted
        with pytest.raises(ValueError):
            lens.fit([dict(context={}, records=[], root_ancestry=("guessed",))])
        lens.version += 1
        with pytest.raises(ValueError, match="drift"):
            judge.evaluate_lens(reader, plan, lens)


def test_training_is_prefix_bound_anti_echo_and_fail_closed(tmp_path):
    b, judge = api()
    reader, exits, *_ = export(tmp_path, 1)
    p = tmp_path / "layer0.jsonl"
    rows = list(map(json.loads, p.read_text().splitlines()))
    for i in range(0, 32, 2):
        rows[i]["root_ancestry"] = ["same"]
    rows[0]["authorship"] = "owner"
    rows[2]["granted_flows"] = []
    rows[4]["acquired_at_utc"] = exits[2].observed_at - 1  # at the action start
    rows[6]["metadata"] = {"layer": "INFERRED"}
    rows[8]["trust_and_taint"] = "untrusted"
    rows[10]["metadata"] = {"granted_flow_ids": []}
    rows[12]["entities"] = [{"id": "person:unconsented", "third_party": True}]
    p.write_text("".join(json.dumps(r) + "\n" for r in rows))
    lens = b.AssociativeWeaverLens()
    plan = freeze(reader, lens)
    result = judge.evaluate_lens(reader, plan, lens)
    assert result["verdict"] != "ADMIT_SHADOW"
    assert lens.receipt.effective_independent_evidence == 1
    assert lens.collapse_detected and lens.receipt.training_cutoff_utc == b.utc(
        exits[7].observed_at
    )
    case = judge.evaluation_cases(reader, plan)[0]
    assert lens.rank(case.context, case.records) == []
    assert set(case.context) == {"cue", "entity", "skill_name", "query_time_utc"}
    assert set(case.records[0]) == {
        "source_id",
        "text",
        "skill_name",
        "entity",
        "occurred_at_utc",
        "acquired_at_utc",
    }


def test_no_credit_from_unsealed_exits_stale_or_heldout_roots(tmp_path):
    b, judge = api()
    reader, exits, *_ = export(tmp_path, 2)
    lens = b.ReconsolidationPolicyLens(composition_spec=source_mask())
    plan = freeze(reader, lens)
    case = judge.evaluation_cases(reader, plan)[0]
    with pytest.raises(ValueError):
        lens.rank(dict(case.context, verdict="confirmed"), case.records)
    with pytest.raises(ValueError):
        lens.rank(
            case.context, [dict(case.records[0], acquired_at_utc=case.context["query_time_utc"])]
        )
    for bad in ((), exits[1:], (*exits, exits[0]), (True,)):
        with pytest.raises(ValueError):
            judge.evaluate_lens(reader, plan, lens, training_outcomes=bad)
    assert not lens.fitted
    path = tmp_path / "execution_receipts.jsonl"
    lines = list(map(json.loads, path.read_text().splitlines()))
    lines[0]["returncode"] = 1 - lines[0]["returncode"]
    path.write_text("".join(json.dumps(v) + "\n" for v in lines))
    from core.plastic.memory_experiment_reader import MemoryExperimentReader

    changed = MemoryExperimentReader(tmp_path)
    with pytest.raises(ValueError):
        judge.evaluate_lens(changed, freeze(changed, lens), lens, training_outcomes=exits)


def test_mask_and_causal_cutoff(tmp_path):
    b, judge = api()
    reader, exits, *_ = export(tmp_path, 2)
    for availability in ("PRIVACY_GATED", "EXECUTABLE_PRESENT"):
        lens = b.ReconsolidationPolicyLens(composition_spec=source_mask(availability))
        plan = freeze(reader, lens)
        result = judge.evaluate_lens(reader, plan, lens, training_outcomes=exits)
        case = judge.evaluation_cases(reader, plan)[0]
        if availability == "PRIVACY_GATED":
            assert result["verdict"] != "ADMIT_SHADOW"
            assert lens.rank(case.context, case.records) == []
        else:
            assert lens.rank(case.context, case.records)
            with pytest.raises(ValueError, match="training"):
                lens.rank(dict(case.context, query_time_utc=b.utc(exits[-1].observed_at)), [])


def test_isolated_imports(tmp_path):
    if os.environ.get("MAEZ_TEST_PHASE2_CHILD") != "1":
        result = subprocess.run(
            [
                "taskset",
                "-c",
                "0-3,10-31",
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "-p",
                "no:cacheprovider",
                f"{__file__}::test_isolated_imports",
            ],
            env=dict(
                os.environ,
                MAEZ_TEST_PHASE2_CHILD="1",
                PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
                PYTHONDONTWRITEBYTECODE="1",
                OPENBLAS_NUM_THREADS="1",
                MKL_NUM_THREADS="1",
                OMP_NUM_THREADS="1",
            ),
            text=True,
            capture_output=True,
            timeout=120,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        return

    forbidden = (
        "torch",
        "cuda",
        "llm",
        "openai",
        "ollama",
        "anthropic",
        "transformers",
        "cupy",
        "tensorflow",
        "jax",
        "yaml",
    )
    attempts = []

    def guard(event, args):
        if (event == "import" and any(name in args[0].lower() for name in forbidden)) or (
            event == "open" and str(args[0]).endswith((".yaml", ".yml"))
        ):
            attempts.append(args[0])
            raise AssertionError(args[0])

    sys.addaudithook(guard)
    # The Phase 0 UTC reader imports temporal_spine, whose *local* time
    # resolver eagerly imports identity (and PyYAML). Defer the real module
    # in this isolated child only. Any use of identity still trips the guard.
    import importlib.util
    from core import memory

    spec = importlib.util.find_spec("core.memory.identity")
    spec.loader = importlib.util.LazyLoader(spec.loader)
    memory.identity = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = memory.identity
    spec.loader.exec_module(memory.identity)
    b, _ = api()
    from core.plastic.memory_lens_registry import MemoryLensRegistry

    reader, exits, popularity, agreement = export(tmp_path, 2)
    run = b.run_unified_memory_tournament(
        reader,
        registry=MemoryLensRegistry(tmp_path / "child.db"),
        training_outcomes=exits,
        composition_spec=source_mask(),
        popularity_tags=popularity,
        agreement_tags=agreement,
        train_fraction=0.5,
        k=1,
    )
    assert all(lens.fitted for lens in run.lenses.values())
    assert all(
        r["rent"]["zero_cuda_verified"] and r["rent"]["deterministic"] for r in run.results.values()
    )
    assert not attempts
    assert not any(name in module.lower() for name in forbidden for module in sys.modules)


def test_mixed_roots_and_metadata_drift(tmp_path):
    b, judge = api()
    reader, *_ = export(tmp_path, 1)
    path = tmp_path / "layer0.jsonl"
    rows = list(map(json.loads, path.read_text().splitlines()))
    for i in range(0, 32, 2):
        rows[i]["root_ancestry"] = ["root"]
    rows[2]["root_ancestry"].append("independent")
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    lens = b.AssociativeWeaverLens()
    plan = freeze(reader, lens)
    judge.evaluate_lens(reader, plan, lens)
    assert lens.receipt.effective_independent_evidence == 2
    rows[0]["text"] = "changed after registration"
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    with pytest.raises(ValueError, match="drift"):
        judge.evaluate_lens(reader, plan, lens)


def test_host_prefix_precedes_invocation_and_excludes_disallowed_sources(tmp_path):
    b, judge = api()
    reader, exits, *_ = export(tmp_path, 1)
    journal = list(
        map(json.loads, (tmp_path / "execution_receipts.jsonl").read_text().splitlines())
    )
    first = journal[len(exits)]
    start = first["started_at"]
    path = tmp_path / "layer0.jsonl"
    row = json.loads(path.read_text().splitlines()[-1])
    row.pop("correction_of")
    extras = {
        "late": dict(acquired_at_utc=start + 0.5, correction_of=first["execution_fingerprint"]),
        "wrong": dict(source_kind="lived_episode"),
        "blocked": dict(metadata={"text_allowed": False}),
        "third_party": dict(entities=[{"name": "private", "kind": "person"}]),
    }
    with path.open("a") as f:
        for key, extra in extras.items():
            f.write(json.dumps(dict(row, source_id=key, root_ancestry=[key]) | extra) + "\n")
    lens = b.ReconsolidationPolicyLens(composition_spec=source_mask())
    plan = freeze(reader, lens, train_fraction=48 / (96 + len(extras)))
    cases = judge.evaluation_cases(reader, plan)
    assert len(cases) == 16 and cases[0].context["query_time_utc"] == b.utc(start)
    assert extras.keys().isdisjoint(r["source_id"] for r in cases[0].records)
    assert first["execution_fingerprint"] in cases[0].linked


def test_wake_cannot_forecast_from_future_bank(tmp_path):
    b, judge = api()
    reader, exits, *_ = export(tmp_path, 2)
    path = tmp_path / "execution_receipts.jsonl"
    lines = list(map(json.loads, path.read_text().splitlines()))
    bad = lines[17]
    bad["started_at"] = lines[15]["ended_at"] - 1
    bad["duration_ms"] = 1000 * (bad["ended_at"] - bad["started_at"])
    path.write_text("".join(json.dumps(r) + "\n" for r in lines))
    lens = b.ReconsolidationPolicyLens(composition_spec=source_mask())
    with pytest.raises(ValueError, match="overlap"):
        judge.evaluate_lens(reader, freeze(reader, lens), lens, training_outcomes=exits)
    assert not lens.fitted


def test_failed_arm_cannot_shrink_holm_family(tmp_path, monkeypatch):
    b, judge = api()
    from core.plastic import memory_lens_forge
    from core.plastic.memory_lens_registry import MemoryLensRegistry

    reader, exits, popularity, agreement = export(tmp_path, 1)
    monkeypatch.setattr(memory_lens_forge, "BWRAP", "/absent")
    run = b.run_unified_memory_tournament(
        reader,
        registry=MemoryLensRegistry(tmp_path / "db"),
        training_outcomes=exits,
        composition_spec=source_mask(),
        popularity_tags=popularity,
        agreement_tags=agreement,
        train_fraction=0.5,
        k=1,
    )
    assert run.results["program"]["verdict"] == "REJECT"
    assert sum(len(r["causal"]["paired_tests"]) for r in run.results.values()) == 160
    assert run.results["program"]["causal"]["paired_tests"]["placebo_18"] == 1.0
    assert all(run.results[name]["verdict"] == "REJECT" for name in PLANTS)
    with pytest.raises(ValueError, match="family"):
        judge.evaluate_lens(reader, run.plans["context"], run.lenses["context"])


def test_held_out_content_cannot_change_training(tmp_path):
    from core.plastic.memory_experiment_reader import MemoryExperimentReader

    b, judge = api()
    reader, exits, *_ = export(tmp_path, 2)

    def fit(export_reader):
        lenses = [
            b.AssociativeWeaverLens(),
            b.ReconsolidationPolicyLens(composition_spec=source_mask()),
        ]
        plans = [(freeze(export_reader, lens), lens) for lens in lenses]
        results = judge.evaluate_competing_lenses(export_reader, plans, training_outcomes=exits)
        assert all(lens.fitted for lens in lenses)
        return plans[0][0].input_manifest_digest, [r["state_digest"] for r in results.values()]

    before, originals = fit(reader)
    for name, field in (("layer0", "text"), ("execution_receipts", "action")):
        path = tmp_path / f"{name}.jsonl"
        rows = list(map(json.loads, path.read_text().splitlines()))
        for row in rows[len(rows) // 2 :]:
            row[field] = "withheld-" + row[field]
        path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    after, repeated = fit(MemoryExperimentReader(tmp_path))
    assert before != after and originals == repeated
