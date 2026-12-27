"""Real offline provider regression. The only Git writes build a temporary fixture."""
from dataclasses import replace
from hashlib import sha256
import os
from pathlib import Path
import subprocess

import pytest

from core.policies.maintenance_proposals import MaintenanceProposals, ProposalStatus
from core.policies.sandbox_witnesses import (
    SandboxWitnesses, StalenessAnchorKind, WitnessStatus, construct_witness_record,
)
from tests.workshop_pool_cleanup import track_test_pool

TARGET = "core/search/example_client.py"
TEST = "tests/test_example_client.py"
BEFORE = 'def decode(payload):\n    return payload.get("results", [])\n'
AFTER = BEFORE.replace('get("results", [])', 'get("results", payload.get("items", []))')
CASE = """from core.search.example_client import decode

def test_new_shape():
    assert decode({"items": [{"content": "rain"}]}) == [{"content": "rain"}]
"""


@pytest.fixture
def case(tmp_path, monkeypatch, request):
    from core.self_dev import workshop_runtime as workshop

    root = tmp_path / "checkout"
    for path, body in [(TARGET, BEFORE), (TEST, CASE), ("config/secrets.local.env", "SECRET")]:
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(body)
    git = ["git", "-C", str(root)]
    subprocess.run(git + ["init", "-q"], check=True)
    subprocess.run(git + ["add", TARGET, TEST], check=True)
    subprocess.run(git + ["-c", "user.name=Fixture", "-c", "user.email=test@example.invalid",
                          "commit", "-qm", "fixture"], check=True)
    original = workshop.workshop_exec

    def observed(workspace, **kwargs):
        assert not Path(workspace).is_relative_to(root)
        assert not (Path(workspace) / "config").exists()
        track_test_pool(request.addfinalizer, Path(workspace))
        return original(workspace, **kwargs)

    monkeypatch.setattr(workshop, "workshop_exec", observed)
    monkeypatch.setenv("PRIVATE_SENTINEL", "SECRET")
    return dict(root=root, target=TARGET, candidate=AFTER, test=TEST, bond_id="fixture",
                diagnosis="New response envelope returned zero results", alternatives="Compared legacy-only parsing",
                rationale="Keep both response envelopes", predicted_effect="One matching item is returned",
                rollback="Restore the frozen provider from its base commit",
                proposals=MaintenanceProposals(tmp_path / "p.db"), witnesses=SandboxWitnesses(tmp_path / "w.db"))


def test_provider_repair_and_independent_reverification(case):
    from core.self_dev import maintenance_runner as runner

    root = case["root"]
    def snapshot():
        return {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}

    before = snapshot()
    proposal, witness = runner.run_repair(**case)
    assert before == snapshot()
    assert proposal == case["proposals"].get("fixture", proposal.proposal_id)
    assert proposal.status is ProposalStatus.PROPOSED and proposal.sandbox_witness is None
    assert proposal.predicted_effect == case["predicted_effect"] and len(proposal.evidence_refs) >= 2
    assert witness.record == case["witnesses"].current_for_proposal("fixture", proposal.proposal_id)
    assert witness.record.witness_status is WitnessStatus.WITNESSED
    assert witness.record.generation == 1 and witness.record.predicted_effect_digest == witness.record.observed_effect_digest
    assert {a.anchor_kind for a in witness.record.staleness_anchors} == {
        StalenessAnchorKind.COMMIT_HASH, StalenessAnchorKind.FILE_HASH_SET, StalenessAnchorKind.DB_CURSOR}
    reproduced = construct_witness_record(bond_id="fixture", proposal_id=proposal.proposal_id,
                                           bundle=witness.bundle)
    assert reproduced.artifact_digest == witness.record.artifact_digest
    a = witness.bundle.artifacts
    assert a["base_hashes"] == {key: sha256((root / key).read_bytes()).hexdigest() for key in (TARGET, TEST)}
    assert a["diff"].startswith(f"--- a/{TARGET}\n+++ b/{TARGET}\n@@")
    assert "SECRET" not in str(a) and "bwrap" in a["isolation"]
    assert [item["verdict"] for item in a["test_results"]] == ["failed_red", "passed"]
    assert a["test_results"][0]["failure_class"] == "AssertionError"
    assert all(a[key] == case[key] for key in ("alternatives", "rationale", "diagnosis", "rollback"))
    loaded = runner.load_evidence(proposal, case["witnesses"], case["proposals"])
    assert runner.verify_promotion_preconditions(proposal, loaded, root)
    assert before == snapshot()
    for key, value in [("diff", "tampered"), ("base_hashes", {}), ("test_results", []),
                       ("target", "core/safety/gate.py"), ("isolation", "none")]:
        bad = replace(witness, bundle=replace(witness.bundle, artifacts={**a, key: value}))
        assert not runner.verify_promotion_preconditions(proposal, bad, root)
    assert not runner.verify_promotion_preconditions(replace(proposal, predicted_effect="other"), witness, root)
    assert not runner.verify_promotion_preconditions(proposal, replace(
        witness, record=replace(witness.record, staleness_anchors=())), root)
    for name in (TARGET, TEST):
        path = root / name
        saved = path.stat()
        path.write_bytes(before[Path(name)] + b"# drift")
        os.utime(path, ns=(saved.st_atime_ns, saved.st_mtime_ns))
        assert not runner.verify_promotion_preconditions(proposal, witness, root)
        path.write_bytes(before[Path(name)])
    case["witnesses"].append(replace(witness.record, witness_id=""))
    assert not runner.verify_promotion_preconditions(proposal, witness, root)


