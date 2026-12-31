"""Optional scratch-only worktree-v2 evidence (Decisions 19–21, 40–41).

The host selects a temporary store per installation, provenance and bond.
Only the existing runner handles Git, Bubblewrap, proposal emission and
verification. No owner decision or live application is available here.
"""

from contextlib import closing
import json
import os
from pathlib import Path
import re
import sqlite3

from core.infra import paths
from core.infra.bounded_text import PLANNER_EVIDENCE_BUDGET
from core.plastic.memory_experiment_reader import _isolated_path, digest
from core.self_dev import defect_harvester as defects, editor_advantage as editor
from core.self_dev import worktree_witness_runner as runner
from core.self_dev.counterexample_vault import snapshot
from core.self_dev.myelinated_skills import _require
from core.self_dev.workshop_reactor_tool import _Workbench, _private_store, render
from core.self_dev.workshop_runtime import WorkshopError

_FIELDS = {
    "status": (set(), set()),
    "harvest": ({"anomalies"}, {"offset"}),
    "witness": (
        {"source_repo", "hypothesis_id", "red_test_patch", "fix_patch", "regression_tests"},
        set(),
    ),
    "verify_witness": ({"source_repo", "proposal_id", "witness_sha256"}, set()),
    "advantage": ({"mode", "budget", "trials"}, {"loadout"}),
}
_TABLES = {
    "hypotheses": "defect_hypotheses",
    "proposals": "maintenance_proposals",
    "witnesses": "sandbox_witnesses",
    "advantage": "editor_runs",
}
_tool = _Workbench("worktree_lab", _FIELDS)
execution = _tool.execution
screen = _tool.screen


def _locations(p):
    temp = defects._temporary_root()
    installation = digest([str(paths.home().resolve()), str(paths.data_dir().resolve())])
    base = temp / f".maez-worktree-lab-{os.geteuid()}-{installation}"
    protected = defects._protected_roots()
    _require(
        temp != Path("/")
        and not {"memory", "logs"}.intersection(temp.parts)
        and not any(base.is_relative_to(root) for root in protected),
        "isolated temporary storage required",
    )
    if "source_repo" in p:
        raw = p["source_repo"]
        _require(type(raw) is str and 0 < len(raw) <= 4096, "invalid source repository")
        repo = Path(raw)
        _require(
            repo.anchor == "/"
            and ".." not in repo.parts
            and temp in repo.parents
            and not {"memory", "logs"}.intersection(repo.parts)
            and repo.suffix.casefold() not in (".yaml", ".yml")
            and not any(
                repo.is_relative_to(root) or root.is_relative_to(repo)
                for root in (*protected, base)
            )
            and _isolated_path(repo).is_dir()
            and repo.stat().st_uid == os.geteuid()
            and (repo / ".git").is_dir()
            and not (repo / ".git").is_symlink(),
            "standalone temporary repository required",
        )
        p["source_repo"] = repo
    return base


def _prepare(path, report, *, write):
    """Persist external exposure before any substrate can commit evidence."""
    path = defects.scratch_database(path)
    if write and not path.exists():
        path.touch(mode=0o600, exist_ok=False)
        with closing(sqlite3.connect(path)) as db:
            db.execute("CREATE TABLE exposure(external INTEGER PRIMARY KEY CHECK(external=1))")
    with snapshot(path) as db:
        report["web_tainted"] |= bool(db.execute("SELECT 1 FROM exposure").fetchone())
    if write and report["web_tainted"]:
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("INSERT OR IGNORE INTO exposure VALUES(1)")


def _status(path, report):
    counts = dict.fromkeys(_TABLES, 0)
    if path:
        with snapshot(path) as db:
            _require(
                db.execute("PRAGMA quick_check").fetchone()[0] == "ok", "damaged scratch store"
            )
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            for name, table in _TABLES.items():
                if table in tables:
                    counts[name] = db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
    report.update(integrity=True, counts=counts)


def _events(rows):
    _require(type(rows) is list and 1 <= len(rows) <= 128, "expected 1..128 witnessed anomalies")
    try:
        events = [defects.Anomaly(**row) for row in rows]
        for event in events:
            defects.check_target(event.target)
        return events
    except (ValueError, TypeError):
        raise WorkshopError("invalid anomaly or forbidden maintenance target") from None


def _harvest(path, bond, events, offset, report):
    packets = defects.DefectHarvester(path, bond).harvest(events)
    first = {}
    for index, event in enumerate(events):
        first.setdefault(event.source_anchor, index)
    report.update(hypotheses=[], total=len(packets), next_offset=None)
    for index, packet in enumerate(packets[offset:], offset):
        report["hypotheses"].append(
            dict(
                hypothesis_id=packet.hypothesis_id,
                source_index=min(first[anchor] for anchor in packet.source_anchors),
                occurrences=packet.occurrences,
                content_sha256=packet.content_sha256,
            )
        )
        if len(render(report)) > PLANNER_EVIDENCE_BUDGET:
            report["hypotheses"].pop()
            report["next_offset"] = index
            break


