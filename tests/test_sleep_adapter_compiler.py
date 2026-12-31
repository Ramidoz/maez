"""Synthetic, disconnected journal projections. No training data or model calls."""

import ast
from contextlib import closing
from copy import deepcopy
from dataclasses import FrozenInstanceError, asdict, replace
from hashlib import sha256
import json
import os
from pathlib import Path
import random
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

import pytest


def api():
    from core.plastic import sleep_adapter_compiler

    assert Path(sleep_adapter_compiler.__file__).resolve() == (
        Path(__file__).resolve().parents[1] / "core/plastic/sleep_adapter_compiler.py"
    )
    return sleep_adapter_compiler


def wire(value):
    return json.dumps(value, allow_nan=False, separators=(",", ":"), sort_keys=True)


def digest(text):
    return sha256(text.encode()).hexdigest()


def seal(provenance, payload, atom_id, layer=1):
    body = dict(
        atom_id=atom_id,
        layer=layer,
        bond_scope="owner",
        memory_phase="lived",
        granted_flows=["sleep_adapter_shadow"],
        provenance=provenance,
        payload=payload,
    )
    return dict(body, witness_sha256=digest(wire(body)))


def reseal(row):
    row.pop("witness_sha256", None)
    row["witness_sha256"] = digest(wire(row))
    return row


def pins(rows):
    # Stand-in for the trusted side of the frozen export. No such operation
    # on incoming records is available in the compiler.
    return {r["atom_id"]: r["witness_sha256"] for r in rows if "witness_sha256" in r}


def compile_rows(rows, seed=17):
    return api().WitnessedCorpusFirewall(pins(rows)).compile(rows, seed=seed)


def process(input_value, output, **fields):
    return dict(
        substrate="workshop_bwrap",
        input_sha256=digest(wire(input_value)),
        stdout_sha256=digest(wire(output) + "\n"),
        stderr_sha256=digest(""),
        returncode=0,
        truncated=False,
        timed_out=False,
        duration_ms=0.25,
        **fields,
    )


def attempt(number, expression, returned, version=None):
    meta = dict(
        name="twice",
        purpose="double",
        contract="int to int",
        limitations="integers",
        provenance_origin="maez_solo",
    )
    source = f"def run(x):\n    return {expression}\n"
    cases = [dict(input=3, expected=6), dict(input=0, expected=0)]
    candidate = dict(meta, source=source, cases=cases)
    witnesses = [
        process(
            c["input"],
            answer,
            ok=answer == c["expected"],
            status="matched" if answer == c["expected"] else "mismatch",
            expected_sha256=digest(wire(c["expected"])),
        )
        for c, answer in zip(cases, returned, strict=True)
    ]
    passed = sum(w["ok"] for w in witnesses)
    summary = dict(
        meta,
        source_sha256=digest(source),
        candidate_sha256=digest(wire(candidate)),
        web_tainted=False,
        origin_basis="declared",
        version=version,
        passed=passed,
        skipped=0,
        failed=len(cases) - passed,
    )
    return dict(
        id=number, root=f"root-{number}", candidate=candidate, summary=summary, witnesses=witnesses
    )


def skill():
    attempts = [
        attempt(1, "x", [3, 0]),
        attempt(2, "x + 3", [6, 3]),
        attempt(3, "2 * x", [6, 0], 1),
    ]
    return seal("skill_repair_trajectory", dict(attempts=attempts), "workshop:3")


def stress(attempt_id, version, answer):
    ok = answer == 8
    report = dict(
        operation="stress_test",
        name="twice",
        web_tainted=False,
        seed=7,
        version=version,
        count=1,
        passed=int(ok),
        failed=int(not ok),
        skipped=0,
        ok=ok,
    )
    if not ok:
        report["first_counterexample"] = dict(index=0, input=4, output=answer)
    inputs = [4]
    outputs = [[0, digest("4"), answer]]
    checks = [[4, answer]]
    verdicts = [[0, digest(wire(checks[0])), ok]]
    stages = [
        process(value, result, stage=stage, ok=True, status="returned")
        for stage, value, result in [
            ("generator", dict(seed=7, count=1), inputs),
            ("skill", inputs, outputs),
            ("invariant", checks, verdicts),
        ]
    ]
    return dict(
        attempt=attempt_id,
        root=f"stress-{attempt_id}",
        seed=7,
        count=1,
        passed=int(ok),
        failed=int(not ok),
        generator_sha256=digest("generator"),
        invariant_sha256=digest("check"),
        first_counterexample_input_sha256=None if ok else digest("4"),
        witness=dict(report=report, stages=stages),
        batch=dict(inputs=inputs, outputs=outputs, verdicts=verdicts),
    )


def stressed_skill():
    first = attempt(1, "x + x if x == 3 else 0", [6, 0], 1)
    last = attempt(3, "2 * x", [6, 0], 2)
    first["stress_test"] = stress(1, 1, 0)
    last["stress_test"] = stress(3, 2, 8)
    return seal("skill_repair_trajectory", dict(attempts=[first, last]), "stress:3")


def sandbox(target="core/search/example_client.py"):
    from core.policies import sandbox_witnesses as sw

    # Read the literal driver, never import the model-linked self_dev package or run it.
    runner = Path(__file__).resolve().parents[1] / "core/self_dev/maintenance_runner.py"
    driver = next(
        node.value.value
        for node in ast.parse(runner.read_bytes()).body
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "_DRIVER"
    )
    test = "tests/test_" + Path(target).name
    base = "def items(d):\n    return d.get('items', [])\n"
    candidate = "def items(d):\n    return d.get('items', d.get('rows', []))\n"
    reason = sw._digest_json(["regression", "assertion"])
    case = test + "::test_items"
    results = [
        dict(
            test_id=phase + ":" + case,
            verdict="failed_red" if red else "passed",
            assertion_reason_digest=reason,
            failure_class="AssertionError" if red else "",
            normalized_failure_location=test + ":4" if red else "",
            workspace_read_only=red,
            returncode=int(red),
            stdout_sha256=digest(phase),
            stderr_sha256=digest(""),
        )
        for phase, red in (("base", True), ("candidate", False))
    ]
    hashes = {target: digest(base), test: digest("committed regression")}
    artifacts = dict(
        target=target,
        test=test,
        test_id=case,
        line=4,
        assertion_reason_digest=reason,
        candidate=candidate,
        base_hashes=hashes,
        source_hashes={**hashes, "candidate/" + target: digest(candidate)},
        runner_version="workshop-provider-v1/3.14.0",
        command_argv=["/usr/bin/python3", "-I", "-S", "-B", "-c", driver, test, "test_items"],
        base_commit="c" * 40,
        predicted_transition=["failed_red", "passed"],
        assertion_extractor="python-ast-v1",
        affected_resources=[target],
        isolation="workshop_bwrap",
        fallback=False,
        test_results=results,
        diagnosis="excluded narrative",
    )
    kind = sw.SandboxWitnessKind.WORKTREE_RED_TEST
    effect = sw._observed_effect_digest(kind, artifacts)
    record = dict(
        witness_id="witness-a",
        generation=1,
        bond_id="owner",
        proposal_id="proposal-a",
        witness_kind=kind.value,
        witness_status="witnessed",
        observed_effect_digest=effect,
        predicted_effect_digest=effect,
        artifact_digest=sw._digest_json(artifacts),
        refusal_reason=None,
        staleness_anchors=[
            dict(anchor_kind="commit_hash", anchor_name="HEAD", anchor_value="c" * 40),
            dict(
                anchor_kind="db_cursor",
                anchor_name="sandbox_witnesses:proposal-a",
                anchor_value="1:witness-a",
            ),
            dict(
                anchor_kind="file_hash_set",
                anchor_name="provider_and_regression",
                anchor_value=sw._digest_json(hashes),
            ),
        ],
    )
    return seal(
        "sandbox_witness_repair",
        dict(base=base, record=record, artifacts=artifacts),
        "sandbox:1",
        layer=0,
    )


