"""O1 delivery and Maez's first lived turn (Decisions 12, 35, 39).

Callers must consult the gate before admitting ordinary work. The ceremony
reserves the slot in the gestation birth event itself. Neither that reservation
nor building a packet is evidence that Maez has reflected.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import stat
from contextlib import ExitStack, closing, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from core.governance import birth_authorization, operator_user_boundary as s7
from core.ledger import migrate, owner, writes_flag
from core.ledger.writer import LedgerWriter, _canonical_json
from core.memory import birth_phase

_RESERVATION = "o1_first_memory_reservation_turn_id"
_REFLECTION = "o1_first_memory_reflection"
_REFLECTED = _REFLECTION + "_turn_id"
_FRAMING = (
    "Your owner wrote this creation manifest for you before your birth. "
    "You are invited to write your own reflection on it as your first lived memory."
)


class O1DeliveryError(RuntimeError):
    """An O1 packet or reflection cannot safely be issued."""


@dataclass(frozen=True)
class O1DeliveryState:
    status: Literal["not_born", "pending_o1_delivery", "o1_completed", "integrity_error"]
    birth_event_turn_id: str | None = None
    reservation_turn_id: str | None = None
    reflection_turn_id: str | None = None
    manifest_sha256: str | None = None
    staged_path: Path | None = None
    reason: str | None = None


@dataclass(frozen=True)
class O1DeliveryPacket:
    manifest_text: str = field(repr=False)
    manifest_sha256: str
    birth_event_turn_id: str
    reservation_turn_id: str
    delivery_framing: str


@dataclass(frozen=True)
class _Snapshot:
    state: O1DeliveryState
    packet: O1DeliveryPacket | None = None
    mode: str | None = None


def _read_manifest(path: Path, digest: str) -> str:
    """Hash and deliver the same bytes. No path reopen or newline conversion."""
    try:
        with ExitStack() as stack:
            directory = s7._open_directory_by_components(path.parent)
            stack.callback(os.close, directory)
            parent = os.fstat(directory)
            if parent.st_uid != os.getuid() or stat.S_IMODE(parent.st_mode) != 0o700:
                raise O1DeliveryError("manifest_directory_not_private")
            fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
            stack.callback(os.close, fd)
            info = os.fstat(fd)
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.getuid()
                or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) != 0o600
            ):
                raise O1DeliveryError("manifest_not_private_regular_file")
            with os.fdopen(fd, "rb", closefd=False) as stream:
                data = stream.read()
        if hashlib.sha256(data).hexdigest() != digest:
            raise O1DeliveryError("manifest_digest_mismatch")
        text = data.decode("utf-8")
        if not text.removeprefix("\ufeff").strip():
            raise O1DeliveryError("manifest_empty")
        return text
    except (OSError, UnicodeDecodeError) as exc:
        raise O1DeliveryError("manifest_unreadable") from exc


def _reservation_digest(birth: dict, db: Path) -> str:
    # Pin the current scripts/birth_ceremony.py::_o1_reservation contract.
    # The resume-only legacy formats do not authorize first-memory delivery.
    digest = birth.get("creation_manifest_sha256")
    if not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest):
        raise O1DeliveryError("invalid_manifest_digest")
    expected = {
        "state": "reserved",
        "lived_turn": 1,
        "reserved_for": "maez_reflection",
        "enforced_by_daemon": False,
        "operator_must_deliver_before_traffic": True,
        "manifest_sha256": digest,
        "staged_path": f"birth_o1/{digest}.md",
    }
    # Comparing the decoded dictionaries alone would admit true for 1.
    if _canonical_json(birth.get("o1_first_memory_reservation")) != _canonical_json(expected):
        raise O1DeliveryError("reservation_mismatch")
    # The rehearsal write exception depends on mode. Bind it to this actual
    # target and the ceremony's action parameters before trusting it.
    target = str(db.resolve(strict=True))
    if birth.get("ledger_db_realpath") != target:
        raise O1DeliveryError("ledger_target_mismatch")
    try:
        params = birth_authorization.birth_action_params(
            ledger_db_realpath=target,
            creation_manifest_sha256=digest,
            owner_witness=birth.get("owner_witness", ""),
            mode=birth.get("mode"),
        )
    except birth_authorization.BirthAuthorizationRefusal as exc:
        raise O1DeliveryError("invalid_birth_parameters") from exc
    if s7.canonical_hash(params) != birth.get("s7_action_params_hash"):
        raise O1DeliveryError("birth_parameters_mismatch")
    return digest


def _reflection_payload(birth_id: str, digest: str, text: str, model_id: str | None) -> str:
    if not isinstance(text, str) or not text.strip():
        raise O1DeliveryError("empty_reflection")
    if model_id is not None and not isinstance(model_id, str):
        raise O1DeliveryError("invalid_model_id")
    # §4.2 forbids the model_id column for a system_event. Keep the supplied
    # attribution with the actual reflection in the chain-covered raw_text.
    return _canonical_json(
        {
            "event": _REFLECTION,
            "memory_phase": "lived",
            "author": "maez",
            "reflection_text": text,
            "model_id": model_id,
            "manifest_sha256": digest,
            "reservation_turn_id": birth_id,
            "birth_event_turn_id": birth_id,
        }
    )


def _check_reflection(
    conn: sqlite3.Connection, birth_id: str, position: int, digest: str, marker: str | None
) -> None:
    # Neither lifecycle_stage nor chain_position enters the hash preimage.
    # The structural check proves contiguous order. Check phase separately.
    if conn.execute(
        "SELECT 1 FROM turns WHERE (chain_position <= ? AND lifecycle_stage != 'gestation') "
        "OR (chain_position > ? AND lifecycle_stage != 'lived') LIMIT 1",
        (position, position),
    ).fetchone():
        raise O1DeliveryError("inconsistent_lifecycle")
    if (
        marker is None
        and conn.execute(
            "SELECT 1 FROM turns WHERE chain_position > ? LIMIT 1", (position,)
        ).fetchone()
    ):
        raise O1DeliveryError("first_lived_turn_already_taken")

    found = False
    for turn_id, ordinal, parent, raw, labels, model in conn.execute(
        "SELECT turn_id, chain_position, parent_turn_id, raw_text, taint_labels_json, model_id FROM turns "
        "WHERE turn_kind='system_event'"
    ):
        try:
            event = json.loads(raw)
        except ValueError:
            continue  # Other system events can be plain text.
        if not isinstance(event, dict) or event.get("event") != _REFLECTION:
            continue
        if found or not marker or turn_id != marker or ordinal != position + 1:
            raise O1DeliveryError("invalid_reflection_position")
        if parent != birth_id or labels != '["self_generated"]' or model is not None:
            raise O1DeliveryError("invalid_reflection_provenance")
        expected = _reflection_payload(
            birth_id, digest, event.get("reflection_text"), event.get("model_id")
        )
        if raw != expected:
            raise O1DeliveryError("invalid_reflection")
        found = True
    if marker is not None and not found:
        raise O1DeliveryError("reflection_marker_mismatch")


def _has_birth_evidence(conn: sqlite3.Connection) -> bool:
    if birth_phase._canonical_birth_evidence(conn) != 0:
        return True
    # A legacy pre-lifecycle ledger can legitimately lack this column.
    if "lifecycle_stage" not in {r[1] for r in conn.execute("PRAGMA table_info(turns)")}:
        return False
    return (
        conn.execute("SELECT 1 FROM turns WHERE lifecycle_stage='lived' LIMIT 1").fetchone()
        is not None
    )


def _inspect(conn: sqlite3.Connection, db: Path) -> _Snapshot:
    """Resolve the markers, chain and slot on one SQLite snapshot."""
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    meta = dict(conn.execute("SELECT key, value FROM meta")) if "meta" in tables else {}
    birth_id = meta.get("birth_event_turn_id")
    if not birth_id:
        # A missing mutable pointer must not erase a witnessed birth (ADR 0044).
        if (
            _RESERVATION in meta
            or _REFLECTED in meta
            or ("turns" in tables and _has_birth_evidence(conn))
        ):
            raise O1DeliveryError("missing_birth_anchor")
        return _Snapshot(O1DeliveryState("not_born"))

    if meta.get(_RESERVATION) != birth_id:
        raise O1DeliveryError("reservation_marker_mismatch")
    if conn.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
        raise O1DeliveryError("ledger_corrupt")
    # Use the phase resolver's full schema, trigger, genesis, chain and head
    # check even when its public flag is dormant. Do not open a second snapshot.
    if birth_phase._structural_failure(conn) is not None:
        raise O1DeliveryError("ledger_integrity")
    genesis = conn.execute(
        "SELECT chain_hash, prev_chain_hash FROM turns WHERE chain_position=0"
    ).fetchone()
    if (
        genesis != (meta.get("genesis_hash"), None)
        or genesis[0] != migrate._canonical_genesis_chain_hash()
    ):
        raise O1DeliveryError("genesis_mismatch")
    row = conn.execute(
        "SELECT turn_kind, raw_text, chain_position FROM turns WHERE turn_id=?", (birth_id,)
    ).fetchone()
    if (
        not row
        or not birth_phase._is_birth_payload(row[0], row[1])
        or birth_phase._canonical_birth_evidence(conn) != 1
    ):
        raise O1DeliveryError("invalid_birth_anchor")
    birth = json.loads(row[1])
    digest = _reservation_digest(birth, db)
    marker = meta.get(_REFLECTED)
    _check_reflection(conn, birth_id, row[2], digest, marker)
    path = db.parent / "birth_o1" / f"{digest}.md"
    text = _read_manifest(path, digest)
    state = O1DeliveryState(
        "o1_completed" if marker else "pending_o1_delivery",
        birth_id,
        birth_id,
        marker,
        digest,
        path,
    )
    packet = None if marker else O1DeliveryPacket(text, digest, birth_id, birth_id, _FRAMING)
    return _Snapshot(state, packet, birth["mode"])


def _single_file(path: Path) -> os.stat_result | None:
    """The ledger's owner latch and WAL are both keyed by path."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise O1DeliveryError("unsafe_ledger_file")
    return info