def _hypothesis(path, bond, number):
    _require(type(number) is int and 0 < number < 2**63, "invalid hypothesis_id")
    with snapshot(path) as db:
        row = db.execute(
            "SELECT packet FROM defect_hypotheses WHERE hypothesis_id=?", (number,)
        ).fetchone()
        _require(row is not None, "unknown hypothesis")
        body = json.loads(row[0])
        _require(body["bond_id"] == bond, "foreign hypothesis")
        body["hypothesis_id"] = number
        body["source_anchors"] = tuple(body["source_anchors"])
        packet = defects.DefectHypothesis(**body, content_sha256=defects.digest(body))
        defects.check_hypothesis(db, packet)
        return packet


def _witness(path, bond, p, report):
    source = p["source_repo"]
    if report["operation"] == "witness":
        packet = _hypothesis(path, bond, p["hypothesis_id"])
        red, fix = p["red_test_patch"], p["fix_patch"]
        _require(type(p["regression_tests"]) is list, "explicit regression tests required")
        regressions = tuple(p["regression_tests"])
        runner._paths(packet, red, fix, regressions)
        proposal, witness = runner.run_worktree_witness(
            source, packet, red, fix, database=path, regression_tests=regressions
        )
    else:
        _require(
            type(p["proposal_id"]) is str
            and re.fullmatch("worktree-[a-f0-9]{64}", p["proposal_id"])
            and type(p["witness_sha256"]) is str
            and re.fullmatch("[a-f0-9]{64}", p["witness_sha256"]),
            "invalid proposal or witness identifier",
        )
        proposal, witness = runner.load_sandbox_witness(source, path, p["proposal_id"])
        _require(witness.witness_sha256 == p["witness_sha256"], "witness seal mismatch")
    _require(
        proposal.bond_id == bond
        and proposal.state == "PENDING_OWNER_RATIFICATION"
        and runner.verify_sandbox_witness(proposal, witness),
        "unverified sandbox witness",
    )
    with snapshot(path) as db:
        row = db.execute(
            "SELECT payload FROM worktree_artifacts WHERE witness_id=? AND seal=?",
            (witness.record.witness_id, witness.witness_sha256),
        ).fetchone()
        artifacts = json.loads(row[0])
    report.update(
        verified=True,
        sealed=True,
        state=proposal.state,
        proposal_id=proposal.proposal_id,
        witness_id=witness.record.witness_id,
        generation=witness.record.generation,
        witness_sha256=witness.witness_sha256,
        base_commit=witness.base_commit,
        runner_version=artifacts["runner_version"],
        red_test_sha256=witness.red_test_sha256,
        fix_patch_sha256=witness.fix_patch_sha256,
        observed_effect=witness.observed_effect,
        red_exit_code=witness.red_exit_code,
        green_exit_code=witness.green_exit_code,
        regression_exit_code=artifacts["regression_exit_code"],
    )


def _scores(result):
    return dict(
        loadout=result.loadout,
        solve_lift=result.solve_lift,
        efficiency_lift=result.efficiency_lift,
        p_value=result.p_value,
        promotable=result.promotable,
    )


def _advantage(path, p, report):
    mode = p["mode"]
    _require(
        mode in ("freeze_benchmark", "evaluate") and ("loadout" in p) == (mode == "evaluate"),
        "expected freeze_benchmark or evaluate with loadout",
    )
    _require(type(p["trials"]) is list, "expected paired trials")
    budget = editor.Budget(**p["budget"])
    trials = [editor.Trial(**row) for row in p["trials"]]
    ledger = editor.EditorAdvantageLedger(path)
    if mode == "freeze_benchmark":
        ledger.freeze_benchmark(trials, budget=budget)
    else:
        result = ledger.evaluate(p["loadout"], trials, budget=budget)
        report.update(_scores(result))
    history = ledger.history()
    report.update(mode=mode, benchmark_frozen=True, history_total=len(history), history=[])
    # Fit the newest complete rows in chronological order. Older runs remain
    # in the append-only ledger, including unsuccessful trials.
    for result in reversed(history):
        report["history"].insert(0, _scores(result))
        if len(render(report)) > PLANNER_EVIDENCE_BUDGET:
            report["history"].pop(0)
            break


def _run(op, p, scope, report):
    base = _locations(p)
    bond = scope if defects._slug(scope) else digest(scope)
    if op == "harvest":
        offset = p.get("offset", 0)
        _require(type(offset) is int and 0 <= offset < 2**63, "invalid offset")
        p["anomalies"] = _events(p["anomalies"])
    write = op in ("harvest", "witness", "advantage")
    with _private_store(base, scope, "lab.sqlite3", create=op in ("harvest", "advantage")) as path:
        if path:
            _prepare(path, report, write=write)
        if op == "status":
            _status(path, report)
            return
        _require(path is not None, "no scratch evidence")
        if op == "harvest":
            _harvest(path, bond, p["anomalies"], offset, report)
        elif op in ("witness", "verify_witness"):
            _witness(path, bond, p, report)
        else:
            _advantage(path, p, report)


def dispatch(operation, params, *, external):
    return _tool.run(operation, params, external, _run)
