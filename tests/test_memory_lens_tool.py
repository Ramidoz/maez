"""Optional Phase 1b action. Synthetic, isolated Phase 0 exports only."""

from importlib.util import find_spec
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core.actions.action_engine import _REMEMBER_TURN_STATE
from core.actions.action_identity import execution_fingerprint, fingerprint_summary
from core.cognition import capability_discovery as discovery, capability_manifest as manifest
from core.cognition import capability_nomination, capability_router as router
from core.infra import paths
from core.infra.bounded_text import PLANNER_EVIDENCE_BUDGET
from core.plastic.memory_experiment_reader import digest
from core.plastic.memory_lens_forge import ContextualAssociationLens, ProgramLens
from core.plastic.memory_lens_registry import MemoryLensRegistry
from core.self_dev import workshop_runtime as workshop
from scripts.memory_retrospective_miss_census import census
from tests.test_memory_lens_workbench import PROGRAM, snapshot
from tests.test_move5_skills import (
    _Boundary,
    _assert_wake_credit,
    _call7,
    _reply7,
    _saturate_progress,
    engine as engine,
    isolate as isolate,
    live8 as live8,
    real_registry,
    wake as wake,
)

ACTION = "memory_lens"
SECRET = "private_prose_8321"
OPS = {"status", "list", "evaluate_l1", "evaluate_l2", "audit", "demote", "census"}


def api():
    assert find_spec("core.self_dev.memory_lens_tool"), "missing offline Tier-0 dispatcher"
    from core.self_dev import memory_lens_tool

    return memory_lens_tool


def store():
    return paths.data_dir() / ".memory_lenses" / "test"


def registry():
    return MemoryLensRegistry(store() / "registry.sqlite3")


def proposal(root, **changes):
    return (
        dict(
            lens_id="context",
            snapshot_dir=str(root),
            gap_id="zero-overlap",
            hypothesis=SECRET,
            evaluation_id="initial",
            train_fraction=0.5,
            k=1,
            min_cases=10,
        )
        | changes
    )


def invoke(engine, op, **params):
    assert callable(getattr(engine, ACTION, None)), "missing Tier-0 action"
    return engine.memory_lens(operation=op, **params)


def _returned(result):
    return json.dumps([result.output, result.error, result.exec_state()])


def call(engine, op, **params):
    result = invoke(engine, op, **params)
    assert result.success and result.execution_completed and result.tier == 0, result.error
    assert 0 < len(result.output) <= PLANNER_EVIDENCE_BUDGET
    assert all(s not in result.output for s in (SECRET, "tulip", "at the park", "def rank"))
    assert router.observation_ok(ACTION, result.output)
    report = json.loads(result.output)
    assert report["operation"] == op and report["ok"] is True
    assert report["live_influence"] is False
    assert workshop.result_is_web_tainted(ACTION, result.output) == report["web_tainted"]
    return report


def test_empty_status_and_execution_root(engine):
    organ = api()
    with pytest.raises(workshop.WorkshopError, match="root"):
        organ.dispatch("status", {}, external=False)
    status = call(engine, "status")
    assert status["registry_integrity"] and not status["web_tainted"]
    assert status["occupied_slots"] == [] and status["active_shadow"] == {}
    assert status["dormant_scars"] == 0
    assert call(engine, "list")["lenses"] == []


def test_unique_phase_two_tiers_reload_through_tool(tmp_path):
    from core.plastic.memory_phase2_bridge import AssociativeWeaverLens, ReconsolidationPolicyLens
    from tests.test_memory_phase2_integration import api as bridge_api, export, freeze, source_mask

    tool = api()
    _, judge = bridge_api()
    weaver = AssociativeWeaverLens()
    policy = ReconsolidationPolicyLens(composition_spec=source_mask())
    assert weaver.tier == "L1_associative_weaver" and policy.tier == "L1_reconsolidation"
    assert set(tool._LENSES.values()) == {
        ContextualAssociationLens,
        ProgramLens,
        type(weaver),
        type(policy),
    }
    root = tmp_path / "export"
    root.mkdir()
    reader, exits, *_ = export(root, 2)
    _, (_, windows), _ = judge._prepare(reader, freeze(reader, policy), training_outcomes=exits)
    db = tool._Registry(tmp_path / "offline", {"web_tainted": False})
    for lens in (weaver, policy):
        sha = lens.fit(windows).state_digest
        path = db.states / (sha + ".json")
        lens.save_state(path)
        path.chmod(0o600)
        copy = db.load(dict(tier=lens.tier, evaluation_receipt={"state_digest": sha}))
        assert type(copy) is type(lens) and copy.state_digest == sha