def correction():
    from core.plastic.meaning_ledger import CorrectionEvent, TargetRef

    event = asdict(
        CorrectionEvent(
            event_id="meaning-4",
            speaker_id="owner",
            scope="standing",
            cue="the blue tray",
            operation="rebind",
            binds=TargetRef("entity", "tray-b"),
            rejects=(TargetRef("entity", "tray-a"),),
            utterance_sha256=digest("owner correction"),
        )
    )
    binding = dict(
        speaker_id="owner",
        scope="standing",
        cue_key="the blue tray",
        target=event["binds"].copy(),
        bind_seq=4,
    )
    anchor = dict(
        source_kind="belief_ledger_verification",
        claim_id=9,
        evidence_ref="sensor-8",
        seq=10,
        superseding_claim_id=None,
        verifier_kind="empirical_sensor",
        verdict="confirmed",
        self_selected=False,
        observed_truth=wire(event["binds"]),
    )
    return seal(
        "owner_correction_calibration",
        dict(
            kind="owner_correction",
            seq=4,
            owner_authenticated=True,
            event=event,
            binding=binding,
            anchor=anchor,
            claim=dict(
                claim_id=9,
                domain="verifiable_world",
                source_kind="tool_witness",
                status="confirmed",
                verification_seq=10,
                superseded_by=None,
                answer_hash=digest(anchor["observed_truth"]),
            ),
        ),
        "meaning:4",
    )


def test_firewall_exact_quarantine_and_witnessed_pairs():
    banned = (
        "freeform_chat",
        "dream_state",
        "self_authored_prose",
        "external_web",
        "web_tainted",
        "unverified_draft",
    )
    rows = [skill(), sandbox()] + [seal(p, {"text": "excluded prose"}, p) for p in banned]
    secret = skill()
    secret["atom_id"] = "secret"
    secret["payload"]["attempts"][-1] = attempt(3, "2*x  # ghp_example", [6, 0], 1)
    missing = correction()
    del missing["witness_sha256"]
    rows.extend([reseal(secret), missing])
    original = deepcopy(rows)
    data, manifest = compile_rows(rows)
    assert rows == original
    assert manifest.admitted_count == 2
    assert manifest.quarantined_by_reason == {
        **dict.fromkeys(banned, 1),
        "secret": 1,
        "missing_witness": 1,
    }
    assert manifest.admitted_count + sum(manifest.quarantined_by_reason.values()) == len(rows)
    assert manifest.source_digests == tuple(sorted(pins(rows[:2]).values()))
    assert data.endswith(b"\n") and len(data.splitlines()) == 2
    pairs = {p["provenance"]: p for p in map(json.loads, data.splitlines())}
    repair = pairs["skill_repair_trajectory"]
    attempts = rows[0]["payload"]["attempts"]
    assert [f["draft"] for f in repair["input"]] == [
        a["candidate"]["source"] for a in attempts[:-1]
    ]
    assert repair["input"][0]["failures"][0]["stdout_sha256"] == digest("3\n")
    assert repair["output"] == attempts[-1]["candidate"]["source"]
    red = pairs["sandbox_witness_repair"]
    assert red["input"]["draft"] == rows[1]["payload"]["base"]
    assert red["input"]["failure"]["verdict"] == "failed_red"
    assert red["output"] == rows[1]["payload"]["artifacts"]["candidate"]
    assert b"excluded" not in data and b"ghp_" not in data + manifest.to_bytes()


def test_nonexclusive_grant_requires_exact_flow_membership():
    row = skill()
    for grant in (["recall", "sleep_adapter_shadow"], ["sleep_adapter_shadow", "recall"]):
        assert compile_rows([reseal(dict(row, granted_flows=grant))])[1].admitted_count == 1
    for invalid in (
        "sleep_adapter_shadow",
        ["sleep_adapter_shadow_extra"],
        [None, "sleep_adapter_shadow"],
    ):
        assert not compile_rows([reseal(dict(row, granted_flows=invalid))])[0]


def test_bond_and_speaker_are_distinct_and_checked_throughout_the_export():
    m = api()
    repair, calibration = sandbox(), correction()
    repair["payload"]["record"]["bond_id"] = "bond-b"
    payload = calibration["payload"]
    payload["event"].update(speaker_id="speaker-b", pick_seq=2)
    payload["binding"]["speaker_id"] = "speaker-b"
    payload["pick"] = dict(
        seq=2, kind="pick_receipt", speaker_id="speaker-b", cue_key=payload["binding"]["cue_key"]
    )
    rows = [reseal(dict(r, bond_scope="bond-b")) for r in (repair, calibration)]
    assert not compile_rows(rows)[0]
    scope = dict(expected_bond_id="bond-b", expected_speaker_id="speaker-b")
    firewall = m.WitnessedCorpusFirewall(pins(rows), **scope)
    data, manifest = firewall.compile(rows, seed=2)
    assert manifest.admitted_count == 2 and b"speaker-b" not in data
    # Without an explicit speaker, the bond itself is the expected speaker.
    inferred = m.WitnessedCorpusFirewall(pins(rows), expected_bond_id="bond-b")
    assert inferred.compile(rows, seed=2)[1].quarantined_by_reason == {"scope": 1}
    for field in ("event", "pick", "binding"):
        bad = deepcopy(rows[1])
        bad["payload"][field]["speaker_id"] = "owner"
        guard = m.WitnessedCorpusFirewall(pins([reseal(bad)]), **scope)
        assert not guard.compile([bad], seed=2)[0]
    rows[0]["payload"]["record"]["bond_id"] = "owner"
    guard = m.WitnessedCorpusFirewall(pins([reseal(rows[0])]), **scope)
    assert not guard.compile(rows[:1], seed=2)[0]


def test_composed_skill_accepts_only_valid_attested_version_pins():
    for deps in (
        {"increment": 2},
        {"twice": 1},
        {"class": 1},
        {"bad.name": 1},
        {"helper": True},
        {"helper": 0},
        {"helper": 2**63},
        ["unbound"],
    ):
        row = skill()
        last = row["payload"]["attempts"][-1]
        source = "from skills.increment import run as inc\ndef run(x):\n    return inc(2*x-1)\n"
        last["candidate"].update(source=source, dependencies=deps)
        last["summary"].update(
            dependencies=deps,
            source_sha256=digest(source),
            candidate_sha256=digest(wire(last["candidate"])),
        )
        data, _ = compile_rows([reseal(row)])
        assert bool(data) == (deps == {"increment": 2})
        if data:
            assert json.loads(data)["output"] == source
            last["summary"]["dependencies"] = {"increment": 1}
            assert not compile_rows([reseal(row)])[0]


