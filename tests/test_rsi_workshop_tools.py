"""TEST_ONLY offline workbenches. Real skill guests and disposable worktree-v2 clones."""

from contextlib import closing
from dataclasses import asdict
from importlib import import_module
from importlib.util import find_spec
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
from types import SimpleNamespace

import pytest

from core.actions.action_engine import _REMEMBER_TURN_STATE
from core.actions.action_identity import execution_fingerprint, fingerprint_summary
from core.cognition import capability_discovery as discovery, capability_manifest, capability_router
from core.infra import paths
from core.infra.bounded_text import PLANNER_EVIDENCE_BUDGET
from core.self_dev import myelinated_skills as skills, workshop_runtime as workshop
from tests.test_move5_skills import engine as engine, isolate as isolate
from tests.test_skill_abstraction_reactor import journal as journal
from tests.test_worktree_witness_engine import (
    FIX_PATCH,
    RED_PATCH,
    REGRESSION,
    TARGET,
    anomaly,
    repo as repo,
    sha,
    tree,
)

REACTOR = "workshop_reactor"
LAB = "worktree_lab"
SECRET = "private_fixture_9823"
MANUAL = {REACTOR: "skill-abstraction-reactor", LAB: "worktree-witness-lab"}
OPS = {
    REACTOR: {"status", "mine_vault", "propose", "verify", "counterexamples"},
    LAB: {"status", "harvest", "witness", "verify_witness", "advantage"},
}


@pytest.fixture(autouse=True)
def scratch(isolate, tmp_path, monkeypatch):
    # Keep the native scratch guard active. Neither installation root is a temp root.
    for key in ("MAEZ_HOME", "MAEZ_DATA"):
        folder = tmp_path / key
        folder.mkdir()
        monkeypatch.setenv(key, str(folder))
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    monkeypatch.setenv("MAEZ_PROVENANCE_CLASS", "test")
    return tmp_path


def api(action):
    name = f"core.self_dev.{action}_tool"
    assert find_spec(name), "missing offline workbench"
    return import_module(name)


def invoke(engine, action, operation, **params):
    assert callable(getattr(engine, action, None)), "missing Tier-0 action"
    return getattr(engine, action)(operation=operation, **params)


def call(engine, action, operation, **params):
    result = invoke(engine, action, operation, **params)
    assert result.success and result.execution_completed and result.tier == 0, result.error
    assert 0 < len(result.output) <= PLANNER_EVIDENCE_BUDGET
    assert all(secret not in result.output for secret in (SECRET, "def run", "def magnitude"))
    assert capability_router.observation_ok(action, result.output)
    report = json.loads(result.output)
    assert report["operation"] == operation and report["ok"] is True
    assert report["live_influence"] is report["live_applied"] is False
    assert workshop.result_is_web_tainted(action, result.output) == report["web_tainted"]
    return report


def refused(engine, action, operation, **params):
    result = invoke(engine, action, operation, **params)
    assert not result.success and not result.execution_completed
    text = json.dumps([result.error, result.output, result.exec_state()])
    assert not any(term in text for term in (SECRET, "def magnitude", str(paths.data_dir())))
    return result


@pytest.mark.parametrize("action", OPS)
def test_closed_dispatch_root_and_read_only_empty_status(engine, action, tmp_path):
    tool = api(action)
    with pytest.raises(workshop.WorkshopError, match="root"):
        tool.dispatch("status", {}, external=False)
    with tool.execution("host", bond_scope="bond-b"):
        with pytest.raises(workshop.WorkshopError):
            with tool.execution("inner", bond_scope="other"):
                pass
    before = tree(tmp_path)
    status = call(engine, action, "status")
    assert not status["web_tainted"]
    assert status["integrity"] and all(n == 0 for n in status["counts"].values())
    for op in ("activate", "apply", "ratify", "merge"):
        assert not refused(engine, action, op).execution_started
    for args in (
        {"web_tainted": False},
        {"live_influence": True},
        {"live_applied": True},
        {"state": "ACTIVE"},
        {SECRET: 0},
        {"database": SECRET},
        {"bond_scope": "other"},
    ):
        assert not refused(engine, action, "status", **args).execution_started
    assert not list(tmp_path.rglob("*.sqlite3"))
    assert not [p for p in (tree(tmp_path).keys() - before.keys()) if action in str(p)]
    _REMEMBER_TURN_STATE.saw_external_web = True
    assert workshop.result_is_web_tainted(action, refused(engine, action, "ratify").error)


