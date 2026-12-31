"""Offline Decisions 40/41 integration. All Git repos and databases are disposable."""

import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import sysconfig
import tempfile
from contextlib import closing
from dataclasses import asdict, fields, replace
from difflib import unified_diff
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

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
        [shutil.which("git"), "--no-optional-locks", "-C", str(repo), *args],
        env={"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "PATH": "/usr/bin:/bin"},
        text=True,
        check=True,
        capture_output=True,
        timeout=10,
    ).stdout.strip()


@pytest.fixture
def scratch():
    with TemporaryDirectory(prefix="leap3-test-") as directory:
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


@pytest.mark.parametrize(
    "path",
    [
        "core/ledger/chain.py",
        "core/ledger/writer.py",
        "core/memory/recall_provenance.py",
        "core/memory/root_ancestry.py",
        "core/memory/revision_ancestry.py",
        "core/memory/m1_lived_episode_promotion.py",
        "core/memory/turn_storage.py",
        "core/cognition/cognitive_ancestry.py",
        "core/cognition/evidence_ancestry_index.py",
        "core/learning/evidence_ancestry.py",
        "core/plastic/memory_experiment_ledger.py",
        "core/plastic/meaning_ledger.py",
        "core/plastic/belief_ledger.py",
        "core/plastic/sleep_adapter_compiler.py",
        "core/plastic/selectionist_sleep.py",
        "core/plastic/earned_autonomy.py",
        "core/brain/continuity_ledger.py",
        "core/routing/veto_ledger.py",
        "core/routing/digestion_endpoint_guard.py",
        "core/other/S174_gate.py",
        "core/moved_s0.py",
        "s250/check.py",
    ],
)
def test_protected_target(path):
    from core.self_dev.defect_harvester import check_target

    with pytest.raises(ValueError, match="forbidden"):
        check_target(path)


def test_stage_boundaries_leave_ordinary_modules_repairable():
    from core.self_dev.defect_harvester import check_target

    for path in ("core/s3client.py", "core/images_s16le.py", "core/loss20.py", TARGET):
        assert check_target(path) is None


def test_canonical_target_sources_are_consulted_without_starting_action_engine(monkeypatch):
    from core.governance import operator_user_boundary as boundary
    from core.self_dev.defect_harvester import check_target

    before = sys.modules.get("core.actions.action_engine")
    check_target(TARGET)
    assert sys.modules.get("core.actions.action_engine") is before
    monkeypatch.setattr(boundary, "_COVENANT_PATH_MARKERS", ("future_marker",))
    root = Path("/installation")
    engine = SimpleNamespace(BASE_DIR=root, COVENANT_PATHS=[root / "core/future_module.py"])
    monkeypatch.setitem(sys.modules, "core.actions.action_engine", engine)
    for path in ("core/future_marker.py", "core/future_module.py"):
        with pytest.raises(ValueError, match="forbidden"):
            check_target(path)


def test_cold_covenant_guard_reads_canonical_source_without_executing_it(monkeypatch):
    from core.self_dev import defect_harvester as harvester

    original = Path.read_bytes

    def source(path):
        if path.name == "action_engine.py":
            return b"raise AssertionError()\nCOVENANT_PATHS = [BASE_DIR / 'core' / 'future']\n"
        return original(path)

    monkeypatch.delitem(sys.modules, "core.actions.action_engine", raising=False)
    monkeypatch.setattr(Path, "read_bytes", source)
    harvester._declared_covenant_paths.cache_clear()
    try:
        with pytest.raises(ValueError, match="forbidden"):
            harvester.check_target("core/future/module.py")
        assert harvester.check_target("core/futureproof.py") is None
    finally:
        harvester._declared_covenant_paths.cache_clear()


def test_scratch_under_custom_tmpdir_outside_tmp(monkeypatch):
    from core.self_dev.defect_harvester import DefectHarvester, scratch_database

    with TemporaryDirectory(dir="/var/tmp") as directory:
        monkeypatch.setenv("TMPDIR", directory)
        monkeypatch.setattr(tempfile, "tempdir", None)
        root = Path(directory)
        database = root / "proof.sqlite3"
        assert scratch_database(database) == database
        DefectHarvester(database, "bond-a")
        assert database.is_file()
        with pytest.raises(ValueError):
            scratch_database(root.parent / "outside.db")
        link = root / "alias"
        link.symlink_to(root, target_is_directory=True)
        with pytest.raises(ValueError):
            scratch_database(link / "alias.db")