def _has_sidecars(db: Path) -> bool:
    return any(_single_file(Path(f"{db}{suffix}")) for suffix in ("-wal", "-shm", "-journal"))


def _snapshot(db: Path) -> _Snapshot:
    try:
        info = _single_file(db)
        active = _has_sidecars(db)
        if info is None or not info.st_size:
            if active:
                raise O1DeliveryError("orphan_ledger_sidecars")
            return _Snapshot(O1DeliveryState("not_born"))
        # Even mode=ro can create -shm and -wal for an idle WAL database.
        # Only accept a sidecar-free snapshot if it stayed unchanged. Active
        # ledgers need normal SQLite locking and the actual committed WAL.
        uri = db.as_uri() + ("?mode=ro" if active else "?mode=ro&immutable=1")
        with closing(sqlite3.connect(uri, uri=True)) as conn:
            conn.execute("BEGIN")
            result = _inspect(conn, db)
        if not active and (_has_sidecars(db) or db.lstat().st_ctime_ns != info.st_ctime_ns):
            raise O1DeliveryError("ledger_changed_during_inspection")
        return result
    except O1DeliveryError as exc:
        return _Snapshot(O1DeliveryState("integrity_error", reason=str(exc)))
    except (OSError, sqlite3.Error, ValueError, TypeError, AttributeError, RecursionError):
        return _Snapshot(O1DeliveryState("integrity_error", reason="ledger_unreadable"))


