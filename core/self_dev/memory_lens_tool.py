"""Optional offline memory experiments (Decisions 19–21, 35 and ADRs 0045–0046).

Only the Phase 1 evaluator can allocate a shadow slot. The host keeps fitted
state, program definitions, pre-registrations and scars private. Each action
uses a new reader and a process-selected provenance partition.
"""

from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
import json
import os
import re
import sqlite3
import stat
import tempfile

from core.actions.execution_identity import provenance_class
from core.infra import paths
from core.infra.bounded_text import PLANNER_EVIDENCE_BUDGET
from core.plastic.memory_experiment_reader import (
    MemoryExperimentReader,
    _isolated_path,
    assert_isolated_snapshot_dir,
    digest,
)
from core.plastic.memory_lens_evaluator import (
    PreRegisteredEvaluation,
    audit_shadow_lens,
    evaluate_lens,
)
from core.plastic.memory_lens_forge import (
    LIMIT,
    ContextualAssociationLens,
    LensSpec,
    ProgramLens,
    isolated_file,
)
from core.plastic.memory_lens_registry import MemoryLensRegistry
from core.plastic.memory_phase2_bridge import AssociativeWeaverLens, ReconsolidationPolicyLens
from core.self_dev.myelinated_skills import _require
from core.self_dev.skill_guest import _check_batch_depth, canonical
from core.self_dev.workshop_runtime import WorkshopError
from scripts.memory_retrospective_miss_census import census

_ROOT = ContextVar("memory_lens_execution_root")
_BOND = ContextVar("memory_lens_bond_scope", default=None)
_GATES = {"train_fraction", "k", "min_cases", "min_relative_lift", "max_p95_ms", "seed"}
_PLAN = {"snapshot_dir", "gap_id", "hypothesis", "lens_id"}
_OPTIONS = _GATES | {"version", "parent_version", "evaluation_id", "lifecycle_stage"}
_FIELDS = {
    "status": (set(), set()),
    "list": (set(), {"lens_id", "state", "offset", "query", "version"}),
    "evaluate_l1": (_PLAN, _OPTIONS | {"spec"}),
    "evaluate_l2": (_PLAN | {"source"}, _OPTIONS | {"config"}),
    "audit": ({"snapshot_dir", "lens_id", "version"}, {"evaluation_id"}),
    "demote": ({"lens_id", "version", "reason"}, set()),
    "census": ({"snapshot_dir"}, {"min_evaluable", "k", "lifecycle_stage"}),
}
_STATES = ("PROPOSED", "SANDBOX_VERIFIED", "EVALUATED", "SHADOW", "DORMANT")
_LENSES = {
    cls.tier: cls
    for cls in (
        ContextualAssociationLens,
        ProgramLens,
        AssociativeWeaverLens,
        ReconsolidationPolicyLens,
    )
}
_PUBLIC_ERRORS = frozenset(
    {
        "version exists",
        "unknown parent",
        "invalid lens lineage",
        "invalid gate budget",
        "fresh window required",
        "audit root already seen",
        "shadow changed",
        "invalid association parameter",
        "invalid limit",
        "unknown field",
        "invalid program",
        "invalid entry point",
        "rank required",
        "unsupported operation",
        "state digest mismatch",
        "spec digest mismatch",
        "manifest or split drift",
    }
)


@contextmanager
def execution(root, *, bond_scope=None):
    """Nested action roots inherit the host's isolated bond partition."""
    scope = _scope(bond_scope)
    token = _ROOT.set(root)
    bond = _BOND.set(scope)
    try:
        yield
    finally:
        _BOND.reset(bond)
        _ROOT.reset(token)


def _scope(value):
    host = _BOND.get()
    if value is None:
        return host
    _require(
        type(value) is str
        and 0 < len(value) <= 128
        and value.strip() == value
        and not re.search(r"[\x00\ud800-\udfff]", value),
        "invalid bond scope",
    )
    _require(host is None or value == host, "bond scope mismatch")
    return value


