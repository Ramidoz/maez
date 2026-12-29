"""Optional reusable Workshop procedures (Decisions 12, 19–21, 40–41).

The host owns an append-only, provenance-partitioned journal outside every
guest. An attempt gets a version only after all its cases pass. Solo means
offline execution, independent of how the source was authored. As in Move 1,
the forecast concerns operation outcomes, never usefulness or general truth.
"""

from contextlib import closing, contextmanager
from contextvars import ContextVar
import json
import keyword
import os
import re
import sqlite3
import time

from core.actions.execution_identity import provenance_class
from core.infra.bounded_text import PLANNER_EVIDENCE_BUDGET
from core.plastic.belief_ledger import Calibration, digest
from core.self_dev import workshop_runtime as wr
from core.self_dev.frontier_allowance import FrontierAllowance
from core.self_dev.skill_guest import MISSING, canonical, observe

_ROOT = ContextVar("skill_execution_root")
_FIELDS = {
    "list": (set(), {"name", "offset"}),
    "verify": (
        {"name", "purpose", "contract", "limitations", "source", "cases", "provenance_origin"},
        {"dependencies", "frontier_receipt"},
    ),
    "invoke": ({"name", "input"}, {"version", "expected"}),
}


@contextmanager
def execution(root):
    token = _ROOT.set(root)
    try:
        yield
    finally:
        _ROOT.reset(token)


def _require(condition, reason):
    if not condition:
        raise wr.WorkshopError(reason)


def _name(name):
    _require(
        type(name) is str
        and re.fullmatch("[a-z][a-z0-9_]{0,47}", name)
        and not keyword.iskeyword(name),
        "invalid skill name",
    )


def _version(version):
    _require(type(version) is int and 0 < version < 2**63, "invalid skill version")


def _validate(operation, p):
    _require(
        type(operation) is str and operation in _FIELDS, "operation must be list, verify or invoke"
    )
    required, optional = _FIELDS[operation]
    _require(
        required <= p.keys() <= required | optional,
        f"invalid {operation} fields. Accepted parameters: {', '.join(sorted(required | optional))}",
    )
    try:
        size = len(canonical(p))
    except (ValueError, TypeError, RecursionError):
        raise wr.WorkshopError("expected finite JSON") from None
    _require(size <= 131072, "skill payload too large")
    if "name" in p:
        _name(p["name"])
    if "version" in p:
        _version(p["version"])
    if "offset" in p:
        _require(type(p["offset"]) is int and 0 <= p["offset"] < 2**63, "invalid offset")
    if operation != "verify":
        return
    for field, limit in (
        ("purpose", 160),
        ("contract", 512),
        ("limitations", 512),
        ("source", 32768),
    ):
        text = p[field]
        _require(
            type(text) is str
            and text.strip()
            and len(text) <= limit
            and not re.search(r"[\x00\ud800-\udfff]", text),
            f"invalid {field}",
        )
    cases = p["cases"]
    _require(
        type(cases) is list
        and 1 <= len(cases) <= 8
        and all(type(c) is dict and c.keys() == {"input", "expected"} for c in cases),
        "expected 1–8 cases with only input and expected",
    )
    dependencies = p.get("dependencies", {})
    _require(type(dependencies) is dict, "expected dependencies by name and version")
    for name, version in dependencies.items():
        _name(name)
        _version(version)
    origin = p["provenance_origin"]
    _require(origin in ("maez_solo", "frontier_assisted"), "invalid provenance_origin")
    _require(
        ("frontier_receipt" in p) == (origin == "frontier_assisted"),
        "frontier_assisted requires a consultation receipt",
    )
    if "frontier_receipt" in p:
        ref = p["frontier_receipt"]
        _require(type(ref) is str and re.fullmatch("[a-f0-9]{32}", ref), "invalid frontier receipt")
        # This confirms dispatch only. Attribution of influence is declared.
        try:
            dispatched = FrontierAllowance().dispatched_provider(ref)
        except (OSError, sqlite3.Error):
            dispatched = None
        _require(dispatched, "unknown frontier receipt")
        p["provider"] = dispatched