def test_default_phase_follows_isolated_birth_helper_and_explicit_stage_wins(engine, tmp_path):
    reader = snapshot(tmp_path / "isolated", 16)
    call(engine, "evaluate_l1", **proposal(reader.root, lens_id="before"))
    assert registry().get("before", 1)["lifecycle_stage"] == "gestation"
    with sqlite3.connect(reader.path("ledger.db")) as db:
        db.execute("CREATE TABLE meta(key TEXT, value TEXT)")
        db.execute("INSERT INTO meta VALUES('birth_event_turn_id','test-turn')")
    call(engine, "evaluate_l1", **proposal(reader.root, lens_id="after"))
    assert registry().get("after", 1)["lifecycle_stage"] == "lived"
    call(
        engine,
        "evaluate_l1",
        **proposal(reader.root, lens_id="explicit", lifecycle_stage="rehearsal"),
    )
    assert registry().get("explicit", 1)["lifecycle_stage"] == "rehearsal"


def test_tool_threads_bond_without_borrowing_native_owner_journals(engine, tmp_path):
    reader = snapshot(tmp_path / "b", 16)
    tool = api()
    with tool.execution("host", bond_scope="bond-b"):
        # ActionEngine's closed action signature inherits scope from the host.
        result = call(engine, "evaluate_l1", **proposal(reader.root))
        report = call(engine, "census", snapshot_dir=str(reader.root))
        db = tool._Registry(store().parent, {"web_tainted": False})
        assert db.get("context", 1)["bond_scope"] == "bond-b"
        assert db.path != store() / "registry.sqlite3"
    assert result["n"] == 0 and result["verdict"] == "INSUFFICIENT_EVIDENCE"
    assert report["counts"] != call(engine, "census", snapshot_dir=str(reader.root))["counts"]
    with tool.execution("direct"):
        args = dict(snapshot_dir=str(reader.root), bond_scope="bond-b")
        assert tool.dispatch("census", args, external=False)["counts"] == report["counts"]
        for value in ("", " b", False):
            with pytest.raises(workshop.WorkshopError):
                tool.dispatch("census", dict(args, bond_scope=value), external=False)


@pytest.mark.parametrize("name", ["export", "export?#"])
def test_birth_lookup_never_modifies_the_export_or_interprets_its_name_as_a_uri(tmp_path, name):
    root = tmp_path / name
    root.mkdir()
    db = sqlite3.connect(root / "ledger.db")
    try:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("CREATE TABLE meta(key TEXT, value TEXT)")
        db.execute("INSERT INTO meta VALUES('birth_event_turn_id','born')")
        db.commit()
    finally:
        db.close()
    before = {p: p.read_bytes() for p in root.iterdir()}
    reader = api()._reader({"snapshot_dir": str(root)}, tmp_path / "private")
    assert reader.lifecycle_stage == "lived"
    assert before == {p: p.read_bytes() for p in root.iterdir()}


@pytest.mark.parametrize(
    "op, extra",
    [
        ("activate", {}),
        ("status", {"live_influence": True}),
        ("list", {"state": "ACTIVE"}),
        ("evaluate_l2", {"state": "ACTIVE"}),
        ("demote", {"live_influence": True, "reason": SECRET}),
    ],
)
def test_consent_precedes_all_other_checks(engine, op, extra):
    result = invoke(engine, op, **extra)
    assert not result.success and "consent_card_required" in result.error
    assert not store().exists() and SECRET not in _returned(result)


@pytest.mark.parametrize("op", ["evaluate_l1", "evaluate_l2", "audit", "census"])
def test_snapshot_boundary_before_open(engine, op, tmp_path, monkeypatch):
    from core.plastic.memory_experiment_reader import MemoryExperimentReader

    read = Mock(side_effect=AssertionError("no snapshot reads"))
    monkeypatch.setattr(MemoryExperimentReader, "read", read)
    alias = tmp_path / "alias"
    alias.symlink_to(tmp_path / "memory")
    for root in (Path(paths._LEGACY_DEFAULT_HOME), tmp_path, Path.cwd()):
        for path in (root / "memory", root / "logs", root / "memory" / SECRET, alias):
            params = {"snapshot_dir": str(path)}
            if op == "audit":
                params.update(lens_id="context", version=1)
            elif op.startswith("evaluate"):
                params = proposal(path)
                if op == "evaluate_l2":
                    params["source"] = PROGRAM
            result = invoke(engine, op, **params)
            assert not result.success and "isolated snapshot" in result.error
            assert str(path) not in _returned(result)
    read.assert_not_called()
    assert not store().exists()