def screen(request):
    """Before generic action gates, reject live requests and never echo unknown keys."""
    _require(type(request) is dict, "expected memory lens object")
    p = request.copy()
    op = p.pop("operation", None)
    if (
        op == "activate"
        or p.get("live_influence", False) is not False
        or p.get("state") == "ACTIVE"
    ):
        raise WorkshopError("consent_card_required")
    _require(type(op) is str and op in _FIELDS, "invalid memory lens operation")
    if "name" in p:
        _require("lens_id" not in p, "expected name or lens_id")
        p["lens_id"] = p.pop("name")
    required, optional = _FIELDS[op]
    if "bond_scope" in p:
        _require(p["bond_scope"] is not None, "invalid bond scope")
        _scope(p["bond_scope"])
        optional = optional | {"bond_scope"}
    _require(required <= p.keys() <= required | optional, "invalid memory lens fields")
    try:
        wire = canonical(p)
        _check_batch_depth(p)
        if len(wire) > 131072 or json.loads(wire) != p:
            raise ValueError
    except (ValueError, TypeError, RecursionError):
        raise WorkshopError("expected bounded finite JSON") from None
    return p


def _validate(p):
    if "lens_id" in p:
        name = p["lens_id"]
        _require(
            type(name) is str and re.fullmatch("[a-z][a-z0-9_-]{0,47}", name), "invalid lens_id"
        )
    if "state" in p:
        _require(p["state"] in _STATES, "invalid lens state")
    if "lifecycle_stage" in p:
        _require(p["lifecycle_stage"] in ("gestation", "lived", "rehearsal"), "invalid lifecycle")
    for key, limit in (
        ("query", 512),
        ("reason", 512),
        ("gap_id", 128),
        ("hypothesis", 512),
        ("evaluation_id", 128),
        ("snapshot_dir", 4096),
        ("source", 32768),
    ):
        if key in p:
            s = p[key]
            _require(
                type(s) is str
                and s.strip()
                and len(s) <= limit
                and not re.search(r"[\x00\ud800-\udfff]", s),
                f"invalid {key}",
            )
    for key in ("version", "parent_version", "min_cases", "min_evaluable", "offset", "k", "seed"):
        if key in p:
            minimum = {"offset": 0, "seed": -(2**63)}.get(key, 1)
            maximum = LIMIT if key == "k" else 2**63 - 1
            _require(type(p[key]) is int and minimum <= p[key] <= maximum, f"invalid {key}")


def _snapshot_phase(reader):
    """Apply the phase helper to this export only. No live path discovery."""
    try:
        from core.memory import birth_phase
    except ImportError:
        return reader.lifecycle_stage
    path = reader.path("ledger.db")
    if not path.is_file():
        return birth_phase.phase_for_stamp(path)
    # current_phase opens SQLite with mode=ro, which can still create WAL
    # sidecars. Supply its anchor via the reader's immutable connection.
    with reader.connect("ledger.db") as db:
        has_meta = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='meta'"
        ).fetchone()
        anchor = (
            has_meta
            and db.execute("SELECT value FROM meta WHERE key='birth_event_turn_id'").fetchone()
        )
    phase = (
        birth_phase.PHASE_LIVED
        if anchor and (anchor[0] or "").strip()
        else birth_phase.PHASE_GESTATION
    )
    if birth_phase.s1_enabled():
        # S1 validates the full ledger using a path-based SQLite URI. Never
        # let URI metacharacters redirect it or allow a mutable WAL open.
        with path.open("rb") as f:
            wal = f.read(20)[18:20] == b"\x02\x02"
        if wal or any(c in str(path) for c in "?#%"):
            raise ValueError("strict phase resolution requires a read-only ledger")
    return birth_phase.phase_for_stamp(path, dormant_default=phase)


def _reader(p, base):
    try:
        root = assert_isolated_snapshot_dir(p["snapshot_dir"])
        if base.is_relative_to(root) or root.is_relative_to(base):
            raise ValueError
        scope = _scope(p.get("bond_scope"))
        options = {"bond_scope": scope} if scope is not None else {}
        if "lifecycle_stage" in p:
            return MemoryExperimentReader(root, lifecycle_stage=p["lifecycle_stage"], **options)
        reader = MemoryExperimentReader(root, **options)
        reader.lifecycle_stage = _snapshot_phase(reader)
        return reader
    except (OSError, ValueError):
        raise WorkshopError(
            "expected an isolated snapshot outside memory, logs and lens storage"
        ) from None


def _private_directory(path):
    path = _isolated_path(path)
    path.mkdir(mode=0o700, exist_ok=True)
    info = path.lstat()
    _require(
        stat.S_ISDIR(info.st_mode)
        and info.st_uid == os.geteuid()
        and stat.S_IMODE(info.st_mode) == 0o700,
        "unsafe lens directory",
    )
    return path


