"""Optional Workshop composers. Decisions 12, 14, 19–21, 27, 40–41.

The host owns the version, forecasts and verification evidence. A fitted
checkpoint grants no new authority and never changes the skill journal.
"""

from contextlib import ExitStack, closing, contextmanager
from contextvars import ContextVar
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import tempfile
import time

import torch

from core.actions.execution_identity import provenance_class
from core.infra.bounded_text import PLANNER_EVIDENCE_BUDGET, bounded, is_truncated_view
from core.plastic.belief_ledger import Calibration, digest
from core.self_dev import apprentice_search, myelinated_skills as skills
from core.self_dev import workshop_runtime as wr
from core.self_dev.apprentice_net import (
    CPU,
    ApprenticeNet,
    bounded_cpu,
    encode_json_state as encode_json_state,
)
from core.self_dev.myelinated_skills import _name, _require, _version
from core.self_dev.skill_guest import _check_batch_depth, canonical

_ROOT = ContextVar("apprentice_execution_root")
_FIELDS = {
    "list": (set(), {"name", "offset", "query"}),
    "train": (
        {"name", "purpose", "skills"},
        {
            "generator_source",
            "sample_inputs",
            "max_depth",
            "train_episodes",
            "heldout_tasks",
            "epochs",
            "seed",
        },
    ),
    "solve": ({"name", "examples"}, {"version", "budget", "max_depth"}),
}


@contextmanager
def execution(root):
    token = _ROOT.set(root)
    try:
        yield
    finally:
        _ROOT.reset(token)


def _validate(operation, p):
    _require(type(operation) is str and operation in _FIELDS, "invalid apprentice operation")
    required, optional = _FIELDS[operation]
    _require(
        type(p) is dict and required <= p.keys() <= required | optional, "invalid apprentice fields"
    )
    try:
        wire = canonical(p)
        _check_batch_depth(p)
        # json.dumps silently coerces tuple values and non-text object keys.
        _require(json.loads(wire) == p, "expected finite JSON")
    except (RecursionError, ValueError, TypeError):
        raise wr.WorkshopError("expected bounded finite JSON") from None
    _require(len(wire) <= 131072, "apprentice JSON too large")
    if "name" in p:
        _name(p["name"])
    if "version" in p:
        _version(p["version"])
    for key, limit in (("purpose", 160), ("query", 512), ("generator_source", 32768)):
        if key in p:
            s = p[key]
            _require(
                type(s) is str
                and s.strip()
                and len(s) <= limit
                and not re.search(r"[\x00\ud800-\udfff]", s),
                f"invalid {key}",
            )

    def integer(key, low, high, default):
        value = p.setdefault(key, default)
        _require(type(value) is int and low <= value <= high, f"invalid {key}")

    if operation == "list":
        integer("offset", 0, 2**63 - 1, 0)
    elif operation == "solve":
        integer("budget", 4, 64, 32)
        if "max_depth" in p:
            integer("max_depth", 1, 4, 1)
        examples = p["examples"]
        _require(
            type(examples) is list
            and 1 <= len(examples) <= 8
            and all(type(pair) is dict and pair.keys() == {"input", "output"} for pair in examples),
            "expected 1..8 input/output examples",
        )
    else:
        pins = p["skills"]
        _require(type(pins) is dict and 2 <= len(pins) <= 16, "expected 2..16 skills")
        for name, version in pins.items():
            _name(name)
            _version(version)
        _require(
            ("sample_inputs" in p) != ("generator_source" in p),
            "expected exactly one of sample_inputs or generator_source",
        )
        if "sample_inputs" in p:
            samples = p["sample_inputs"]
            _require(
                type(samples) is list and 8 <= len(samples) <= 64, "expected 8..64 sample inputs"
            )
        integer("max_depth", 2, 4, 3)
        integer("train_episodes", 24, 256, 96)
        integer("heldout_tasks", 6, 32, 12)
        integer("epochs", 8, 32, 18)
        integer("seed", -(2**63), 2**63 - 1, 0)


def _private_dir(path):
    path.mkdir(mode=0o700, exist_ok=True)
    info = path.lstat()
    _require(
        stat.S_ISDIR(info.st_mode)
        and info.st_uid == os.geteuid()
        and stat.S_IMODE(info.st_mode) == 0o700,
        "unsafe apprentice directory",
    )
    return path