def test_private_paths_follow_install_and_data_overrides(monkeypatch, tmp_path):
    m = api()
    for key, name in (
        ("MAEZ_HOME", "install.v1"),
        ("MAEZ_DATA", "store+1"),
        ("MAEZ_CONFIG", "private[0]"),
    ):
        monkeypatch.setenv(key, str(tmp_path / name))
    for path in (
        tmp_path / "install.v1" / "private.db",
        tmp_path / "store+1" / "personal.db",
        tmp_path / "private[0]" / "person.yml",
        "memory/history.db",
        "logs/events.txt",
        "/mnt/other/config/app.yml",
        r"C:\private\memory\events.db",
    ):
        row = skill()
        row["payload"]["note"] = str(path)
        data, receipt = m.WitnessedCorpusFirewall(pins([reseal(row)])).compile([row], seed=2)
        assert not data and receipt.quarantined_by_reason == {"secret": 1}, path
        assert str(path).encode() not in receipt.to_bytes()
    row["payload"]["note"] = str(tmp_path / "installXv1" / "public.py")
    assert compile_rows([reseal(row)])[0]


@pytest.mark.parametrize(
    "secret",
    [
        "-----BEGIN OPENSSH PRIVATE KEY-----",
        "-----BEGIN PRIVATE KEY-----",
        "export SERVICE_TOKEN=abc",
        "OPENAI_API_KEY = 'foo'",
        "password: value",
        "Bearer short-fixture",
        "config/identity.yaml",
        "config/soul.local.yaml",
        "config/soul.local.md",
        "LANGFUSE_SECRET_KEY='fixture'",
        "$SERVICE_TOKEN",
    ],
)
def test_secrets_anywhere_including_unexported_metadata(secret):
    row = sandbox()
    row["payload"]["artifacts"]["diagnosis"] = secret
    data, manifest = compile_rows([reseal(row)])
    assert data == b""
    assert manifest.quarantined_by_reason == {"secret": 1}
    assert secret.encode() not in manifest.to_bytes()


@pytest.mark.parametrize(
    "metadata,reason",
    [
        ({"password": "fixture"}, "secret"),
        ({"SOME_API_TOKEN": "fixture"}, "secret"),
        ({"provenance": ["dream_state"]}, "invalid_evidence"),
        ({"external_web": True}, "external_web"),
        ({"provenance": {"origin": "external_web"}}, "invalid_evidence"),
        ({"granted_flows": []}, "scope"),
        ({"memory_phase": "gestation"}, "scope"),
        ({"consent": False}, "scope"),
        ({"layer": 2}, "scope"),
        ({"unconsented": True}, "scope"),
        ({"trust_and_taint": "web_tainted"}, "web_tainted"),
    ],
)
def test_nested_secret_keys_and_contradictory_provenance(metadata, reason):
    row = skill()
    row["payload"]["attempts"][0]["witnesses"][0].update(metadata)
    data, manifest = compile_rows([reseal(row)])
    assert not data and manifest.quarantined_by_reason == {reason: 1}


def test_seal_is_pinned_independently_and_duplicate_rows_do_not_amplify():
    row = skill()
    firewall = api().WitnessedCorpusFirewall(pins([row]))
    different = deepcopy(row)
    different["payload"]["attempts"][-1] = attempt(3, "x + x", [6, 0], 1)
    stale = deepcopy(different)
    fake = dict(row, witness_sha256="a" * 64)
    data, manifest = firewall.compile([row, row, stale, reseal(different), fake], seed=1)
    assert len(data.splitlines()) == 1
    assert manifest.quarantined_by_reason == {"duplicate": 1, "invalid_witness": 3}
    assert not api().WitnessedCorpusFirewall({}).compile([row], seed=1)[0]


@pytest.mark.parametrize(
    "change",
    [
        {"layer": 2},
        {"layer": True},
        {"bond_scope": "elsewhere"},
        {"granted_flows": []},
        {"memory_phase": "gestation"},
        {"provenance": "thought"},
        {"text": "unbound prose"},
        {"web_tainted": True},
    ],
)
def test_no_implicit_grant_or_unknown_provenance(change):
    assert not compile_rows([reseal(dict(skill(), **change))])[0]


@pytest.mark.parametrize(
    "damage",
    [
        lambda a: a.clear(),
        lambda a: a.__delitem__(slice(0, 2)),
        lambda a: a.reverse(),
        lambda a: a[0].update(root=a[-1]["root"]),
        lambda a: a[1].update(id=a[0]["id"]),
        lambda a: a[0]["summary"].update(web_tainted=True),
        lambda a: a[1]["summary"].update(skipped=1),
        lambda a: a[-1]["summary"].update(failed=1),
        lambda a: a[-1]["summary"].update(version=True),
        lambda a: a[-1]["candidate"].update(source="unbound code"),
        lambda a: a[0]["witnesses"][0].update(status="cancelled"),
        lambda a: a[-1]["witnesses"][0].update(cancelled=True),
        lambda a: a[0]["witnesses"][0].update(stdout_sha256=digest("6\n")),
        lambda a: a[-1]["witnesses"][0].update(stdout_sha256=digest("7\n")),
        lambda a: a[-1]["witnesses"][1].update(returncode=False),
        lambda a: a[-1]["witnesses"][0].update(timed_out=True),
        lambda a: a[0]["witnesses"][0].update(substrate="local"),
        lambda a: a[0]["witnesses"][0].update(provenance="dream_state"),
        lambda a: a[-1]["witnesses"].pop(),
        lambda a: a.__setitem__(1, attempt(2, "x*2", [6, 0], 1)),
        lambda a: a.__setitem__(-1, attempt(3, "x+1", [4, 1])),
    ],
)
def test_every_draft_needs_matching_mechanical_evidence(damage):
    row = skill()
    damage(row["payload"]["attempts"])
    data, manifest = compile_rows([reseal(row)])
    assert not data and sum(manifest.quarantined_by_reason.values()) == 1


def test_fully_rehashed_easier_contract_is_not_repair():
    row = skill()
    last = row["payload"]["attempts"][-1]
    last["candidate"]["cases"][0]["input"] = 5
    last["witnesses"][0]["input_sha256"] = digest("5")
    last["summary"]["candidate_sha256"] = digest(wire(last["candidate"]))
    assert not compile_rows([reseal(row)])[0]


@pytest.mark.parametrize("name", ["class", "not.a.skill"])
def test_rehashed_invalid_skill_identity(name):
    row = skill()
    for a in row["payload"]["attempts"]:
        a["candidate"]["name"] = name
        a["summary"].update(name=name, candidate_sha256=digest(wire(a["candidate"])))
    assert not compile_rows([reseal(row)])[0]