def test_closed_requests(engine, tmp_path):
    organ = api()
    study = tmp_path / "study"
    study.mkdir()
    with organ.execution("root"):
        for edits in (
            {"version": True},
            {"parent_version": 1},
            {"lens_id": "../outside"},
            {"name": "other"},
            {"spec": {"threshold": True}},
            {"spec": {"unknown": 1}},
            {"k": False},
            {"min_cases": 0},
            {"max_p95_ms": 26},
            {"hypothesis": ""},
            {"train_fraction": 1},
            {"registry_path": str(tmp_path)},
            {"web_tainted": False},
        ):
            with pytest.raises(workshop.WorkshopError):
                organ.dispatch("evaluate_l1", proposal(study, **edits), external=False)
        for config in ({"x": float("nan")}, {1: "x"}, {"v": (1,)}, {"x": "A" * 131072}):
            with pytest.raises(workshop.WorkshopError):
                organ.dispatch(
                    "evaluate_l2", proposal(study, source=PROGRAM, config=config), external=True
                )
    for op, p in [
        ("list", dict(offset=-1)),
        ("list", dict(offset=True)),
        ("list", dict(state="random")),
        ("census", dict(snapshot_dir=str(study), k=0)),
        ("run", {}),
        ("status", dict(source=SECRET)),
        ("status", {SECRET: "bad"}),
    ]:
        result = invoke(engine, op, **p)
        assert not result.success and SECRET not in _returned(result)
    assert not store().exists()


def test_l1_exact_receipt_and_audit_frozen_adverse_scar(engine, tmp_path):
    old = snapshot(tmp_path / "old", 80)
    initial = call(engine, "evaluate_l1", **proposal(old.root, spec={"limit": 1}))
    assert initial["state"] == "SHADOW" and initial["slot_index"] == 0
    assert initial["verdict"] == "ADMIT_SHADOW" and initial["n"] == 40
    assert all(initial["gates"].values()) and initial["controls"]["placebo_rank"] == 1
    assert initial["rent"]["zero_cuda_verified"] and initial["rent"]["p95_ms"] <= 25
    row = registry().get("context", 1)
    assert initial["receipt_sha256"] == row["receipt_sha256"]
    for key in ("gates", "rent", "utility", "causal", "prediction", "state_digest"):
        assert initial[key] == row["evaluation_receipt"][key]
    (path,) = (store() / "states").iterdir()
    assert ContextualAssociationLens.load_state(path).state_digest == initial["state_digest"]
    assert path.stat().st_mode & 0o777 == 0o600
    assert store().stat().st_mode & 0o777 == 0o700
    duplicate = invoke(engine, "evaluate_l1", **proposal(old.root))
    assert not duplicate.success and "version exists" in duplicate.error
    identity = dict(lens_id="context", version=1)
    stale = invoke(engine, "audit", **identity, snapshot_dir=str(old.root))
    assert not stale.success and "fresh window" in stale.error
    later = snapshot(tmp_path / "later", 80, 5000, True)
    drift = call(engine, "audit", **identity, snapshot_dir=str(later.root))
    assert drift["state"] == "DORMANT" and drift["slot_index"] is None
    assert drift["causal"]["delta"] < 0 and drift["state_digest"] == initial["state_digest"]
    assert call(engine, "status")["dormant_scars"] == 1
    history = registry().get("context", 1)
    assert history["retirement_reason"] == "lost_incumbent_advantage"
    assert history["evaluation_receipt"] == row["evaluation_receipt"]
    assert history["audit_receipt"]["registration"]["train_fraction"] == 0.5
    assert registry().verify_integrity() and path.exists()