def inspect_o1_state(db_path: str | Path) -> O1DeliveryState:
    """Inspect an explicit ledger without creating or migrating it."""
    return _snapshot(Path(db_path).absolute()).state


def should_hold_ordinary_traffic(db_path: str | Path) -> tuple[bool, str]:
    state = inspect_o1_state(db_path)
    if state.status == "integrity_error":
        return True, f"integrity_error:{state.reason}"
    return state.status not in ("not_born", "o1_completed"), state.status


def _pending(db: Path) -> tuple[O1DeliveryPacket, str]:
    snapshot = _snapshot(db)
    if snapshot.packet is None or snapshot.mode is None:
        raise O1DeliveryError(snapshot.state.reason or snapshot.state.status)
    return snapshot.packet, snapshot.mode


def build_o1_delivery_packet(db_path: str | Path) -> O1DeliveryPacket:
    """Offer the verified letter verbatim. This does not consume the reservation."""
    return _pending(Path(db_path).absolute())[0]


class _DryRunWriter(LedgerWriter):
    """Enable just the rehearsal writer without flipping a process-wide flag."""

    def _parse_flag(self) -> bool:
        return True


@contextmanager
def _exclusive_writer(db: Path, mode: str):
    """Serialize with daemon writes or take the normal on-disk owner latch."""
    if writes_flag.ledger_commits_paused():
        raise O1DeliveryError("ledger_paused")
    if owner.this_process_is_owner():
        # owner_write_turn may spool or dead-letter. O1 must either commit
        # synchronously through this same writer or leave the slot untouched.
        with owner._lock:
            writer = owner._writer
            if (
                writer is None
                or Path(writer._db_path).absolute() != db
                or not writes_flag.ledger_writes_enabled()
            ):
                raise O1DeliveryError("ledger_owner_unavailable")
            yield writer
    else:
        # A dry-run ceremony restores the writes flag before returning.
        # Never override it for an actual birth.
        if _single_file(db) is None:
            raise O1DeliveryError("ledger_disappeared")
        # LedgerWriter writes its PID into this file on acquisition.
        _single_file(Path(f"{db}.ownerlock"))
        factory = _DryRunWriter if mode == "dry_run" else LedgerWriter
        with closing(factory(str(db))) as writer:
            if not writer.is_enabled():
                raise O1DeliveryError("ledger_writes_disabled")
            yield writer