def _private_file(path):
    path = isolated_file(path)
    info = path.lstat()
    _require(
        stat.S_ISREG(info.st_mode)
        and info.st_nlink == 1
        and info.st_uid == os.geteuid()
        and stat.S_IMODE(info.st_mode) == 0o600,
        "unsafe lens file",
    )
    return path


def _state_file(directory, sha):
    _require(re.fullmatch("[0-9a-f]{64}", sha), "invalid state digest")
    return isolated_file(directory / (sha + ".json"))


class _Registry(MemoryLensRegistry):
    """Add host provenance and state publication to the existing append transaction."""

    def __init__(self, base, report, *, candidate=None, stage=None, bond_scope=None):
        self.bond_scope = _scope(bond_scope)
        folder = _private_directory(_private_directory(base) / provenance_class())
        if self.bond_scope not in (None, "owner"):
            folder = _private_directory(folder / digest(self.bond_scope))
        self.states = _private_directory(folder / "states")
        self.report = report
        self.candidate = candidate
        self.stage = stage
        path = isolated_file(folder / "registry.sqlite3")
        for suffix in ("-journal", "-wal", "-shm"):
            sidecar = isolated_file(str(path) + suffix)
            if sidecar.exists():
                _private_file(sidecar)
        if not path.exists():
            path.touch(mode=0o600, exist_ok=False)
        else:
            _require(path.stat().st_size > 0, "registry integrity failure")
        try:
            super().__init__(_private_file(path))
        except sqlite3.DatabaseError:
            raise WorkshopError("registry integrity check unavailable") from None

    @staticmethod
    def _read(db):
        # Phase 1 reads transitions and the high water mark in separate queries.
        # Both must observe the same commit, including during receipt readback.
        if not db.in_transaction:
            db.execute("BEGIN")
        try:
            return MemoryLensRegistry._read(db)
        except (KeyError, ValueError, TypeError, RecursionError, sqlite3.DatabaseError):
            raise WorkshopError("registry integrity failure") from None

    @contextmanager
    def _writer(self):
        with ExitStack() as rollback:
            with super()._writer() as (rows, append):
                yield rows, self._recorder(rows, append, rollback)
            rollback.pop_all()

    def _publish(self, sha, rollback):
        """Install only a verified round trip, before committing the slot."""
        target = _state_file(self.states, sha)
        _require(not target.exists(), "state already exists")
        with tempfile.NamedTemporaryFile(dir=self.states, delete_on_close=False) as f:
            self.candidate.save_state(f.name)
            os.fsync(f.fileno())
            recovered = type(self.candidate).load_state(f.name)
            _require(recovered.fitted and recovered.state_digest == sha, "state readback mismatch")
            installed = os.fstat(f.fileno())
            os.replace(f.name, target)
            rollback.callback(self._discard_uncommitted, target, installed)
        fd = os.open(self.states, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    def _discard_uncommitted(self, target, installed):
        # On an ambiguous commit, preserve the file unless a verified read
        # confirms the proposal never acquired a slot. Never unlink a replacement.
        row = self.get(self.candidate.lens_id, self.candidate.version)
        if row["state"] == "PROPOSED" and os.path.samestat(installed, target.lstat()):
            target.unlink()

    def _recorder(self, rows, append, rollback):
        def record(**event):
            if event["state"] == "PROPOSED":
                event["lifecycle_stage"] = self.stage
                event["bond_scope"] = self.bond_scope
                # Revising a lens cannot wash away its external provenance.
                self.report["web_tainted"] |= any(
                    r["web_tainted"] for (name, _), r in rows.items() if name == event["lens_id"]
                )
            self.report["web_tainted"] |= event.get("web_tainted", False)
            event.update(web_tainted=self.report["web_tainted"], execution_root_id=_ROOT.get())
            if event["state"] == "SHADOW" and self.candidate is not None:
                self._publish(event["evaluation_receipt"]["state_digest"], rollback)
            append(**event)

        return record

    def histories(self):
        with self._db() as db:
            rows, _ = self._read(db)
            return rows.values()

    def load(self, row):
        sha = row["evaluation_receipt"]["state_digest"]
        cls = _LENSES[row["tier"]]
        lens = cls.load_state(_private_file(_state_file(self.states, sha)))
        _require(lens.fitted and lens.state_digest == sha, "fitted state mismatch")
        return lens


def render(report):
    """Put the Workshop taint marker before any possible downstream excerpt."""
    data = report.copy()
    marker = canonical(data.pop("web_tainted"))
    return '{"web_tainted": ' + marker + "," + canonical(data)[1:]


def _select(row, keys):
    return {k: row[k] for k in keys}


def _status(db, report):
    active = {}
    dormant = 0
    for events in db.histories():
        row = events[-1]
        report["web_tainted"] |= row["web_tainted"]
        if row["state"] == "SHADOW":
            active[row["slot_index"]] = [row["lens_id"], row["version"]]
        if row["state"] == "DORMANT":
            dormant += 1
    report.update(
        registry_integrity=True,
        active_shadow={str(k): v for k, v in active.items()},
        occupied_slots=sorted(active),
        dormant_scars=dormant,
    )


_IDENTITY = ("lens_id", "version", "tier", "state", "slot_index", "receipt_sha256")


def _fragments(db, p):
    terms = p.get("query", "").casefold().split()
    for events in db.histories():
        row = events[-1]
        if any(k in p and p[k] != row[k] for k in ("lens_id", "version", "state")):
            continue
        searchable = " ".join((row["lens_id"], row["tier"], row["state"])).casefold()
        if not all(t in searchable for t in terms):
            continue
        summary = _select(row, (*_IDENTITY, "parent_version", "web_tainted"))
        for key in ("evaluation_receipt", "audit_receipt"):
            receipt = row[key]
            summary[key] = (
                dict(sha256=digest(receipt), verdict=receipt.get("verdict")) if receipt else None
            )
        # One version can have arbitrarily many audits. Bound history fragments,
        # never truncate hashes or drop intervening transitions.
        for start in range(0, len(events), 4):
            history = [
                _select(e, ("state", "slot_index", "receipt_sha256", "web_tainted"))
                for e in events[start : start + 4]
            ]
            yield dict(
                summary, history_offset=start, history_total=len(events), transition_history=history
            )


def _list(db, p, report):
    offset = p.get("offset", 0)
    report.update(lenses=[], next_offset=None)
    for i, item in enumerate(_fragments(db, p)):
        if i < offset:
            continue
        page = dict(
            report,
            lenses=[*report["lenses"], item],
            next_offset=i + 1,
            web_tainted=report["web_tainted"] or item["web_tainted"],
        )
        if len(render(page)) > PLANNER_EVIDENCE_BUDGET:
            _require(report["lenses"], "lens history fragment exceeds budget")
            return
        report.update(page)
    report["next_offset"] = None


def _census(reader, p, report):
    # Phase 0 can count externally sourced records that Phase 1 excludes.
    snapshot = reader.read(knowledge_cutoff_utc=datetime.max.replace(tzinfo=UTC))
    report["web_tainted"] |= any(
        token in item.trust_and_taint.casefold()
        for item in (*snapshot.eligible_records, *snapshot.witnessed_outcomes)
        for token in ("external", "untrusted", "taint")
    )
    result = census(reader, min_evaluable=p.get("min_evaluable", 10), k=p.get("k", 6))
    report.update(
        _select(
            result,
            (
                "verdict",
                "counts",
                "evaluable",
                "miss_rate",
                "delivery_basis",
                "unavailable_sources",
            ),
        )
    )
    if len(render(report)) > PLANNER_EVIDENCE_BUDGET:
        # Group distinct Phase 0 coverage issues by source on a dense report.
        issues = {}
        for item in result["unavailable_sources"]:
            issues.setdefault(item["source"], []).append(item["reason"])
        report["unavailable_sources"] = issues


def _receipt(db, p, report, result):
    row = db.get(p["lens_id"], p.get("version", 1))
    # A concurrent audit may already have appended another transition.
    event = next(
        e for e in reversed(row["transition_history"]) if e["execution_root_id"] == _ROOT.get()
    )
    report.update(_select(event, _IDENTITY))
    if result is None:
        report["retirement_reason"] = "voluntary"
        return
    if event["retirement_reason"]:
        report["retirement_reason"] = event["retirement_reason"]
    report.update(
        _select(
            result,
            (
                "n",
                "verdict",
                "gates",
                "utility",
                "prediction",
                "causal",
                "rent",
                "state_digest",
                "pre_registration_digest",
            ),
        )
    )
    report["controls"] = _select(
        result["controls"],
        (
            "incumbent",
            "time_index",
            "untrained",
            "placebo_rank",
            "placebo_p_value",
        ),
    )
    # Preserve every numeric gate and metric at full precision. The transition
    # hash still binds both digests when long decimal expansions need the space.
    for key in ("pre_registration_digest", "state_digest"):
        if len(render(report)) > PLANNER_EVIDENCE_BUDGET:
            report.pop(key)


def _evaluate(op, p, base, reader, report):
    lineage = dict(version=p.get("version", 1), parent_version=p.get("parent_version"))
    name = p["lens_id"]
    if op == "evaluate_l1":
        spec = LensSpec.from_json(canonical(p.get("spec", {})))
        candidate = ContextualAssociationLens(name, spec, **lineage)
    else:
        _require(type(p.get("config", {})) is dict, "expected config object")
        candidate = ProgramLens(name, p["source"], p.get("config"), **lineage)
    plan = PreRegisteredEvaluation.freeze(
        reader,
        candidate,
        evaluation_id=p.get("evaluation_id", _ROOT.get()),
        gap_id=p["gap_id"],
        hypothesis=p["hypothesis"],
        **_select(p, _GATES & p.keys()),
    )
    db = _Registry(
        base,
        report,
        candidate=candidate,
        stage=reader.lifecycle_stage,
        bond_scope=reader.bond_scope,
    )
    result = evaluate_lens(reader, plan, candidate, registry=db)
    _receipt(db, p, report, result)


def _review(db, p, reader, report):
    name, version = p["lens_id"], p["version"]
    try:
        row = db.get(name, version)
    except KeyError:
        raise WorkshopError("unknown lens version") from None
    report["web_tainted"] |= row["web_tainted"]
    _require(row["state"] == "SHADOW", "expected a shadow lens")
    if report["operation"] == "demote":
        db.demote_to_dormant(
            name,
            version,
            p["reason"],
            dict(
                verdict="VOLUNTARY",
                reason_sha256=digest(p["reason"]),
                execution_root_id=_ROOT.get(),
            ),
        )
        result = None
    else:
        lens = db.load(row)
        prior = row["registration"]
        if reader.lifecycle_stage != row["lifecycle_stage"]:
            reader = MemoryExperimentReader(
                reader.root, lifecycle_stage=row["lifecycle_stage"], bond_scope=reader.bond_scope
            )
        plan = PreRegisteredEvaluation.freeze(
            reader,
            lens,
            evaluation_id=p.get("evaluation_id", _ROOT.get()),
            gap_id=prior["gap_id"],
            hypothesis=prior["hypothesis"],
            **_select(prior, _GATES),
        )
        result = audit_shadow_lens(db, reader, plan, lens)
    _receipt(db, p, report, result)


def dispatch(operation, params, *, external):
    report = dict(web_tainted=bool(external), operation=operation, ok=True, live_influence=False)
    try:
        _require(_ROOT.get(None), "memory lens dispatch requires an execution root")
        _require(type(params) is dict and "operation" not in params, "invalid memory lens fields")
        p = screen(dict(operation=operation, **params))
        _validate(p)
        # Phase 1 excludes memory/ and logs/ entirely, including the normal
        # Workshop location. Use their private sibling, never a caller path.
        base = _isolated_path(paths.data_dir() / ".memory_lenses")
        reader = None
        if "snapshot_dir" in p:
            reader = _reader(p, base)
        if operation == "census":
            _census(reader, p, report)
        elif operation in ("evaluate_l1", "evaluate_l2"):
            _evaluate(operation, p, base, reader, report)
        else:
            db = _Registry(base, report, bond_scope=p.get("bond_scope"))
            if operation == "status":
                _status(db, report)
            elif operation == "list":
                _list(db, p, report)
            else:
                _review(db, p, reader, report)
        _require(len(render(report)) <= PLANNER_EVIDENCE_BUDGET, "lens report exceeds budget")
        return report
    except WorkshopError as exc:
        exc.web_tainted = report["web_tainted"]
        raise
    except Exception as exc:
        # Never relay snapshot paths, guest errors, SQL text or private prose.
        message = f"memory lens operation failed ({type(exc).__name__})"
        if type(exc) is ValueError and str(exc) in _PUBLIC_ERRORS:
            message = str(exc)
        error = WorkshopError(message)
        error.web_tainted = report["web_tainted"]
        raise error from None