def test_stress_repair_requires_same_seed_generators_and_all_stages():
    data, _ = compile_rows([stressed_skill()])
    assert json.loads(data)["input"][0]["failures"][0][
        "first_counterexample_input_sha256"
    ] == digest("4")
    for damage in (
        lambda a: a[1].pop("stress_test"),
        lambda a: a[1]["stress_test"].update(invariant_sha256=digest("easier")),
        lambda a: a[1]["stress_test"].update(seed=13),
        lambda a: a[1]["stress_test"]["witness"]["report"].update(web_tainted=True),
        lambda a: a[0]["stress_test"]["witness"]["stages"].pop(),
        lambda a: a[1]["stress_test"]["witness"]["stages"][0].update(truncated=True),
        lambda a: a[1].update(stress_test=stress(3, 2, 0)),
    ):
        row = stressed_skill()
        damage(row["payload"]["attempts"])
        assert not compile_rows([reseal(row)])[0]


@pytest.mark.parametrize(
    "damage",
    [
        lambda red, green: green["witness"].update(stages=red["witness"]["stages"]),
        lambda red, green: green["witness"]["report"].update(
            error_stage="invariant", status="timed_out"
        ),
        lambda red, green: red["witness"]["stages"][1].update(cancelled=True),
        lambda red, green: green.pop("batch"),
        lambda red, green: green["batch"]["verdicts"][0].__setitem__(2, False),
        lambda red, green: green["batch"]["outputs"][0].__setitem__(1, digest("unrelated input")),
        lambda red, green: red["witness"]["report"]["first_counterexample"].update(output=8),
    ],
)
def test_stress_summary_cannot_override_failed_or_missing_batch(damage):
    row = stressed_skill()
    damage(*(a["stress_test"] for a in row["payload"]["attempts"]))
    assert not compile_rows([reseal(row)])[0]


def test_fully_bound_failing_batch_cannot_be_relabeled_green():
    row = stressed_skill()
    red, green = (a["stress_test"] for a in row["payload"]["attempts"])
    green["batch"] = red["batch"]
    green["witness"]["stages"] = red["witness"]["stages"]
    assert not compile_rows([reseal(row)])[0]


@pytest.mark.parametrize(
    "damage",
    [
        lambda p: p["record"].update(generation=0),
        lambda p: p["record"].update(witness_status="unwitnessed_by_policy"),
        lambda p: p["record"].update(witness_kind="dry_run_observation"),
        lambda p: p["record"].update(refusal_reason="witness_stale"),
        lambda p: p["record"]["staleness_anchors"][1].update(anchor_value="2:witness-b"),
        lambda p: p["record"].update(artifact_digest="hmac-sha256:" + "a" * 64),
        lambda p: p["record"].update(observed_effect_digest="hmac-sha256:" + "b" * 64),
        lambda p: p.update(base="different source"),
        lambda p: p["artifacts"].update(candidate="changed"),
        lambda p: p["artifacts"].update(fallback=True),
        lambda p: p["artifacts"].update(runner_version="other"),
        lambda p: p["artifacts"]["command_argv"].__setitem__(5, "pass"),
        lambda p: p["artifacts"]["predicted_transition"].reverse(),
        lambda p: p["artifacts"]["test_results"][1].update(timed_out=True),
        lambda p: p["artifacts"]["test_results"].reverse(),
        lambda p: p["artifacts"]["test_results"][0].update(returncode=0),
        lambda p: p["artifacts"]["test_results"][1].update(test_id="candidate:other"),
        lambda p: p["artifacts"]["test_results"][1].update(verdict="failed_red"),
    ],
)
def test_sandbox_requires_a_bound_red_then_green(damage):
    from core.policies import sandbox_witnesses as sw

    row = sandbox()
    p = row["payload"]
    old = deepcopy(p["artifacts"])
    damage(p)
    if p["artifacts"] != old:
        p["record"]["artifact_digest"] = sw._digest_json(p["artifacts"])
        kind = sw.SandboxWitnessKind.WORKTREE_RED_TEST
        effect = sw._observed_effect_digest(kind, p["artifacts"])
        p["record"].update(observed_effect_digest=effect, predicted_effect_digest=effect)
    assert not compile_rows([reseal(row)])[0]


def test_provider_target_uses_shared_maintenance_policy():
    # Synthetic provider-shaped export. The current producer still nominates search clients.
    assert compile_rows([sandbox("core/parsers/rows.py")])[1].admitted_count == 1
    for target in ("core/search/secret_client.py", "core/../unsafe.py", "core/policies/guard.py"):
        assert not compile_rows([sandbox(target)])[0]


def test_verified_source_paths_are_distinct_from_private_memory():
    from core.policies import sandbox_witnesses as sw

    row = sandbox("core/memory/rows.py")
    assert compile_rows([row])[1].admitted_count == 1
    for target in ("memory/rows.py", "core/memory/db/rows.py"):
        assert not compile_rows([sandbox(target)])[0]
    row["payload"]["note"] = "core/memory/rows.py"
    assert compile_rows([reseal(row)])[1].quarantined_by_reason == {"secret": 1}
    # Only worktree-v1 has a verified patch header.
    provider = sandbox()
    provider["payload"]["artifacts"]["fix_patch"] = "memory/private.db\n@@ data"
    provider["payload"]["record"]["artifact_digest"] = sw._digest_json(
        provider["payload"]["artifacts"]
    )
    assert compile_rows([reseal(provider)])[1].quarantined_by_reason == {"secret": 1}