@pytest.fixture
def export(journal, tmp_path):
    path, verify = journal
    with pytest.raises(workshop.WorkshopError, match="failed=1"):
        verify("mixed", "def run(x): return x", [({SECRET: 0}, None)], external=True)
    for i, var in enumerate(("x", "value", "arg", "v")):
        source = f"""def run({var}):
    return [(({var}+{i}) * ({var}+{i}) + 1234567891) % 2147483647, {i}]"""
        verify(f"compute{i}", source, [(1, [(1 + i) ** 2 + 1234567891, i])])
    with skills.execution("stress"), pytest.raises(skills.StressFailure):
        skills.dispatch(
            "stress_test",
            dict(
                name="compute0",
                count=1,
                generator_source="def generate(rng): return 0",
                invariant_source="def check(x, y): return False",
            ),
            external=False,
        )
    detached = tmp_path / "export"
    detached.mkdir()
    return shutil.copyfile(path, detached / "copy?#.sqlite3")


def test_mining_ranking_and_real_bwrap_seal(engine, export, monkeypatch):
    snapshot = {"skill_db_path": str(export)}
    before = tree(export.parent)
    tool = api(REACTOR)
    with tool.execution("outer", bond_scope="bond-b"):
        mined = call(engine, REACTOR, "mine_vault", **snapshot)
        assert mined["mined"] == 2 and mined["web_tainted"]
        for name, count in (("mixed", 1), ("compute0", 1), ("compute1", 0)):
            _REMEMBER_TURN_STATE.saw_external_web = False
            info = call(engine, REACTOR, "counterexamples", skill_name=name)
            assert info["count"] == len(info["digests"]) == count
            assert all(re.fullmatch("[0-9a-f]{64}", d) for d in info["digests"])
        _REMEMBER_TURN_STATE.saw_external_web = False
        proposal = call(engine, REACTOR, "propose", **snapshot)
        candidates = proposal["candidates"]
        deltas = [c["delta_mdl"] for c in candidates]
        assert deltas == sorted(deltas) and max(deltas) < 0
        candidate = next(c for c in candidates if c["kind"] == "ast_helper")
        args = dict(snapshot, candidate_id=candidate["candidate_id"])
        _REMEMBER_TURN_STATE.saw_external_web = False
        bad = refused(engine, REACTOR, "verify", **dict(args, candidate_id="0" * 64))
        assert workshop.result_is_web_tainted(REACTOR, bad.error)
        _REMEMBER_TURN_STATE.saw_external_web = False
        proof = call(engine, REACTOR, "verify", **args)
        assert proof["sealed"] and proof["web_tainted"] and _REMEMBER_TURN_STATE.saw_external_web
        assert proof["matched"] == proof["recorded"] + proof["augmented"]
        assert proof["recorded"] == 4 and proof["augmented"] >= 4
        assert proof["corpus_sha256"] == proposal["corpus_sha256"]
        assert proof["delta_mdl"] == candidate["delta_mdl"]
        assert re.fullmatch("[a-f0-9]{64}", proof["evidence_sha256"])
        _REMEMBER_TURN_STATE.saw_external_web = False
        status = call(engine, REACTOR, "status")
        assert status["integrity"] and status["web_tainted"]
        assert status["counts"]["counterexamples"] == 2 and status["counts"]["verifications"] == 1
        base = paths.data_dir() / ".workshop_reactor/test"
        assert base.stat().st_mode & 0o777 == 0o700
        assert all(SECRET.encode() not in data for data in tree(base).values())
        assert "bond-b" not in str(list(base.rglob("*")))
        with monkeypatch.context() as m:
            m.setenv("MAEZ_PROVENANCE_CLASS", "research")
            assert call(engine, REACTOR, "status")["counts"]["counterexamples"] == 0
    assert call(engine, REACTOR, "status")["counts"]["counterexamples"] == 0
    assert tree(export.parent) == before


