"""Optional offline Workshop compression (Decisions 19–21 and 40–41).

The vault retains only failure shapes. A private index relates them to skill
digests. Candidates are reconstructed from immutable exports on every call.
Only a sealed finite replay can add a verification receipt.
"""

from contextlib import closing, contextmanager
from contextvars import ContextVar
from dataclasses import asdict
import fcntl
import json
import os
from pathlib import Path
import re
import sqlite3
import stat

from core.actions.execution_identity import provenance_class
from core.infra import paths
from core.infra.bounded_text import PLANNER_EVIDENCE_BUDGET
from core.plastic.memory_experiment_reader import _isolated_path, digest
from core.self_dev import counterexample_vault as vaults, myelinated_skills as skills
from core.self_dev import skill_abstraction_reactor as reactor, workshop_runtime
from core.self_dev.myelinated_skills import _require
from core.self_dev.skill_guest import _check_batch_depth, canonical
from core.self_dev.workshop_runtime import WorkshopError

_FIELDS = {
    "status": (set(), set()),
    "mine_vault": ({"skill_db_path"}, set()),
    "counterexamples": ({"skill_name"}, {"offset"}),
    "propose": ({"skill_db_path"}, {"apprentice_db_path", "offset"}),
    "verify": ({"skill_db_path", "candidate_id"}, {"apprentice_db_path", "seed"}),
}


def render(report):
    """Match memory_lens and the Workshop excerpt scanner's leading marker."""
    data = report.copy()
    marker = canonical(data.pop("web_tainted"))
    return '{"web_tainted": ' + marker + "," + canonical(data)[1:]


class _Workbench:
    """Shared host boundary for the two RSI adapters. No request selects its bond."""

    def __init__(self, action, fields):
        self._context = ContextVar(action, default=None)
        self._fields = fields

    @contextmanager
    def execution(self, root_id, *, bond_scope=None):
        parent = self._context.get()
        scope = parent[1] if parent else "owner"
        if bond_scope is not None:
            _require(
                type(bond_scope) is str
                and 0 < len(bond_scope) <= 128
                and bond_scope.strip() == bond_scope
                and not re.search(r"[\x00\ud800-\udfff]", bond_scope),
                "invalid bond scope",
            )
            _require(not parent or scope == bond_scope, "bond scope mismatch")
            scope = bond_scope
        token = self._context.set((root_id, scope))
        try:
            yield
        finally:
            self._context.reset(token)

    def screen(self, params):
        _require(type(params) is dict, "expected workbench object")
        p = params.copy()
        op = p.pop("operation", None)
        if (
            op in ("activate", "apply", "merge", "ratify", "promote")
            or p.get("state") in ("ACTIVE", "RATIFIED")
            or p.get("live_influence", False) is not False
            or p.get("live_applied", False) is not False
        ):
            raise WorkshopError("consent_card_required")
        _require(type(op) is str and op in self._fields, "invalid workbench operation")
        required, optional = self._fields[op]
        _require(required <= p.keys() <= required | optional, "invalid workbench fields")
        try:
            wire = canonical(p)
            if len(wire) > 131072 or json.loads(wire) != p:
                raise ValueError
            _check_batch_depth(p)
        except (TypeError, ValueError, RecursionError):
            raise WorkshopError("expected bounded finite JSON") from None
        return p

    def run(self, operation, params, external, handler):
        report = dict(
            operation=operation,
            ok=True,
            web_tainted=bool(external),
            live_influence=False,
            live_applied=False,
        )
        try:
            context = self._context.get()
            _require(context and context[0], "workbench dispatch requires an execution root")
            _require(type(params) is dict and "operation" not in params, "invalid workbench fields")
            p = self.screen({"operation": operation, **params})
            handler(operation, p, context[1], report)
            _require(len(render(report)) <= PLANNER_EVIDENCE_BUDGET, "report exceeds budget")
            return report
        except WorkshopError as exc:
            exc.web_tainted = report["web_tainted"] or getattr(exc, "web_tainted", False)
            raise
        except Exception as exc:
            # Paths, SQL, user material and guest diagnostics stay host-side.
            error = WorkshopError(f"offline operation failed ({type(exc).__name__})")
            error.web_tainted = report["web_tainted"]
            raise error from None


_tool = _Workbench("workshop_reactor", _FIELDS)
execution = _tool.execution
screen = _tool.screen