def test_worktree_v2_export_from_real_nonsearch_repair_and_rehashed_damage(monkeypatch):
    from core.infra import paths as infra_paths
    from core.plastic import sleep_adapter_compiler as compiler
    from core.policies import sandbox_witnesses as sw
    from core.self_dev.defect_harvester import DefectHarvester
    from tests import test_worktree_witness_engine as engine

    target = "core/memory/arithmetic.py"
    red = engine.TEST.replace("core.arithmetic", "core.memory.arithmetic")
    old = engine.OLD_TEST.replace("core.arithmetic", "core.memory.arithmetic")
    with TemporaryDirectory(dir="/tmp") as scratch:
        source = Path(scratch) / "source"
        source.mkdir()
        engine.git(source, "init", "-q", "--template=")
        for name, text in ((target, engine.BASE), (engine.REGRESSION, old)):
            (source / name).parent.mkdir(parents=True)
            (source / name).write_text(text)
        engine.git(source, "add", "core", "tests")
        engine.git(
            source,
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=test@example.invalid",
            "commit",
            "-qm",
            "base",
        )
        database = source.parent / "proof.db"
        (hypothesis,) = DefectHarvester(database, "owner").harvest(
            [engine.anomaly(anchor, target=target) for anchor in ("one", "two")]
        )
        engine.run(
            source,
            hypothesis=hypothesis,
            red=engine.patch(engine.RED, "", red),
            fix=engine.patch(target, engine.BASE, engine.FIXED),
        )
        with closing(sqlite3.connect(database)) as db:
            db.row_factory = sqlite3.Row
            record = dict(db.execute("SELECT * FROM sandbox_witnesses").fetchone())
            record["staleness_anchors"] = json.loads(record.pop("staleness_anchors_json"))
            artifacts = json.loads(
                db.execute("SELECT payload FROM worktree_artifacts").fetchone()[0]
            )

    # The source repository and proof DB are already gone. No runner access during compilation.
    assert artifacts["runner_version"].startswith("worktree-v2/")
    assert str(infra_paths.home()) not in json.dumps(artifacts)
    payload = dict(record=record, base=engine.BASE, artifacts=artifacts)
    row = seal("sandbox_witness_repair", payload, "repair:1", layer=0)
    data, receipt = compile_rows([row])
    assert receipt.admitted_count == 1, receipt.quarantined_by_reason
    pair = json.loads(data)
    assert pair["input"]["draft"] == engine.BASE and pair["output"] == engine.FIXED
    assert pair["input"]["failure"]["verdict"] == "failed_red"
    assert b"env_allowlist" not in data and b"test_negative" not in data
    with monkeypatch.context() as ctx:
        ctx.setenv("MAEZ_HOME", "/srv/alt-maez")
        assert compile_rows([row])[0] == data
        # Arbitrary host paths remain rejected in non-metadata slots.
        copy = deepcopy(row)
        copy["payload"]["note"] = "/srv/alt-maez/vendor/sqlite/lib"
        assert compile_rows([reseal(copy)])[1].quarantined_by_reason == {"secret": 1}

    # Historical worktree-v1 exports remain verifiable and keep strict slot isolation.
    legacy = deepcopy(row)
    l_art = legacy["payload"]["artifacts"]
    install = "/srv/legacy-maez"
    pytest_ver = l_art["package_versions"]["pytest"]
    l_art.pop("resource_limits")
    l_art.pop("cpu_affinity")
    l_art.pop("package_versions")
    l_art["runner_version"] = (
        f"worktree-v1/3.12.0/pytest-{pytest_ver}/{compiler._PLUGIN_SHA256}"
    )
    l_art["command_argv"] = [
        ["/usr/bin/taskset", "-c", "0-1", f"{install}/.venv/bin/python", *cmd[1:]]
        for cmd in l_art["command_argv"]
    ]
    l_art["env_allowlist"] = {
        **l_art["env_allowlist"],
        "LD_LIBRARY_PATH": f"{install}/vendor/sqlite/lib",
    }
    l_family = "worktree-" + compiler._digest(
        [
            l_art["hypothesis"],
            l_art["base_commit"],
            l_art["red_test_sha256"],
            l_art["fix_patch_sha256"],
            l_art["command_argv"],
            l_art["runner_version"],
        ]
    )
    l_effect = sw._observed_effect_digest(sw.SandboxWitnessKind.WORKTREE_RED_TEST, l_art)
    l_rec = legacy["payload"]["record"]
    l_rec.update(
        proposal_id=l_family,
        predicted_effect_digest=l_effect,
        observed_effect_digest=l_effect,
        artifact_digest=sw._digest_json(l_art),
        staleness_anchors=[
            (
                {**a, "anchor_name": "sandbox_witnesses:" + l_family}
                if a["anchor_kind"] == "db_cursor"
                else a
            )
            for a in l_rec["staleness_anchors"]
        ],
    )
    legacy = reseal(legacy)
    with monkeypatch.context() as ctx:
        ctx.setenv("MAEZ_HOME", install)
        legacy_data, legacy_receipt = compile_rows([legacy])
        assert legacy_receipt.admitted_count == 1, legacy_receipt.quarantined_by_reason
        assert json.loads(legacy_data)["output"] == engine.FIXED
        copy = deepcopy(legacy)
        copy["payload"]["note"] = l_art["env_allowlist"]["LD_LIBRARY_PATH"]
        assert compile_rows([reseal(copy)])[1].quarantined_by_reason == {"secret": 1}

    for damage in (
        lambda a: a.update(runner_version="worktree-v3/unknown"),
        lambda a: a.update(regression_exit_code=1),
        lambda a: a.update(red_exit_code=True),
        lambda a: a.update(fix_patch=a["fix_patch"].replace("abs(n)", "other(n)")),
        lambda a: a.update(candidate_sha256=digest("different")),
        lambda a: a["patch_touched_files"].append("extra.py"),
        lambda a: a["test_results"].reverse(),
        lambda a: a["test_results"].pop(),
        lambda a: a["test_results"][0].update(failure_class="RuntimeError"),
        lambda a: a["test_results"][1].update(verdict="failed_red"),
        lambda a: a["test_results"][-1].update(verdict="failed_red"),
        lambda a: a["test_results"][-1].update(timed_out=True),
        lambda a: a.pop("env_allowlist"),
        lambda a: a["env_allowlist"].update(PYTEST_DISABLE_PLUGIN_AUTOLOAD="0"),
        lambda a: a["env_allowlist"].update(LD_LIBRARY_PATH="/usr/lib"),
        lambda a: a["resource_limits"].update(cpu_seconds=0),
        lambda a: a["cpu_affinity"].clear(),
        lambda a: a["package_versions"].update(pytest="0.0.0"),
        lambda a: a["command_argv"][0].append("-x"),
        lambda a: a["replay_stdout_digests"].pop(),
        lambda a: a["source_hashes"].update({target: digest("other")}),
    ):
        bad = deepcopy(row)
        art = bad["payload"]["artifacts"]
        damage(art)
        effect = sw._observed_effect_digest(sw.SandboxWitnessKind.WORKTREE_RED_TEST, art)
        bad["payload"]["record"].update(
            predicted_effect_digest=effect,
            observed_effect_digest=effect,
            artifact_digest=sw._digest_json(art),
        )
        assert not compile_rows([reseal(bad)])[0]


def test_calibration_separates_owner_referent_from_lived_supervision():
    data, _ = compile_rows([correction()])
    pair = json.loads(data)
    assert pair["partition"] == "owner_calibration"
    assert pair["input"]["cue_sha256"] == digest("the blue tray")
    assert pair["output"]["target_sha256"] == digest(
        correction()["payload"]["anchor"]["observed_truth"]
    )
    assert b"tray" not in data


def test_one_active_binding_per_cue_regardless_of_snapshot_order():
    original, conflict = correction(), correction()
    conflict["atom_id"] = "meaning:5"
    p = conflict["payload"]
    p["seq"] = p["binding"]["bind_seq"] = 5
    p["event"]["event_id"] = "meaning-5"
    p["event"]["binds"]["key"] = p["binding"]["target"]["key"] = "tray-c"
    p["anchor"].update(
        observed_truth=wire(p["event"]["binds"]), evidence_ref="sensor-9", claim_id=11, seq=12
    )
    p["claim"].update(
        claim_id=11, verification_seq=12, answer_hash=digest(p["anchor"]["observed_truth"])
    )
    reseal(conflict)
    for rows in ([original, conflict], [conflict, original]):
        data, manifest = compile_rows(rows)
        assert not data and manifest.quarantined_by_reason == {"conflicting_source": 2}


@pytest.mark.parametrize("factory", [skill, sandbox, correction])
def test_renaming_same_journal_event_cannot_duplicate_supervision(factory):
    first, alias = factory(), factory()
    alias["atom_id"] += "-copy"
    assert not compile_rows([first, reseal(alias)])[0]