def test_misattributed_stress_row_rolls_back_whole_batch(engine, export):
    with closing(sqlite3.connect(export)) as db, db:
        stress = json.loads(db.execute("SELECT witness FROM stress_tests").fetchone()[0])
        stress["report"]["name"] = "compute1"
        db.execute("UPDATE stress_tests SET witness=?", (json.dumps(stress),))
    before = tree(export.parent)
    refused(engine, REACTOR, "mine_vault", skill_db_path=str(export))
    assert call(engine, REACTOR, "status")["counts"]["counterexamples"] == 0
    assert tree(export.parent) == before


def test_verified_attempt_taint_survives_stress_relabelling(engine, export):
    with closing(sqlite3.connect(export)) as db, db:
        db.execute("DELETE FROM attempts WHERE version IS NULL")
        sql = "SELECT summary FROM attempts WHERE name='compute0'"
        summary = json.loads(db.execute(sql).fetchone()[0])
        summary["web_tainted"] = True
        db.execute("UPDATE attempts SET summary=? WHERE name='compute0'", (json.dumps(summary),))
    reaction = call(engine, REACTOR, "mine_vault", skill_db_path=str(export))
    assert reaction["web_tainted"]


def test_damaged_skill_refusal_keeps_unresolved_taint(engine, export):
    with closing(sqlite3.connect(export)) as db, db:
        sql = "SELECT summary FROM attempts WHERE name='compute0'"
        summary = json.loads(db.execute(sql).fetchone()[0])
        summary["web_tainted"] = True
        summary["source_sha256"] = "0" * 64
        db.execute("UPDATE attempts SET summary=? WHERE name='compute0'", (json.dumps(summary),))
    with api(REACTOR).execution("host", bond_scope="empty"):
        _REMEMBER_TURN_STATE.saw_external_web = False
        failure = refused(engine, REACTOR, "propose", skill_db_path=str(export))
        assert workshop.result_is_web_tainted(REACTOR, failure.error)


def test_integrity_covers_skill_attribution_on_read_only_status(engine, export):
    call(engine, REACTOR, "mine_vault", skill_db_path=str(export))
    base = paths.data_dir() / ".workshop_reactor"
    (vault,) = base.rglob("*.sqlite3")
    assert vault.stat().st_mode & 0o777 == 0o600
    before = tree(base)
    assert call(engine, REACTOR, "status")["integrity"]
    assert tree(base) == before
    with closing(sqlite3.connect(vault)) as db, db:
        db.execute("UPDATE skill_index SET skill_sha256=?", ("0" * 64,))
    refused(engine, REACTOR, "status")


def test_reactor_refuses_live_alias_yaml_and_pending_journals(engine, export, tmp_path, journal):
    original = tree(export.parent)
    alias = tmp_path / "alias"
    alias.symlink_to(export)
    yaml = shutil.copyfile(export, tmp_path / (SECRET + ".YAML"))
    for path in (
        paths.memory_dir() / SECRET,
        paths.logs_dir() / SECRET,
        alias,
        yaml,
        journal[0],
        Path(paths._LEGACY_DEFAULT_HOME) / "memory/db/skills.db",
    ):
        for op in ("mine_vault", "propose", "verify"):
            extra = {"candidate_id": "1" * 64} if op == "verify" else {}
            refused(engine, REACTOR, op, skill_db_path=str(path), **extra)
    assert tree(export.parent) == original
    wal = export.with_name(export.name + "-wal")
    wal.write_bytes(b"pending")
    refused(engine, REACTOR, "mine_vault", skill_db_path=str(export))
    wal.unlink()
    (tmp_path / "link").hardlink_to(export)
    refused(engine, REACTOR, "propose", skill_db_path=str(export))
    assert not (paths.data_dir() / ".workshop_reactor").exists()


def events(target=TARGET):
    return [asdict(anomaly(anchor, target=target)) for anchor in ("tool:1", "tool:2")]


