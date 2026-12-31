"""Offline Decision 40 defect packets. No discovery of stores or live readers.

The host supplies an isolated snapshot and the location to investigate. A
receipt identifies an observation, not a diagnosis or permission to edit.
Repeated identical snapshots are idempotent within an explicit scratch DB.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import stat
import sys
from collections import defaultdict
from collections.abc import Iterable
from contextlib import closing
from dataclasses import asdict, dataclass
from pathlib import Path

from core.policies.maintenance_proposals import ProposalScopeClass

_KINDS = {"residual_gap", "recall_disagreement", "chronology_failure", "tool_failure"}
_SCOPE = frozenset(item.value for item in ProposalScopeClass)
# Decision 34, operator_user_boundary._COVENANT_PATH_MARKERS and action_engine.COVENANT_PATHS.
# Admit a narrow Python source shape first, then exclude protected organs even
# when moved under a different package or referenced through a shim.
_PRIVATE = re.compile(
    r"covenant|governance|secret|credential|password|auth|consent|approval|token|keyring|"
    r"api_key|private_key|webauthn|soul|identity|birth|ceremony|operator_user_boundary|"
    r"voice_continuity|successor|private_thought|retention|deletion|refusal|protection|"
    r"action_engine|evolution_engine|self_mod|model_routing|prompt|config|policy|policies|"
    r"safety|security|injection|sandbox|airlock|self_dev|conftest|sitecustomize|usercustomize|"
    r"will_i|owner_trust|decision_pipeline|pending_card|grant|capability_activation|"
    r"capability_acquisition|audit|autonomy|activation_registry|cloud_redactor|"
    r"^core/(?:action_classifier|command_decomposer|destructive_snapshot|tool_loop|workshop|"
    r"dream_state|temperament|wants|wonderings|proposal_lookup)\.py$|"
    r"(?:^|[/_])s(?:1[0-3]|[1-9])|(?:^|/)(?:daemon|scripts|logs|memory/db|docs|actions|"
    r"egress|evolution|decision|dispatcher|subscription_proxy)/",
    re.IGNORECASE,
)


def check_target(path: str) -> None:
    """Only canonical relative Python module paths. Never normalize away a traversal."""
    if (
        type(path) is not str
        or len(path) > 240
        or not re.fullmatch(r"(?:[a-zA-Z][a-zA-Z0-9_]*/)*[a-zA-Z][a-zA-Z0-9_]*\.py", path)
        or path.partition("/")[0].removesuffix(".py") in sys.stdlib_module_names
        or path.partition("/")[0].removesuffix(".py").casefold()
        in {
            "memory",
            "logs",
            "config",
            "daemon",
            "scripts",
            "pytest",
            "pluggy",
            "py",
            "iniconfig",
            "packaging",
            "pygments",
        }
        or _PRIVATE.search(path)
    ):
        raise ValueError("forbidden maintenance target")


def _scope(path: str, scope: str) -> None:
    check_target(path)
    if (
        type(scope) is not str
        or scope not in _SCOPE
        or path.startswith("tests/") != (scope == "test_stabilization")
    ):
        raise ValueError("invalid maintenance scope for target")


def _protect_rows(db, table):
    """Prevent overwrites on any connection, including SQLite REPLACE conflicts."""
    keys = {
        "defect_hypotheses": "hypothesis_id=NEW.hypothesis_id OR packet=NEW.packet",
        "worktree_artifacts": "witness_id=NEW.witness_id",
        "maintenance_proposals": "proposal_id=NEW.proposal_id OR rowid=NEW.rowid",
        "sandbox_witnesses": """witness_id=NEW.witness_id OR rowid=NEW.rowid OR
            (bond_id=NEW.bond_id AND proposal_id=NEW.proposal_id AND generation=NEW.generation)""",
    }[table]
    for action in ("UPDATE", "DELETE", "INSERT"):
        when = f"WHEN EXISTS(SELECT 1 FROM {table} WHERE {keys})" if action == "INSERT" else ""
        db.execute(f"""CREATE TRIGGER IF NOT EXISTS immutable_{table}_{action}
            BEFORE {action} ON {table} {when} BEGIN SELECT RAISE(ABORT,'append only'); END""")


def scratch_database(database: Path) -> Path:
    """Only host-owned databases in explicit, private temporary directories."""
    path = Path(database)
    if (
        not path.is_relative_to("/tmp")
        or ".." in path.parts
        or not re.fullmatch(r"[A-Za-z0-9_-]+\.(?:db|sqlite|sqlite3)", path.name)
        or any(part.is_symlink() for part in reversed(path.parents))
    ):
        raise ValueError("isolated scratch database required")
    parent = path.parent.stat()
    if parent.st_uid != os.getuid() or parent.st_mode & 0o077:
        raise ValueError("private scratch directory required")
    for suffix in ("", "-journal", "-wal", "-shm"):
        try:
            info = path.with_name(path.name + suffix).lstat()
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid():
            raise ValueError("aliased scratch store")
    return path


def canonical(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value) -> str:
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def _slug(value: str) -> bool:
    return type(value) is str and re.fullmatch(r"[\w:.-]{1,192}", value, re.ASCII) is not None


@dataclass(frozen=True)
class Anomaly:
    kind: str
    signature: str
    target: str
    source_anchor: str
    scope_class: str


@dataclass(frozen=True)
class DefectHypothesis:
    hypothesis_id: int
    bond_id: str
    kind: str
    signature: str
    target: str
    scope_class: str
    source_anchors: tuple[str, ...]
    occurrences: int
    content_sha256: str


def check_hypothesis(db: sqlite3.Connection, packet: DefectHypothesis) -> None:
    """Rebind the entire input to its harvested row before admitting a patch."""
    if type(packet) is not DefectHypothesis or type(packet.hypothesis_id) is not int:
        raise ValueError("invalid hypothesis")
    _scope(packet.target, packet.scope_class)
    anchors = packet.source_anchors
    if (
        packet.hypothesis_id <= 0
        or type(packet.occurrences) is not int
        or packet.occurrences < 2
        or not _slug(packet.bond_id)
        or not _slug(packet.signature)
        or type(anchors) is not tuple
        or not all(map(_slug, anchors))
        or anchors != tuple(sorted(set(anchors)))
    ):
        raise ValueError("invalid hypothesis evidence")
    if packet.kind == "self_evidence":
        if len(anchors) != 1 or not re.fullmatch("self_evidence:[0-9a-f]{64}", anchors[0]):
            raise ValueError("invalid snapshot anchor")
    elif packet.kind not in _KINDS or packet.occurrences != len(anchors):
        raise ValueError("invalid receipt cluster")
    body = asdict(packet)
    supplied = body.pop("content_sha256")
    if supplied != digest(body):
        raise ValueError("invalid hypothesis digest or scope")
    body.pop("hypothesis_id")
    if not db.execute(
        "SELECT 1 FROM defect_hypotheses WHERE hypothesis_id=? AND packet=?",
        (packet.hypothesis_id, canonical(body)),
    ).fetchone():
        raise ValueError("unknown hypothesis")


class DefectHarvester:
    def __init__(self, database: Path, bond_id: str):
        if not _slug(bond_id):
            raise ValueError("bond identifier required")
        self.database = scratch_database(database)
        self.bond_id = bond_id
        with closing(sqlite3.connect(self.database)) as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS defect_hypotheses(
                    hypothesis_id INTEGER PRIMARY KEY AUTOINCREMENT, packet TEXT UNIQUE NOT NULL
                )
            """)
            _protect_rows(db, "defect_hypotheses")

    def harvest(self, anomalies: Iterable[Anomaly]) -> tuple[DefectHypothesis, ...]:
        groups = defaultdict(set)
        seen = {}
        for event in anomalies:
            if (
                type(event) is not Anomaly
                or type(event.kind) is not str
                or event.kind not in _KINDS
                or not _slug(event.signature)
                or not _slug(event.source_anchor)
                or seen.setdefault(event.source_anchor, event) != event
            ):
                raise ValueError("invalid or contradictory source evidence")
            _scope(event.target, event.scope_class)
            key = (event.kind, event.signature, event.target, event.scope_class)
            groups[key].add(event.source_anchor)
        return self._emit(
            (*key, tuple(sorted(refs)), len(refs))
            for key, refs in sorted(groups.items())
            if len(refs) >= 2
        )

    def from_self_evidence(
        self, snapshot: dict, *, target: str, scope_class: str
    ) -> tuple[DefectHypothesis, ...]:
        """Use SelfEvidence's overlap-unified counts, never sum raw source counters.

        Aggregates license only a snapshot anchor, never invented event IDs.
        """
        _scope(target, scope_class)
        merged = snapshot.get("merged_events")
        if (
            snapshot.get("kind") != "self_evidence_integrity_ledger"
            or not isinstance(merged, dict)
            or merged.get("status") != "ok"
        ):
            raise ValueError("unavailable evidence or invalid scope")
        counts = merged.get("by_class")
        total = merged.get("distinct_integrity_events")
        if (
            not isinstance(counts, dict)
            or type(total) is not int
            or any(not _slug(k) or type(n) is not int or n < 0 for k, n in counts.items())
            or sum(counts.values()) != total
        ):
            raise ValueError("inconsistent merged counts")
        anchor = "self_evidence:" + digest([snapshot.get("window"), merged])
        return self._emit(
            ("self_evidence", key, target, scope_class, (anchor,), count)
            for key, count in sorted(counts.items())
            if count >= 2
        )

    def _emit(self, clusters) -> tuple[DefectHypothesis, ...]:
        result = []
        with closing(sqlite3.connect(scratch_database(self.database))) as db, db:
            db.execute("BEGIN IMMEDIATE")
            for kind, signature, target, scope, anchors, count in clusters:
                body = dict(
                    bond_id=self.bond_id,
                    kind=kind,
                    signature=signature,
                    target=target,
                    scope_class=scope,
                    source_anchors=anchors,
                    occurrences=count,
                )
                payload = (canonical(body),)
                row = db.execute(
                    "SELECT hypothesis_id FROM defect_hypotheses WHERE packet=?", payload
                ).fetchone()
                body["hypothesis_id"] = (
                    row[0]
                    if row
                    else db.execute(
                        "INSERT INTO defect_hypotheses(packet) VALUES (?)", payload
                    ).lastrowid
                )
                result.append(DefectHypothesis(**body, content_sha256=digest(body)))
        return tuple(result)
