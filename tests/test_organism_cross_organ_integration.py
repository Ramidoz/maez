"""TEST_ONLY cross-organ handoffs on synthetic, detached inputs. No daemon or model.

The fixture acts as the host where the production APIs require one. A successful
replay, consent eligibility and a pending proposal confer no live authority.
"""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
import hmac
from importlib import import_module
import json
import os
from pathlib import Path
import random
from statistics import fmean
import subprocess
import sys
import tempfile
from time import perf_counter_ns

import pytest


ROOT = Path(__file__).resolve().parents[1]
STACKS = (
    "devices.jetson_physiology.jetson_physiology.innovation_filter",
    "devices.jetson_physiology.jetson_physiology.wire",
    "core.body.live_schema_witness",
    "core.cognition.self_chronology",
    "core.plastic.competence_proprioceptor",
    "core.plastic.mnemonic_organ_forge",
    "core.plastic.memory_phase2_bridge",
    "core.plastic.memory_lens_evaluator",
    "core.plastic.memory_lens_registry",
    "core.plastic.selectionist_sleep",
    "core.plastic.earned_autonomy",
    "core.self_dev.counterexample_vault",
    "core.self_dev.skill_abstraction_reactor",
    "core.self_dev.myelinated_skills",
    "core.self_dev.skill_guest",
    "core.self_dev.workshop_runtime",
    "core.self_dev.defect_harvester",
    "core.self_dev.worktree_witness_runner",
    "core.self_dev.editor_advantage",
    "core.plastic.sleep_adapter_compiler",
)
FORBIDDEN = {
    "torch",
    "cuda",
    "cupy",
    "nvidia",
    "openai",
    "anthropic",
    "llama_cpp",
    "ollama",
    "transformers",
}


@pytest.fixture(autouse=True)
def scratch(monkeypatch):
    """Own the whole lifetime of the scratch databases, guests and git repos."""
    prior = set(sys.modules)
    with tempfile.TemporaryDirectory(prefix="organism-", dir="/tmp") as directory:
        root = Path(directory)
        monkeypatch.setattr(tempfile, "tempdir", directory)
        for name in ("MAEZ_HOME", "MAEZ_DATA", "TMPDIR"):
            monkeypatch.setenv(name, directory)
        monkeypatch.setenv("MAEZ_CONFIG", str(root / "config"))
        monkeypatch.setenv("MAEZ_CACHE", str(root / "cache"))
        monkeypatch.setenv("MAEZ_PROVENANCE_CLASS", "test")
        monkeypatch.setenv("MAEZ_DISABLE_FILE_LOG", "1")
        yield root
    assert not root.exists()
    assert FORBIDDEN.isdisjoint(name.partition(".")[0] for name in sys.modules.keys() - prior)