def witness_args(repo, hypothesis_id):
    return dict(
        source_repo=str(repo),
        hypothesis_id=hypothesis_id,
        red_test_patch=RED_PATCH,
        fix_patch=FIX_PATCH,
        regression_tests=[REGRESSION],
    )


def test_harvest_real_worktree_v2_reopen_and_advantage(engine, repo, tmp_path):
    before = tree(repo)
    assert call(engine, LAB, "harvest", anomalies=events()[:1] * 2)["hypotheses"] == []
    _REMEMBER_TURN_STATE.saw_external_web = True
    (h,) = call(engine, LAB, "harvest", anomalies=events())["hypotheses"]
    assert h["occurrences"] == 2
    _REMEMBER_TURN_STATE.saw_external_web = False
    proof = call(engine, LAB, "witness", **witness_args(repo, h["hypothesis_id"]))
    assert proof["state"] == "PENDING_OWNER_RATIFICATION" and proof["web_tainted"]
    assert proof["sealed"] and proof["runner_version"].startswith("worktree-v2/")
    assert (proof["red_exit_code"], proof["green_exit_code"], proof["regression_exit_code"]) == (
        1,
        0,
        0,
    )
    assert proof["fix_patch_sha256"] == sha(FIX_PATCH) and proof["red_test_sha256"] == sha(
        RED_PATCH
    )
    assert tree(repo) == before and not list(tmp_path.rglob("worktree-witness-*"))
    request = dict(
        source_repo=str(repo),
        proposal_id=proof["proposal_id"],
        witness_sha256=proof["witness_sha256"],
    )
    _REMEMBER_TURN_STATE.saw_external_web = False
    assert call(engine, LAB, "verify_witness", **request)["verified"]
    assert _REMEMBER_TURN_STATE.saw_external_web
    refused(engine, LAB, "verify_witness", **dict(request, witness_sha256="0" * 64))
    with api(LAB).execution("other", bond_scope="bond-c"):
        assert not call(engine, LAB, "status")["counts"]["hypotheses"]
        refused(engine, LAB, "verify_witness", **request)

    # Synthetic resource charges and fixed trial identities, independent of the single witness.
    budget = dict(tokens=32, wall_ms=10, steps=2)
    trials = [
        dict(budget, target_id=str(i), target_sha256=sha(str(i)), solved=False) for i in range(6)
    ]
    freeze = dict(mode="freeze_benchmark", budget=budget, trials=trials)
    assert call(engine, LAB, "advantage", **freeze)["history"] == []
    refused(engine, LAB, "advantage", **freeze)
    candidate = dict(
        mode="evaluate", budget=budget, loadout="I_1", trials=[dict(t, solved=True) for t in trials]
    )
    scores = call(engine, LAB, "advantage", **candidate)
    assert scores["solve_lift"] == 1 and scores["efficiency_lift"] > 0
    assert scores["p_value"] < 0.05 and scores["promotable"] is True
    assert scores["history"][0]["loadout"] == "I_1"
    refused(engine, LAB, "advantage", **dict(candidate, loadout="I_2", trials=trials[:-1]))
    _REMEMBER_TURN_STATE.saw_external_web = False
    status = call(engine, LAB, "status")
    assert status["counts"] == dict(hypotheses=1, proposals=1, witnesses=1, advantage=2)
    assert status["web_tainted"] and status["integrity"]
    assert tree(repo) == before
    (repo / TARGET).write_text("drift")
    refused(engine, LAB, "verify_witness", **request)


@pytest.mark.parametrize(
    "target",
    [
        "core/ledger/writer.py",
        "core/learning/evidence_ancestry.py",
        "core/actions/action_engine.py",
        "core/governance/gate.py",
        "core/memory/recall_provenance.py",
        "core/plastic/earned_autonomy.py",
        "core/other/S174_gate.py",
        "config/identity.yaml",
        "logs/private.py",
        "memory/db/private.py",
        "../bad.py",
    ],
)
def test_harvest_closed_scope(engine, target):
    refused(engine, LAB, "harvest", anomalies=events(target))
    assert call(engine, LAB, "status")["counts"]["hypotheses"] == 0


