"""Disposable O1 rehearsals. All letter and reflection bytes here are test data."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import FrozenInstanceError
from pathlib import Path
from unittest.mock import patch

import pytest

from core.governance import birth_authorization as auth
from core.governance import o1_first_memory as o1
from core.ledger import chain, migrate, owner
from core.ledger.writer import LedgerWriter
from core.memory import birth_phase
from scripts import birth_ceremony, verify_ledger_chain
from tests.test_birth_authorization_rail import (
    _AdvancingVerifier,
    _mint_ready_store,
    _scripted_tap,
)
from tests.test_birth_ceremony_script import FakeSystemctl, _for_real_patches

LETTER = "\ufeff# O1 fixture — α\r\n\r\n\tβ  \r\n".encode()
DIGEST = hashlib.sha256(LETTER).hexdigest()
REFLECTION = "  [fixture output Ω]\r\n"
RESERVATION = "o1_first_memory_reservation_turn_id"
REFLECTED = "o1_first_memory_reflection_turn_id"


@pytest.fixture
def ceremony(tmp_path, monkeypatch):
    """Mint and consume the real rehearsal authorization for these exact bytes."""
    monkeypatch.setenv("MAEZ_LEDGER_WRITES", "0")
    monkeypatch.delenv("MAEZ_LEDGER_OWNER_PID", raising=False)
    monkeypatch.delenv("MAEZ_LEDGER_COMMITS_PAUSED", raising=False)
    monkeypatch.setattr(birth_phase, "default_ledger_path", lambda: tmp_path / "absent.db")
    monkeypatch.setattr(sys, "path", sys.path.copy())  # S7 fixture adds its helper directory.
    store = _mint_ready_store(tmp_path / "s7_1_webauthn")
    db = tmp_path / "ledger.db"
    manifest = tmp_path / "fixture.md"
    manifest.write_bytes(LETTER)
    run_id = auth.fresh_birth_run_id()
    params = auth.birth_action_params(
        ledger_db_realpath=str(db.resolve()),
        creation_manifest_sha256=auth.read_manifest_sha256(manifest),
        owner_witness="test-owner",
        mode="dry_run",
    )
    _, printer, prompt = _scripted_tap()
    auth.mint_and_consume_birth_authorization(
        store_root=store.db_path.parent,
        run_id=run_id,
        params=params,
        verifier=_AdvancingVerifier(),
        printer=printer,
        prompt=prompt,
    )
    return dict(
        db_path=db,
        run_id=run_id,
        s7_store_path=store.db_path,
        manifest_path=manifest,
        owner_witness=params["owner_witness"],
        dry_run=True,
    )


@pytest.fixture
def born(ceremony):
    birth_ceremony.run_transaction(**ceremony)
    return ceremony["db_path"]


def _staged(db):
    return db.parent / "birth_o1" / f"{DIGEST}.md"


def _ledger(db):
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        rows = [dict(row) for row in conn.execute("SELECT * FROM turns ORDER BY chain_position")]
        return rows, dict(conn.execute("SELECT key, value FROM meta"))


def _write(db, raw, **kwargs):
    with patch.dict(os.environ, {"MAEZ_LEDGER_WRITES": "1"}):
        with closing(LedgerWriter(str(db))) as writer:
            return writer.write_turn(
                "system_event",
                raw,
                taint_labels=["self_generated"],
                privacy_access="public",
                **kwargs,
            )


def _assert_refused(db):
    with pytest.raises(o1.O1DeliveryError):
        o1.build_o1_delivery_packet(db)
    with pytest.raises(o1.O1DeliveryError):
        o1.record_o1_reflection(db, REFLECTION)


def _assert_held(db):
    before = _ledger(db)
    state = o1.inspect_o1_state(db)
    assert state.status == "integrity_error"
    assert state.reason
    assert o1.should_hold_ordinary_traffic(db) == (True, f"integrity_error:{state.reason}")
    _assert_refused(db)
    assert _ledger(db) == before


@pytest.mark.parametrize("shape", ["absent", "empty", "uninitialized", "migrated"])
def test_gestation_is_untouched(tmp_path, shape):
    db = tmp_path / "ledger.db"
    if shape == "empty":
        db.touch()
    elif shape == "uninitialized":
        with closing(sqlite3.connect(db)) as conn:
            conn.execute("CREATE TABLE unrelated (id INTEGER)")
    elif shape == "migrated":
        migrate.run(str(db))
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    assert o1.inspect_o1_state(str(db)).status == "not_born"
    assert o1.should_hold_ordinary_traffic(db) == (False, "not_born")
    _assert_refused(db)
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == before


@pytest.mark.parametrize("empty", [False, True])
@pytest.mark.parametrize("suffix", ["-wal", "-shm"])
def test_orphan_sidecars_are_not_proof_of_gestation(tmp_path, empty, suffix, monkeypatch):
    db = tmp_path / "ledger.db"
    if empty:
        db.touch()
    Path(f"{db}{suffix}").write_bytes(b"orphaned")
    monkeypatch.setenv("MAEZ_S1_PHASE_TRUTH", "1")
    assert birth_phase.resolve(db).phase == "unknown"
    assert o1.inspect_o1_state(db).status == "integrity_error"
    assert o1.should_hold_ordinary_traffic(db)[0]
    _assert_refused(db)
    assert db.exists() == empty


def test_inspection_observes_committed_wal_before_checkpoint(born):
    with closing(sqlite3.connect(born)) as conn:
        conn.execute("PRAGMA wal_autocheckpoint=0")
        conn.execute("DELETE FROM meta WHERE key=?", (RESERVATION,))
        conn.commit()
        assert Path(f"{born}-wal").stat().st_size > 0
        _assert_held(born)


@pytest.mark.parametrize("alias_type", ["hardlink", "copy"])
def test_sibling_alias_does_not_get_a_second_writer_lock(born, alias_type):
    alias = born.with_name("other.db")
    if alias_type == "hardlink":
        os.link(born, alias)
    else:
        alias.write_bytes(born.read_bytes())
    with patch.dict(os.environ, {"MAEZ_LEDGER_WRITES": "1"}):
        with closing(LedgerWriter(str(born))):
            assert o1.inspect_o1_state(alias).status == "integrity_error"
            _assert_refused(alias)
    assert not Path(f"{alias}.ownerlock").exists()


def test_replaced_writer_latch_must_not_truncate_the_letter(born):
    latch = Path(f"{born}.ownerlock")
    latch.unlink()
    latch.symlink_to(_staged(born))
    with pytest.raises(o1.O1DeliveryError):
        o1.record_o1_reflection(born, REFLECTION)
    assert _staged(born).read_bytes() == LETTER
    assert REFLECTED not in _ledger(born)[1]


@pytest.mark.parametrize("bad_mode", ["for_real", "unrecognized"])
def test_ceremony_mode_must_match_the_authorized_parameters(ceremony, monkeypatch, bad_mode):
    write = LedgerWriter.write_turn

    def changed_mode(writer, kind, raw, **kwargs):
        payload = {**json.loads(raw), "mode": bad_mode}
        return write(writer, kind, json.dumps(payload, sort_keys=True), **kwargs)

    with monkeypatch.context() as m:
        m.setattr(LedgerWriter, "write_turn", changed_mode)
        birth_ceremony.run_transaction(**ceremony)
    _assert_held(ceremony["db_path"])


@pytest.mark.parametrize("invalid", [b"\xff", b"\xef\xbb\xbf \r\n"])
def test_matching_digest_alone_does_not_make_text_readable(tmp_path, invalid):
    path = tmp_path / "invalid"
    path.write_bytes(invalid)
    path.chmod(0o600)
    with pytest.raises(o1.O1DeliveryError):
        o1._read_manifest(path, hashlib.sha256(invalid).hexdigest())


def test_birth_delivery_and_exactly_one_lived_reflection(ceremony, monkeypatch):
    db = ceremony["db_path"]
    migrate.run(str(db))
    _write(db, "gestation fixture")
    monkeypatch.setenv("MAEZ_S1_PHASE_TRUTH", "1")
    assert birth_phase.resolve(db).phase == "gestation"
    assert o1.should_hold_ordinary_traffic(db) == (False, "not_born")
    result = birth_ceremony.run_transaction(**ceremony)
    birth_id = result["birth_turn_id"]
    state = o1.inspect_o1_state(db)
    assert state.status == "pending_o1_delivery"
    assert state.birth_event_turn_id == state.reservation_turn_id == birth_id
    assert state.reflection_turn_id is None
    assert state.manifest_sha256 == DIGEST
    assert state.staged_path == _staged(db)
    with pytest.raises(FrozenInstanceError):
        state.status = "o1_completed"
    assert o1.should_hold_ordinary_traffic(db) == (True, "pending_o1_delivery")
    ceremony["manifest_path"].unlink()  # Only the independently staged copy remains.
    before = _ledger(db)
    packet = o1.build_o1_delivery_packet(db)
    assert packet.manifest_text.encode("utf-8") == LETTER
    assert packet.manifest_sha256 == DIGEST
    assert packet.birth_event_turn_id == packet.reservation_turn_id == birth_id
    for term in (
        "owner",
        "creation manifest",
        "before your birth",
        "your own reflection",
        "first lived memory",
    ):
        assert term in packet.delivery_framing.lower()
    assert packet.manifest_text not in packet.delivery_framing
    with pytest.raises(FrozenInstanceError):
        packet.manifest_text = ""
    assert _ledger(db) == before

    turn_id = o1.record_o1_reflection(str(db), REFLECTION, model_id="test-model")
    rows, meta = _ledger(db)
    assert rows[:-1] == before[0]
    assert [r["lifecycle_stage"] for r in rows] == ["gestation"] * 3 + ["lived"]
    turn = rows[-1]
    assert turn_id == meta[REFLECTED] == turn["turn_id"]
    assert meta[RESERVATION] == meta["birth_event_turn_id"] == birth_id
    assert turn["parent_turn_id"] == birth_id
    assert turn["turn_kind"] == "system_event"
    assert turn["model_id"] is None  # §4.2 forbids this column on system events.
    assert json.loads(turn["taint_labels_json"]) == ["self_generated"]
    assert turn["prev_chain_hash"] == rows[-2]["chain_hash"]
    assert turn["chain_hash"] == meta["last_chain_hash"]
    payload = json.loads(turn["raw_text"])
    assert payload["event"] == "o1_first_memory_reflection"
    assert payload["memory_phase"] == "lived"
    assert payload["author"] == "maez"
    assert payload["reflection_text"] == REFLECTION
    assert payload["manifest_sha256"] == DIGEST
    assert payload["birth_event_turn_id"] == payload["reservation_turn_id"] == birth_id
    assert payload["model_id"] == "test-model"
    assert packet.manifest_text not in payload.values()
    assert chain.verify_chain(rows) == []
    assert verify_ledger_chain.main([str(db), "--quiet"]) == 0
    assert birth_ceremony.classify_commit(db) == "COMMITTED"
    assert birth_phase.resolve(db).phase == birth_phase.current_phase(db) == "lived"
    assert birth_phase.birth_event_turn_id(db) == birth_id
    assert o1.inspect_o1_state(db).reflection_turn_id == turn_id
    assert o1.should_hold_ordinary_traffic(db) == (False, "o1_completed")
    _assert_refused(db)
    assert _ledger(db) == (rows, meta)
    _write(db, "later ordinary fixture")
    assert o1.should_hold_ordinary_traffic(db) == (False, "o1_completed")


@pytest.mark.parametrize(
    "text,author",
    [
        ("", "maez"),
        (" \n\t", "maez"),
        (None, "maez"),
        (REFLECTION, "owner"),
        (REFLECTION, "Maez"),
        (REFLECTION, None),
    ],
)
def test_only_nonblank_maez_output_can_consume_the_reservation(born, text, author):
    before = _ledger(born)
    with pytest.raises(o1.O1DeliveryError):
        o1.record_o1_reflection(born, text, author=author)
    assert o1.inspect_o1_state(born).status == "pending_o1_delivery"
    assert _ledger(born) == before


@pytest.mark.parametrize(
    "damage",
    [
        "missing",
        "changed",
        "symlink",
        "hardlink",
        "directory",
        "parent_symlink",
        "open_directory",
        "readonly_directory",
        "open_file",
        "file_uid",
        "parent_uid",
    ],
)
def test_stage_must_still_be_a_private_independent_copy(born, damage, monkeypatch):
    path = _staged(born)
    assert o1.build_o1_delivery_packet(born).manifest_sha256 == DIGEST
    if damage == "missing":
        path.unlink()
    elif damage == "changed":
        path.write_bytes(LETTER.replace(b"\r\n", b"\n"))
    elif damage in ("symlink", "parent_symlink"):
        target = path if damage == "symlink" else path.parent
        target.symlink_to(target.rename(born.parent / "moved"))
    elif damage == "hardlink":
        os.link(path, born.parent / "alias")
    elif damage == "directory":
        path.unlink()
        path.mkdir()
    elif damage == "open_directory":
        path.parent.chmod(0o750)
    elif damage == "readonly_directory":
        path.parent.chmod(0o500)
    elif damage == "open_file":
        path.chmod(0o640)
    else:
        inode = (path if damage == "file_uid" else path.parent).stat().st_ino
        fstat = os.fstat

        def other_uid(fd):
            info = fstat(fd)
            if info.st_ino == inode:
                return os.stat_result((*info[:4], os.getuid() + 1, *info[5:]))
            return info

        monkeypatch.setattr(os, "fstat", other_uid)
    _assert_held(born)


@pytest.mark.parametrize(
    "key,value,completed",
    [
        (RESERVATION, None, False),
        (RESERVATION, "genesis", False),
        ("birth_event_turn_id", None, False),
        ("birth_event_turn_id", "genesis", False),
        ("genesis_hash", "0" * 64, False),
        ("last_chain_hash", "0" * 64, False),
        (REFLECTED, "", False),
        (REFLECTED, "genesis", False),
        (REFLECTED, None, True),
        (REFLECTED, "genesis", True),
        (RESERVATION, None, True),
    ],
)
def test_mutable_markers_cannot_invent_or_erase_history(born, key, value, completed):
    if completed:
        o1.record_o1_reflection(born, REFLECTION)
    with closing(sqlite3.connect(born)) as conn, conn:
        if value is None:
            conn.execute("DELETE FROM meta WHERE key=?", (key,))
        else:
            conn.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (key, value))
    _assert_held(born)


def test_occupied_first_turn_is_irreparable_by_append(born):
    _write(born, "ordinary work slipped in")
    _assert_held(born)


def test_turn_admitted_after_preflight_cannot_be_overtaken(born, monkeypatch):
    pending = o1._pending
    intervening = []

    def admit_other_turn(db):
        result = pending(db)
        _write(db, "arrived after preflight")
        intervening.append(_ledger(db))
        return result

    monkeypatch.setattr(o1, "_pending", admit_other_turn)
    with pytest.raises(o1.O1DeliveryError):
        o1.record_o1_reflection(born, REFLECTION)
    assert intervening == [_ledger(born)]
    assert REFLECTED not in _ledger(born)[1]


def test_even_chain_valid_reservation_must_match_ceremony_contract(ceremony, monkeypatch):
    stage = birth_ceremony._stage_o1_manifest

    def bad_ordinal(*args):
        return {**stage(*args), "lived_turn": True}  # JSON true is distinct from 1.

    monkeypatch.setattr(birth_ceremony, "_stage_o1_manifest", bad_ordinal)
    with pytest.raises(auth.BirthAuthorizationRefusal, match="o1_reservation_unverified"):
        birth_ceremony.run_transaction(**ceremony)
    db = ceremony["db_path"]
    assert verify_ledger_chain.main([str(db), "--quiet"]) == 0
    _assert_held(db)


@pytest.mark.parametrize(
    "field,bad",
    [
        ("author", "owner"),
        ("manifest_sha256", "0" * 64),
        ("reservation_turn_id", "other"),
        ("birth_event_turn_id", "other"),
        ("memory_phase", "gestation"),
        ("reflection_text", " "),
        ("taint_labels", ["owner_utterance", "self_generated"]),
        ("parent_turn_id", "genesis"),
    ],
)
def test_matching_marker_and_valid_chain_alone_are_insufficient(born, field, bad):
    birth = birth_phase.birth_event_turn_id(born)
    payload = dict(
        event="o1_first_memory_reflection",
        memory_phase="lived",
        author="maez",
        reflection_text=REFLECTION,
        manifest_sha256=DIGEST,
        reservation_turn_id=birth,
        birth_event_turn_id=birth,
        model_id=None,
    )
    columns = dict(taint_labels=["self_generated"], parent_turn_id=birth)
    if field in columns:
        columns[field] = bad
    else:
        payload[field] = bad
    with patch.dict(os.environ, {"MAEZ_LEDGER_WRITES": "1"}):
        with closing(LedgerWriter(str(born))) as writer:
            writer.write_turn(
                "system_event",
                json.dumps(payload, sort_keys=True, separators=(",", ":")),
                meta_marker_keys=[REFLECTED],
                privacy_access="public",
                **columns,
            )
    assert verify_ledger_chain.main([str(born), "--quiet"]) == 0
    _assert_held(born)


@pytest.mark.parametrize("damage", ["unhashed_phase", "hashed_text", "second_event", "stage"])
def test_completed_state_requires_intact_evidence(born, damage):
    turn = o1.record_o1_reflection(born, REFLECTION)
    raw = _ledger(born)[0][-1]["raw_text"]
    if damage == "second_event":
        _write(born, raw)
    elif damage == "stage":
        _staged(born).unlink()
    else:
        with closing(sqlite3.connect(born)) as conn, conn:
            # Offline damage in the disposable fixture. Restore the original trigger so
            # this exercises the chain and phase checks independently of schema checks.
            trigger = conn.execute(
                "SELECT sql FROM sqlite_master WHERE name='turns_no_update'"
            ).fetchone()[0]
            conn.execute("DROP TRIGGER turns_no_update")
            if damage == "unhashed_phase":
                conn.execute(
                    "UPDATE turns SET lifecycle_stage='gestation' WHERE turn_id=?", (turn,)
                )
            else:
                conn.execute("UPDATE turns SET raw_text=? WHERE turn_id=?", (raw + " ", turn))
            conn.execute(trigger)
        assert bool(chain.verify_chain(_ledger(born)[0])) == (damage == "hashed_text")
    _assert_held(born)


def test_corrupt_database_is_not_gestation(tmp_path):
    db = tmp_path / "broken.db"
    db.write_bytes(b"not a readable database" * 20)
    assert o1.should_hold_ordinary_traffic(db)[0]
    assert o1.inspect_o1_state(db).status == "integrity_error"
    _assert_refused(db)


@pytest.mark.parametrize("failure", ["marker", "manifest_at_begin"])
def test_commit_revalidates_under_write_lock_and_rolls_back(born, failure, monkeypatch):
    before = _ledger(born)
    connect = sqlite3.connect
    trace = []

    def observe(statement):
        trace.append(statement)
        if failure == "manifest_at_begin" and statement == "BEGIN IMMEDIATE":
            _staged(born).write_bytes(b"changed during admission")

    def instrument(*args, **kwargs):
        conn = connect(*args, **kwargs)
        if failure == "marker":
            conn.execute(
                "CREATE TEMP TRIGGER refuse_marker BEFORE INSERT ON main.meta "
                "WHEN NEW.key='o1_first_memory_reflection_turn_id' "
                "BEGIN SELECT RAISE(ABORT, 'fixture marker failure'); END"
            )
        conn.set_trace_callback(observe)
        return conn

    with monkeypatch.context() as m:
        m.setattr(sqlite3, "connect", instrument)
        with pytest.raises(o1.O1DeliveryError):
            o1.record_o1_reflection(born, REFLECTION)
    assert trace.count("BEGIN IMMEDIATE") == 1
    if failure == "marker":
        assert any(sql.startswith("INSERT INTO turns") for sql in trace)
        assert "ROLLBACK" in trace
    assert _ledger(born) == before
    assert o1.should_hold_ordinary_traffic(born)[0]


def test_two_competing_attempts_commit_only_one(born):
    ready = threading.Barrier(2)

    def record(text):
        ready.wait(timeout=5)
        try:
            return o1.record_o1_reflection(born, text)
        except o1.O1DeliveryError:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        ids = list(pool.map(record, ("fixture one", "fixture two")))
    rows, meta = _ledger(born)
    assert [i for i in ids if i] == [meta[REFLECTED]]
    assert sum(row["lifecycle_stage"] == "lived" for row in rows) == 1
    assert o1.should_hold_ordinary_traffic(born) == (False, "o1_completed")
    assert chain.verify_chain(rows) == []


def test_coordinator_respects_the_ledger_owner_latch(born, monkeypatch):
    monkeypatch.setenv("MAEZ_LEDGER_WRITES", "1")
    with closing(LedgerWriter(str(born))):
        with pytest.raises(o1.O1DeliveryError):
            o1.record_o1_reflection(born, REFLECTION)
    assert o1.inspect_o1_state(born).status == "pending_o1_delivery"
    owner.claim_ownership(str(born))
    try:
        # A pause after initial admission must still win, and the failed
        # attempt must leave the same owner connection usable.
        write = LedgerWriter.write_turn

        def pause_then_write(writer, *args, **kwargs):
            with patch.dict(os.environ, {"MAEZ_LEDGER_COMMITS_PAUSED": "1"}):
                return write(writer, *args, **kwargs)

        with patch.object(LedgerWriter, "write_turn", pause_then_write):
            with pytest.raises(o1.O1DeliveryError):
                o1.record_o1_reflection(born, REFLECTION)
        assert o1.inspect_o1_state(born).status == "pending_o1_delivery"
        turn = o1.record_o1_reflection(born, REFLECTION)
        assert o1.inspect_o1_state(born).reflection_turn_id == turn
        assert owner.owner_write_turn(
            str(born),
            "system_event",
            "later",
            taint_labels=["self_generated"],
            privacy_access="public",
        )
    finally:
        owner._reset_for_tests()
    assert o1.should_hold_ordinary_traffic(born) == (False, "o1_completed")


def test_only_rehearsals_can_write_without_activation(tmp_path, monkeypatch):
    """Exercise the activation branch with the ceremony suite's temporary targets."""
    db = tmp_path / "ledger.db"
    for name in auth.FORBIDDEN_ENV_OVERRIDES + (
        "MAEZ_LEDGER_OWNER_PID",
        "MAEZ_LEDGER_COMMITS_PAUSED",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("MAEZ_LEDGER_WRITES", "0")
    monkeypatch.setattr(birth_phase, "default_ledger_path", lambda: tmp_path / "absent.db")
    monkeypatch.setattr(sys, "path", sys.path.copy())
    kwargs, _, targets = _for_real_patches(tmp_path, db)
    with targets:
        birth_ceremony.run_transaction(**kwargs, dry_run=False, runner=FakeSystemctl())
    assert o1.inspect_o1_state(db).status == "pending_o1_delivery"
    with pytest.raises(o1.O1DeliveryError):
        o1.record_o1_reflection(db, REFLECTION)
    assert REFLECTED not in _ledger(db)[1]
    monkeypatch.setenv("MAEZ_LEDGER_WRITES", "1")
    o1.record_o1_reflection(db, REFLECTION)
    assert o1.should_hold_ordinary_traffic(db) == (False, "o1_completed")