def test_real_l2_guest_taint_persists_and_manual_demotion_releases_slot(engine, tmp_path):
    reader = snapshot(tmp_path / "original", 40)
    _REMEMBER_TURN_STATE.saw_external_web = True
    out = call(engine, "evaluate_l2", **proposal(reader.root, source=PROGRAM, config={"x": SECRET}))
    assert out["web_tainted"] and out["state"] == "SHADOW" and out["slot_index"] == 0
    assert out["utility"]["hit_at_k"] == 1 and out["rent"]["zero_cuda_verified"]
    (path,) = (store() / "states").iterdir()
    assert ProgramLens.load_state(path).state_digest == out["state_digest"]
    for op in ("status", "list"):
        _REMEMBER_TURN_STATE.saw_external_web = False
        view = call(engine, op)
        assert view["web_tainted"] and _REMEMBER_TURN_STATE.saw_external_web
    assert view["lenses"][0]["web_tainted"]
    _REMEMBER_TURN_STATE.saw_external_web = False
    identity = dict(name="context", version=1)
    stale = invoke(engine, "audit", **identity, snapshot_dir=str(reader.root))
    assert not stale.success and workshop.result_is_web_tainted(ACTION, stale.error)
    assert "fresh window" in stale.error and SECRET not in _returned(stale)
    later = snapshot(tmp_path / "new", 40, 9000)
    _REMEMBER_TURN_STATE.saw_external_web = False
    audit = call(engine, "audit", **identity, snapshot_dir=str(later.root))
    assert audit["state"] == "SHADOW" and audit["web_tainted"]
    for invalid in ({}, {"reason": ""}, {"reason": True}):
        assert not invoke(engine, "demote", **identity, **invalid).success
    retired = call(engine, "demote", **identity, reason=SECRET)
    assert retired["state"] == "DORMANT" and retired["slot_index"] is None
    assert not invoke(engine, "demote", **identity, reason="again").success
    row = registry().get("context", 1)
    assert row["retirement_reason"] == SECRET and path.exists()
    assert row["transition_history"][-2]["audit_receipt"]["state_digest"] == out["state_digest"]
    _REMEMBER_TURN_STATE.saw_external_web = False
    child = call(engine, "evaluate_l1", **proposal(reader.root, version=2, parent_version=1))
    assert child["slot_index"] == 0 and child["web_tainted"]
    assert call(engine, "status")["active_shadow"] == {"0": ["context", 2]}


def test_unsafe_or_failed_program_gets_no_state(engine, tmp_path, monkeypatch):
    from core.plastic import memory_lens_forge

    reader = snapshot(tmp_path / "copy", 16)
    source = "def rank(context, records, state): return open('private_prose_8321')"
    assert not invoke(engine, "evaluate_l2", **proposal(reader.root, source=source)).success
    monkeypatch.setattr(memory_lens_forge, "BWRAP", "/missing/bwrap")
    rejected = call(engine, "evaluate_l2", **proposal(reader.root, source=PROGRAM))
    assert rejected["state"] == "DORMANT" and not rejected["gates"]["invariants"]
    assert not list((store() / "states").glob("*"))


def test_paginated_history_filters_and_partition(engine, tmp_path, monkeypatch):
    reader = snapshot(tmp_path / "few", 8)
    versions = list(range(1, 7))
    for version in versions:
        receipt = call(engine, "evaluate_l1", **proposal(reader.root, version=version))
        assert receipt["state"] == "DORMANT" and receipt["verdict"] == "INSUFFICIENT_EVIDENCE"
    assert call(engine, "list", state="SHADOW")["lenses"] == []
    assert call(engine, "list", query="unmatched")["lenses"] == []
    assert call(engine, "list", lens_id="other")["lenses"] == []
    offset, seen, pages = 0, [], 0
    while offset is not None:
        page = call(engine, "list", name="context", state="DORMANT", query="ConT L1", offset=offset)
        for item in page["lenses"]:
            seen.append(item["version"])
            history = registry().get("context", item["version"])["transition_history"]
            assert item["state"] == "DORMANT" and item["slot_index"] is None
            for field in ("state", "receipt_sha256", "slot_index"):
                assert [e[field] for e in item["transition_history"]] == [e[field] for e in history]
            assert item["evaluation_receipt"]["sha256"] == digest(history[-1]["evaluation_receipt"])
        assert page["next_offset"] is None or page["next_offset"] > offset
        offset = page["next_offset"]
        pages += 1
    assert pages > 1 and seen == versions
    monkeypatch.setenv("MAEZ_PROVENANCE_CLASS", "research")
    assert call(engine, "status")["dormant_scars"] == 0
    assert not call(engine, "list")["lenses"]