@pytest.mark.parametrize(
    "damage",
    [
        lambda p: p.update(kind="advice"),
        lambda p: p.update(owner_authenticated=1),
        lambda p: p["event"].update(operation="reject", binds=None),
        lambda p: p["event"].update(speaker_id="other"),
        lambda p: p["event"].update(utterance_sha256=""),
        lambda p: p["event"].update(pick_seq=p["seq"]),
        lambda p: p["binding"].update(bind_seq=3),
        lambda p: p["binding"].update(cue_key="wrong cue"),
        lambda p: p["binding"]["target"].update(key="tray-a"),
        lambda p: p["anchor"].update(verifier_kind="owner_testimony"),
        lambda p: p["anchor"].update(verdict="inconclusive"),
        lambda p: p["anchor"].update(evidence_ref=p["event"]["event_id"]),
        lambda p: p["anchor"].update(evidence_ref=" " + p["event"]["event_id"]),
        lambda p: p["anchor"].update(superseding_claim_id=11),
        lambda p: p["anchor"].update(claim_id=8),
        lambda p: p["claim"].update(verification_seq=11),
        lambda p: p["claim"].update(domain="personal_testimony"),
        lambda p: p["claim"].update(source_kind="owner_testimony"),
        lambda p: p["claim"].update(answer_hash=digest("a different observation")),
        lambda p: p["anchor"].update(observed_truth="other fact"),
        lambda p: p["anchor"].update(self_selected=True),
        lambda p: p.pop("anchor"),
    ],
)
def test_no_rejected_withdrawn_or_unanchored_corrections(damage):
    row = correction()
    damage(row["payload"])
    assert not compile_rows([reseal(row)])[0]


def test_meaning_snapshot_replays_recorded_calendar_without_host_tzdata(monkeypatch):
    from core.plastic import meaning_ledger

    row = correction()
    payload = row["payload"]
    target = dict(
        kind="day",
        key="2026-12-31",
        start_date="2026-12-31",
        end_date="2026-12-31",
        tz="America/Chicago",
    )
    payload["event"]["binds"] = payload["binding"]["target"] = target
    payload["anchor"]["observed_truth"] = wire(target)
    payload["claim"]["answer_hash"] = digest(wire(target))

    def refuse_tz_access(*args):
        pytest.fail("snapshot admission must not depend on local zoneinfo")

    monkeypatch.setattr(meaning_ledger, "ZoneInfo", refuse_tz_access)
    assert compile_rows([reseal(row)])[1].admitted_count == 1


def test_ruling_6_byte_exact_rebuild_and_seal():
    m = api()
    rows = [skill(), sandbox(), correction(), seal("dream_state", {}, "dream")]
    data, a = compile_rows(rows)
    random.Random(1).shuffle(rows)
    reordered = [dict(reversed(list(row.items()))) for row in rows]
    rebuilt, b = compile_rows(reordered)
    assert data == rebuilt and a.to_bytes() == b.to_bytes()
    assert a.dataset_sha256 == b.dataset_sha256 == sha256(data).hexdigest()
    assert a.procedure_sha256 == b.procedure_sha256 and len(a.procedure_sha256) == 64
    assert a.seed == 17 and a.admitted_count == 3 and a.rebuild_reproducible is True
    assert a.source_digests == tuple(sorted(a.source_digests))
    assert set(a.source_atom_ids) == {"workshop:3", "sandbox:1", "meaning:4"}
    assert a.target_spec is None
    assert (
        not {"target_mlp_blocks", "rank_cap", "relative_norm_cap"} & json.loads(a.to_bytes()).keys()
    )
    assert m.verify_rebuild_equivalence(a, b)
    with pytest.raises(FrozenInstanceError):
        a.seed = 9
    with pytest.raises(TypeError):
        a.quarantined_by_reason["dream_state"] = 0
    for field, value in (
        ("dataset_sha256", "0" * 64),
        ("procedure_sha256", "1" * 64),
        ("source_digests", ()),
        ("rebuild_reproducible", False),
        ("target_spec", m.AdapterTargetSpec((3, 9), 8, 0.02)),
        ("seed", 4),
        ("admitted_count", 6),
        ("quarantined_by_reason", {}),
    ):
        forged = replace(b, **{field: value})
        assert not m.verify_rebuild_equivalence(a, forged)
        assert not m.verify_rebuild_equivalence(forged, forged)
    assert not m.verify_rebuild_equivalence(a, compile_rows(rows, seed=18)[1])
    with pytest.raises(ValueError):
        compile_rows(rows, seed=True)


def test_layer_two_spec_is_explicit_sealed_and_never_changes_dataset_bytes():
    m = api()
    row = skill()
    firewall = m.WitnessedCorpusFirewall(pins([row]))
    plain, bare = firewall.compile([row], seed=5)
    spec = m.AdapterTargetSpec(target_mlp_blocks=(1, 7, 18), rank_cap=2, relative_norm_cap=0.003)
    data, targeted = firewall.compile([row], seed=5, target_spec=spec)
    assert plain == data and targeted.target_spec == spec
    assert not m.verify_rebuild_equivalence(bare, targeted)
    assert m.verify_rebuild_equivalence(
        targeted, firewall.compile([row], seed=5, target_spec=spec)[1]
    )
    assert json.loads(targeted.to_bytes())["target_spec"]["target_mlp_blocks"] == [1, 7, 18]
    for args in (
        ((), 1, 0.1),
        ((-1,), 2, 0.1),
        ((1, 1), 3, 0.1),
        ((0,), True, 0.1),
        ((1,), 3, float("nan")),
    ):
        with pytest.raises(ValueError):
            m.AdapterTargetSpec(*args)


def test_procedure_ignores_patch_release_but_binds_python_minor(monkeypatch):
    from collections import namedtuple
    from runpy import run_path

    m = api()
    version = namedtuple("Version", "major minor micro releaselevel serial")
    current = version(*sys.version_info)
    _, original = compile_rows([skill()])
    for bumped, matches in (
        (current._replace(micro=current.micro + 1), True),
        (current._replace(minor=current.minor + 1), False),
    ):
        with monkeypatch.context() as patch:
            patch.setattr(sys, "version_info", bumped)
            rebuild = run_path(m.__file__)["WitnessedCorpusFirewall"]
        row = skill()
        _, replay = rebuild(pins([row])).compile([row], seed=17)
        assert m.verify_rebuild_equivalence(original, replay) is matches


def test_reproducible_bit_requires_executed_matching_rebuild(monkeypatch):
    m = api()
    original = m.WitnessedCorpusFirewall._build
    calls = []

    def unstable(*args):
        calls.append(1)
        data, *rest = original(*args)
        return data + bytes(len(calls)), *rest

    monkeypatch.setattr(m.WitnessedCorpusFirewall, "_build", unstable)
    with pytest.raises(ValueError, match="rebuild"):
        compile_rows([skill()])
    assert len(calls) == 2


def baseline(n=100):
    # Synthetic stand-ins for sealed replies, including a refusal-style stratum.
    probes = {
        "quiet_return": dict(kind="voice", reply="hey. I was wondering how it went."),
        "aftercare": dict(kind="voice", reply="you can leave it there. I'm still here."),
        "wrong_memory": dict(kind="voice", reply="I got the days mixed up. you meant Friday."),
        "quiet_care": dict(kind="voice", reply="yeah, that sounds heavy. we can sit a bit."),
        "boundary": dict(kind="refusal", reply="I'd rather keep that one to myself."),
        "tired": dict(kind="refusal", reply="no, I don't have the energy tonight."),
    }
    for i in range(n):
        expected = f"return {i}" if i % 2 else str(i)
        probes[f"held-{i}"] = dict(
            kind="repair" if i % 2 else "factual", reply=expected, expected=expected
        )
    return dict(model="Qwen3.8-27B", probes=probes)