def test_scratch_rejects_live_and_reserved_subtrees(scratch, monkeypatch):
    from core.self_dev.defect_harvester import scratch_database

    monkeypatch.setenv("MAEZ_HOME", str(scratch / "home"))
    monkeypatch.setenv("MAEZ_DATA", str(scratch / "data"))
    for subdir in ("home", "data", "home/logs", "data/memory", "memory", "logs", "other/logs"):
        directory = scratch / subdir
        directory.mkdir(mode=0o700, parents=True)
        with pytest.raises(ValueError):
            scratch_database(directory / "proof.db")


def test_rejected_temp_root_never_receives_a_tempfile_probe(scratch, monkeypatch):
    from core.self_dev.defect_harvester import scratch_database

    live = scratch / "data"
    live.mkdir(mode=0o700)
    alias = scratch / "alias"
    alias.symlink_to(live, target_is_directory=True)
    monkeypatch.setenv("MAEZ_DATA", str(live))
    monkeypatch.setattr(tempfile, "tempdir", None)
    monkeypatch.setattr(tempfile, "gettempdir", lambda: pytest.fail("probed a protected path"))
    for tmp in (live, alias):
        monkeypatch.setenv("TMPDIR", str(tmp))
        with pytest.raises(ValueError):
            scratch_database(tmp / "proof.db")


def test_home_redirected_to_tmpdir_is_still_protected_by_default(scratch, monkeypatch):
    from core.self_dev.defect_harvester import scratch_database

    for name in ("MAEZ_HOME", "MAEZ_DATA", "TMPDIR"):
        monkeypatch.setenv(name, str(scratch))
    monkeypatch.delenv("MAEZ_PROVENANCE_CLASS", raising=False)
    with pytest.raises(ValueError):
        scratch_database(scratch / "proof.db")
    (scratch / ".git").mkdir()
    monkeypatch.setenv("MAEZ_PROVENANCE_CLASS", "test")
    with pytest.raises(ValueError):
        scratch_database(scratch / "proof.db")


@pytest.mark.parametrize("minimum", [0, -1, True, 1.5])
def test_invalid_occurrence_threshold_creates_no_store(scratch, minimum):
    from core.self_dev.defect_harvester import DefectHarvester

    database = scratch / "proof.db"
    with pytest.raises(ValueError):
        DefectHarvester(database, "bond-a", min_occurrences=minimum)
    assert not database.exists()


@pytest.mark.parametrize("minimum", [1, 3])
def test_occurrence_threshold_applies_to_receipts_snapshots_and_admission(scratch, minimum):
    from core.self_dev.defect_harvester import DefectHarvester, check_hypothesis

    harvester = DefectHarvester(scratch / "proof.db", "bond-a", min_occurrences=minimum)
    events = [anomaly(str(n)) for n in range(minimum)]
    assert not harvester.harvest(events[:-1] * 2)
    (packet,) = harvester.harvest(events * 2)
    snapshot = {
        "kind": "self_evidence_integrity_ledger",
        "merged_events": {
            "status": "ok",
            "by_class": {"scar": minimum, "less": minimum - 1},
            "distinct_integrity_events": 2 * minimum - 1,
        },
    }
    (merged,) = harvester.from_self_evidence(snapshot, target=TARGET, scope_class="behavioral_fix")
    assert packet.occurrences == merged.occurrences == minimum
    with closing(sqlite3.connect(harvester.database)) as db:
        check_hypothesis(db, packet)
        check_hypothesis(db, merged)
        with pytest.raises(ValueError):
            check_hypothesis(db, replace(merged, occurrences=minimum - 1))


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


def run(
    repo, *, red=RED_PATCH, fix=FIX_PATCH, hypothesis=None, regressions=(REGRESSION,), **options
):
    from core.self_dev.worktree_witness_runner import run_worktree_witness

    return run_worktree_witness(
        repo,
        hypothesis or packet(repo.parent),
        red,
        fix,
        database=repo.parent / "proof.db",
        regression_tests=regressions,
        **options,
    )


def test_runner_contains_no_host_layout_or_affinity():
    from core.self_dev import worktree_witness_runner as engine

    source = Path(engine.__file__).read_text()
    for literal in ("/home/rohit", "0-3,10-31", "x86_64", "ld-linux", "libc.so", '"py.py"'):
        assert literal not in source