def test_harvest_pages_bind_public_ids_to_input_positions(engine):
    rows = [
        dict(event, source_anchor=f"{i}-{j}", signature=f"tag-{i}")
        for i in reversed(range(15))
        for j, event in enumerate(events())
    ]
    position, indexes = 0, set()
    while position is not None:
        page = call(engine, LAB, "harvest", anomalies=rows, offset=position)
        assert page["total"] == 15
        for item in page["hypotheses"]:
            indexes.add(item["source_index"])
        position = page["next_offset"]
    assert indexes == set(range(0, len(rows), 2))
    assert call(engine, LAB, "status")["counts"]["hypotheses"] == 15


def test_rejected_contradictory_anchors_do_not_synthesize_web_exposure(engine):
    first = events()[0]
    refused(engine, LAB, "harvest", anomalies=[first, dict(first, signature="contradiction")])
    assert not _REMEMBER_TURN_STATE.saw_external_web
    assert not call(engine, LAB, "harvest", anomalies=events())["web_tainted"]


def test_lab_scratch_only_and_closed_patches(engine, repo, tmp_path, monkeypatch):
    from core.self_dev import worktree_witness_runner as runner

    calls = []
    monkeypatch.setattr(runner, "run_worktree_witness", lambda *a, **k: calls.append(a))
    (h,) = call(engine, LAB, "harvest", anomalies=events())["hypotheses"]
    args = witness_args(repo, h["hypothesis_id"])
    alias = tmp_path / "alias"
    alias.symlink_to(repo)
    for path in (
        Path.cwd(),
        paths.home(),
        paths.data_dir(),
        paths.memory_dir(),
        paths.logs_dir(),
        Path(paths._LEGACY_DEFAULT_HOME),
        alias,
        tmp_path.parent,
        repo / "../source",
    ):
        refused(engine, LAB, "witness", **dict(args, source_repo=str(path)))
    for extra in (
        {"regression_tests": ["tests/test_covenant.py"]},
        {"fix_patch": FIX_PATCH.replace(TARGET, "core/ledger/writer.py")},
        {"red_test_patch": RED_PATCH.replace("test_negative", "test_safety")},
        {"hypothesis_id": True},
        {"hypothesis_id": 123},
        {"cpu_mask": SECRET},
        {"live_applied": True},
        {"ratify": True},
    ):
        refused(engine, LAB, "witness", **dict(args, **extra))
    assert not calls


@pytest.mark.parametrize("action", OPS)
def test_discovery_private_identity_routes_and_bounded_reports(engine, action):
    from core.governance.operator_user_boundary import _NON_GUARDED_DIRECT_ACTIONS
    from core.learning.ordinary_experience import _external_claim

    assert action in discovery.WORKSHOP_PROCEDURES and action in _NON_GUARDED_DIRECT_ACTIONS
    assert discovery.registry(engine)[action]["tier"] == 0
    assert _external_claim(action + "_result_1")
    entries = capability_manifest.build_manifest(
        producer_id="test", probe=capability_manifest.engine_probe(engine)
    )
    assert action in {entry.capability for entry in entries}
    for mode in ("owner", "ambient"):
        assert discovery.route(engine, action, mode=mode)["route"] == "direct"
    for op in ("contract", "detail"):
        offset, parts = 0, []
        while offset is not None:
            page = json.loads(discovery.describe(engine, operation=op, name=action, offset=offset))
            assert not page.get("not_delivered")
            if op == "contract":
                parts += page["parts"]
                offset = page["next_offset"]
            else:
                parts += page["entry"]["interface"]
                offset = page["entry"]["next_interface_offset"]
        if op == "contract":
            assert all(key in "".join(parts) for key in OPS[action])
        else:
            assert parts == discovery.registry(engine)[action]["interface"]
            assert {x["name"] for x in parts if x["required"]} == {"operation"}
            assert not {"database", "bond_scope", "cpu_mask"} & {x["name"] for x in parts}
    assert SECRET not in fingerprint_summary(action, {"fix_patch": SECRET})
    assert execution_fingerprint(action, {"seed": "1"}) != execution_fingerprint(
        action, {"seed": 1}
    )
    nomination = SimpleNamespace(
        capability=action, params={"operation": "status"}, producer_pass_id="fixture"
    )
    result = capability_router.route_nomination(
        nomination=nomination, engine=engine, manifest_capabilities=[action]
    )
    assert (
        result.trust_tier == "untrusted"
        and result.provenance_source == action
        and not result.params
    )
    assert capability_router.nomination_ok(result)
    assert "<<EXT:" in capability_router.render_result_for_cognition(result)
    for edits in (dict(operation="ratify"), dict(live_influence=True), dict(live_applied=True)):
        assert not capability_router.observation_ok(
            action, json.dumps(dict(json.loads(result.result_text), **edits))
        )
    for op in OPS[action] & {"mine_vault", "harvest", "witness", "advantage"}:
        views = discovery.SkillViews()
        seen = {"status": 1, "counterexamples": 2}
        for key in seen:
            views.record(seen, key, {"operation": key}, ok=True)
        views.record(seen, "write", {"operation": op}, ok=True)
        assert "status" not in seen
        if op == "mine_vault":
            assert not seen