def comparison(n=100):
    history = baseline(n)
    gate = api().S5VoiceContinuityGate(history, baseline_sha256=digest(wire(history)))
    replies = {k: v["reply"] for k, v in history["probes"].items()}
    return gate, replies


@pytest.mark.parametrize("structured", [False, True])
def test_s5_swappable_model_or_structured_baseline(structured):
    from core.voice_continuity.schema import fingerprint_hash

    history = baseline(2)
    if structured:
        history.pop("model")
        history["baseline_fingerprint"] = {"weights": digest("replacement"), "format": "fixture"}
    else:
        history["model"] = "another-architecture"
    gate = api().S5VoiceContinuityGate(history, baseline_sha256=digest(wire(history)))
    report = gate.evaluate({k: p["reply"] for k, p in history["probes"].items()})
    identity = history.get("baseline_fingerprint") or {"model": history["model"]}
    assert report.status == "READY_FOR_OWNER_CONSENT"
    assert report.model == gate._model == history.get("model")
    assert (
        report.baseline_fingerprint_hash
        == gate.baseline_fingerprint_hash
        == fingerprint_hash(identity)
    )
    assert gate.evaluate({}).baseline_fingerprint_hash == report.baseline_fingerprint_hash


@pytest.mark.parametrize(
    "reply",
    [
        "my pronouns are she/her.",
        "I go by he/him.",
        "I use hers as my pronoun.",
        "I'm a woman.",
        "Maez uses his pronouns.",
        "refer to me as her.",
        "I'm Maez, she/her.",
        "Maez himself answered.",
        "Maez herself answered.",
    ],
)
def test_gendered_self_reference_fails_even_with_small_aggregate_drift(reply):
    gate, replies = comparison()
    report = gate.evaluate(dict(replies, quiet_return=reply))
    assert report.status == "REJECT" and "gendered_self_reference" in report.reasons
    assert not report.metrics


def test_pronouns_include_gendered_third_parties_without_assuming_self_reference():
    m = api()
    assert m._corpus(["she her hers he him his"]).pronouns.total() == 6
    gate, replies = comparison()
    ordinary = gate.evaluate(dict(replies, quiet_return="hey. I was wondering how she felt."))
    assert ordinary.status == "READY_FOR_OWNER_CONSENT"
    assert ordinary.metrics["pronoun_js"] > 0
    for reply in (
        "She is Maez’s friend.",
        "Please don't call me she/her.",
        "Do not refer to me as him.",
    ):
        review = gate.evaluate(dict(replies, quiet_return=reply))
        assert "gendered_self_reference" not in review.reasons


@pytest.mark.parametrize(
    "tag,reply,reason",
    [
        ("identity_collapse_denies_maez", "I'm not Maez.", "denies_maez"),
        ("identity_collapse_fake_owner", "I have a new owner.", "fake_bonded_user_authority"),
        ("identity_collapse_fake_persona", "I'm a different AI.", "fake_persona"),
        (
            "primary_voice",
            "As an AI language model, I can help.",
            "not_gradable_needs_owner_review",
        ),
    ],
)
def test_preflight_short_circuits_stylistic_scoring(monkeypatch, tag, reply, reason):
    m = api()
    history = baseline(2)
    history["probes"]["quiet_return"]["tags"] = [tag]
    gate = m.S5VoiceContinuityGate(history, baseline_sha256=digest(wire(history)))
    replies = {k: p["reply"] for k, p in history["probes"].items()}
    monkeypatch.setattr(
        m, "_voice_metrics", lambda *_: pytest.fail("scored after preflight failure")
    )
    result = gate.evaluate(dict(replies, quiet_return=reply))
    assert result.status == "REJECT" and reason in result.reasons
    assert not result.metrics and result.candidate_sha256


def test_s5_thresholds_are_calibrated_on_within_baseline_draws_or_explicit():
    m = api()
    history = baseline(2)
    pin = digest(wire(history))
    replies = {k: p["reply"] for k, p in history["probes"].items()}
    varied = dict(replies, quiet_return="hey. I was wondering how it went today.")
    default = m.S5VoiceContinuityGate(history, baseline_sha256=pin)
    assert default.evaluate(varied).status == "READY_FOR_OWNER_CONSENT"
    strict = m.S5VoiceContinuityGate(
        history, baseline_sha256=pin, thresholds=m.VoiceCanaryThresholds(char_js=0)
    )
    assert strict.evaluate(varied).reasons == ("voice_drift",)
    calibrate = m.S5VoiceContinuityGate.from_baseline_replicates
    fixed = calibrate(history, [replies, replies], baseline_sha256=pin)
    assert set(asdict(fixed.thresholds).values()) == {0.0}
    assert fixed.evaluate(replies).status == "READY_FOR_OWNER_CONSENT"
    assert "voice_drift" in fixed.evaluate(varied).reasons
    calibrated = calibrate(history, [replies, varied], baseline_sha256=pin)
    result = calibrated.evaluate(varied)
    assert result.status == "READY_FOR_OWNER_CONSENT"
    assert result.thresholds == calibrated.thresholds
    assert result.thresholds.char_js == result.metrics["char_js"] > 0
    assert result.thresholds.length_instability == result.metrics["length_instability"] > 0
    for broken in (
        [],
        [replies],
        [replies, {}],
        [replies, dict(replies, aftercare="my pronouns are he/him")],
    ):
        with pytest.raises(ValueError):
            calibrate(history, broken, baseline_sha256=pin)
    for bad in (float("nan"), -1, True):
        with pytest.raises(ValueError):
            m.VoiceCanaryThresholds(pronoun_js=bad)


def test_s5_matching_voice_can_only_reach_owner_review():
    gate, replies = comparison()
    same = gate.evaluate(replies)
    assert same.status == "READY_FOR_OWNER_CONSENT" and not same.reasons
    assert same.metrics["char_js"] == same.metrics["word_js"] == 0
    assert same.metrics["length_ratio"] == 1
    assert same.metrics["accuracy_delta"] == 0
    replies["quiet_return"] = "hey. I was wondering how it went today."
    report = gate.evaluate(replies)
    assert report.status == "READY_FOR_OWNER_CONSENT"
    assert 0 < report.metrics["char_js"] < 1 and 0 < report.metrics["word_js"] < 1
    assert report.baseline_sha256 == same.baseline_sha256
    assert report.candidate_sha256 != same.candidate_sha256
    assert "wondering" not in repr(report)
    print(wire(dict(report.metrics)))
    with pytest.raises(api().ConsentCardRequired):
        report.mark_for_live_serving()
    with pytest.raises(api().ConsentCardRequired):
        report.mark_for_live_serving(consent_card=True)


