"""Append-only SQLite store for transition atoms, with the evidence hash chain (§3.3a, §3.4).

Live authority by composition: importing this module grants no sink. `_LIVE_SINK` is None
until the daemon (`daemon/maez_daemon.py::_arm_live_witness_sinks`, only when
MAEZ_TRANSITION_SHADOW=1) names memory/transition_shadow.db. A None sink writes nothing.

Every atom and its chain link are written in ONE transaction, so an atom never exists
without its link (and vice versa). The chain is h_0 = sha256("transition-shadow-chain-v1"),
h_k = sha256(h_{k-1} || atom_id_k) in append order; a frame commits to (seq, head) taken
inside the same transaction, BEFORE its own atom is appended.

Atoms and chain rows are immutable: UPDATE, DELETE and INSERT-OR-REPLACE abort at the
database. Idempotency: an outcome is unique per (root, exact receipt line sha); a join per
(frame, outcome, rule); a redelivery reports already_present and writes nothing.
Single writer: the daemon process (see the SQLite WAL multi-writer hazard).
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
from pathlib import Path

from core.transitions import schema as sc

DB_PATH_ENV = "MAEZ_TRANSITION_SHADOW_DB_PATH"
_LIVE_SINK: Path | None = None
_LOCK = threading.RLock()
# The action path never waits on the organ: a busy store is a recorded loss, not a stall.
LOCK_WAIT_S = 0.05
BUSY_TIMEOUT_S = 0.05


class StoreBusy(RuntimeError):
    pass


class _Held:
    def __enter__(self):
        if not _LOCK.acquire(timeout=LOCK_WAIT_S):
            raise StoreBusy("transition store lock busy")
        return self

    def __exit__(self, *exc):
        _LOCK.release()
        return False

_DDL = """
CREATE TABLE IF NOT EXISTS atoms (
    atom_id           TEXT PRIMARY KEY,
    kind              TEXT NOT NULL,
    execution_root_id TEXT NOT NULL,
    process_instance  TEXT NOT NULL,
    recorded_mono_ns  INTEGER NOT NULL,
    source_sha256     TEXT,
    join_key          TEXT,
    content           TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_outcome_source ON atoms(execution_root_id, source_sha256)
    WHERE kind = 'channel_outcome';
CREATE UNIQUE INDEX IF NOT EXISTS ux_join_key ON atoms(join_key) WHERE kind = 'witnessed_join';
CREATE INDEX IF NOT EXISTS ix_atoms_root ON atoms(execution_root_id);
CREATE TABLE IF NOT EXISTS chain (
    seq       INTEGER PRIMARY KEY,
    atom_id   TEXT NOT NULL UNIQUE,
    prev_head TEXT NOT NULL,
    head      TEXT NOT NULL
);
"""
_TRIGGERS = "".join(f"""
CREATE TRIGGER IF NOT EXISTS trg_{t}_no_update BEFORE UPDATE ON {t}
BEGIN SELECT RAISE(ABORT, '{t} is append-only: UPDATE forbidden'); END;
CREATE TRIGGER IF NOT EXISTS trg_{t}_no_delete BEFORE DELETE ON {t}
BEGIN SELECT RAISE(ABORT, '{t} is append-only: DELETE forbidden'); END;
CREATE TRIGGER IF NOT EXISTS trg_{t}_no_replace BEFORE INSERT ON {t}
WHEN EXISTS (SELECT 1 FROM {t} WHERE {k} = NEW.{k})
BEGIN SELECT RAISE(ABORT, '{t} is append-only: REPLACE forbidden'); END;
""" for t, k in (("atoms", "atom_id"), ("chain", "atom_id")))


def transition_shadow_db_path() -> Path:
    """The configured live path, returned WITHOUT initialising anything."""
    override = os.environ.get(DB_PATH_ENV)
    if override:
        return Path(override)
    from core.infra.paths import memory_dir
    return Path(memory_dir()) / "transition_shadow.db"


def set_live_sink(path: Path | None) -> None:
    global _LIVE_SINK
    _LIVE_SINK = Path(path) if path is not None else None


def live_sink() -> Path | None:
    return _LIVE_SINK


_CONNS: dict[str, sqlite3.Connection] = {}


def _writer(path: Path) -> sqlite3.Connection:
    """One persistent writer connection per sink (used only under _LOCK): no per-atom
    open/DDL/close-checkpoint, so an atom costs one commit."""
    key = f"{os.getpid()}:{Path(path)}"           # a connection is never reused across fork()
    con = _CONNS.get(key)
    if con is None:
        con = connect(path)
        _CONNS[key] = con
    return con


def _drop_writer(path: Path) -> None:
    con = _CONNS.pop(f"{os.getpid()}:{Path(path)}", None)
    if con is not None:
        try:
            con.close()
        except Exception:
            pass


def connect(path: Path) -> sqlite3.Connection:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(path), timeout=BUSY_TIMEOUT_S, isolation_level=None, check_same_thread=False)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA synchronous=FULL")
    con.executescript(_DDL + _TRIGGERS)
    return con


def _head(con) -> tuple[int, str, str | None]:
    row = con.execute("SELECT seq, head, atom_id FROM chain ORDER BY seq DESC LIMIT 1").fetchone()
    return (0, sc.CHAIN_GENESIS, None) if row is None else (int(row[0]), row[1], row[2])


def _append(con, content: dict, *, source_sha256=None, join_key=None) -> str:
    sc.validate(content)
    aid = sc.atom_id(content)
    seq, head, _ = _head(con)
    con.execute("INSERT INTO atoms(atom_id, kind, execution_root_id, process_instance, recorded_mono_ns, "
                "source_sha256, join_key, content) VALUES (?,?,?,?,?,?,?,?)",
                (aid, content["kind"], content["execution_root_id"], content["process_instance"],
                 int(content["recorded_mono_ns"]), source_sha256, join_key, sc.canonical(content).decode("utf-8")))
    new_head = hashlib.sha256((head + aid).encode("ascii")).hexdigest()
    con.execute("INSERT INTO chain(seq, atom_id, prev_head, head) VALUES (?,?,?,?)", (seq + 1, aid, head, new_head))
    return aid


def append_frame(path: Path, build) -> str:
    """build(commitment) -> frame content. The commitment is taken inside the write
    transaction, so it names exactly the atoms that existed before this frame."""
    with _Held():
        con = _writer(path)
        try:
            con.execute("BEGIN IMMEDIATE")
            seq, head, last = _head(con)
            commitment = {"eligibility": sc.ELIGIBILITY, "chain_seq": seq, "chain_head_sha256": head,
                          "last_atom_id": last, "ineligible_sources": list(sc.INELIGIBLE_SOURCES)}
            aid = _append(con, build(commitment))
            con.execute("COMMIT")
            return aid
        except BaseException:
            try:
                if con.in_transaction:
                    con.execute("ROLLBACK")
            finally:
                _drop_writer(path)                 # never reuse a connection in an unknown state
            raise


def append_outcome(path: Path, outcome: dict, make_join) -> dict:
    """Insert the outcome (idempotent on its exact receipt line) and, in the same
    transaction, the join the frozen inventory admits. Returns what happened."""
    with _Held():
        con = _writer(path)
        try:
            con.execute("BEGIN IMMEDIATE")
            root, src = outcome["execution_root_id"], outcome["source_sha256"]
            prior = con.execute("SELECT atom_id FROM atoms WHERE kind=? AND execution_root_id=? AND source_sha256=?",
                                (sc.KIND_OUTCOME, root, src)).fetchone()
            if prior:
                con.execute("COMMIT")
                return {"status": "already_present", "outcome_atom_id": prior[0], "join_atom_id": None}
            oid = _append(con, outcome, source_sha256=src)
            frames = [json.loads(r[0]) for r in con.execute(
                "SELECT content FROM atoms WHERE kind=? AND execution_root_id=? AND process_instance=?",
                (sc.KIND_FRAME, root, outcome["process_instance"]))]
            jid, why = None, "no frame for this root in this process"
            others = con.execute("SELECT COUNT(*) FROM atoms WHERE kind=? AND execution_root_id=? AND atom_id<>?",
                                 (sc.KIND_OUTCOME, root, oid)).fetchone()[0]
            if others:
                why = "conflict: another outcome already exists for this root"
            elif len(frames) > 1:
                why = "more than one frame for this root in this process"
            elif frames:
                join, why = make_join(frames[0], sc.atom_id(frames[0]), outcome, oid)
                if join is not None:
                    jid = append_join(con, join)
            con.execute("COMMIT")
            return {"status": "inserted", "outcome_atom_id": oid, "join_atom_id": jid, "join_refused": why if not jid else None}
        except BaseException:
            try:
                if con.in_transaction:
                    con.execute("ROLLBACK")
            finally:
                _drop_writer(path)                 # never reuse a connection in an unknown state
            raise


def append_join(con, content: dict) -> str:
    key = f"{content['frame_atom_id']}|{content['outcome_atom_id']}|{content['witness_rule']}"
    prior = con.execute("SELECT atom_id FROM atoms WHERE join_key=?", (key,)).fetchone()
    return prior[0] if prior else _append(con, content, join_key=key)


def read_atoms(path: Path) -> list[dict]:
    """Every atom, in chain order (read-only)."""
    con = sqlite3.connect(f"file:{Path(path)}?mode=ro", uri=True)
    try:
        return [json.loads(r[0]) for r in con.execute(
            "SELECT a.content FROM chain c JOIN atoms a ON a.atom_id = c.atom_id ORDER BY c.seq")]
    finally:
        con.close()


def read_chain(path: Path) -> list[tuple[int, str, str, str]]:
    con = sqlite3.connect(f"file:{Path(path)}?mode=ro", uri=True)
    try:
        return [tuple(r) for r in con.execute("SELECT seq, atom_id, prev_head, head FROM chain ORDER BY seq")]
    finally:
        con.close()


def losses_path(path: Path) -> Path:
    return Path(str(path) + "-losses.jsonl")


def record_loss(path: Path, entry: dict) -> None:
    """Append one loss line beside the store, so a lost atom is distinguishable after a
    restart from a real cancellation or an unpersisted receipt (best effort; never raises)."""
    try:
        with open(losses_path(path), "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, sort_keys=True) + "\n")
    except Exception:
        pass


def recompute_head(atom_ids: list[str]) -> str:
    h = sc.CHAIN_GENESIS
    for aid in atom_ids:
        h = hashlib.sha256((h + aid).encode("ascii")).hexdigest()
    return h