@pytest.mark.parametrize(
    ("request_params", "prerequisite"),
    [
        (dict(operation="verify", candidate_id="a" * 64), dict(operation="mine_vault")),
        (dict(operation="witness", hypothesis_id=1), dict(operation="harvest")),
        (
            dict(operation="advantage", mode="evaluate"),
            dict(operation="advantage", mode="freeze_benchmark"),
        ),
    ],
)
def test_prerequisite_refreshes_failed_requests_only(request_params, prerequisite):
    views = discovery.SkillViews()
    seen = {"failed": 1, "completed": 2}
    views.record(seen, "failed", request_params, ok=False)
    views.record(seen, "completed", request_params, ok=True)
    views.record(seen, "prerequisite", prerequisite, ok=False)
    assert "failed" in seen
    views.record(seen, "prerequisite", prerequisite, ok=True)
    assert seen == {"completed": 2}


def test_clean_interpreter_guest_and_lab_no_tensor_or_model(tmp_path, export, repo):
    child = subprocess.run(
        [
            sys.executable,
            "-B",
            "-c",
            """
import sys, json
forbidden = []
def guard(event, args):
    if event == "import" and args[0].split(".")[0] in (
        "torch", "cuda", "cupy", "transformers", "llama_cpp", "openai", "anthropic"
    ) or event == "subprocess.Popen" and "nvidia-smi" in str(args[0]):
        forbidden.append(args[0])
        raise RuntimeError("forbidden import or probe")
sys.addaudithook(guard)
from core.actions.action_engine import ActionEngine
engine = ActionEngine()
def run(name, op, **params):
    result = getattr(engine, name)(operation=op, **params)
    assert result.success, result.error
    return json.loads(result.output)
snapshot, anomalies, request = json.load(sys.stdin)
run("workshop_reactor", "mine_vault", **snapshot)
first = run("workshop_reactor", "propose", **snapshot)["candidates"][0]
run("workshop_reactor", "verify", **snapshot, candidate_id=first["candidate_id"])
h, = run("worktree_lab", "harvest", anomalies=anomalies)["hypotheses"]
run("worktree_lab", "witness", **dict(request, hypothesis_id=h["hypothesis_id"]))
assert not forbidden, forbidden
""",
        ],
        text=True,
        input=json.dumps([dict(skill_db_path=str(export)), events(), witness_args(repo, 1)]),
        capture_output=True,
        env=dict(os.environ, MAEZ_PROVENANCE_CLASS="test"),
        timeout=90,
    )
    assert child.returncode == 0, child.stderr


@pytest.mark.parametrize("action", OPS)
def test_manual(action):
    from core.capability_manual import load_manual

    manual = load_manual(Path.cwd() / "docs/maez_manual")
    assert not manual.errors and not manual.warnings
    entry = manual.find_by_id(MANUAL[action])
    assert entry and all(op in entry.body for op in OPS[action])
    for block in re.findall(r"```json\n(.*?)\n```", entry.body, re.S):
        example = json.loads(block)
        api(action).screen(example.get("params", example))