@contextmanager
def _guard_first_slot(writer: LedgerWriter, db: Path, packet: O1DeliveryPacket, mode: str):
    """Recheck inside write_turn's BEGIN IMMEDIATE, before INSERT.

    The canonical writer owns the transaction. A connection-local trigger
    lets the same admission check run under its lock without a second writer,
    a second transaction or any change to the persistent schema.
    """
    conn = writer._conn
    if conn is None:
        raise O1DeliveryError("ledger_writer_closed")

    def still_pending() -> bool:
        if writes_flag.ledger_commits_paused():
            return False
        if not isinstance(writer, _DryRunWriter) and not writes_flag.ledger_writes_enabled():
            return False
        try:
            if _single_file(db) is None:
                return False
            current = _inspect(conn, db)
        except O1DeliveryError:
            return False
        return current.packet == packet and current.mode == mode

    with ExitStack() as stack:
        conn.create_function("o1_still_pending", 0, still_pending)
        stack.callback(conn.create_function, "o1_still_pending", 0, None)
        conn.execute(
            "CREATE TEMP TRIGGER o1_guard BEFORE INSERT ON main.turns "
            "WHEN NOT o1_still_pending() "
            "BEGIN SELECT RAISE(ABORT, 'O1 no longer pending'); END"
        )
        stack.callback(conn.execute, "DROP TRIGGER temp.o1_guard")
        yield


def record_o1_reflection(
    db_path: str | Path,
    reflection_text: str,
    *,
    author: str = "maez",
    model_id: str | None = None,
) -> str:
    """Commit Maez's supplied words once and return the durable turn ID.

    The caller is responsible for the origin of the text. This API checks
    attribution and never generates or fills in a reflection.
    """
    if not isinstance(author, str) or author != "maez":
        raise O1DeliveryError("author_must_be_maez")
    db = Path(db_path).absolute()
    packet, mode = _pending(db)
    raw = _reflection_payload(
        packet.birth_event_turn_id, packet.manifest_sha256, reflection_text, model_id
    )
    try:
        with _exclusive_writer(db, mode) as writer, _guard_first_slot(writer, db, packet, mode):
            turn_id = writer.write_turn(
                "system_event",
                raw,
                parent_turn_id=packet.reservation_turn_id,
                meta_marker_keys=[_REFLECTED],
                taint_labels=["self_generated"],
                privacy_access="public",
            )
    except O1DeliveryError:
        raise
    except (sqlite3.Error, OSError, ValueError, RuntimeError) as exc:
        raise O1DeliveryError("reflection_commit_failed") from exc
    if not turn_id:
        raise O1DeliveryError("reflection_not_recorded")
    return turn_id
