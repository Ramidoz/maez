"""TEST_ONLY. Frozen synthetic exports and real offline process exits, never live recall."""

import json
from dataclasses import replace
from hashlib import sha256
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


def test_subsecond_native_receipt_matches_exact_ns(tmp_path):
    from core.actions.execution_identity import build_execution_receipt
    from core.actions.os_witness import ProcessChannelWitness
    from core.plastic.memory_experiment_reader import MemoryExperimentReader

    b, judge = api()
    start, end = 1798091861.0075154, 1798091861.1548088
    cp = subprocess.run(["/usr/bin/true"], check=True)
    root = "a" * 32
    receipt = build_execution_receipt(
        execution_root_id=root,
        action="test",
        params={},
        tier=0,
        authority_decision="permitted",
        execution_started=True,
        execution_completed=True,
        result_status="success",
        returncode=cp.returncode,
        started_at=start,
        ended_at=end,
    )
    receipt["provenance_class"] = "ordinary_life"  # synthetic export, never an ordinary sink
    (tmp_path / "execution_receipts.jsonl").write_text(json.dumps(receipt) + "\n")
    reader = MemoryExperimentReader(tmp_path)
    snapshot = judge._snapshot(reader)
    (event,) = snapshot.witnessed_outcomes
    result = b.ProcessOutcome(
        root, 1798091861154808800, ProcessChannelWitness.from_completed_process(cp)
    )
    cohort = b.SensorCohort(reader, snapshot, (event,), (result,))
    assert cohort.start(event) == b.utc(start)
    prior = dict(
        source_id="lamp",
        source_kind="service_started",
        occurred_at_utc=1798091860,
        acquired_at_utc=1798091860,
        root_ancestry=["lamp"],
        origin="sensor",
        tier=0,
        bond_scope="owner",
        trust_and_taint="observed",
        authorship="sensor",
        granted_flows=["memory_experiment"],
        entity="lamp",
        text="",
    )
    from core.plastic.memory_experiment_reader import _record

    cohort.add(event, {}, [_record(prior)], {"lamp"}, judge._view)
    window = cohort.windows[0]["records"][0]
    assert window.started_at == 1798091861007515400
    assert window.outcome is result and result.after(window.started_at) == 1
    drift = b.ProcessOutcome(
        root, result.observed_at + 1, ProcessChannelWitness.from_completed_process(cp)
    )
    with pytest.raises(ValueError, match="mismatch"):
        b.SensorCohort(reader, snapshot, (event,), (drift,))


def test_process_order_uses_ns_even_when_iso_timestamps_round_together(tmp_path):
    from core.actions.os_witness import ProcessChannelWitness

    b, judge = api()
    reader, *_ = export(tmp_path, 1)
    _, (_, windows), _ = judge._prepare(reader, freeze(reader, b.AssociativeWeaverLens()))
    rows = []
    for i, case in enumerate(windows[:2]):
        w = case["records"][0]
        start = 1798091861000000000 + 300 * i
        cp = subprocess.run(["/usr/bin/true"], check=True)
        result = b.ProcessOutcome(
            w.execution.artifact_id, start + 100, ProcessChannelWitness.from_completed_process(cp)
        )
        stamp = b.utc(1798091861)
        rows.append(
            dict(
                context=dict(case["context"], query_time_utc=stamp),
                records=[replace(w, started_at=start, acquired_at_utc=stamp, outcome=result)],
            )
        )
    assert len(list(b._windows(rows, require_process=True))) == 2
    rows[1]["records"][0] = replace(rows[1]["records"][0], started_at=1798091861000000050)
    with pytest.raises(ValueError):
        list(b._windows(rows, require_process=True))


def test_structural_event_and_subject_are_independently_visible(tmp_path):
    b, judge = api()
    reader, *_ = export(tmp_path, 1)
    path = tmp_path / "layer0.jsonl"
    rows = list(map(json.loads, path.read_text().splitlines()))
    for row, kind in zip(rows[:2], ("service_started", "service_stopped"), strict=True):
        row.update(text="", source_kind=kind, entity="db")
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    snapshot = judge._snapshot(reader)
    cohort = b.SensorCohort(reader, snapshot, (), None)
    prefix, _, _ = reader.prefix(knowledge_cutoff_utc=rows[1]["acquired_at_utc"])
    a, z = (cohort.project(r) for r in prefix)
    assert a["entity"] == z["entity"] == "db" and b._key(a) != b._key(z)


def test_malformed_singular_person_metadata_is_not_stringified_into_a_guest(tmp_path):
    b, judge = api()
    reader, *_ = export(tmp_path, 1)
    path = tmp_path / "layer0.jsonl"
    rows = list(map(json.loads, path.read_text().splitlines()))
    for r, field in zip(rows[:2], ("entity", "skill_name"), strict=True):
        r[field] = dict(id="person:1", kind="person", consent=False, name="private")
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    snapshot = judge._snapshot(reader)
    cohort = b.SensorCohort(reader, snapshot, (), None)
    prefix, _, _ = reader.prefix(knowledge_cutoff_utc=rows[1]["acquired_at_utc"])
    assert len(prefix) == 2 and not any(cohort.sensor(r) for r in prefix)