def _check_file(path):
    info = path.lstat()
    _require(
        stat.S_ISREG(info.st_mode)
        and info.st_uid == os.geteuid()
        and info.st_nlink == 1
        and stat.S_IMODE(info.st_mode) == 0o600,
        "unsafe apprentice file",
    )


@contextmanager
def _journal():
    root = wr._ensure_root(wr.DEFAULT_WORKSHOP_DIR)
    directory = _private_dir(root.parent / f".{root.name}_apprentices")
    path = directory / (provenance_class() + ".sqlite3")
    if not os.path.lexists(path):
        path.touch(mode=0o600, exist_ok=False)
    _check_file(path)
    for suffix in ("-journal", "-wal", "-shm"):
        _require(not Path(str(path) + suffix).is_symlink(), "unsafe apprentice journal")
    with closing(sqlite3.connect(path)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("""CREATE TABLE IF NOT EXISTS attempts(
            id INTEGER PRIMARY KEY, root TEXT UNIQUE, at REAL, name TEXT, version INTEGER,
            candidate TEXT, summary TEXT, witnesses TEXT, receipt TEXT, UNIQUE(name,version)) STRICT""")
        db.execute("""CREATE TABLE IF NOT EXISTS forecasts(
            root TEXT PRIMARY KEY, at REAL, attempt INTEGER, probability REAL) STRICT""")
        db.execute("""CREATE TABLE IF NOT EXISTS runs(
            id INTEGER PRIMARY KEY, root TEXT UNIQUE, at REAL, attempt INTEGER,
            ok INTEGER, witness TEXT) STRICT""")
        db.execute("CREATE INDEX IF NOT EXISTS runs_by_attempt ON runs(attempt,ok)")
        yield db, directory


def _checkpoints(directory):
    return _private_dir(_private_dir(directory / "checkpoints") / provenance_class())


def _load_net(directory, report, state_digest):
    sha = report["checkpoint_sha256"]
    _require(re.fullmatch("[a-f0-9]{64}", sha), "invalid checkpoint digest")
    path = _checkpoints(directory) / (sha + ".pt")
    _check_file(path)
    # Hash and deserialize the very same bytes, with no second path lookup.
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as f:
        data = f.read(2**20 + 1)
    _require(
        len(data) <= 2**20 and hashlib.sha256(data).hexdigest() == sha,
        "checkpoint SHA-256 mismatch",
    )
    model = ApprenticeNet(len(report["skills"]), report["max_depth"])
    weights = torch.load(io.BytesIO(data), map_location=CPU, weights_only=True)
    model.load_state_dict(weights, strict=True)
    _require(model.state_digest() == state_digest, "checkpoint state digest mismatch")
    return model.eval()


def _save(directory, model, report):
    folder = _checkpoints(directory)
    expected = model.state_digest()
    buf = io.BytesIO()
    torch.save(model.state_dict(), buf)
    data = buf.getvalue()
    sha = hashlib.sha256(data).hexdigest()
    path = folder / (sha + ".pt")
    if not os.path.lexists(path):
        with ExitStack() as cleanup:
            with tempfile.NamedTemporaryFile(dir=folder, delete=False) as f:
                cleanup.callback(Path(f.name).unlink, missing_ok=True)
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            os.replace(f.name, path)
            fd = os.open(folder, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
    report["checkpoint_sha256"] = sha
    _load_net(directory, report, expected)
    return expected


def _track(db, attempt):
    trials, correct, taint = db.execute(
        """SELECT count(ok),coalesce(sum(ok),0),max(json_extract(witness,'$.web_tainted'))
           FROM runs WHERE attempt=? AND ok IS NOT NULL""",
        (attempt,),
    ).fetchone()
    return dict(
        web_tainted=bool(taint),
        solo_solved=correct,
        solo_attempted=trials,
        reliability=Calibration(trials=trials, correct=correct).accuracy,
    )


def _append(db, p, summary, witness):
    contents = tuple(map(canonical, (p, summary, witness)))
    row = db.execute(
        """INSERT INTO attempts(root,at,name,version,candidate,summary,witnesses,receipt)
                  VALUES(?,?,?,?,?,?,?,?) RETURNING id,at""",
        (
            _ROOT.get(),
            time.time(),
            p["name"],
            summary.get("version"),
            *contents,
            digest(canonical(contents)),
        ),
    ).fetchone()
    db.commit()
    return row


def _checked(row):
    _require(row is not None, "no matching verified apprentice")
    report = json.loads(row["summary"])
    _require(
        report["name"] == row["name"]
        and report["version"] == row["version"]
        and row["receipt"]
        == digest(canonical([row[k] for k in ("candidate", "summary", "witnesses")])),
        "inconsistent apprentice evidence",
    )
    return report


def render(report):
    """Keep Unicode metadata readable and the host taint marker first."""
    ordered = {"web_tainted": report["web_tainted"], **report}
    wire = json.dumps(ordered, ensure_ascii=False, separators=(",", ": "))
    if len(wire) <= PLANNER_EVIDENCE_BUDGET:
        return wire

    def compact():
        # Preserve the literal leading marker read by result_is_web_tainted.
        return json.dumps(ordered, ensure_ascii=False, separators=(",", ":")).replace(":", ": ", 1)

    wire = compact()
    if len(wire) <= PLANNER_EVIDENCE_BUDGET:
        return wire
    # Page multiple entries normally. For a single wide set of pins, shorten
    # only the rendered purpose so the planner still receives the entire JSON.
    if report.get("operation") == "train":
        item = ordered
    elif len(report.get("apprentices", ())) == 1:
        item = report["apprentices"][0].copy()
        ordered["apprentices"] = [item]
    else:
        return wire
    purpose = item["purpose"]
    limit = len(purpose)
    while len(wire) > PLANNER_EVIDENCE_BUDGET:
        limit -= len(wire) - PLANNER_EVIDENCE_BUDGET
        if limit <= 0 or not is_truncated_view(preview := bounded(purpose, limit)):
            item["purpose"] = f"…[+{len(purpose)} more]"
            return compact()
        item["purpose"] = preview
        wire = compact()
    return wire


def _list(db, external, offset, name=None, query=""):
    tokens = query.casefold().split()

    def matches(raw):
        s = json.loads(raw)
        text = " ".join([s["name"], s["purpose"], *s["skills"]]).casefold()
        return all(t in text for t in tokens)

    db.create_function("matches", 1, matches)
    rows = db.execute(
        """SELECT * FROM attempts WHERE version IS NOT NULL AND
        (? IS NULL OR name=?) AND matches(summary) ORDER BY id LIMIT 13 OFFSET ?""",
        (name, name, offset),
    ).fetchall()
    page = dict(web_tainted=external, operation="list", ok=True, apprentices=[], next_offset=None)
    for i, row in enumerate(rows[:12]):
        report = _checked(row)
        item = dict(
            report, id=row["id"], at=row["at"], **skills._attempt_fields(row), **_track(db, row["id"])
        )
        item["web_tainted"] |= report["web_tainted"]
        for key in ("train_ms", "train_trajectories"):
            item.pop(key)
        candidate = dict(
            page,
            web_tainted=page["web_tainted"] or item["web_tainted"],
            apprentices=[*page["apprentices"], item],
            next_offset=offset + i + 1 if i + 1 < len(rows) else None,
        )
        if len(render(candidate)) > PLANNER_EVIDENCE_BUDGET:
            _require(i > 0, "apprentice record exceeds planner budget")
            break
        page = candidate
    return page


def _resolve(pins, witness):
    versions = dict(pins)
    sources = {}
    with skills._journal() as db:
        for name, version in pins.items():
            _, spec, summary = skills._load(db, name, version)
            witness["web_tainted"] |= summary["web_tainted"]
            sources[name], inherited = skills._closure(db, spec, shared_versions=versions)
            witness["web_tainted"] |= inherited
    witness["closure_sha256"] = digest(canonical([versions, sources]))
    return apprentice_search.Evaluator(pins, sources, witness["stages"])


def _train(db, directory, p, witness):
    start = time.monotonic()
    try:
        evaluator = _resolve(p["skills"], witness)
        with bounded_cpu():
            net, metrics = apprentice_search.train(evaluator, p, witness)
            report = {k: p[k] for k in ("name", "purpose", "skills", "max_depth")}
            report.update(metrics, param_count=sum(v.numel() for v in net.parameters()))
            witness["state_digest"] = _save(directory, net, report)
        db.execute("BEGIN IMMEDIATE")
        previous = db.execute(
            "SELECT * FROM attempts WHERE name=? AND version IS NOT NULL ORDER BY version DESC LIMIT 1",
            (p["name"],),
        ).fetchone()
        if previous:
            witness["web_tainted"] |= _checked(previous)["web_tainted"]
        report.update(
            version=previous["version"] + 1 if previous else 1,
            train_ms=round((time.monotonic() - start) * 1000),
            web_tainted=witness["web_tainted"],
        )
        row = _append(db, p, report, witness)
    except Exception as exc:
        db.rollback()
        _append(
            db,
            p,
            dict(version=None, error=type(exc).__name__, web_tainted=witness["web_tainted"]),
            witness,
        )
        raise
    return dict(operation="train", ok=True, id=row["id"], **report, **skills._attempt_fields(row))


def _solve(db, directory, p, witness):
    version = p.get("version")
    row = db.execute(
        """SELECT * FROM attempts WHERE name=? AND version IS NOT NULL
                   AND (? IS NULL OR version=?) ORDER BY version DESC LIMIT 1""",
        (p["name"], version, version),
    ).fetchone()
    report = _checked(row)
    witness["web_tainted"] |= report["web_tainted"]
    depth = p.get("max_depth", report["max_depth"])
    _require(depth <= report["max_depth"], "invalid solve depth")
    pins = report["skills"]
    evaluator = _resolve(pins, witness)
    evidence = json.loads(row["witnesses"])
    _require(witness["closure_sha256"] == evidence["closure_sha256"], "skill closure mismatch")
    attempt, root = row["id"], _ROOT.get()
    task = ([pair["input"] for pair in p["examples"]], [pair["output"] for pair in p["examples"]])
    with bounded_cpu():
        model = _load_net(directory, report, evidence["state_digest"])
        track = _track(db, attempt)
        witness["web_tainted"] |= track["web_tainted"]
        probability = track["reliability"]
        db.execute(
            "INSERT INTO forecasts VALUES(?,?,?,?)", (root, time.time(), attempt, probability)
        )
        db.commit()
        witness.update(request_sha256=digest(canonical(p)), budget=p["budget"], max_depth=depth)
        matched = None
        try:
            (result,) = evaluator.search(model, [task], depth, p["budget"])
            program, used = result
            pipeline = (
                [dict(name=evaluator.names[a], version=pins[evaluator.names[a]]) for a in program]
                if program
                else None
            )
            witness.update(pipeline=pipeline, evaluations_used=used)
            matched = program is not None
        finally:
            # An interrupted or unsealed search has no scored outcome.
            run = db.execute(
                "INSERT INTO runs(root,at,attempt,ok,witness) VALUES(?,?,?,?,?) RETURNING id,at",
                (root, time.time(), attempt, matched, canonical(witness)),
            ).fetchone()
            db.commit()
    if provenance_class() in ("test", "ordinary_life"):
        from core.learning import consequence_memory

        consequence_memory._mirror_skill(
            dict(
                execution_root_id=root,
                probability=probability,
                outcome="matched" if matched else "miss",
                topic=row["receipt"],
                version=row["version"],
                squared_error=(probability - int(matched)) ** 2,
            ),
            apprentice=True,
        )
    return dict(
        operation="solve",
        ok=True,
        id=run["id"],
        attempt_id=attempt,
        recorded_at=skills._recorded_at(run),
        name=row["name"],
        version=row["version"],
        matched=matched,
        pipeline=pipeline,
        evaluations_used=used,
        **_track(db, attempt),
    )


def dispatch(operation, params, *, external):
    _require(_ROOT.get(None), "apprentice dispatch requires an execution root")
    witness = dict(web_tainted=bool(external), stages=[])
    try:
        p = params.copy()
        _validate(operation, p)
        with _journal() as (db, directory):
            if operation == "list":
                return _list(db, external, **p)
            if operation == "train":
                return _train(db, directory, p, witness)
            return _solve(db, directory, p, witness)
    except wr.WorkshopError as exc:
        exc.web_tainted = witness["web_tainted"]
        raise
    except Exception as exc:
        error = wr.WorkshopError(f"apprentice operation failed ({type(exc).__name__})")
        error.web_tainted = witness["web_tainted"]
        raise error from exc