@contextmanager
def _private_store(base, scope, filename, *, create):
    """Keep directories host-owned and serialize writers with immutable readers."""
    directory = _isolated_path(base)
    folders = [directory, directory / provenance_class()]
    if scope != "owner":
        folders.append(folders[-1] / digest(scope))
    for folder in folders:
        _isolated_path(folder)
        if create:
            folder.mkdir(mode=0o700, exist_ok=True)
        elif not folder.exists():
            yield None
            return
        info = folder.lstat()
        _require(
            stat.S_ISDIR(info.st_mode)
            and info.st_uid == os.geteuid()
            and stat.S_IMODE(info.st_mode) == 0o700,
            "unsafe workbench directory",
        )
    fd = os.open(folders[-1], os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        path = _isolated_path(folders[-1] / filename)
        for suffix in ("-wal", "-journal", "-shm"):
            _require(not _isolated_path(str(path) + suffix).exists(), "pending workbench journal")
        if path.exists():
            info = path.lstat()
            _require(
                stat.S_ISREG(info.st_mode)
                and info.st_nlink == 1
                and info.st_uid == os.geteuid()
                and stat.S_IMODE(info.st_mode) == 0o600
                and info.st_size > 0,
                "unsafe workbench database",
            )
        yield path if create or path.exists() else None
    finally:
        os.close(fd)


def _snapshot_path(value, base):
    _require(type(value) is str and 0 < len(value) <= 4096, "invalid snapshot path")
    path = Path(value)
    live = workshop_runtime.DEFAULT_WORKSHOP_DIR.absolute()
    forbidden = (
        base,
        live,
        live.with_name(f".{live.name}_skills"),
        live.with_name(f".{live.name}_apprentices"),
    )
    _require(
        path.anchor == "/"
        and ".." not in path.parts
        and path.suffix.casefold() not in (".yaml", ".yml")
        and not {"memory", "logs"}.intersection(path.parts)
        and not any(path.is_relative_to(root) for root in forbidden),
        "isolated skill snapshot required",
    )
    try:
        return vaults._checked_file(path)[0]
    except (ValueError, OSError):
        raise WorkshopError("isolated checkpointed snapshot required") from None


_SCHEMA = """
CREATE TABLE skill_index(
    failure_id INTEGER PRIMARY KEY REFERENCES failures(id),
    skill_sha256 TEXT NOT NULL, entry_sha256 TEXT NOT NULL
) STRICT;
CREATE INDEX failures_by_skill ON skill_index(skill_sha256, failure_id);
CREATE TABLE verifications(
    id INTEGER PRIMARY KEY, receipt TEXT NOT NULL, sha256 TEXT NOT NULL, web_tainted INTEGER NOT NULL
) STRICT;
"""


def _open(path, report):
    new = not path.exists()
    vault = vaults.CounterexampleVault(path)
    if new:
        with closing(sqlite3.connect(path)) as db:
            db.executescript(_SCHEMA)
    with vaults.snapshot(path) as db:
        report["web_tainted"] |= bool(
            db.execute(
                "SELECT max(web_tainted) FROM (SELECT web_tainted FROM failures UNION ALL "
                "SELECT web_tainted FROM verifications)"
            ).fetchone()[0]
        )
    return vault


_INDEX = """SELECT skill_sha256, origin, web_tainted, signature, entry_sha256
    FROM failures LEFT JOIN skill_index ON failure_id=id"""


def _shape_digest(row):
    skill, origin, taint, signature, entry = row
    _require(digest([skill, origin, taint, signature]) == entry, "damaged failure index")
    return digest(json.loads(signature))


def _status(vault, report):
    counts = dict(counterexamples=0, verifications=0)
    if vault:
        with vaults.snapshot(vault.path) as db:
            _require(
                db.execute("PRAGMA quick_check").fetchone()[0] == "ok"
                and not db.execute("PRAGMA foreign_key_check").fetchone(),
                "damaged vault",
            )
            for row in db.execute(_INDEX):
                _shape_digest(row)
                counts["counterexamples"] += 1
            for value, sha, taint in db.execute(
                "SELECT receipt,sha256,web_tainted FROM verifications"
            ):
                receipt = json.loads(value)
                _require(
                    digest(receipt) == sha and receipt["web_tainted"] == taint,
                    "damaged verification",
                )
                counts["verifications"] += 1
    report.update(integrity=True, counts=counts)


def _tagged_failures(source):
    """Preserve the current row's skill while the native miner checks its witnesses.

    One attempt may yield several failures, or none. Never infer the skill by
    zipping source rows with emitted shapes.
    """
    row = None

    def remember(cursor, values):
        nonlocal row
        row = sqlite3.Row(cursor, values)
        return row

    # Keep the row binding local to the miner. Dependency lookups below
    # have their own cursor and cannot replace the current failure row.
    cursor = source.cursor()
    cursor.row_factory = remember
    for origin, value, taint in vaults._failed_inputs(cursor):
        if origin == "verify":
            spec = json.loads(row["candidate"])
            name = spec["name"]
            _require(name == row["name"], "inconsistent failure identity")
        else:
            stress = json.loads(row["witness"])["report"]
            name = stress["name"]
            skills._version(stress["version"])
            attempt, spec, summary = skills._load(source, name, stress["version"])
            _require(attempt == row["attempt"], "inconsistent stress identity")
            taint = taint is not False or summary["web_tainted"] is not False
        skills._name(name)
        _, inherited = skills._closure(source, spec)
        tainted = taint is not False or inherited is not False or "frontier_receipt" in spec
        yield digest(name), origin, canonical(vaults.failure_shape(value).paths), tainted


def _mine(vault, path, report):
    # Extend the vault append transaction so a failed index write cannot
    # leave a mined example without its skill attribution.
    with vaults.snapshot(path) as source, closing(sqlite3.connect(vault.path)) as db, db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN IMMEDIATE")
        vault._check_vault(db)
        mined = 0
        external = report["web_tainted"]
        for skill, origin, signature, taint in _tagged_failures(source):
            report["web_tainted"] |= taint
            entry = (origin, int(external or taint), signature)
            row = db.execute(
                "INSERT INTO failures(origin,web_tainted,signature) VALUES(?,?,?)", entry
            )
            db.execute(
                "INSERT INTO skill_index VALUES(?,?,?)",
                (row.lastrowid, skill, digest([skill, *entry])),
            )
            mined += 1
        report["mined"] = mined


def _counterexamples(vault, p, report):
    skills._name(p["skill_name"])
    report.update(count=0, digests=[], next_offset=None)
    if vault is None:
        return
    key, offset = digest(p["skill_name"]), p.get("offset", 0)
    with vaults.snapshot(vault.path) as db:
        report["count"] = db.execute(
            "SELECT count(*) FROM skill_index WHERE skill_sha256=?", (key,)
        ).fetchone()[0]
        for row in db.execute(
            _INDEX + " WHERE skill_sha256=? ORDER BY failure_id LIMIT 16 OFFSET ?",
            (key, offset),
        ):
            report["digests"].append(_shape_digest(row))
        end = offset + len(report["digests"])
        if end < report["count"]:
            report["next_offset"] = end


def _candidate_id(history, candidate):
    return digest([history.corpus_sha256, asdict(candidate)])


@contextmanager
def _reading_export(report):
    # A malformed row may fail before the native reader recovers its taint.
    try:
        yield
    except Exception:
        report["web_tainted"] = True
        raise


def _compare(vault, p, report):
    with _reading_export(report):
        history = reactor.detect_repeated_compositions(
            p["skill_db_path"], p.get("apprentice_db_path")
        )
    report["web_tainted"] |= history.web_tainted is not False
    report["corpus_sha256"] = history.corpus_sha256
    ranked = reactor.propose_abstractions(history)
    if report["operation"] == "propose":
        offset = p.get("offset", 0)
        report.update(candidates=[], total=len(ranked), next_offset=None)
        for candidate in ranked[offset : offset + 5]:
            report["candidates"].append(
                dict(
                    candidate_id=_candidate_id(history, candidate),
                    kind=candidate.kind,
                    uses=candidate.uses,
                    before_dl=candidate.before_dl,
                    after_dl=candidate.after_dl,
                    delta_mdl=candidate.delta_mdl,
                )
            )
        end = offset + len(report["candidates"])
        if end < len(ranked):
            report["next_offset"] = end
        return
    _require(vault is not None, "mine a detached snapshot before verification")
    selected = next((c for c in ranked if _candidate_id(history, c) == p["candidate_id"]), None)
    _require(selected is not None, "unknown candidate for this corpus")
    receipt = reactor.verify_abstraction_candidate(history, selected, vault, seed=p.get("seed", 0))
    _require(
        receipt.is_sealed()
        and receipt.corpus_sha256 == history.corpus_sha256
        and receipt.candidate == selected,
        "unsealed verification",
    )
    report["web_tainted"] |= receipt.web_tainted is not False
    report.update(
        sealed=True,
        candidate_id=p["candidate_id"],
        delta_mdl=selected.delta_mdl,
        matched=receipt.matched,
        recorded=receipt.recorded,
        augmented=receipt.augmented,
        evidence_sha256=receipt.evidence_sha256,
    )
    with closing(sqlite3.connect(vault.path)) as db, db:
        vault._check_vault(db)
        db.execute(
            "INSERT INTO verifications(receipt,sha256,web_tainted) VALUES(?,?,?)",
            (canonical(report), digest(report), report["web_tainted"]),
        )


def _run(op, p, scope, report):
    base = _isolated_path(paths.data_dir() / ".workshop_reactor")
    for key in ("skill_db_path", "apprentice_db_path"):
        if key in p:
            p[key] = _snapshot_path(p[key], base)
    if "offset" in p:
        _require(type(p["offset"]) is int and 0 <= p["offset"] < 2**63, "invalid offset")
    if "seed" in p:
        _require(type(p["seed"]) is int and -(2**63) <= p["seed"] < 2**63, "invalid seed")
    if "candidate_id" in p:
        _require(
            type(p["candidate_id"]) is str and re.fullmatch("[0-9a-f]{64}", p["candidate_id"]),
            "invalid candidate identifier",
        )
    with _private_store(base, scope, "vault.sqlite3", create=op == "mine_vault") as path:
        vault = _open(path, report) if path else None
        if op == "status":
            _status(vault, report)
        elif op == "counterexamples":
            _counterexamples(vault, p, report)
        elif op == "mine_vault":
            with _reading_export(report):
                _mine(vault, p["skill_db_path"], report)
        else:
            _compare(vault, p, report)


def dispatch(operation, params, *, external):
    return _tool.run(operation, params, external, _run)