def test_census_exact_private_read_only(engine, tmp_path):
    reader = snapshot(tmp_path / "copy", 16)
    before = {p.name: p.read_bytes() for p in reader.root.iterdir()}
    report = call(engine, "census", snapshot_dir=str(reader.root))
    expected = census(reader)
    keys = {"verdict", "counts", "evaluable", "miss_rate", "delivery_basis", "unavailable_sources"}
    assert set(report) == keys | {"ok", "operation", "live_influence", "web_tainted"}
    assert {k: report[k] for k in keys} == {k: expected[k] for k in keys}
    assert before == {p.name: p.read_bytes() for p in reader.root.iterdir()}
    assert not store().exists()


def test_store_refuses_aliases_corruption_and_snapshot_overlap(engine, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    store().parent.symlink_to(other)
    assert not invoke(engine, "status").success and not list(other.iterdir())
    store().parent.unlink()
    assert not invoke(engine, "evaluate_l1", **proposal(tmp_path)).success
    call(engine, "status")
    db = store() / "registry.sqlite3"
    victim = other / "victim"
    victim.write_text(SECRET)
    journal = db.with_name(db.name + "-journal")
    os.link(victim, journal)
    assert not invoke(engine, "status").success
    assert victim.read_text() == SECRET
    journal.unlink()
    reader = snapshot(tmp_path / "snapshot", 8)
    call(engine, "evaluate_l1", **proposal(reader.root))
    with sqlite3.connect(db) as con:
        con.execute("DROP TRIGGER immutable_update")
        con.execute("UPDATE transitions SET receipt_sha256='bad' WHERE seq=1")
    for op in ("status", "list"):
        broken = invoke(engine, op)
        assert not broken.success and "integrity" in broken.error


def test_damaged_fitted_state_cannot_be_audited(engine, tmp_path):
    first = snapshot(tmp_path / "first", 40)
    call(engine, "evaluate_l1", **proposal(first.root))
    (path,) = (store() / "states").iterdir()
    path.write_text(SECRET)
    later = snapshot(tmp_path / "later", 40, 5000)
    failed = invoke(engine, "audit", lens_id="context", version=1, snapshot_dir=str(later.root))
    assert not failed.success and SECRET not in _returned(failed)
    assert registry().get("context", 1)["audit_receipt"] is None


def test_failed_state_publication_never_occupies_a_slot(engine, tmp_path, monkeypatch):
    reader = snapshot(tmp_path / "training", 40)
    monkeypatch.setattr(os, "replace", Mock(side_effect=OSError(SECRET)))
    failed = invoke(engine, "evaluate_l1", **proposal(reader.root))
    assert not failed.success and SECRET not in _returned(failed)
    assert call(engine, "status")["occupied_slots"] == []
    assert not list((store() / "states").iterdir())


def test_discovery_identity_nomination_replay_and_refresh(engine):
    from core.cognition.continuous_stream import _record
    from core.governance.operator_user_boundary import _NON_GUARDED_DIRECT_ACTIONS
    from core.learning.ordinary_experience import _external_claim

    assert ACTION in _NON_GUARDED_DIRECT_ACTIONS and ACTION in discovery.WORKSHOP_PROCEDURES
    for mode in ("ambient", "owner"):
        assert discovery.route(engine, ACTION, mode=mode)["route"] == "direct"
    assert discovery.registry(engine)[ACTION]["tier"] == 0
    entries = manifest.build_manifest(producer_id="test", probe=manifest.engine_probe(engine))
    assert ACTION in {entry.capability for entry in entries}
    parts, offset = [], 0
    while offset is not None:
        page = json.loads(
            discovery.describe(engine, operation="contract", name=ACTION, offset=offset)
        )
        assert not page.get("not_delivered")
        parts += page["parts"]
        offset = page["next_offset"]
    assert all(op in "".join(parts) for op in OPS)
    interface, offset = [], 0
    while offset is not None:
        detail = json.loads(
            discovery.describe(engine, operation="detail", name=ACTION, offset=offset)
        )
        entry = detail["entry"]
        assert entry["handler_bound"] and entry["interface_offset"] == len(interface)
        interface.extend(entry["interface"])
        offset = entry["next_interface_offset"]
    assert interface == discovery.registry(engine)[ACTION]["interface"]
    assert {x["name"] for x in interface if x["required"]} == {"operation"}
    assert {"reason", "source", "config", "snapshot_dir"} <= {x["name"] for x in interface}
    assert SECRET not in fingerprint_summary(ACTION, {"source": SECRET})
    for key, first, other in [("reason", "one", "two"), ("version", "2", 2)]:
        assert execution_fingerprint(ACTION, {key: first}) != execution_fingerprint(
            ACTION, {key: other}
        )
    request = dict(operation="list", query=SECRET)
    nomination = capability_nomination.parse_nomination(
        "TOOL_CALL: " + json.dumps(dict(action=ACTION, params=request)),
        producer_pass_id="ip_0123456789abcdef",
        manifest_capabilities=[ACTION],
        additional_read_capabilities=[ACTION],
    )
    assert not nomination.raw_span
    receipt = router.route_nomination(
        nomination=nomination, engine=engine, manifest_capabilities=[ACTION]
    )
    assert receipt.trust_tier == "untrusted" and receipt.provenance_source == ACTION
    assert router.nomination_ok(receipt) and not receipt.params
    assert "<<EXT:" in router.render_result_for_cognition(receipt)
    assert _external_claim("memory_lens_result_1")
    step = dict(action=ACTION, params=request, output=SECRET)
    assert SECRET not in _record(
        dict(
            tools=json.dumps([step]),
            seq=1,
            cycle=1,
            kind="wake",
            timestamp_ns=1,
            visible="",
            web_tainted=False,
        )
    )
    for op in ("demote", "audit", "evaluate_l1", "evaluate_l2"):
        views = discovery.SkillViews()
        seen = {"status": 1, "list": 2, "census": 3}
        for key in seen:
            views.record(seen, key, {"operation": key}, ok=True)
        views.record(seen, "write", {"operation": op}, ok=True)
        assert seen == {"census": 3}


def test_clean_interpreter_action_path_without_torch_or_cuda(tmp_path):
    reader = snapshot(tmp_path / "sample", 16)
    child = subprocess.run(
        [
            sys.executable,
            "-B",
            "-c",
            """
import sys
forbidden = []
def guard(event, args):
    if event == 'import' and args[0].split('.')[0] in ('torch','cuda','cupy','transformers'):
        forbidden.append(args[0])
        raise RuntimeError('forbidden import')
    if event == 'subprocess.Popen' and 'nvidia-smi' in str(args[0]):
        forbidden.append(args[0])
        raise RuntimeError('forbidden probe')
sys.addaudithook(guard)
from core.actions.action_engine import ActionEngine
engine = ActionEngine()
for op, extra in [('evaluate_l1', {}), ('evaluate_l2', {'source':sys.argv[2]})]:
    result = engine.memory_lens(operation=op, snapshot_dir=sys.argv[1], lens_id=op,
                                gap_id='test', hypothesis='test', **extra)
    assert result.success, result.error
    import json
    assert json.loads(result.output)['rent']['zero_cuda_verified']
assert not forbidden, forbidden
""",
            str(reader.root),
            PROGRAM,
        ],
        text=True,
        capture_output=True,
    )
    assert child.returncode == 0, child.stderr


def test_manual():
    from core.capability_manual import load_manual

    manual = load_manual(Path.cwd() / "docs/maez_manual")
    assert not manual.errors and not manual.warnings
    entry = manual.find_by_id("memory-lens")
    assert entry and all(op in entry.body for op in OPS)
    for block in re.findall(r"```json\n(.*?)\n```", entry.body, re.S):
        example = json.loads(block)
        api().screen(example.get("params", example))


def test_all_slots_and_overflow_are_registry_facts(tmp_path):
    tool = api()
    reader = snapshot(tmp_path / "training", 32)
    with tool.execution("test"):
        for i in range(17):
            params = proposal(reader.root, lens_id="a" * 46 + f"{i:02}", version=2**63 - 1)
            out = tool.dispatch("evaluate_l1", params, external=False)
            assert len(tool.render(out)) <= PLANNER_EVIDENCE_BUDGET
            assert out["verdict"] == "ADMIT_SHADOW"
            assert out["slot_index"] == (i if i < 16 else None)
        assert out["state"] == "DORMANT" and out["retirement_reason"] == "slots_full"
        status = tool.dispatch("status", {}, external=False)
        assert status["occupied_slots"] == list(range(16))
        assert len(status["active_shadow"]) == len(list((store() / "states").iterdir())) == 16
        assert len(tool.render(status)) <= PLANNER_EVIDENCE_BUDGET


def test_repeated_shadow_audits_have_lossless_pages(engine, tmp_path):
    reader = snapshot(tmp_path / "base", 32)
    call(engine, "evaluate_l1", **proposal(reader.root))
    for i in range(4):
        more = snapshot(tmp_path / f"later{i}", 32, 5000 + i * 1000)
        audit = call(engine, "audit", lens_id="context", version=1, snapshot_dir=str(more.root))
        assert audit["state"] == "SHADOW"
    offset, hashes = 0, []
    while offset is not None:
        page = call(engine, "list", lens_id="context", offset=offset)
        for fragment in page["lenses"]:
            hashes += [e["receipt_sha256"] for e in fragment["transition_history"]]
        offset = page["next_offset"]
    expected = registry().get("context", 1)["transition_history"]
    assert hashes == [e["receipt_sha256"] for e in expected]


def test_private_planner_success_and_refusal(engine, monkeypatch):
    from core.brain import brain_loop
    from core.learning import consequence_memory
    from tests.test_slice7_unblock_cognition import _s7_plan_response

    monkeypatch.setattr(consequence_memory, "relevant", lambda *a, **kw: [])
    monkeypatch.setattr(brain_loop, "_dispatcher_enabled", lambda *_: False)
    calls = [
        _call7(ACTION, operation="list", query=SECRET),
        _call7(ACTION, operation="activate", name=SECRET),
        "DONE",
    ]
    chat = Mock(side_effect=[_s7_plan_response(text) for text in calls])
    monkeypatch.setattr(brain_loop._llm_client, "chat", chat)
    res = brain_loop.run_brain_loop(
        "What was the result?",
        action_engine=engine,
        get_pipeline=None,
        user_id="fixture",
        model="fixture",
        max_iters=3,
        return_structured=True,
    )
    assert SECRET not in res.transcript
    assert res.transcript.count("<<EXT:") >= 2 and "consent_card_required" in res.transcript


def test_ambient_refusal_is_private_and_duplicate_is_not_retried(
    engine, wake, tmp_path, monkeypatch
):
    daemon, chat, *_, bus = wake
    _saturate_progress(bus, monkeypatch)
    monkeypatch.setattr(discovery, "registry", real_registry)
    daemon._get_public_context.return_value = ""
    engine.execute_pending = engine.execute_tier2_pending = Mock(return_value=[])
    daemon.actions = engine
    del daemon._route_capability_nomination
    sink = tmp_path / "nominations.jsonl"
    monkeypatch.setenv(router.CAPABILITY_FLAG, "1")
    monkeypatch.setattr(router, "_LIVE_SINK", sink)
    monkeypatch.setattr(
        manifest, "build_manifest", lambda **kw: [SimpleNamespace(capability=ACTION)]
    )
    question = _call7(ACTION, operation="activate", name=SECRET)
    first = _reply7(question)
    first.pass_id = "ip_abcd0123456789ab"
    chat.side_effect = [first, _reply7(question), _reply7("DONE")]
    with pytest.raises(_Boundary):
        daemon._loop()
    receipt = json.loads(sink.read_text())
    assert SECRET not in sink.read_text() and not receipt["params"] and not receipt["executed"]
    assert "consent_card_required" in receipt["failure_reason"]
    _assert_wake_credit(wake, observed=False, expected_reward=-0.30)


@pytest.mark.parametrize("failure", ["after_rename", "shadow_insert"])
def test_rolled_back_admission_keeps_only_existing_states(engine, tmp_path, monkeypatch, failure):
    import stat

    reader = snapshot(tmp_path / "sample", 32)
    before = call(engine, "evaluate_l1", **proposal(reader.root))
    (saved,) = (store() / "states").iterdir()
    if failure == "after_rename":
        original = os.fsync

        def fail_directory(fd):
            if stat.S_ISDIR(os.fstat(fd).st_mode):
                raise OSError(SECRET)
            original(fd)

        monkeypatch.setattr(os, "fsync", fail_directory)
    else:
        with sqlite3.connect(store() / "registry.sqlite3") as con:
            con.execute("""CREATE TRIGGER deny_shadow BEFORE INSERT ON transitions
                           WHEN NEW.payload LIKE '%"state":"SHADOW"%'
                           BEGIN SELECT RAISE(ABORT,'refused'); END""")
    result = invoke(engine, "evaluate_l1", **proposal(reader.root, version=2))
    assert not result.success and SECRET not in _returned(result)
    assert call(engine, "status")["occupied_slots"] == [0]
    assert list((store() / "states").iterdir()) == [saved]
    assert ContextualAssociationLens.load_state(saved).state_digest == before["state_digest"]


def test_manual_script_uses_checkout_validator(tmp_path):
    command = [sys.executable, "scripts/validate_maez_manual.py", "--json"]
    good = subprocess.run(command, text=True, capture_output=True)
    assert good.returncode == 0, good.stderr
    result = json.loads(good.stdout)
    assert not result["errors"] and not result["warnings"]
    assert any(e["capability_id"] == "memory-lens" for e in result["entries"])
    (tmp_path / "bad.md").write_text("# Missing frontmatter")
    bad = subprocess.run([*command, "--root", str(tmp_path)], text=True, capture_output=True)
    assert bad.returncode == 1 and json.loads(bad.stdout)["errors"]


def test_insufficient_fresh_window_stays_shadow_and_carries_turn_taint(engine, tmp_path):
    reader = snapshot(tmp_path / "training", 40)
    initial = call(engine, "evaluate_l1", **proposal(reader.root))
    small = snapshot(tmp_path / "later", 8, 5000, True)
    _REMEMBER_TURN_STATE.saw_external_web = True
    out = call(engine, "audit", name="context", version=1, snapshot_dir=str(small.root))
    assert out["verdict"] == "INSUFFICIENT_EVIDENCE"
    assert out["state"] == "SHADOW" and out["slot_index"] == initial["slot_index"]
    _REMEMBER_TURN_STATE.saw_external_web = False
    assert call(engine, "list")["web_tainted"]
    assert SECRET not in (tmp_path / "receipts.jsonl").read_text()


def test_census_inherits_external_sources_and_bounds_repeated_coverage_errors(engine, tmp_path):
    reader = snapshot(tmp_path / "study", 16)
    layer = reader.root / "layer0.jsonl"
    lines = layer.read_text().splitlines()
    row = json.loads(lines[0])
    lines[0] = json.dumps(dict(row, authorship="external", text=SECRET))
    lines.extend([json.dumps(dict(row, root_ancestry=[]))] * 200)
    layer.write_text("\n".join(lines))
    assert not _REMEMBER_TURN_STATE.saw_external_web
    result = call(engine, "census", snapshot_dir=str(reader.root))
    assert result["web_tainted"] and _REMEMBER_TURN_STATE.saw_external_web
    # The Phase 0 reader deduplicates identical source/reason pairs.
    issue = {"source": "layer0", "reason": "missing_ancestry"}
    assert result["unavailable_sources"].count(issue) == 1


def test_concurrent_append_does_not_split_registry_read(engine, tmp_path, monkeypatch):
    """Commit a genuine demotion in the gap between the registry's two SELECTs."""
    reader = snapshot(tmp_path / "first", 40)
    call(engine, "evaluate_l1", **proposal(reader.root))
    path = store() / "registry.sqlite3"
    connect = sqlite3.connect
    with connect(path) as db:
        assert db.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
    db.close()
    writer = registry()
    committed = []
    inserted = []

    def intercept(name, *args, **kwargs):
        db = connect(name, *args, **kwargs)
        if str(name) == str(path):

            def between_queries(sql):
                if sql.startswith("INSERT INTO transitions") and '"state":"SHADOW"' in sql:
                    inserted.append(True)
                if sql.startswith("SELECT seq FROM sqlite_sequence") and inserted and not committed:
                    committed.append(True)
                    writer.demote_to_dormant("context", 1, "concurrent", {"verdict": "VOLUNTARY"})

            db.set_trace_callback(between_queries)
        return db

    monkeypatch.setattr(sqlite3, "connect", intercept)
    second = invoke(engine, "evaluate_l1", **proposal(reader.root, version=2))
    assert committed and writer.get("context", 1)["state"] == "DORMANT"
    assert writer.get("context", 2)["state"] == "SHADOW"
    assert second.success and json.loads(second.output)["slot_index"] == 1, second.error


def test_zero_length_existing_registry_is_not_a_pristine_store(engine, tmp_path):
    reader = snapshot(tmp_path / "study", 16)
    call(engine, "evaluate_l1", **proposal(reader.root))
    db = store() / "registry.sqlite3"
    db.write_bytes(b"")
    failed = invoke(engine, "status")
    assert not failed.success and "integrity" in failed.error
    assert db.stat().st_size == 0