@contextmanager
def _journal():
    root = wr._ensure_root(wr.DEFAULT_WORKSHOP_DIR)
    directory = root.parent / f".{root.name}_skills"
    directory.mkdir(mode=0o700, exist_ok=True)
    _require(
        not directory.is_symlink()
        and directory.stat().st_uid == os.geteuid()
        and not directory.stat().st_mode & 0o077,
        "unsafe skill journal",
    )
    path = directory / (provenance_class() + ".sqlite3")
    _require(not path.is_symlink(), "unsafe skill journal")
    with closing(sqlite3.connect(path)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("""CREATE TABLE IF NOT EXISTS attempts(
            id INTEGER PRIMARY KEY, root TEXT UNIQUE, at REAL, name TEXT, version INTEGER,
            candidate TEXT, summary TEXT, witnesses TEXT, UNIQUE(name,version)) STRICT""")
        db.execute("""CREATE TABLE IF NOT EXISTS forecasts(
            root TEXT PRIMARY KEY, at REAL, attempt INTEGER, probability REAL) STRICT""")
        db.execute("""CREATE TABLE IF NOT EXISTS runs(
            id INTEGER PRIMARY KEY, root TEXT UNIQUE, at REAL, attempt INTEGER,
            ok INTEGER, witness TEXT) STRICT""")
        db.execute("CREATE INDEX IF NOT EXISTS runs_by_attempt ON runs(attempt,ok)")
        yield db


def _load(db, name, version=None):
    row = db.execute(
        """SELECT * FROM attempts WHERE name=? AND version IS NOT NULL
                        AND (? IS NULL OR version=?) ORDER BY version DESC LIMIT 1""",
        (name, version, version),
    ).fetchone()
    _require(row, "no matching verified skill")
    return _checked(row)


def _checked(row):
    spec, summary = json.loads(row["candidate"]), json.loads(row["summary"])
    witnesses = json.loads(row["witnesses"])
    _name(row["name"])
    _require(
        spec["name"] == row["name"]
        and summary["version"] == row["version"]
        and summary["source_sha256"] == digest(spec["source"])
        and all(summary.get(k) == v for k, v in spec.items() if k not in ("source", "cases"))
        and len(witnesses) == len(spec["cases"])
        and all(
            w["ok"] is True
            and w["substrate"] == "workshop_bwrap"
            and w["status"] == "matched"
            and w["returncode"] == 0
            and not w["timed_out"]
            and not w["truncated"]
            and w["stderr_sha256"] == digest("")
            and w["expected_sha256"] == digest(canonical(c["expected"]))
            and w["input_sha256"] == digest(canonical(c["input"]))
            and w["stdout_sha256"] == digest(canonical(c["expected"]) + "\n")
            for c, w in zip(spec["cases"], witnesses, strict=True)
        )
        and digest(canonical(spec)) == summary["candidate_sha256"]
        and summary["passed"] == len(spec["cases"]) > 0
        and summary["failed"] == 0,
        "inconsistent skill evidence",
    )
    return row["id"], spec, summary


def _closure(db, spec):
    """Pin the entire import graph. Refuse incompatible versions in a diamond."""
    sources = {spec["name"]: spec["source"]}
    pinned = {}
    tainted = False
    pending = list(spec.get("dependencies", {}).items())
    while pending:
        name, version = pending.pop()
        _name(name)
        _version(version)
        if name in sources:
            _require(pinned.get(name) == version, "conflicting skill dependency")
            continue
        _require(len(sources) < 16, "dependency closure too large")
        _, child, summary = _load(db, name, version)
        sources[name] = child["source"]
        pinned[name] = version
        tainted |= summary["web_tainted"]
        pending.extend(child.get("dependencies", {}).items())
    return sources, tainted


def _track(db, attempt):
    trials, correct = db.execute(
        "SELECT count(ok),coalesce(sum(ok),0) FROM runs WHERE attempt=?", (attempt,)
    ).fetchone()
    calibration = Calibration(trials=trials, correct=correct)
    return dict(solo_passed=correct, solo_failed=trials - correct, reliability=calibration.accuracy)


def _list(db, name=None, offset=0):
    rows = db.execute(
        """SELECT * FROM attempts
        WHERE (? IS NULL OR name=?) ORDER BY id LIMIT 13 OFFSET ?""",
        (name, name, offset),
    ).fetchall()
    page = dict(
        web_tainted=False, operation="list", ok=True, next_offset=None, skills=[], attempts=[]
    )
    for index, row in enumerate(rows[:12]):
        summary = json.loads(row["summary"])
        attempt = {k: summary[k] for k in ("name", "version", "passed", "failed", "skipped")}
        skills = page["skills"]
        if row["version"] is not None:
            _checked(row)
            skills = [*skills, dict(summary, **_track(db, row["id"]))]
        candidate = dict(
            page,
            web_tainted=page["web_tainted"] or summary["web_tainted"],
            skills=skills,
            attempts=[*page["attempts"], attempt],
            next_offset=offset + index + 1 if index + 1 < len(rows) else None,
        )
        if len(json.dumps(candidate)) > PLANNER_EVIDENCE_BUDGET:
            _require(index > 0, "skill record exceeds planner budget")
            break
        page = candidate
    return page


def _verify(db, spec, external):
    metadata = {k: v for k, v in spec.items() if k not in ("source", "cases")}
    # Leave space for hashes, page cursor, witness counts and run statistics.
    _require(len(json.dumps(metadata)) <= PLANNER_EVIDENCE_BUDGET - 720, "skill metadata too large")
    sources, inherited = _closure(db, spec)
    witnesses = []
    for case in spec["cases"]:
        evidence, _ = observe(spec["name"], sources, case["input"], case["expected"])
        witnesses.append(evidence)
        if evidence["status"] in ("cancelled", "unavailable"):
            break
    skipped = len(spec["cases"]) - sum("substrate" in w for w in witnesses)
    passed = sum(w["ok"] for w in witnesses)
    failed = len(spec["cases"]) - skipped - passed
    db.execute("BEGIN IMMEDIATE")
    name = spec["name"]
    (previous,) = db.execute("SELECT max(version) FROM attempts WHERE name=?", (name,)).fetchone()
    if previous:
        inherited |= _load(db, name, previous)[2]["web_tainted"]
    version = None if failed or skipped else (previous or 0) + 1
    summary = dict(
        web_tainted=external or inherited or "frontier_receipt" in spec,
        origin_basis="declared",
        version=version,
        passed=passed,
        failed=failed,
        skipped=skipped,
        source_sha256=digest(spec["source"]),
        candidate_sha256=digest(canonical(spec)),
        **metadata,
    )
    db.execute(
        "INSERT INTO attempts(root,at,name,version,candidate,summary,witnesses) VALUES(?,?,?,?,?,?,?)",
        (
            _ROOT.get(),
            time.time(),
            name,
            version,
            canonical(spec),
            canonical(summary),
            canonical(witnesses),
        ),
    )
    db.commit()
    if failed or skipped:
        raise wr.WorkshopError(
            f"verification failed: passed={passed} failed={failed} skipped={skipped} "
            f"cases={[w['status'] for w in witnesses]}"
        )
    return dict(operation="verify", ok=True, **summary)


def _invoke(db, params, external):
    attempt, spec, summary = _load(db, params["name"], params.get("version"))
    sources, inherited = _closure(db, spec)
    probability = _track(db, attempt)["reliability"]
    root = _ROOT.get()
    db.execute("INSERT INTO forecasts VALUES(?,?,?,?)", (root, time.time(), attempt, probability))
    db.commit()
    witness, result = observe(
        spec["name"], sources, params["input"], params.get("expected", MISSING)
    )
    # A missing process witness cannot teach. Leave the interruption visible.
    scored = witness.get("substrate") == "workshop_bwrap"
    db.execute(
        "INSERT INTO runs(root,at,attempt,ok,witness) VALUES(?,?,?,?,?)",
        (root, time.time(), attempt, witness["ok"] if scored else None, canonical(witness)),
    )
    db.commit()
    if scored and provenance_class() in ("test", "ordinary_life"):
        from core.learning import consequence_memory

        consequence_memory._mirror_skill(
            dict(
                execution_root_id=root,
                probability=probability,
                outcome=witness["status"],
                topic=summary["candidate_sha256"],
                version=summary["version"],
                squared_error=(probability - int(witness["ok"])) ** 2,
            )
        )
    if not witness["ok"]:
        raise wr.WorkshopError(f"skill invocation failed: {witness['status']}")
    return dict(
        web_tainted=external or inherited or summary["web_tainted"],
        operation="invoke",
        ok=True,
        version=summary["version"],
        name=spec["name"],
        status=witness["status"],
        result=result,
        **_track(db, attempt),
    )


def dispatch(operation, params, *, external):
    _require(_ROOT.get(None), "skill dispatch requires an execution root")
    _validate(operation, params)
    with _journal() as db:
        if operation == "list":
            return _list(db, **params)
        if operation == "verify":
            return _verify(db, params, external)
        return _invoke(db, params, external)