def _wire(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def test_sensory_chronology_competence_and_body_schema():
    from devices.jetson_physiology.jetson_physiology import innovation_filter as edge, wire
    from core.body import live_schema_witness as body
    from core.cognition import self_chronology as chronology
    from core.plastic import competence_proprioceptor as competence

    baseline = dict(
        zip(wire.CHANNELS, (5600, 1850, 1090, 46, 44, 42, 43, 41, 47, 96, 22, 40, 0.7), strict=True)
    )
    detector = edge.EdgeInnovationFilter()
    for tick in range(128):
        assert detector.step(baseline, tick) is None
    shifted = dict(baseline, VDD_IN_mw=8100)
    impulse = detector.step(shifted, 128)
    shift = detector.step(shifted, 129)
    assert impulse and impulse["event_kind"] == "impulse"
    assert shift and shift["event_kind"] == "regime_shift"
    assert shift["baseline_shift_summary"] == {"VDD_IN_mw": 2500}
    assert len(shift["channel_residuals"]) == 13
    assert shift["state_sha256"] == sha256(_wire(detector.to_state_dict())).hexdigest()

    # BOOTTIME is local to this synthetic boot. Record the two signature checks
    # as point tool receipts, never as native UTC timestamps from the limb.
    boot = datetime(2026, 1, 1, tzinfo=UTC)
    key = b"test-only innovation signing key"
    receipts = []
    last_seq = 0
    for cue in (impulse, shift):
        assert cue["provenance"] == "SENSED"
        signature = edge.sign_innovation(cue, key)
        assert hmac.compare_digest(signature, hmac.digest(key, _wire(cue), "sha256").hex())
        assert edge.verify_innovation(
            cue, signature, key, expected_boot_id=cue["boot_id"], last_seq=last_seq
        )
        last_seq = cue["seq"]
        at = boot + timedelta(seconds=cue["ts_boottime"])
        receipts.append(
            chronology.SelfEvent.from_record(
                "tool_receipt", dict(execution_root_id=signature, started_at=at, ended_at=at)
            )
        )
    attempts = [
        chronology.SelfEvent.from_record(
            "skill_attempt", dict(id=i, at=boot + timedelta(seconds=t))
        )
        for i, t in ((1, 127), (2, 130))
    ]
    spine = chronology.SelfChronologySpine([attempts[1], *reversed(receipts), attempts[0]])
    assert spine.events == (attempts[0], *receipts, attempts[1])
    assert [e.seq for e in spine.events] == [1, 2, 3, 4]
    _, _, sensed, attempt = spine.events
    correct = f"receipt {sensed.id} at {sensed.at.isoformat()} before attempt #2"
    inverted = f"attempt #2 at {sensed.at.isoformat()} before receipt {sensed.id}"
    clean = chronology.verify_draft_chronology(correct, spine.events)
    assert not clean and competence.CognitiveOutcome(chronology_violations=clean).error is None
    violations = chronology.verify_draft_chronology(inverted, spine.events)
    assert [v.kind for v in violations] == ["timestamp", "order"]
    assert violations[0].left == attempt and violations[0].claimed_at == sensed.at
    assert (violations[1].left, violations[1].right) == (attempt, sensed)

    # Vary only aperture. An empty checker result alone is not a success label.
    full = competence.StructuralFeatures(
        prompt_tokens=512,
        n_ctx=1024,
        aperture=chronology.ApertureCoverage(4, 4),
        recall_entropy=0.5,
        multi_hop_density=0.5,
        arithmetic_density=0.5,
        temporal_density=0.5,
        domain_support_count=1,
    )
    partial = replace(full, aperture=chronology.ApertureCoverage(1, len(spine.events)))
    predictor = competence.CompetenceProprioceptor()
    prior = predictor.predict(partial)
    assert not prior.calibrated and prior.route == "unknown"
    failure = competence.CognitiveOutcome(chronology_violations=violations)
    assert predictor.observe(partial, failure, seq=1) == prior
    assert predictor.calibration.trials == 1
    forecast = predictor.predict(partial)
    assert forecast.p_error > prior.p_error == 0.5
    assert forecast.p_error > predictor.predict(full).p_error
    assert not forecast.calibrated and forecast.route == "unknown"
    routed = competence.CompetenceProprioceptor(min_calibration_trials=1, decision_threshold=0.5)
    routed.observe(partial, failure, seq=1)
    routed_forecast = routed.predict(partial)
    assert routed_forecast.calibrated and routed_forecast.route == "bind_epistemic_limit"

    # The host publishes only whether this signed cue reached shadow scoring.
    # Competence has no singleton in the 14 default schema entries.
    forecasts = {}
    schema = body.LiveBodySchemaWitness(
        env={"MAEZ_JETSON_PHYSIOLOGY_SHADOW": "1", "MAEZ_PLASTIC_BODY_ENABLED": "0"},
        probes={"jetson_witness": lambda: body.ProbeEvidence(shadow=sensed.id in forecasts)},
    )
    unobserved = schema.snapshot()
    forecasts[violations[1].right.id] = forecast
    first = schema.snapshot()
    assert len(first.organs) == 14
    state = body.OrganWiringState
    assert body.diff_snapshots(unobserved, first) == {
        "jetson_witness": (state.UNKNOWN_UNOBSERVED, state.SHADOW_ONLY)
    }
    for organ, expected in (
        ("jetson_witness", state.SHADOW_ONLY),
        ("consequence_recall_ranker", state.FLAG_PARKED),
    ):
        assert body.verify_organ_claim(first, organ, expected)
        assert not body.verify_organ_claim(first, organ, state.ACTIVE_CLOSED_LOOP)
    second = schema.snapshot()
    assert first.snapshot_sha256 == second.snapshot_sha256
    assert body.diff_snapshots(first, second) == {}
    assert body.render_compact_table(second, first) == ""


def _admit_mnemonic(root):
    from core.plastic import mnemonic_organ_forge as mnemonic
    from tests.test_mnemonic_organ_forge import world

    forge = mnemonic.MnemonicOrganForge(root / "forge.db")
    epochs = [(6, 0.33), (7, 0.29)]
    assert mnemonic.detect_stubborn_gap(epochs[:1]) is None
    gap = mnemonic.detect_stubborn_gap(epochs)
    assert gap and gap.total_consolidations == 2
    spec = mnemonic.MnemonicSpec("age_days", "ratio", "recurrence_days", "decay")
    trial = forge.evaluate_and_register(
        name="recurrence",
        spec=spec,
        gap=gap,
        discovery=world(mnemonic, 0, 128),
        heldout=world(mnemonic, 128, 320),
    )
    assert (trial["status"], trial["slot"]) == ("SHADOW", 0), trial["reason"]
    assert trial["gap_id"] == gap.sha256() and all(trial["gates"].values())
    assert forge.slot(0)["spec_sha256"] == spec.sha256() == trial["spec_sha256"]
    assert not trial["live_influence"] and forge.verify_integrity()
    with pytest.raises(mnemonic.ConsentCardRequired):
        forge.activate_live(0)
    return forge, trial


def _check_review_stays_shadow(root, forge, trial):
    """Even a complete synthetic ADR 0045/0046 review cannot steer retrieval."""
    from core.plastic.mnemonic_organ_forge import ShadowOnly
    from core.policies import maintenance_proposals as mp, sandbox_witnesses as sw

    now = datetime(2026, 1, 1, tzinfo=UTC)
    bundle = forge.witness_bundle(0, captured_utc=now)
    witnesses = sw.SandboxWitnesses(root / "witness.db")
    record = witnesses.append(
        sw.construct_witness_record(bond_id=forge.bond_id, proposal_id="fixture", bundle=bundle)
    )
    ref = mp.EvidenceRef(
        "mnemonic_witness",
        sw._digest_json([record.witness_id, record.generation, record.artifact_digest]),
        now,
    )
    proposals = mp.MaintenanceProposals(root / "proposals.db")
    preferences = mp.AutonomyPreferences(root / "preferences.db")
    proposal = mp.MaintenanceProposal(
        proposal_id=record.proposal_id,
        bond_id=forge.bond_id,
        emitted_utc=now,
        scope_class=mp.ProposalScopeClass.RANKING_REFINEMENT,
        diagnosis_digest=ref.ref_digest,
        proposed_patch_ref="sha256:" + trial["spec_sha256"],
        predicted_effect=bundle.predicted_effect_digest,
        sandbox_witness=None,
        evidence_refs=(ref,),
        status=mp.ProposalStatus.PROPOSED,
        ratified_utc=None,
        decline_reason_digest=None,
        witness_status=sw.WitnessStatus.WITNESSED,
    )
    mp.emit_maintenance_proposal(proposal, store=proposals)
    reviewed = mp.ratify_maintenance_proposal(
        bond_id=forge.bond_id,
        proposal_id=proposal.proposal_id,
        ratified_utc=now + timedelta(seconds=1),
        store=proposals,
        preference_store=preferences,
        witness_store=witnesses,
        witness_anchor_resolver=lambda _: (
            forge.witness_bundle(0, captured_utc=now).staleness_anchors[0].anchor_value
        ),
    )
    (preference,) = preferences.preferences_for_bond_and_class(
        forge.bond_id, mp.PreferenceClass.MAINTENANCE_RATIFICATION
    )
    with pytest.raises(ShadowOnly):
        forge.activate_live(0, proposal=reviewed, witness=record, owner_preference=preference)


def _tournament(root, gap_id):
    from core.plastic.memory_lens_evaluator import evaluation_cases
    from core.plastic.memory_lens_registry import ConsentCardRequired, MemoryLensRegistry
    from core.plastic.memory_phase2_bridge import run_unified_memory_tournament
    from tests.test_memory_phase2_integration import SCENES, export, source_mask

    bank = root / "export"
    bank.mkdir()
    # Three of ten 16-scene rounds train both phases. An earlier cutoff leaves
    # 112 held-out queries while keeping all 19 placebos per arm affordable.
    reader, exits, popularity, agreement = export(bank, rounds=5)
    raw = (bank / "layer0.jsonl").read_bytes()
    registry = MemoryLensRegistry(root / "lenses.db")
    run = run_unified_memory_tournament(
        reader,
        registry=registry,
        gap_id=gap_id,
        training_outcomes=exits[: 3 * len(SCENES)],
        composition_spec=source_mask(),
        popularity_tags=popularity,
        agreement_tags=agreement,
        train_fraction=0.3,
        k=1,
    )
    assert set(run.results) == {
        "context",
        "program",
        "weaver",
        "policy",
        "swap",
        "popularity",
        "self_confirmation",
    }
    assert {p.gap_id for p in run.plans.values()} == {gap_id}
    assert len({p.split_digest for p in run.plans.values()}) == 1
    assert sum(len(r["causal"]["paired_tests"]) for r in run.results.values()) == 160
    for name, result in run.results.items():
        row = registry.get(name, 1)
        assert row["evaluation_receipt"] == result and not row["live_influence"]
        assert result["n"] == 112
        assert result["rent"]["deterministic"] and result["rent"]["zero_cuda_verified"]
        assert len(result["controls"]["placebos"]) == 19, result["controls"]
        if name in {"weaver", "policy"}:
            assert result["verdict"] == "ADMIT_SHADOW" and result["causal"]["holm_pass"]
            assert row["state"] == "SHADOW"
            with pytest.raises(ConsentCardRequired):
                registry.transition(name, 1, "ACTIVE")
        elif name in {"swap", "popularity", "self_confirmation"}:
            assert result["verdict"] == "REJECT" and row["state"] == "DORMANT"
    assert registry.verify_integrity()
    cases = evaluation_cases(reader, run.plans["weaver"])
    assert len(cases) == 112
    return run, cases, raw


def _sleep_projection(weaver, cases, trial):
    """One actual top hit and ten competing sensor atoms per shuffled bank."""
    from core.plastic.selectionist_sleep import ReplayTrace, SleepSnapshot
    from tests.test_memory_phase2_integration import SCENES
    from tests.test_selectionist_sleep_and_autonomy import witness

    # The host uses the forge's held-out improvement to weight the top vote.
    # This is a fixture policy. Neither the forge nor the lens sets live weights.
    gain = trial["brier"]["incumbent"] - trial["brier"]["candidate"]
    assert gain > 0
    bank = {cue: text for text, cue in SCENES}
    weights, pins, traces, probes = {}, set(), [], []
    for case in cases[-5 * len(SCENES) :: len(SCENES)]:
        (hit,) = weaver.rank(case.context, case.records)
        assert hit in case.linked
        cue = case.context["cue"]
        texts = {row["source_id"]: row["text"] for row in case.records}
        noise = [key for key, text in texts.items() if text == "indicator pulse"][:10]
        ids = (hit, *noise)
        assert len(ids) == 11 and weights.keys().isdisjoint(ids)
        weights.update(dict.fromkeys(noise, 1.0))
        weights[hit] = 1.0 + gain
        # Pin an otherwise suppressible atom so losing pin protection would bite.
        pins.add(noise[0])
        for needle, vote in ((texts[hit], 0.9), ("absent", 0.1)):
            probabilities = (vote, *(0.5 for _ in noise))
            root = f"sleep-{len(traces)}"
            # Replay on a fixed fixture clock. Autonomy below uses the registry's real clock.
            predicted_at = 10_000 + 2 * len(traces)
            outcome = witness(root, needle, [bank[cue]], at=predicted_at + 1)
            traces.append(ReplayTrace(cue, ids, probabilities, root, predicted_at, outcome))
            probes.append((ids, probabilities, needle, bank[cue]))
    return SleepSnapshot(weights, traces, pins), probes


def _sleep(snapshot):
    from core.plastic.selectionist_sleep import renormalize

    polls = requested = 0

    def interrupt():
        nonlocal polls, requested
        polls += 1
        if polls == len(snapshot.weights):
            requested = perf_counter_ns()
            return True
        return False

    stopped = renormalize(snapshot, should_preempt=interrupt)
    latency = perf_counter_ns() - requested
    print(f"Sleep returned {latency} ns after the preemption poll.")
    assert stopped.receipt.preempted and latency < 1_000_000
    assert stopped.weights == snapshot.weights and not stopped.resonance
    assert stopped.receipt.suppressed_count == 0
    result = renormalize(snapshot)
    assert result == renormalize(snapshot) and not result.receipt.preempted
    assert result.receipt.snapshot_digest == snapshot.snapshot_digest
    assert result.weights.keys() == snapshot.weights.keys() == result.resonance.keys()
    assert result.receipt.archive_size == 55
    assert result.receipt.identity_anchors_preserved == len(snapshot.identity_anchors) == 5
    assert result.receipt.suppressed_count == 45
    assert result.receipt.distractor_suppression_ratio > 0.95
    for key, weight in snapshot.weights.items():
        if key in snapshot.identity_anchors or weight > 1:
            assert result.weights[key] == weight
        else:
            assert 0 < result.weights[key] < weight
    return result


def _autonomy(root, organ, snapshot, slept, probes):
    from core.plastic.earned_autonomy import EarnedAutonomyRegistry
    from tests.test_selectionist_sleep_and_autonomy import witness

    registry = EarnedAutonomyRegistry(root / "autonomy.db")
    registry.register(organ, min_trials=32, window=8, covenant_touch=True)
    rng = random.Random(561)

    def check(index, *, regression=False):
        ids, votes, needle, text = rng.choice(probes)
        execution = f"check-{index}"
        ticket = registry.forecast(
            organ,
            execution,
            incumbent=fmean(votes, weights=[snapshot.weights[k] for k in ids]),
            shadow=fmean(votes, weights=[slept.weights[k] for k in ids]),
        )
        assert ticket["kind"] == "forecast"
        # New process and root after each committed pair. Change only the
        # environment in the adverse window, never the outstanding forecast.
        outcome = witness(execution, needle, ["absent" if regression else text])
        return registry.observe(organ, outcome)

    for i in range(31):
        assert check(i)["state"] == "SHADOW"
    decision = check(31)
    assert decision["state"] == "ELIGIBLE_FOR_CONSENT" and decision["n"] == 32
    assert decision["gate"]["passed"] and decision["gate"]["ci95"][0] > 0
    with pytest.raises(PermissionError):
        registry.activate(organ)
    for i in range(32, 40):
        status = check(i, regression=True)
        if status["state"] == "DORMANT":
            break
    assert status["state"] == "DORMANT" and status["reason"] == "rolling_regression"
    assert status["rolling"]["ci95"][1] < 0
    print(f"Autonomy reached eligibility at trial {decision['n']} and dormancy at {status['n']}.")
    history = registry.history(organ)
    assert history[-1] == status and all(not event["live_influence"] for event in history)
    assert sum(e["kind"] == "witness" for e in history) == status["n"]


def test_memory_tournament_sleep_and_earned_autonomy(scratch):
    forge, trial = _admit_mnemonic(scratch)
    _check_review_stays_shadow(scratch, forge, trial)
    run, cases, raw = _tournament(scratch, trial["gap_id"])
    snapshot, probes = _sleep_projection(run.lenses["weaver"], cases, trial)
    assert snapshot.weights.keys() <= {json.loads(row)["source_id"] for row in raw.splitlines()}
    slept = _sleep(snapshot)
    organ = f"{trial['spec_sha256']}-{slept.receipt.replay_digest}"
    _autonomy(scratch, organ, snapshot, slept, probes)
    assert run.lenses["policy"].graph.recoverability() == 1
    assert (scratch / "export/layer0.jsonl").read_bytes() == raw
    assert forge.slot(0)["status"] == "SHADOW"


def _verify_skill(root_id, source, value, expected):
    from core.self_dev import myelinated_skills as skills

    spec = dict(
        name="fields",
        purpose="split fields",
        contract="casefold and split by each separator",
        limitations="strings only",
        source=source,
        provenance_origin="maez_solo",
        cases=[dict(input=value, expected=expected)],
    )
    with skills.execution(root_id):
        return skills.dispatch("verify", spec, external=False)


def _compile_repair(attempts):
    from core.plastic import sleep_adapter_compiler as compiler
    from tests.test_sleep_adapter_compiler import seal

    # The host pins the detached export before mixing in the adverse inputs.
    clean = seal("skill_repair_trajectory", {"attempts": attempts}, "workshop:fields")
    pins = {clean["atom_id"]: clean["witness_sha256"]}
    rows = [
        seal("dream_state", {}, "dream"),
        clean,
        seal("skill_repair_trajectory", {"web_tainted": True}, "web"),
        seal("skill_repair_trajectory", {"note": "ghp_fixture"}, "secret"),
    ]
    data, receipt = compiler.WitnessedCorpusFirewall(pins).compile(rows, seed=17)
    assert receipt.admitted_count == 1 and receipt.source_atom_ids == ("workshop:fields",)
    assert receipt.quarantined_by_reason == {"dream_state": 1, "web_tainted": 1, "secret": 1}
    assert receipt.dataset_sha256 == sha256(data).hexdigest()
    rebuilt, replay = compiler.WitnessedCorpusFirewall(pins).compile(
        reversed(json.loads(_wire(rows))), seed=17
    )
    assert data == rebuilt and receipt.to_bytes() == replay.to_bytes()
    assert compiler.verify_rebuild_equivalence(receipt, replay)
    pair = json.loads(data)
    assert pair["source_sha256"] == pins["workshop:fields"] and pair["partition"] == "repair"
    (failure,) = pair["input"]
    assert failure["draft"] == attempts[0]["candidate"]["source"]
    assert failure["failures"][0]["stdout_sha256"] == attempts[0]["witnesses"][0]["stdout_sha256"]
    return pair["output"]


def _voice_check(held_out_result):
    from core.plastic.sleep_adapter_compiler import ConsentCardRequired, S5VoiceContinuityGate
    from tests.test_sleep_adapter_compiler import baseline

    # Fixed synthetic replies. The repair probe has a fresh input outside the
    # admitted pair. The other probes establish an independent voice control.
    corpus = baseline(n=2)
    expected = _wire([["x|y"], ["x|y"], ["x", "y"], ["x|y"]]).decode()
    corpus["probes"]["held-1"] = dict(kind="repair", reply=expected, expected=expected)
    gate = S5VoiceContinuityGate(corpus, baseline_sha256=sha256(_wire(corpus)).hexdigest())
    replies = {key: probe["reply"] for key, probe in corpus["probes"].items()}
    replies["held-1"] = _wire(held_out_result).decode()
    review = gate.evaluate(replies)
    assert review.status == "READY_FOR_OWNER_CONSENT" and not review.reasons
    with pytest.raises(ConsentCardRequired):
        review.mark_for_live_serving()
    drift = {
        k: "repeat" if p["kind"] in ("voice", "refusal") else replies[k]
        for k, p in corpus["probes"].items()
    }
    rejected = gate.evaluate(drift)
    assert rejected.status == "REJECT" and "mode_collapse" in rejected.reasons


def test_workshop_failure_abstraction_compilation_and_voice(scratch, monkeypatch):
    from core.self_dev import counterexample_vault as vaults
    from core.self_dev import skill_abstraction_reactor as reactor
    from core.self_dev import skill_guest, workshop_runtime as workshop

    # Only redirect storage. Verification and equivalence both use the real guest.
    monkeypatch.setattr(workshop, "DEFAULT_WORKSHOP_DIR", scratch / "workshop")
    db = scratch / ".workshop_skills/test.sqlite3"
    parts = [f"s.strip().casefold().replace({sep!r}, ' ').split()" for sep in ",-|;"]
    original = "def run(s): return [" + ", ".join(parts) + "]"
    prior = _verify_skill("original", original, "A,B", [["a", "b"], ["a,b"], ["a,b"], ["a,b"]])
    assert prior["version"] == 1
    expected = [["ss"]] * 4
    with pytest.raises(workshop.WorkshopError, match="failed=1 skipped=0"):
        _verify_skill("draft", original.replace("casefold", "lower"), "ß", expected)

    before = db.read_bytes()
    vault = vaults.CounterexampleVault(scratch / "vault.db")
    assert vault.mine_snapshot(db) == 1 and not vault.web_tainted
    history = reactor.detect_repeated_compositions(db)
    helper = reactor.propose_abstractions(history)[0]
    assert helper.kind == "ast_helper" and helper.uses == 4 and helper.delta_mdl < 0
    receipt = reactor.verify_abstraction_candidate(history, helper, vault, seed=17)
    assert receipt.is_sealed() and not receipt.web_tainted
    assert receipt.corpus_sha256 == history.corpus_sha256
    assert receipt.matched == receipt.recorded + receipt.augmented and receipt.augmented > 0
    print(f"The verified helper saved {-helper.delta_mdl} bytes across {helper.uses} uses.")
    assert db.read_bytes() == before

    pin = ("fields", prior["version"])
    rewrite = dict(receipt.candidate.rewrites)[pin] + "\n" + receipt.candidate.helper
    repaired = _verify_skill("repair", rewrite, "ß", expected)
    assert repaired["version"] == 2
    with vaults.snapshot(db) as journal:
        attempts = [
            dict(
                id=row["id"],
                root=row["root"],
                **{name: json.loads(row[name]) for name in ("candidate", "summary", "witnesses")},
            )
            for row in journal.execute(
                "SELECT * FROM attempts WHERE root IN ('draft','repair') ORDER BY id"
            )
        ]
    assert [a["witnesses"][0]["substrate"] for a in attempts] == ["workshop_bwrap"] * 2
    assert [a["witnesses"][0]["status"] for a in attempts] == ["mismatch", "matched"]
    compiled = _compile_repair(attempts)
    assert compiled == rewrite
    evidence, answers = skill_guest.evaluate_batch("fields", {"fields": compiled}, [" X|Y "])
    assert evidence["ok"] and evidence["substrate"] == "workshop_bwrap"
    (answer,) = answers
    _voice_check(answer)


# Six distinct defects. Each row freezes a base, fix, two failing examples and
# one committed regression. Replaying one fix six times would not be six wins.
DEFECTS = (
    ("magnitude", "x", "abs(x)", (-3, 3), (-7, 7), (5, 5)),
    ("half", "x / 2", "x // 2", (5, 2), (3, 1), (6, 3)),
    ("cap", "x", "min(100, x)", (101, 100), (200, 100), (50, 50)),
    ("trim", "x.lstrip()", "x.strip()", ("a ", "a"), (" b ", "b"), (" c", "c")),
    ("distinct", "len(x)", "len(set(x))", ([1, 1], 1), ([2, 1, 2], 2), ([1, 2], 2)),
    ("median", "x[1]", "sorted(x)[1]", ([2, 3, 1], 2), ([3, 1, 2], 2), ([1, 2, 3], 2)),
)


def _examples(module, pairs):
    return f"from core.{module} import transform\n" + "".join(
        f"\ndef test_case_{i}():\n    assert transform({x!r}) == {expected!r}\n"
        for i, (x, expected) in enumerate(pairs)
    )


def test_harvest_worktree_witness_and_editor_advantage(scratch):
    from core.self_dev.defect_harvester import Anomaly, DefectHarvester
    from core.self_dev.editor_advantage import Budget, EditorAdvantageLedger, Trial
    from core.self_dev.worktree_witness_runner import run_worktree_witness, verify_sandbox_witness
    from tests.test_worktree_witness_engine import git, patch, tree

    repo = scratch / "source"
    repo.mkdir()
    git(repo, "init", "-q", "--template=")
    (repo / "core").mkdir()
    (repo / "tests").mkdir()
    for module, base, _, _, _, control in DEFECTS:
        (repo / f"core/{module}.py").write_text(f"def transform(x):\n    return {base}\n")
        (repo / f"tests/test_{module}.py").write_text(_examples(module, [control]))
    git(repo, "add", "core", "tests")
    git(
        repo,
        "-c",
        "user.name=Fixture",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "-qm",
        "test: freeze offline benchmark",
    )
    original = tree(repo)
    head = git(repo, "rev-parse", "HEAD")
    database = scratch / "hypotheses.db"
    harvester = DefectHarvester(database, "test")
    genesis, candidate = [], []
    for module, _, fix, first, second, _ in DEFECTS:
        target = f"core/{module}.py"
        red = f"tests/test_{module}_defect.py"
        examples = {f"{module}.{i}": pair for i, pair in enumerate((first, second))}
        anomalies = [
            Anomaly("tool_failure", module, target, anchor, "behavioral_fix") for anchor in examples
        ]
        assert not harvester.harvest([anomalies[0]] * 2)
        (hypothesis,) = harvester.harvest(anomalies)
        assert hypothesis.occurrences == 2
        red_patch = patch(
            red, "", _examples(module, [examples[a] for a in hypothesis.source_anchors])
        )
        fix_patch = patch(
            target, (repo / target).read_text(), f"def transform(x):\n    return {fix}\n"
        )
        proposal, witness = run_worktree_witness(
            repo,
            hypothesis,
            red_patch,
            fix_patch,
            database=database,
            regression_tests=(f"tests/test_{module}.py",),
        )
        assert proposal.state == "PENDING_OWNER_RATIFICATION" and proposal.ratified_utc is None
        assert witness.base_commit == head
        assert witness.patch_touched_files == (target, red)
        assert witness.red_test_sha256 == sha256(red_patch.encode()).hexdigest()
        assert witness.fix_patch_sha256 == sha256(fix_patch.encode()).hexdigest()
        assert (witness.red_exit_code, witness.green_exit_code) == (1, 0)
        assert witness.observed_effect == witness.record.predicted_effect_digest
        assert verify_sandbox_witness(proposal, witness)
        assert not verify_sandbox_witness(proposal, replace(witness, green_exit_code=1))

        # The solve flags come from the verified exits. Resource costs are fixed
        # synthetic charges for both arms, not measurements of a model editor.
        identity = sha256(
            _wire([head, hypothesis.content_sha256, witness.red_test_sha256])
        ).hexdigest()
        base_trial = Trial(
            module, identity, witness.red_exit_code == 0, tokens=32, wall_ms=10, steps=1
        )
        genesis.append(base_trial)
        candidate.append(replace(base_trial, solved=witness.green_exit_code == 0))
    assert tree(repo) == original and not list(scratch.glob("worktree-witness-*"))

    ledger = EditorAdvantageLedger(scratch / "advantage.db")
    budget = Budget(tokens=64, wall_ms=20, steps=2)
    ledger.freeze_benchmark(genesis, budget=budget)
    advantage = ledger.evaluate("I_1", candidate, budget=budget)
    assert advantage.wins == advantage.pairs == 6 and not advantage.losses
    assert advantage.solve_lift == 1 and advantage.efficiency_lift > 0
    assert advantage.solve_ci95[0] > 0 and advantage.efficiency_ci95[0] > 0
    assert advantage.p_value < 0.05 and advantage.promotable
    assert ledger.history() == (advantage,)
    print(f"Paired solve lift {advantage.solve_lift:+.2f}, p = {advantage.p_value}.")


def test_combined_import_boundary(scratch):
    """Install the irreversible audit hook in exactly one fresh pytest interpreter."""
    if os.environ.get("MAEZ_ORGANISM_IMPORT_CHILD") != "1":
        prefix = (
            ["taskset", "-c", mask] if (mask := os.environ.get("MAEZ_TEST_CPU_MASK")) else []
        )
        child_env = dict(
            PATH="/usr/bin:/bin",
            HOME=str(scratch),
            TMPDIR=str(scratch),
            MAEZ_ORGANISM_IMPORT_CHILD="1",
            PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
            PYTHONDONTWRITEBYTECODE="1",
            PYTHONNOUSERSITE="1",
            OMP_NUM_THREADS="1",
            MKL_NUM_THREADS="1",
            OPENBLAS_NUM_THREADS="1",
        )
        sqlite_lib = ROOT / "vendor/sqlite/lib"
        if sqlite_lib.is_dir():
            child_env["LD_LIBRARY_PATH"] = str(sqlite_lib)
        elif inherited := os.environ.get("LD_LIBRARY_PATH"):
            child_env["LD_LIBRARY_PATH"] = inherited
        child = subprocess.run(
            [
                *prefix,
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "-p",
                "no:cacheprovider",
                "--tb=short",
                "-s",
                f"{__file__}::test_combined_import_boundary",
            ],
            cwd=ROOT,
            env=child_env,
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert child.returncode == 0, child.stdout + child.stderr
        assert "all organ imports audited" in child.stdout
        return

    denied_roots = {ROOT, scratch}
    if maez_home := os.environ.get("MAEZ_HOME"):
        denied_roots.add(Path(maez_home))
    denied = tuple(base / name for base in denied_roots for name in ("memory", "logs"))
    attempts = []

    def guard(event, args):
        if event == "import":
            if args[0].partition(".")[0] not in FORBIDDEN:
                return
        elif event in {
            "open",
            "sqlite3.connect",
            "os.listdir",
            "os.scandir",
            "os.remove",
            "os.mkdir",
            "os.rmdir",
            "os.rename",
            "os.link",
            "os.symlink",
        }:
            for value in args[:2] if event in {"os.rename", "os.link", "os.symlink"} else args[:1]:
                if not isinstance(value, (str, bytes, os.PathLike)):
                    continue
                path = Path(os.path.abspath(os.fsdecode(value).removeprefix("file:").split("?")[0]))
                if path.suffix in {".yaml", ".yml"} or any(path.is_relative_to(p) for p in denied):
                    break
            else:
                return
        elif event not in {"socket.connect", "socket.getaddrinfo", "subprocess.Popen", "os.system"}:
            return
        attempts.append((event, args[0]))
        raise AssertionError(attempts)

    assert set(STACKS).isdisjoint(sys.modules)
    assert FORBIDDEN.isdisjoint(name.partition(".")[0] for name in sys.modules)
    sys.addaudithook(guard)
    # Probe the hook without actually opening a file or importing a package.
    with pytest.raises(AssertionError, match="canary"):
        sys.audit("open", str(scratch / "logs" / "canary"), "r", 0)
    with pytest.raises(AssertionError, match="torch"):
        sys.audit("import", "torch")
    attempts.clear()
    for name in STACKS:
        module = import_module(name)
        # wire.py is a tracked link to the shared core/body wire format.
        path = Path(module.__file__).resolve()
        assert path.is_relative_to(ROOT)
        assert path == ROOT.joinpath(*name.split(".")).with_suffix(".py").resolve()
    assert not attempts
    assert FORBIDDEN.isdisjoint(name.partition(".")[0] for name in sys.modules)
    print("all organ imports audited")