def test_closed_scope_before_execution(case, monkeypatch):
    from core.self_dev import maintenance_runner as runner, workshop_runtime
    monkeypatch.setattr(workshop_runtime, "workshop_exec", lambda *a, **k: pytest.fail("guest started"))
    for target in ("soul.local.md", "core/governance/x.py", "core/policies/x.py", "core/safety/x.py",
                   "core/egress/gate.py", "core/actions/action_engine.py", "memory/x", "config/x",
                   "core/search/secrets.py", "maez.service", "core/search/../policies/x.py", "/tmp/x"):
        with pytest.raises(ValueError, match="target"):
            runner.run_repair(**{**case, "target": target})
    path = case["root"] / TARGET
    path.unlink()
    path.symlink_to(case["root"] / "config/secrets.local.env")
    with pytest.raises((ValueError, PermissionError)):
        runner.run_repair(**case)
    assert not case["proposals"].proposals_for_bond("fixture")


@pytest.mark.parametrize("candidate", [
    BEFORE.replace("[]", "[1]"), 'raise RuntimeError("not a test failure")\n',
    'import sys\nsys.exit(0)\n', 'def decode(payload):\n    return []\n',
])
def test_no_false_green(case, candidate):
    from core.self_dev import maintenance_runner as runner
    with pytest.raises(ValueError):
        runner.run_repair(**{**case, "candidate": candidate})
    assert not case["proposals"].proposals_for_bond("fixture")


def test_missing_isolation_never_runs_host_code(case, monkeypatch):
    from core.self_dev import maintenance_runner as runner, workshop_runtime
    def unavailable(*args, **kwargs):
        raise workshop_runtime.WorkshopError("bwrap unavailable")
    monkeypatch.setattr(workshop_runtime, "workshop_exec", unavailable)
    with pytest.raises(ValueError, match="bwrap"):
        runner.run_repair(**case)
    assert not case["proposals"].proposals_for_bond("fixture")


@pytest.mark.parametrize("candidate", [
    'def decode(payload):\n    return [{"content": "rain"}]\n',
    '# unrelated change\n' + AFTER,
])
def test_rejects_hardcoded_answer_and_unrelated_edits_before_guest(case, candidate, monkeypatch):
    from core.self_dev import maintenance_runner as runner, workshop_runtime
    monkeypatch.setattr(workshop_runtime, "workshop_exec", lambda *a, **k: pytest.fail("guest started"))
    with pytest.raises(ValueError):
        runner.run_repair(**{**case, "candidate": candidate})


def test_declined_proposal_and_missing_store_fail_without_recreation(case):
    from core.self_dev import maintenance_runner as runner
    proposal, witness = runner.run_repair(**case)
    case["proposals"].update(replace(proposal, status=ProposalStatus.DECLINED))
    assert not runner.verify_promotion_preconditions(proposal, witness, case["root"])
    path = case["witnesses"].db_path
    path.unlink()
    assert not runner.verify_promotion_preconditions(proposal, witness, case["root"])
    assert not path.exists()


def test_witness_commits_both_process_channel_receipts(case):
    from core.self_dev import maintenance_runner as runner
    proposal, proof = runner.run_repair(**case)
    receipts = runner.load_evidence(proposal, case["witnesses"], case["proposals"]).bundle.artifacts["test_results"]
    assert [row["returncode"] for row in receipts] == [1, 0]
    assert all(row["stderr_sha256"] == sha256(b"").hexdigest() for row in receipts)
    assert receipts[0]["stdout_sha256"] != receipts[1]["stdout_sha256"]
    assert receipts == proof.bundle.artifacts["test_results"]


def test_mount_modes_are_observed_inside_both_guests(case):
    from core.self_dev import maintenance_runner as runner
    _, proof = runner.run_repair(**case)
    assert [r["workspace_read_only"] for r in proof.bundle.artifacts["test_results"]] == [True, False]