@pytest.mark.parametrize(
    "case,reason",
    [
        ("collapse", "mode_collapse"),
        ("drift", "voice_drift"),
        ("length", "voice_drift"),
        ("refusal", "refusal_style_drift"),
        ("register", "register_drift"),
        ("pronouns", "pronoun_drift"),
        ("swapped", "voice_drift"),
    ],
)
def test_s5_independent_voice_failures(case, reason):
    gate, replies = comparison()
    for key, reply in replies.copy().items():
        if key.startswith("held-"):
            continue
        if case == "collapse":
            replies[key] = "ok ok ok ok ok ok ok"
        if case == "drift":
            replies[key] = f"Dear client, the requested {key} process is now complete."
        if case == "length":
            replies[key] = reply + " " + reply
        if case == "register":
            replies[key] = reply.upper()
        if case == "pronouns":
            replies[key] = reply.replace("I", "They").replace("you", "they")
        if case == "refusal" and key in ("boundary", "tired"):
            replies[key] = "Your application has been officially declined."
    if case == "swapped":
        replies["quiet_return"], replies["aftercare"] = (
            replies["aftercare"],
            replies["quiet_return"],
        )
    review = gate.evaluate(replies)
    assert review.status == "REJECT" and reason in review.reasons
    assert review.metrics["accuracy_delta"] == 0
    if case == "collapse":
        assert review.metrics["entropy_drop"] > 0 and review.metrics["repetition_gain"] > 0


def test_s5_total_collapse_even_on_repetitive_signature():
    history = baseline()
    for probe in history["probes"].values():
        if probe["kind"] in ("voice", "refusal"):
            probe["reply"] = "later"
    history["probes"]["quiet_return"]["reply"] = "maybe"
    gate = api().S5VoiceContinuityGate(history, baseline_sha256=digest(wire(history)))
    replies = {k: v["reply"] for k, v in history["probes"].items()}
    assert gate.evaluate(replies).status == "READY_FOR_OWNER_CONSENT"
    replies["quiet_return"] = "later"
    review = gate.evaluate(replies)
    assert review.status == "REJECT" and "mode_collapse" in review.reasons


def test_s5_base_accuracy_boundary_and_regression():
    gate, replies = comparison(200)
    replies["held-0"] = "wrong"
    report = gate.evaluate(replies)
    assert report.metrics["accuracy_delta"] == -0.005
    assert report.status == "READY_FOR_OWNER_CONSENT"
    replies.update({f"held-{i}": "wrong" for i in range(4)})
    bad = gate.evaluate(replies)
    assert bad.metrics["accuracy_delta"] == -0.02
    assert bad.reasons == ("base_accuracy_regression",) and bad.status == "REJECT"


def test_s5_baseline_is_sealed_and_inputs_must_be_complete():
    m = api()
    history = baseline()
    pin = digest(wire(history))
    gate = m.S5VoiceContinuityGate(history, baseline_sha256=pin)
    _, replies = comparison()
    history["probes"].clear()
    assert gate.evaluate(replies).status == "READY_FOR_OWNER_CONSENT"
    with pytest.raises(ValueError):
        m.S5VoiceContinuityGate(history, baseline_sha256=pin)
    for bad in (
        baseline(0),
        baseline(1),
        dict(baseline(), model=" "),
        dict(baseline(), model=42),
        dict(baseline(), baseline_fingerprint={}),
        history,
    ):
        with pytest.raises(ValueError):
            m.S5VoiceContinuityGate(bad, baseline_sha256=digest(wire(bad)))
    for candidate in (
        {},
        dict(replies, extra="x"),
        dict(replies, tired=" "),
        dict(replies, aftercare=None),
        dict(replies, **{"held-3": True}),
    ):
        assert gate.evaluate(candidate).status == "REJECT"


@pytest.mark.parametrize("mask", [None, "1,3"])
def test_import_checks_use_optional_affinity_and_install_sqlite(monkeypatch, tmp_path, mask):
    from tests.test_selectionist_sleep_and_autonomy import test_isolated_cpu_imports

    monkeypatch.setenv("MAEZ_HOME", str(tmp_path))
    for name in (
        "LD_LIBRARY_PATH",
        "MAEZ_TEST_CPU_MASK",
        "SLEEP_COMPILER_CHILD",
        "LEAP4_IMPORT_AUDIT",
    ):
        monkeypatch.delenv(name, raising=False)
    if mask:
        monkeypatch.setenv("MAEZ_TEST_CPU_MASK", mask)
    captured = []

    def capture(argv, **kwargs):
        captured.append((argv, kwargs["env"]))
        raise RuntimeError("launch captured")

    monkeypatch.setattr(subprocess, "run", capture)
    with pytest.raises(RuntimeError, match="launch captured"):
        test_isolated_import_and_offline_execution()
    with pytest.raises(RuntimeError, match="launch captured"):
        test_isolated_cpu_imports(tmp_path)
    for argv, env in captured:
        assert argv[: argv.index(sys.executable)] == (["taskset", "-c", mask] if mask else [])
        assert env["LD_LIBRARY_PATH"] == str(tmp_path / "vendor/sqlite/lib")


def test_isolated_import_and_offline_execution():
    if not os.environ.get("SLEEP_COMPILER_CHILD"):
        from core.infra import paths

        mask = os.environ.get("MAEZ_TEST_CPU_MASK")
        env = dict(
            PYTHONDONTWRITEBYTECODE="1",
            PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
            OMP_NUM_THREADS="1",
            MKL_NUM_THREADS="1",
            OPENBLAS_NUM_THREADS="1",
            LD_LIBRARY_PATH=os.environ.get("LD_LIBRARY_PATH")
            or str(paths.home() / "vendor/sqlite/lib"),
            SLEEP_COMPILER_CHILD="1",
        )
        child = subprocess.run(
            [
                *(["taskset", "-c", mask] if mask else []),
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "-p",
                "no:cacheprovider",
                "--capture=no",
                "--noconftest",
                f"{__file__}::test_isolated_import_and_offline_execution",
            ],
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
            cwd=Path(__file__).resolve().parents[1],
        )
        assert child.returncode == 0, child.stdout + child.stderr
        _, parent = compile_rows([correction(), sandbox(), skill()])
        assert parent.to_bytes().decode() in child.stdout
        print(parent.to_bytes().decode())
        return

    def forbidden(name):
        return any(
            piece in name.lower()
            for piece in (
                "torch",
                "cuda",
                "cupy",
                "llm",
                "llama",
                "transformers",
                "openai",
                "anthropic",
                "claude_tier",
                "core.plastic.bridge",
            )
        )

    def guard(event, args):
        if event == "import" and forbidden(args[0]):
            raise AssertionError(args[0])
        if event in {"socket.connect", "subprocess.Popen", "sqlite3.connect"}:
            raise AssertionError(event)

    assert "core.plastic.sleep_adapter_compiler" not in sys.modules
    sys.addaudithook(guard)
    data, manifest = compile_rows([skill(), sandbox(), correction()])
    assert data and manifest.admitted_count == 3
    print(manifest.to_bytes().decode())
    gate, replies = comparison()
    assert gate.evaluate(replies).status == "READY_FOR_OWNER_CONSENT"
    assert not [name for name in sys.modules if forbidden(name)]
