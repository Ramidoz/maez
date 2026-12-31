"""Offline Decisions 40/41 integration. All Git repos and databases are disposable."""

import hashlib
import json
import os
import sqlite3
import subprocess
from contextlib import closing
from dataclasses import fields, replace
from difflib import unified_diff
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from core.policies import maintenance_proposals as mp
from core.policies import sandbox_witnesses as sw

TARGET = "core/arithmetic.py"
RED = "tests/test_negative.py"
REGRESSION = "tests/test_positive.py"
BASE = "def magnitude(n):\n    return n\n"
FIXED = "def magnitude(n):\n    return abs(n)\n"
TEST = """from core.arithmetic import magnitude

def test_negative():
    assert magnitude(-2) == 2
"""
OLD_TEST = TEST.replace("negative", "positive").replace("(-2)", "(5)").replace("== 2", "== 5")


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def patch(path, before, after):
    return "".join(
        unified_diff(
            before.splitlines(True),
            after.splitlines(True),
            "a/" + path if before else "/dev/null",
            "b/" + path,
        )
    )


RED_PATCH = patch(RED, "", TEST)
FIX_PATCH = patch(TARGET, BASE, FIXED)


def git(repo, *args):
    return subprocess.run(
        ["/usr/bin/git", "--no-optional-locks", "-C", str(repo), *args],
        env={"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "PATH": "/usr/bin:/bin"},
        text=True,
        check=True,
        capture_output=True,
        timeout=10,
    ).stdout.strip()


@pytest.fixture
def scratch():
    with TemporaryDirectory(prefix="leap3-test-", dir="/tmp") as directory:
        yield Path(directory)
    assert not Path(directory).exists()


@pytest.fixture
def repo(scratch):
    root = scratch / "source"
    root.mkdir()
    git(root, "init", "-q", "--template=")
    for path, text in ((TARGET, BASE), (REGRESSION, OLD_TEST)):
        (root / path).parent.mkdir()
        (root / path).write_text(text)
    (root / "unrelated.txt").write_text("not selected")
    git(root, "add", ".")
    git(
        root,
        "-c",
        "user.name=Fixture",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "-qm",
        "base",
    )
    return root


def tree(repo):
    return {p.relative_to(repo): p.read_bytes() for p in repo.rglob("*") if p.is_file()}


def anomaly(anchor, **changes):
    from core.self_dev.defect_harvester import Anomaly

    return replace(Anomaly("tool_failure", "negative", TARGET, anchor, "behavioral_fix"), **changes)


def harvest(scratch, *events):
    from core.self_dev.defect_harvester import DefectHarvester

    return DefectHarvester(scratch / "proof.db", "bond-a").harvest(events)


def packet(scratch):
    return harvest(scratch, anomaly("tool:1"), anomaly("tool:2"))[0]


def test_clusters_require_distinct_anchors_are_deterministic_and_monotonic(scratch):
    a, b = anomaly("receipt:1"), anomaly("receipt:2")
    assert harvest(scratch, a, a) == ()
    (first,) = harvest(scratch, b, a, b)
    assert first.source_anchors == ("receipt:1", "receipt:2")
    assert first.occurrences == 2
    assert len(first.content_sha256) == 64
    assert harvest(scratch, a, b) == (first,)
    other = scratch / "other"
    other.mkdir(mode=0o700)
    assert harvest(other, a, b) == (first,)
    (second,) = harvest(scratch, a, b, anomaly("receipt:3"))
    assert second.hypothesis_id > first.hypothesis_id
    assert second.content_sha256 != first.content_sha256
    assert harvest(scratch, a, replace(b, signature="other")) == ()
    with pytest.raises(ValueError):
        harvest(scratch, a, replace(a, signature="other"))


def test_self_evidence_uses_only_merged_snapshot_counts(scratch):
    from core.self_dev.defect_harvester import DefectHarvester

    h = DefectHarvester(scratch / "proof.db", "bond-a")
    merged = {
        "status": "ok",
        "by_class": {"veto_proven_wrong": 2, "scar": 1},
        "distinct_integrity_events": 3,
        "overlap_unified": 5,
    }
    digest = {
        "kind": "self_evidence_integrity_ledger",
        "merged_events": merged,
        "sources": {"veto_proven_wrong": {"count": 7}},
    }
    (result,) = h.from_self_evidence(digest, target=TARGET, scope_class="ranking_refinement")
    assert result.occurrences == 2 and result.signature == "veto_proven_wrong"
    assert result.scope_class == "ranking_refinement" and len(result.source_anchors) == 1
    merged["status"] = "unavailable"
    with pytest.raises(ValueError):
        h.from_self_evidence(digest, target=TARGET, scope_class="ranking_refinement")


@pytest.mark.parametrize(
    "kind,scope",
    [
        ("residual_gap", "pattern_set_extension"),
        ("chronology_failure", "diagnostic_instrumentation"),
        ("recall_disagreement", "ranking_refinement"),
        ("tool_failure", "test_stabilization"),
    ],
)
def test_closed_vocabulary(scratch, kind, scope):
    target = REGRESSION if scope == "test_stabilization" else TARGET
    events = [anomaly(str(i), kind=kind, scope_class=scope, target=target) for i in range(2)]
    assert harvest(scratch, *events)[0].scope_class == scope


@pytest.mark.parametrize(
    "changes",
    [
        {"scope_class": "architecture_change"},
        {"scope_class": "test_stabilization"},
        {"target": "tests/test_other.py"},
        {"kind": "unwitnessed"},
        {"source_anchor": ""},
        *(
            {"target": path}
            for path in (
                "core/governance/covenant.py",
                "config/secrets.local.env",
                "scripts/birth_ceremony.py",
                "daemon/s7_guard.py",
                "core/infra/secrets.py",
                "core/consent_gate.py",
                "core/auth/key.py",
                "core/action_engine.py",
                "core/actions/action_classifier.py",
                "core/action_classifier.py",
                "core/workshop.py",
                "core/temperament.py",
                "core/command_decomposer.py",
                "core/tool_loop.py",
                "core/proposal_lookup.py",
                "core/destructive_snapshot.py",
                "core/dream_state.py",
                "core/wants.py",
                "core/wonderings.py",
                "core/egress/gate.py",
                "core/dispatcher/frontier_grant.py",
                "core/decision/pending_cards.py",
                "core/pending_cards.py",
                "core/decision_pipeline.py",
                "core/evolution/will_i.py",
                "core/owner_trust.py",
                "core/infra/capability_activation_registry.py",
                "pytest.py",
                "json.py",
                "core/voice_continuity.py",
                "core/policies/new.py",
                "core/../config/foo.py",
                "/tmp/foo.py",
                "core//x.py",
                "core\\x.py",
                "logs/x.py",
                "memory/x.py",
                ".git/hooks/x.py",
                "core/CoVeNaNt.py",
                "conftest.py",
            )
        ),
    ],
)
def test_bad_evidence_or_target_rejected(scratch, changes):
    with pytest.raises(ValueError):
        harvest(scratch, anomaly("one", **changes), anomaly("two", **changes))


def run(repo, *, red=RED_PATCH, fix=FIX_PATCH, hypothesis=None, regressions=(REGRESSION,)):
    from core.self_dev.worktree_witness_runner import run_worktree_witness

    return run_worktree_witness(
        repo,
        hypothesis or packet(repo.parent),
        red,
        fix,
        database=repo.parent / "proof.db",
        regression_tests=regressions,
    )


def test_real_detached_red_green_chain_and_cleanup(repo, monkeypatch):
    from core.self_dev import worktree_witness_runner as engine

    before = tree(repo)
    head = git(repo, "rev-parse", "HEAD")
    monkeypatch.setenv("LEAK_CANARY", "must-not-cross")
    monkeypatch.setenv("PYTEST_ADDOPTS", "--collect-only")
    monkeypatch.setenv("GIT_DIR", "/nonexistent")
    hidden = repo.parent / "unmounted_canary"
    hidden.write_text("not visible")
    checks = f"""import os
from pathlib import Path
assert not os.environ.get("LEAK_CANARY")
assert os.environ["PYTHONDONTWRITEBYTECODE"] == "1"
assert os.sched_getaffinity(0) == set(range(4)) | set(range(10, 32))
assert not Path({str(hidden)!r}).exists()
assert not Path(".git").exists()
assert os.statvfs(".").f_flag & os.ST_RDONLY
"""
    red = patch(RED, "", checks + TEST)
    proposal, witness = run(repo, red=red)
    assert isinstance(proposal, mp.MaintenanceProposal)
    assert proposal.state == "PENDING_OWNER_RATIFICATION"
    assert proposal.status is mp.ProposalStatus.PROPOSED and proposal.ratified_utc is None
    assert proposal.bond_id == "bond-a" and proposal.evidence_refs
    assert proposal.scope_class is mp.ProposalScopeClass.BEHAVIORAL_FIX
    assert (
        proposal.sandbox_witness is None and proposal.witness_status is sw.WitnessStatus.WITNESSED
    )
    with pytest.raises(ValueError):
        replace(proposal, status=mp.ProposalStatus.RATIFIED)
    assert witness.record.witness_kind is sw.SandboxWitnessKind.WORKTREE_RED_TEST
    assert witness.record.generation == 1
    assert witness.base_commit == head and witness.red_test_sha256 == sha(red)
    assert witness.fix_patch_sha256 == sha(FIX_PATCH)
    assert witness.red_exit_code == 1 and witness.green_exit_code == 0
    assert witness.patch_touched_files == (TARGET, RED)
    assert len(witness.stdout_sha256) == len(witness.witness_sha256) == 64
    assert witness.observed_effect == witness.record.predicted_effect_digest
    assert engine.verify_sandbox_witness(proposal, witness)
    assert tree(repo) == before
    assert git(repo, "status", "--porcelain") == ""
    assert git(repo, "worktree", "list", "--porcelain").count("worktree ") == 1
    assert not list(repo.parent.glob("worktree-witness-*"))
    assert not (repo / RED).exists()


def test_every_witness_field_and_proposal_binding_are_checked(repo):
    from core.self_dev.worktree_witness_runner import verify_sandbox_witness

    p, w = run(repo)
    assert verify_sandbox_witness(p, w)
    for field in fields(w):
        value = getattr(w, field.name)
        if field.name == "record":
            changed = replace(value, generation=value.generation + 1)
        elif isinstance(value, tuple):
            changed = value + ("extra",)
        elif type(value) is int:
            changed = value + 1
        else:
            assert isinstance(value, str)
            changed = value + "x"
        assert not verify_sandbox_witness(p, replace(w, **{field.name: changed})), field.name
    assert not verify_sandbox_witness(replace(p, bond_id="other"), w)
    assert not verify_sandbox_witness(replace(p, predicted_effect="made up"), w)
    assert not verify_sandbox_witness(p, object())
    (repo / TARGET).write_text(FIXED)
    assert not verify_sandbox_witness(p, w)


def test_rewitness_preserves_generation_but_stales_old_receipt(repo):
    from core.self_dev.worktree_witness_runner import verify_sandbox_witness

    p1, w1 = run(repo)
    p2, w2 = run(repo)
    assert p1.proposal_id == p2.proposal_id and w1.observed_effect == w2.observed_effect
    assert w2.record.generation == 2 and w1.witness_sha256 != w2.witness_sha256
    assert not verify_sandbox_witness(p1, w1)
    assert verify_sandbox_witness(p2, w2)
    db = repo.parent / "proof.db"
    assert sw.SandboxWitnesses(db).family_for_proposal(p1.bond_id, p1.proposal_id) == [
        w1.record,
        w2.record,
    ]
    assert (
        mp.MaintenanceProposals(db).get(p1.bond_id, p1.proposal_id).status
        is mp.ProposalStatus.PROPOSED
    )
    db.unlink()
    assert not verify_sandbox_witness(p2, w2)
    assert not db.exists()


def test_regression_visibility_alone_cannot_turn_red_green(repo):
    # A presence check passes in a combined run even with a cosmetic patch.
    red = "from pathlib import Path\n" + TEST.replace(
        "magnitude(-2) == 2", f"Path({REGRESSION!r}).exists()"
    )
    with pytest.raises(ValueError, match="GREEN"):
        run(repo, red=patch(RED, "", red), fix=patch(TARGET, BASE, BASE + "# unchanged\n"))


def test_matching_before_after_runs_and_retained_proof(repo):
    from core.self_dev import worktree_witness_runner as engine

    p, w = run(repo)
    with closing(sqlite3.connect(p.database)) as db:
        a = json.loads(db.execute("SELECT payload FROM worktree_artifacts").fetchone()[0])
        assert a["command_argv"][0] == a["command_argv"][1]
        assert a["command_argv"][-1][-2:] == [RED, REGRESSION]
        assert len(a["stdout_digests"]) == 4
        assert [row["verdict"] for row in a["test_results"]] == [
            "failed_red",
            "passed",
            "passed",
            "passed",
        ]
        assert a["test_results"][0]["failure_class"] == "AssertionError"
        assert a["test_results"][0]["normalized_failure_location"] == RED + ":4"
        assert (
            a["test_results"][0]["assertion_reason_digest"]
            == a["test_results"][1]["assertion_reason_digest"]
        )
    assert engine.load_sandbox_witness(repo, p.database, p.proposal_id) == (p, w)


def test_all_proof_tables_are_append_only_across_connections(repo):
    p, _ = run(repo)
    with closing(sqlite3.connect(p.database)) as db:
        for table in (
            "sandbox_witnesses",
            "worktree_artifacts",
            "maintenance_proposals",
            "defect_hypotheses",
        ):
            for sql in (
                f"INSERT OR REPLACE INTO {table} SELECT * FROM {table}",
                f"DELETE FROM {table}",
            ):
                with pytest.raises(sqlite3.IntegrityError):
                    db.execute(sql)
                db.rollback()
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("UPDATE maintenance_proposals SET status='ratified'")
        db.rollback()
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("UPDATE worktree_artifacts SET payload='{}'")


def test_generation_advancing_during_readonly_git_checks_invalidates_proof(repo, monkeypatch):
    from core.self_dev import worktree_witness_runner as engine

    p, w = run(repo)
    with closing(sqlite3.connect(p.database)) as db:
        assert db.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
    store = sw.SandboxWitnesses(p.database)
    original = engine._fresh

    def advance(*args):
        original(*args)
        store.append(replace(w.record, witness_id=""))

    monkeypatch.setattr(engine, "_fresh", advance)
    assert not engine.verify_sandbox_witness(p, w)
    assert store.current_for_proposal(p.bond_id, p.proposal_id).generation == 2


def test_missing_bwrap_never_falls_back_to_host(repo, monkeypatch):
    from core.self_dev import worktree_witness_runner as engine

    monkeypatch.setattr(engine, "_BWRAP", ("/nonexistent/leap3-bwrap",))
    monkeypatch.setattr(engine, "_pytest", lambda *a, **kw: pytest.fail("guest started"))
    with pytest.raises(ValueError, match="isolated git"):
        run(repo)
    assert not list(repo.parent.glob("worktree-witness-*"))


def test_double_root_alias_is_refused_before_git(repo, monkeypatch):
    from core.self_dev import worktree_witness_runner as engine

    monkeypatch.setattr(engine, "_git", lambda *a, **kw: pytest.fail("opened aliased source"))
    with pytest.raises(ValueError):
        engine.run_worktree_witness(
            Path("/" + str(repo)),
            packet(repo.parent),
            RED_PATCH,
            FIX_PATCH,
            database=repo.parent / "proof.db",
            regression_tests=(REGRESSION,),
        )


def test_missing_or_aliased_scratch_never_creates_a_default_store(scratch):
    from core.self_dev.defect_harvester import DefectHarvester
    from core.self_dev.editor_advantage import EditorAdvantageLedger

    direct = scratch / "real.db"
    direct.write_bytes(b"unrelated")
    symlink = scratch / "alias.db"
    symlink.symlink_to(direct)
    link = scratch / "hardlink.db"
    link.hardlink_to(direct)
    for path in (Path("relative.db"), symlink, link):
        with pytest.raises(ValueError):
            DefectHarvester(path, "bond-a")
        with pytest.raises(ValueError):
            EditorAdvantageLedger(path)
    assert direct.read_bytes() == b"unrelated"


def test_source_change_at_publication_rolls_back_the_entire_chain(repo, monkeypatch):
    from core.self_dev import worktree_witness_runner as engine

    original = engine._fresh

    def drift(*args):
        (repo / TARGET).write_text(FIXED)
        original(*args)

    monkeypatch.setattr(engine, "_fresh", drift)
    with pytest.raises(ValueError):
        run(repo)
    with closing(sqlite3.connect(repo.parent / "proof.db")) as db:
        assert db.execute("SELECT count(*) FROM sandbox_witnesses").fetchone() == (0,)
        assert db.execute("SELECT count(*) FROM maintenance_proposals").fetchone() == (0,)
        assert db.execute("SELECT count(*) FROM defect_hypotheses").fetchone() == (1,)
    assert not list(repo.parent.glob("worktree-witness-*"))


def test_attachment_rechecks_in_a_second_clean_detached_clone(repo, monkeypatch):
    from core.self_dev import worktree_witness_runner as engine

    clones = []
    original = engine._checkout

    def checked(source, clone, head, hashes):
        original(source, clone, head, hashes)
        assert git(clone, "rev-parse", "--abbrev-ref", "HEAD") == "HEAD"
        assert git(clone, "rev-parse", "HEAD") == head
        assert git(clone, "status", "--porcelain") == ""
        assert not (clone / "unrelated.txt").exists()
        clones.append(clone)

    monkeypatch.setattr(engine, "_checkout", checked)
    proposal, witness = run(repo)
    assert engine.verify_sandbox_witness(proposal, witness)
    assert len(set(clones)) == 2 and all(not c.exists() for c in clones)


@pytest.mark.parametrize("tamper", ["candidate", "transcript", "boolean"])
def test_altered_execution_artifacts_cannot_be_sealed(repo, monkeypatch, tamper):
    from core.self_dev import worktree_witness_runner as engine

    original = engine._execute

    def corrupt(*args):
        a, prediction = original(*args)
        if tamper == "transcript":
            bad = [""] * 4
            return dict(a, stdout_digests=bad, stdout_sha256=engine.digest(bad)), prediction
        if tamper == "boolean":
            return dict(a, red_exit_code=True, green_exit_code=False), prediction
        return dict(a, candidate_sha256="0" * 64, test_results=a["test_results"][:-1]), prediction

    monkeypatch.setattr(engine, "_execute", corrupt)
    with pytest.raises(ValueError):
        run(repo)
    assert not list(repo.parent.glob("worktree-witness-*"))


def test_canary_symlink_in_new_test_ancestor_is_refused_before_guest(repo, monkeypatch):
    from core.self_dev import worktree_witness_runner as engine

    (repo / "tests/elsewhere").symlink_to(repo.parent, target_is_directory=True)
    git(repo, "add", "tests/elsewhere")
    git(
        repo,
        "-c",
        "user.name=Fixture",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "-qm",
        "alias",
    )
    monkeypatch.setattr(engine, "_pytest", lambda *a, **kw: pytest.fail("guest started"))
    with pytest.raises(ValueError):
        run(repo, red=patch("tests/elsewhere/test_bad.py", "", TEST))


@pytest.mark.parametrize(
    "red,fix,reason",
    [
        (patch(RED, "", TEST.replace("== 2", "== -2")), FIX_PATCH, "RED"),
        (patch(RED, "", TEST.replace("magnitude(-2)", "missing(-2)")), FIX_PATCH, "RED"),
        (patch(RED, "", "raise RuntimeError()\n" + TEST), FIX_PATCH, "RED"),
        (RED_PATCH, patch(TARGET, BASE, BASE.replace("return n", "return 2")), "REGRESSION"),
        (RED_PATCH, patch(TARGET, BASE, "import os\nos._exit(0)\n"), "GREEN"),
    ],
)
def test_vacuous_nonassertion_or_incomplete_run_refused(repo, red, fix, reason):
    before = tree(repo)
    with pytest.raises(ValueError, match=reason):
        run(repo, red=red, fix=fix)
    assert tree(repo) == before
    assert not list(repo.parent.glob("worktree-witness-*"))


@pytest.mark.parametrize(
    "red,fix",
    [
        (patch("config/secrets.local.env", "", TEST), FIX_PATCH),
        (RED_PATCH, patch("core/governance/covenant.py", "", FIXED)),
        (RED_PATCH, FIX_PATCH + patch("config/private.py", "", "x=1\n")),
        (RED_PATCH, FIX_PATCH + patch(RED, TEST, TEST.replace("2", "1"))),
        (RED_PATCH, FIX_PATCH + patch(REGRESSION, OLD_TEST, TEST)),
        (RED_PATCH + FIX_PATCH, FIX_PATCH),
        (RED_PATCH, patch("core/other.py", "", FIXED)),
        (RED_PATCH, patch("../outside.py", "", FIXED)),
        (RED_PATCH, "diff --git a/config/secrets.py b/config/secrets.py\n" + FIX_PATCH),
        (
            RED_PATCH,
            "diff --git a/core/arithmetic.py b/core/arithmetic.py\nold mode 100644\nnew mode 120000\n",
        ),
    ],
)
def test_all_patch_paths_validated_before_execution(repo, monkeypatch, red, fix):
    from core.self_dev import worktree_witness_runner as engine

    monkeypatch.setattr(engine, "_pytest", lambda *a, **kw: pytest.fail("guest started"))
    with pytest.raises(ValueError):
        run(repo, red=red, fix=fix)
    assert not list(repo.parent.glob("worktree-witness-*"))


def test_dirty_source_bad_selector_or_forged_hypothesis_never_executes(repo, monkeypatch):
    from core.self_dev import worktree_witness_runner as engine

    monkeypatch.setattr(engine, "_pytest", lambda *a, **kw: pytest.fail("guest started"))
    h = packet(repo.parent)
    with pytest.raises(ValueError):
        run(repo, hypothesis=replace(h, content_sha256="0" * 64))
    for selectors in ((), ("--collect-only",), ("tests/../test_a.py",), (RED,)):
        with pytest.raises(ValueError):
            run(repo, regressions=selectors)
    (repo / "untracked").touch()
    with pytest.raises(ValueError):
        run(repo)
    (repo / "untracked").unlink()
    (repo / TARGET).write_text(FIXED)
    git(repo, "add", TARGET)
    with pytest.raises(ValueError):
        run(repo)


def test_committed_symlink_never_reaches_guest(repo, monkeypatch):
    from core.self_dev import worktree_witness_runner as engine

    monkeypatch.setattr(engine, "_pytest", lambda *a, **kw: pytest.fail("guest started"))
    (repo / TARGET).unlink()
    (repo / TARGET).symlink_to("../" + REGRESSION)
    git(repo, "add", TARGET)
    git(
        repo,
        "-c",
        "user.name=Fixture",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "-qm",
        "link",
    )
    with pytest.raises(ValueError):
        run(repo)


def trials(solved, *, cost=50, count=24):
    from core.self_dev.editor_advantage import Trial

    return tuple(
        Trial(f"B{i}", sha(f"defect-{i}"), i in solved, cost, cost, cost) for i in range(count)
    )


def ledger(scratch, baseline=range(4), *, count=24):
    from core.self_dev.editor_advantage import Budget, EditorAdvantageLedger

    store = EditorAdvantageLedger(scratch / "editor.db")
    budget = Budget(100, 100, 100)
    store.freeze_benchmark(trials(baseline, cost=100, count=count), budget=budget)
    return store, budget


def test_exact_paired_gain_ci_and_monotonic_gate_across_reload(scratch):
    from core.self_dev.editor_advantage import EditorAdvantageLedger

    store, budget = ledger(scratch)
    first = store.evaluate("I_1", tuple(reversed(trials(range(16)))), budget=budget)
    assert first.solve_lift == pytest.approx(12 / 24)
    assert first.efficiency_lift == pytest.approx((16 / 1.5 - 4 / 2) / 24)
    assert first.p_value == pytest.approx(2 / 2**12)
    assert first.solve_ci95[0] > 0 and first.efficiency_ci95[0] > 0
    assert first.promotable and first.monotonic
    store = EditorAdvantageLedger(scratch / "editor.db")
    assert store.history() == (first,)
    flat = store.evaluate("I_2", trials(range(16)), budget=budget)
    assert not flat.promotable and not flat.monotonic
    assert flat.solve_ci95 == first.solve_ci95
    assert flat.efficiency_ci95 == first.efficiency_ci95
    lost = store.evaluate("I_3", trials(range(12)), budget=budget)
    assert not lost.promotable and not lost.monotonic
    assert not store.evaluate("I_4", trials(range(15)), budget=budget).promotable
    better = store.evaluate("I_5", trials(range(20)), budget=budget)
    assert better.monotonic and better.promotable
    assert [r.loadout for r in store.history()] == [f"I_{i}" for i in range(1, 6)]


def test_zero_gain_noisy_loss_and_underpowered_gain_cannot_promote(scratch):
    store, budget = ledger(scratch, range(12))
    for name, solved in (("tie", range(12)), ("loss", range(5)), ("noisy", range(11, 24))):
        r = store.evaluate(name, trials(solved), budget=budget)
        assert not r.promotable and r.solve_ci95[0] <= 0
    assert r.solve_lift > 0 and r.p_value >= 0.05
    alt = scratch / "small"
    alt.mkdir(mode=0o700)
    small, budget = ledger(alt, (), count=3)
    r = small.evaluate("lucky", trials(range(3), count=3), budget=budget)
    assert r.solve_ci95 == (1.0, 1.0) and r.p_value == 0.25 and not r.promotable


def test_efficiency_is_paired_and_has_its_own_gate(scratch):
    from core.self_dev.editor_advantage import Budget, EditorAdvantageLedger

    store = EditorAdvantageLedger(scratch / "editor.db")
    budget = Budget(100, 100, 100)
    store.freeze_benchmark(trials(range(15), cost=10), budget=budget)
    result = store.evaluate("expensive", trials(range(24), cost=100), budget=budget)
    assert result.solve_ci95[0] > 0 and result.p_value < 0.05
    assert result.efficiency_ci95[0] < 0 and not result.promotable


def test_refuse_refreeze_duplicate_mismatched_or_unbudgeted_trials(scratch):
    from core.self_dev.editor_advantage import EditorAdvantageLedger

    store = EditorAdvantageLedger(scratch / "editor.db")
    good = trials(range(20))
    with pytest.raises(ValueError):
        store.freeze_benchmark((), budget=None)
    store, budget = ledger(scratch)
    with pytest.raises(ValueError):
        store.freeze_benchmark(good, budget=budget)
    with pytest.raises(ValueError):
        store.evaluate("I_0", good, budget=budget)
    for key in ("tokens", "wall_ms", "steps"):
        with pytest.raises(ValueError):
            store.evaluate("I_1", good, budget=replace(budget, **{key: 101}))
        for value in (101, -1, 0, True, float("nan")):
            with pytest.raises(ValueError):
                changed = replace(good[0], **{key: value})
                store.evaluate("I_1", (changed, *good[1:]), budget=budget)
    for bad in (
        good[1:],
        good + good[:1],
        (good[1], *good[1:]),
        (replace(good[0], target_sha256=sha("other")), *good[1:]),
    ):
        with pytest.raises(ValueError):
            store.evaluate("I_1", bad, budget=budget)
    assert store.history() == ()
    store.evaluate("I_1", good, budget=budget)
    with pytest.raises(ValueError):
        store.evaluate("I_1", good, budget=budget)


def test_append_only_even_from_another_connection(scratch):
    store, budget = ledger(scratch)
    entry = store.evaluate("I_1", trials(range(20)), budget=budget)
    with closing(sqlite3.connect(scratch / "editor.db")) as db:
        for sql in (
            "DELETE FROM editor_runs",
            "UPDATE editor_runs SET loadout = 'forged'",
            "INSERT OR REPLACE INTO editor_runs SELECT * FROM editor_runs",
        ):
            with pytest.raises(sqlite3.IntegrityError):
                db.execute(sql)
            db.rollback()
    assert store.history() == (entry,)


def test_an_appended_verdict_without_matching_target_trials_is_not_evidence(scratch):
    store, budget = ledger(scratch)
    store.evaluate("I_1", trials(range(20)), budget=budget)
    with closing(sqlite3.connect(scratch / "editor.db")) as db, db:
        db.execute("""INSERT INTO editor_runs
            SELECT 2,'I_2',budget,'[]',result FROM editor_runs WHERE iteration=1""")
    with pytest.raises(ValueError):
        store.history()
    with pytest.raises(ValueError):
        store.evaluate("I_3", trials(range(24)), budget=budget)