@pytest.mark.parametrize("root_var", ["MAEZ_HOME", "MAEZ_DATA"])
@pytest.mark.parametrize("relation", ["parent", "equal", "child"])
def test_source_overlap_refused_before_git(repo, root_var, relation, monkeypatch):
    from core.self_dev import worktree_witness_runner as engine

    root = {"parent": repo.parent, "equal": repo, "child": repo / "nested"}[relation]
    monkeypatch.setenv(root_var, str(root))
    monkeypatch.setattr(engine, "_git", lambda *a, **kw: pytest.fail("opened live root"))
    with pytest.raises(ValueError, match="isolated"):
        engine._source_head(repo)


def test_runner_venv_lookup_and_optional_sqlite(scratch, monkeypatch):
    from core.self_dev import worktree_witness_runner as engine

    for name in ("MAEZ_VENV", "MAEZ_SQLITE_LIB"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("MAEZ_HOME", str(scratch))
    monkeypatch.setattr(sys, "prefix", str(scratch))
    fallback = scratch / ".venv"
    active = scratch / "active"
    configured = scratch / "configured"
    for directory in (fallback, active, configured):
        (directory / "bin").mkdir(parents=True)
        (directory / "pyvenv.cfg").touch()
        (directory / "bin/python").symlink_to(sys.executable)
    assert engine._venv() == fallback
    monkeypatch.setattr(sys, "prefix", str(active))
    assert engine._venv() == active
    monkeypatch.setenv("MAEZ_VENV", str(configured))
    assert engine._venv() == configured
    assert engine._sqlite_lib() is None
    vendor = scratch / "vendor/sqlite/lib"
    vendor.mkdir(parents=True)
    assert engine._sqlite_lib() == vendor
    custom = scratch / "alternative"
    custom.mkdir()
    monkeypatch.setenv("MAEZ_SQLITE_LIB", str(custom))
    assert engine._sqlite_lib() == custom


def test_library_overrides_cannot_expose_live_roots_or_ancestors(scratch, monkeypatch):
    from core.self_dev import worktree_witness_runner as engine

    data = scratch / "data"
    monkeypatch.setenv("MAEZ_DATA", str(data))
    memory = data / "memory"
    memory.mkdir(parents=True)
    (memory / "bin").mkdir()
    (memory / "pyvenv.cfg").touch()
    (memory / "bin/python").symlink_to(sys.executable)
    alias = scratch / "elsewhere"
    alias.symlink_to(memory)
    for path in (memory, alias, data, scratch):
        monkeypatch.setenv("MAEZ_SQLITE_LIB", str(path))
        with pytest.raises(ValueError):
            engine._sqlite_lib()
        monkeypatch.setenv("MAEZ_VENV", str(path))
        with pytest.raises(ValueError):
            engine._venv()


@pytest.mark.parametrize("alias", ["pyvenv.cfg", "bin/python"])
def test_venv_cannot_link_config_or_interpreter_into_live_state(scratch, monkeypatch, alias):
    from core.self_dev import worktree_witness_runner as engine

    venv = scratch / "selected"
    (venv / "bin").mkdir(parents=True)
    data = scratch / "data"
    (data / "memory").mkdir(parents=True)
    private = data / "memory/private"
    private.touch(mode=0o700)
    (venv / "pyvenv.cfg").touch()
    (venv / "bin/python").symlink_to(sys.executable)
    (venv / alias).unlink()
    (venv / alias).symlink_to(private)
    monkeypatch.setenv("MAEZ_DATA", str(data))
    monkeypatch.setenv("MAEZ_VENV", str(venv))
    with pytest.raises(ValueError):
        engine._venv()


def test_python_layout_uses_selected_base_outside_system_prefix(scratch):
    from core.self_dev import worktree_witness_runner as engine

    # A local Python installation with its libraries under a non-system base.
    base, venv = scratch / "local", scratch / "selected"
    (base / "bin").mkdir(parents=True)
    stdlib = Path(sysconfig.get_path("stdlib"))
    (base / "lib").symlink_to(stdlib.parent, target_is_directory=True)
    venv.mkdir()
    cfg = venv / "pyvenv.cfg"
    cfg.write_text(f"home = {base / 'bin'}\ninclude-system-site-packages = false\n")
    interpreter = [
        "--ro-bind",
        sys.executable,
        engine._GUEST_PYTHON,
        "--ro-bind",
        str(cfg),
        str(engine._GUEST_VENV / cfg.name),
    ]
    version, selected, sites, _ = engine._python_layout(venv, interpreter)
    assert version == sys.version.split()[0]
    assert selected == base / "lib" / stdlib.name
    assert all(p.is_relative_to(venv) for p in sites)


def test_sqlite_guest_mount_is_limited_to_shared_libraries(repo, monkeypatch):
    from core.self_dev import worktree_witness_runner as engine

    lib = repo.parent / "lib"
    lib.mkdir()
    (lib / "unrelated").write_text("unavailable")
    (lib / "libsqlite3.so.99").touch()
    monkeypatch.setenv("MAEZ_SQLITE_LIB", str(lib))
    checks = """import os
from pathlib import Path
lib = Path(os.environ["LD_LIBRARY_PATH"])
assert (lib / "libsqlite3.so.99").is_file()
assert not (lib / "unrelated").exists()
"""
    p, w = run(repo, red=patch(RED, "", checks + TEST))
    assert engine.verify_sandbox_witness(p, w)


@pytest.mark.parametrize(
    "field", ["address_space_bytes", "cpu_seconds", "file_size_bytes", "nofile", "timeout_seconds"]
)
def test_invalid_limits_rejected(field):
    from core.self_dev import worktree_witness_runner as engine

    for value in (0, -1, True):
        with pytest.raises(ValueError):
            engine.ResourceLimits(**{field: value})


def test_custom_limits_and_affinity_applied_and_sealed(repo, monkeypatch):
    from core.self_dev import worktree_witness_runner as engine
    from core.self_dev.defect_harvester import DefectHarvester

    monkeypatch.setenv("MAEZ_SQLITE_LIB", str(repo.parent / "absent"))
    limits = engine.ResourceLimits(3 << 30, 11, 2 << 20, 144, 20)
    assert engine.ResourceLimits().address_space_bytes >= 2 << 30
    cpu = min(os.sched_getaffinity(0))
    checks = f"""import importlib.util, os, resource, sqlite3
assert os.sched_getaffinity(0) == {{{cpu}}}
assert "LD_LIBRARY_PATH" not in os.environ
assert resource.getrlimit(resource.RLIMIT_AS) == ({3 << 30},) * 2
assert resource.getrlimit(resource.RLIMIT_CPU) == (11, 11)
assert resource.getrlimit(resource.RLIMIT_FSIZE) == ({2 << 20},) * 2
assert resource.getrlimit(resource.RLIMIT_NOFILE) == (144, 144)
assert resource.getrlimit(resource.RLIMIT_NPROC) == (1, 1)
if importlib.util.find_spec("numpy"):
    import numpy as np
    assert np.arange(3).sum() == 3
"""
    harvester = DefectHarvester(repo.parent / "proof.db", "bond-a", min_occurrences=1)
    (single,) = harvester.harvest([anomaly("one")])
    p, w = run(
        repo, hypothesis=single, red=patch(RED, "", checks + TEST), limits=limits, cpu_mask=str(cpu)
    )
    assert engine.verify_sandbox_witness(p, w)
    with closing(sqlite3.connect(p.database)) as db:
        evidence = json.loads(db.execute("SELECT payload FROM worktree_artifacts").fetchone()[0])
    assert evidence["resource_limits"] == asdict(limits)
    assert evidence["cpu_affinity"] == [cpu]
    assert "LD_LIBRARY_PATH" not in evidence["env_allowlist"]
    assert all("taskset" not in " ".join(cmd) for cmd in evidence["command_argv"])


def test_invalid_or_widened_cpu_mask_never_launches(repo, monkeypatch):
    from core.self_dev import worktree_witness_runner as engine

    monkeypatch.setattr(engine, "_git", lambda *a, **kw: pytest.fail("started git"))
    outside = max(os.sched_getaffinity(0)) + 1
    for mask in ("", "-1", "0-", "3-1", "1,,2", str(outside), f"0-{outside}"):
        with pytest.raises(ValueError, match="CPU"):
            run(repo, cpu_mask=mask)
    monkeypatch.setenv("MAEZ_WITNESS_CPU_MASK", str(outside))
    with pytest.raises(ValueError, match="CPU"):
        run(repo)


def test_affinity_narrowed_during_setup_cannot_be_widened_again(repo, monkeypatch):
    from core.self_dev import worktree_witness_runner as engine

    original = engine._runtime

    def narrowed(*args):
        runtime = original(*args)
        monkeypatch.setattr(os, "sched_getaffinity", lambda pid: set(runtime.cpus[1:]))
        return runtime

    monkeypatch.setattr(engine, "_runtime", narrowed)
    with pytest.raises(ValueError, match="CPU"):
        run(repo)


def test_real_detached_red_green_chain_and_cleanup(repo, monkeypatch):
    from core.self_dev import worktree_witness_runner as engine

    before = tree(repo)
    head = git(repo, "rev-parse", "HEAD")
    monkeypatch.setenv("LEAK_CANARY", "must-not-cross")
    monkeypatch.setenv("PYTEST_ADDOPTS", "--collect-only")
    monkeypatch.setenv("GIT_DIR", "/nonexistent")
    monkeypatch.delenv("MAEZ_WITNESS_CPU_MASK", raising=False)
    hidden = repo.parent / "unmounted_canary"
    hidden.write_text("not visible")
    checks = f"""import os
from pathlib import Path
assert not os.environ.get("LEAK_CANARY")
assert os.environ["PYTHONDONTWRITEBYTECODE"] == "1"
assert os.sched_getaffinity(0) == {os.sched_getaffinity(0)!r}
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


def test_rewitness_preserves_generation_but_stales_old_receipt(repo, monkeypatch):
    from core.self_dev.worktree_witness_runner import verify_sandbox_witness

    p1, w1 = run(repo)
    monkeypatch.setenv("MAEZ_WITNESS_CPU_MASK", str(min(os.sched_getaffinity(0))))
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


@pytest.mark.parametrize("missing", ["bwrap", "git", "prlimit"])
def test_missing_tool_never_falls_back_to_host(repo, monkeypatch, missing):
    from core.self_dev import worktree_witness_runner as engine

    which = shutil.which
    monkeypatch.setattr(shutil, "which", lambda name: None if name == missing else which(name))
    monkeypatch.setattr(engine, "_pytest", lambda *a, **kw: pytest.fail("guest started"))
    with pytest.raises(ValueError, match=missing):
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


def test_bootstrap_settings_frozen_and_replayed_independently_of_defaults(scratch, monkeypatch):
    from core.self_dev import editor_advantage as editor

    params = dict(alpha=0.1, seed=39, resamples=257)
    budget = editor.Budget(100, 100, 100)
    genesis = trials((), count=8)
    candidate = trials(range(5), count=8)
    store = editor.EditorAdvantageLedger(scratch / "editor.db")
    store.freeze_benchmark(genesis, budget=budget, **params)
    first = store.evaluate("I_1", candidate, budget=budget)
    with closing(sqlite3.connect(store.database)) as db:
        frozen = db.execute("SELECT trials FROM editor_runs WHERE iteration=0").fetchone()[0]
    assert json.loads(frozen)["bootstrap"] == params
    assert first.solve_ci95 == editor.paired_bootstrap_ci((1,) * 5 + (0,) * 3, **params)
    assert first.p_value == 0.0625 and first.diagnostic_eligible and first.promotable

    original = editor.paired_bootstrap_ci

    def changed_defaults(diffs, *, alpha=0.6, seed=1, resamples=5):
        assert dict(alpha=alpha, seed=seed, resamples=resamples) == params
        return original(diffs, alpha=alpha, seed=seed, resamples=resamples)

    monkeypatch.setattr(editor, "paired_bootstrap_ci", changed_defaults)
    editor._interval.cache_clear()
    reopened = editor.EditorAdvantageLedger(store.database)
    assert reopened.history() == (first,)
    second = reopened.evaluate("I_2", trials(range(7), count=8), budget=budget)
    assert reopened.history() == (first, second)


@pytest.mark.parametrize(
    "bad",
    [
        {"alpha": 0},
        {"alpha": 1},
        {"alpha": float("nan")},
        {"seed": True},
        {"resamples": 0},
        {"resamples": 1.5},
    ],
)
def test_invalid_bootstrap_settings_cannot_freeze(scratch, bad):
    from core.self_dev.editor_advantage import Budget, EditorAdvantageLedger

    store = EditorAdvantageLedger(scratch / "editor.db")
    with pytest.raises(ValueError):
        store.freeze_benchmark(trials(()), budget=Budget(100, 100, 100), **bad)
    assert not store.history()


def test_legacy_benchmark_retains_original_bootstrap_and_diagnostic_alias(scratch):
    from core.self_dev.editor_advantage import Budget, EditorAdvantageLedger, canonical

    store = EditorAdvantageLedger(scratch / "editor.db")
    budget = Budget(100, 100, 100)
    with closing(sqlite3.connect(store.database)) as db, db:
        db.execute(
            "INSERT INTO editor_runs VALUES(0,'I_0',?,?,NULL)",
            (canonical(asdict(budget)), canonical([asdict(t) for t in trials(())])),
        )
    result = store.evaluate("I_1", trials(range(16)), budget=budget)
    assert result.diagnostic_eligible is result.promotable is True
    assert store.history() == (result,)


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