@pytest.mark.parametrize("kind", ["belief_ledger_verification", "read_experience_receipt"])
def test_textless_native_verification_uses_kind_without_exposing_the_answer(tmp_path, kind):
    b, judge = api()
    reader, *_ = export(tmp_path, 1)
    inputs = list(reader._inputs)
    inputs[3] = [
        replace(
            o,
            source_kind=kind,
            cue="",
            trust_and_taint="host_verification",
            claim_id="hidden",
            verdict="refuted",
        )
        for o in inputs[3]
    ]
    reader._inputs = tuple(inputs)
    lens = b.AssociativeWeaverLens()
    _, (_, windows), cases = judge._prepare(reader, freeze(reader, lens))
    assert lens.fit(windows).receipt.effective_independent_evidence == len(SCENES)
    assert all(
        c.context["skill_name"] == kind and not c.context["entity"] and not c.context["cue"]
        for c in cases
    )


def test_canonical_textless_sensors_reach_both_lenses(tmp_path):
    from core.body.subscribed.event_stream import EVENT_KINDS

    b, judge = api()
    reader, exits, *_ = export(tmp_path, 2)
    path = tmp_path / "layer0.jsonl"
    rows = list(map(json.loads, path.read_text().splitlines()))
    kinds = sorted(
        EVENT_KINDS
        | {
            "sensor",
            "world_observation",
            "screen_observation",
            "tool_execution_receipt",
            "tool_observation",
        }
    )
    for i, r in enumerate(rows):
        identity = "device:" + sha256(r.pop("text").encode()).hexdigest()
        r.update(
            source_kind=kinds[i % len(kinds)],
            tier=0,
            trust_tier="covenant",
            trust_and_taint="process_exit_only",
            content_sha256=sha256(b"").hexdigest(),
            entities=[dict(id=identity, kind="service", name="relay")],
        )
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    weaver = b.AssociativeWeaverLens()
    policy = b.ReconsolidationPolicyLens(composition_spec=source_mask())
    plan = freeze(reader, weaver)
    _, (_, windows), cases = judge._prepare(reader, plan, training_outcomes=exits)
    assert len(windows) == len(cases) == len(exits)
    assert all(r["text"] is None for c in cases for r in c.records)
    assert weaver.fit(windows).receipt.effective_independent_evidence == len(exits)
    assert policy.fit(windows).policy.generation
    for lens in (weaver, policy):
        assert lens.rank(cases[0].context, cases[0].records)


def test_linked_priors_prefer_exact_identity_once_regardless_of_order(tmp_path):
    b, judge = api()
    reader, *_ = export(tmp_path, 1)
    snapshot = judge._snapshot(reader)
    event = snapshot.witnessed_outcomes[0]
    first, second = snapshot.eligible_records[:2]
    assert event.target_ref == first.source_id
    for records in ([first, second], [second, first]):
        cohort = b.SensorCohort(reader, snapshot, (), None)
        linked = {r.source_id for r in records}
        cohort.add(event, {}, records, linked, judge._view)
        cohort.add(event, {}, records, linked, judge._view)
        (case,) = cohort.windows
        (window,) = case["records"]
        assert window.prior["source_id"] == first.source_id
        assert window.via.artifact_id == second.source_id


def test_non_process_witnesses_train_associations_without_exit_credit(tmp_path):
    b, judge = api()
    reader, *_ = export(tmp_path, 1)
    inputs = list(reader._inputs)
    inputs[3] = [
        replace(
            o,
            source_kind="workshop_skill_attempt",
            trust_and_taint="workshop",
            skill_name=o.cue,
            cue="",
        )
        for o in inputs[3]
    ]
    reader._inputs = tuple(inputs)
    lens = b.AssociativeWeaverLens()
    plan = freeze(reader, lens)
    _, (_, windows), cases = judge._prepare(reader, plan)
    assert len(cases) == len(windows) == len(SCENES)
    assert all(c["records"][0].outcome is None for c in windows)
    assert lens.fit(windows).receipt.effective_independent_evidence == len(SCENES)
    assert lens.rank(cases[0].context, cases[0].records)
    policy = b.ReconsolidationPolicyLens(composition_spec=source_mask())
    assert policy.requires_process_outcomes
    assert not judge.evaluation_cases(reader, freeze(reader, policy))


def test_context_uses_structure_without_english_or_identity_leakage():
    b, _ = api()
    ctx = dict(entity="device:1", skill_name="service_started", cue="lights on")
    value = b._context(ctx)
    assert value == b._context(dict(ctx, cue="different words"))
    assert value != b._context(dict(ctx, entity="device:2"))
    assert value != b._context(dict(ctx, skill_name="service_stopped"))
    assert b._context(dict(ctx, cue="")) == value
    assert any(b._context(dict(entity="", skill_name="", cue="")))


def test_all_successor_horizons_and_actual_time_recency(tmp_path):
    b, judge = api()
    reader, exits, *_ = export(tmp_path, 2)
    lens = b.ReconsolidationPolicyLens(composition_spec=source_mask())
    _, (_, windows), _ = judge._prepare(reader, freeze(reader, lens), training_outcomes=exits)
    lens.fit(windows)
    (atom, record), *_ = lens.state["readings"].items()
    bank = [(atom, record[0], 100), ("recent", record[0], 200), ("old", record[0], 99)]
    pool = lens._pool(windows[0]["context"], bank)
    assert {c.pathway for c in pool} == {"sr_short", "sr_medium", "sr_long", "recency"}
    z = {c.atom_id: c.z for c in pool if c.pathway == "recency"}
    assert z["recent"] - z[atom] == pytest.approx(100 * (z[atom] - z["old"]))


def test_policy_uses_every_configured_horizon(tmp_path):
    b, judge = api()
    reader, exits, *_ = export(tmp_path, 2)
    lens = b.ReconsolidationPolicyLens(
        composition_spec=source_mask(), horizons=(0.2, 0.5, 0.7, 0.9)
    )
    _, (_, windows), _ = judge._prepare(reader, freeze(reader, lens), training_outcomes=exits)
    lens.fit(windows)
    bank = [(k, v[0], v[2]) for k, v in lens.state["readings"].items()]
    pool = lens._pool(windows[0]["context"], bank)
    assert len({c.pathway for c in pool if c.pathway != "recency"}) == len(lens.graph.horizons) == 4


def test_reconsolidation_options_are_sealed_and_drive_bank_and_epochs(tmp_path):
    b, judge = api()
    reader, exits, *_ = export(tmp_path, 2)
    opts = dict(batch_size=3, bank_fraction=0.25, error_threshold=1)
    lens = b.ReconsolidationPolicyLens(composition_spec=source_mask(), **opts)
    assert all(lens.definition[k] == v for k, v in opts.items())
    assert lens.spec_sha256 != type(lens)(composition_spec=source_mask()).spec_sha256
    _, (_, windows), _ = judge._prepare(reader, freeze(reader, lens), training_outcomes=exits)
    lens.fit(windows)
    assert len(lens.state["readings"]) == len(windows) // 4
    assert not lens.graph.edit_counts
    lens.save_state(tmp_path / "policy")
    assert type(lens).load_state(tmp_path / "policy").state_digest == lens.state_digest
    for bad in (dict(batch_size=0), dict(bank_fraction=1), dict(error_threshold=-0.1)):
        with pytest.raises(ValueError):
            type(lens)(**bad)


def test_witness_errors_can_merge_split_and_bridge_without_reusing_an_exit(tmp_path):
    b, judge = api()
    reader, exits, *_ = export(tmp_path, 2)
    lens = b.ReconsolidationPolicyLens(
        composition_spec=source_mask(), batch_size=1, bank_fraction=0.25, error_threshold=0
    )
    _, (_, windows), _ = judge._prepare(reader, freeze(reader, lens), training_outcomes=exits)
    # Two cues share a reading, but their later witnessed exits disagree. A
    # third cue has two different readings that can be bridged, never merged.
    rows = []
    # Partition by the original action, before looking at any result.
    groups = {cue: "ab"[i % 2] for i, (_, cue) in enumerate(SCENES)}
    for i, case in enumerate(windows[:16]):
        (w,) = case["records"]
        cue = (
            ("a", "b", "c", "c")[i]
            if i < 4
            else ("c" if i % 4 == 0 else groups[case["context"]["cue"]])
        )
        text = "shared" if cue != "c" else ("left" if i == 2 else "right")
        rows.append(
            dict(
                context=dict(case["context"], cue=cue),
                records=[replace(w, prior=dict(w.prior, text=text))],
            )
        )
    lens.fit(rows)
    assert {"MERGE", "SPLIT", "BRIDGE"} <= lens.graph.edit_counts.keys()
    roots = [event[0] for event in lens.state["graph"]["events"]]
    assert len(roots) == len(set(roots)) and lens.graph.recoverability() == 1
    control = type(lens)(**(lens.definition | {"error_threshold": 1}))
    assert not control.fit(rows).graph.edit_counts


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
        mask = os.environ.get("MAEZ_TEST_CPU_MASK")
        result = subprocess.run(
            [
                *(["taskset", "-c", mask] if mask else []),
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
    _, (_, windows), _ = judge._prepare(reader, freeze(reader, lens), training_outcomes=exits)
    kept = [case["records"][0].outcome for case in windows]
    assert kept == [e for e in exits if e.execution_root_id != bad["execution_root_id"]]
    assert lens.fit(windows).graph.recoverability() == 1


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
