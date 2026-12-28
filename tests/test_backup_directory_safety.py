# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""A backed-up directory is copied faithfully, safely, and without touching it.

2026-12-17. After the 2026-12-14 birth archive the backup manifest fell
behind the body: `memory/plastic/` (every learned checkpoint and ledger),
`memory/workshop/` and the sealed gestation archive were in no entry. Adding
them as directories is only honest if the directory copier can be trusted
with what those directories hold, and before this change it could not:

* only a file literally named `chroma.sqlite3` went through SQLite's online
  backup; any other live database was byte-copied mid-write, and its
  `-wal` companion was copied or dropped by accident of its suffix;
* a symlink was followed, so a link inside a directory Maez can write to
  (`memory/workshop/`) could pull any readable file on the machine into the
  snapshot;
* one file vanishing between listing and copying aborted the whole backup.

Everything here runs in pytest's `tmp_path`.
"""

from __future__ import annotations

import logging
import os
import shutil
import sqlite3
import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parent.parent
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

from scripts.backup import backup as backup_module  # noqa: E402
from scripts.backup.backup import _copy_directory, run_backup  # noqa: E402


def _rows(db: Path) -> list:
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        return [r[0] for r in con.execute("SELECT note FROM life ORDER BY id")]
    finally:
        con.close()


def _listing(root: Path) -> dict:
    """name -> (size, bytes) for every file under root: what "untouched" means here."""
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def _live_wal_db(path: Path, notes: list) -> sqlite3.Connection:
    """A WAL database with an open writer and rows that exist only in the -wal file."""
    con = sqlite3.connect(path)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA wal_autocheckpoint=0")
    con.execute("CREATE TABLE life (id INTEGER PRIMARY KEY, note TEXT)")
    con.commit()
    con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    con.executemany("INSERT INTO life (note) VALUES (?)", [(n,) for n in notes])
    con.commit()
    assert Path(f"{path}-wal").stat().st_size > 0, "fixture: the rows must still be in the WAL"
    return con


def test_a_live_wal_database_inside_a_directory_is_snapshotted_whole(tmp_path):
    src, dst = tmp_path / "plastic", tmp_path / "out"
    src.mkdir()
    writer = _live_wal_db(src / "belief_ledger.db", ["first", "second", "third"])
    (src / "cortex.pt").write_bytes(b"\x80weights")
    try:
        _copy_directory(src, dst)
    finally:
        writer.close()
    assert sorted(p.name for p in dst.iterdir()) == ["belief_ledger.db", "cortex.pt"], (
        "the snapshot must be one self-contained database file, with no -wal/-shm beside it")
    assert _rows(dst / "belief_ledger.db") == ["first", "second", "third"]
    assert (dst / "cortex.pt").read_bytes() == b"\x80weights"


def test_any_sqlite_file_is_recognised_by_content_not_by_name(tmp_path):
    src, dst = tmp_path / "state", tmp_path / "out"
    src.mkdir()
    writer = _live_wal_db(src / "no_extension_at_all", ["kept"])
    (src / "empty.db").write_bytes(b"")
    (src / "pretender.db").write_text("not a database", encoding="utf-8")
    try:
        _copy_directory(src, dst)
    finally:
        writer.close()
    # Checked before the copy is opened: reading a WAL-mode copy creates its own -wal.
    assert sorted(p.name for p in dst.iterdir()) == ["empty.db", "no_extension_at_all", "pretender.db"]
    assert _rows(dst / "no_extension_at_all") == ["kept"]
    assert (dst / "empty.db").read_bytes() == b""
    assert (dst / "pretender.db").read_text(encoding="utf-8") == "not a database"


def test_a_sealed_read_only_archive_is_copied_without_being_touched(tmp_path):
    """Decision 12: the gestation archive is preserved. Backing it up may not write into it."""
    staging = tmp_path / "staging"
    staging.mkdir()
    writer = _live_wal_db(staging / "transition_shadow.db", ["archived-in-wal"])
    quiet = sqlite3.connect(staging / "claims.db")
    quiet.execute("CREATE TABLE life (id INTEGER PRIMARY KEY, note TEXT)")
    quiet.execute("INSERT INTO life (note) VALUES ('quiet')")
    quiet.commit()
    quiet.close()
    archive = tmp_path / "archive"
    shutil.copytree(staging, archive)   # taken while the writer is open: the -wal is left behind, as on disk
    writer.close()
    (archive / "MANIFEST.json").write_text("{}", encoding="utf-8")
    for path in archive.iterdir():
        path.chmod(0o444)
    archive.chmod(0o555)
    before = _listing(archive)
    assert "transition_shadow.db-wal" in before
    try:
        _copy_directory(archive, tmp_path / "out")
        assert _listing(archive) == before, "the sealed archive changed while it was being backed up"
    finally:
        archive.chmod(0o755)
    out = tmp_path / "out"
    assert _rows(out / "transition_shadow.db") == ["archived-in-wal"], "rows held only in the -wal were lost"
    assert _rows(out / "claims.db") == ["quiet"]
    assert (out / "claims.db").read_bytes() == before["claims.db"], "a quiet database is copied byte for byte"
    assert (out / "MANIFEST.json").read_text(encoding="utf-8") == "{}"


def test_a_live_database_at_rest_is_still_snapshotted_through_sqlite(tmp_path, monkeypatch):
    """A database with no -wal / -journal at the instant of listing can start a
    write one instant later, and a byte copy taken across that write is torn.
    Any database the backup could still be raced on (it is writable) goes
    through SQLite; a sealed one (not writable) is byte-copied and never opened."""
    src = tmp_path / "state"
    src.mkdir()
    for name in ("live_at_rest.db", "sealed_at_rest.db"):
        con = sqlite3.connect(src / name)
        con.execute("CREATE TABLE life (id INTEGER PRIMARY KEY, note TEXT)")
        con.execute("INSERT INTO life (note) VALUES (?)", (name,))
        con.commit()
        con.close()
    (src / "sealed_at_rest.db").chmod(0o444)
    through_sqlite = []
    real = backup_module.backup_sqlite

    def _spy(source, destination, **kwargs):
        through_sqlite.append(Path(source).name)
        return real(source, destination, **kwargs)

    monkeypatch.setattr(backup_module, "backup_sqlite", _spy)
    before = _listing(src)
    _copy_directory(src, tmp_path / "out")
    assert through_sqlite == ["live_at_rest.db"]
    assert _listing(src) == before, "snapshotting a database at rest changed the directory"
    assert _rows(tmp_path / "out" / "live_at_rest.db") == ["live_at_rest.db"]
    assert _rows(tmp_path / "out" / "sealed_at_rest.db") == ["sealed_at_rest.db"]


def test_snapshotting_a_wal_database_at_rest_never_rewrites_the_database_itself(tmp_path):
    """Pins what the 2026-12-17 run against the live tree showed. Reading a
    WAL-mode database that is at rest makes SQLite put an empty -wal and a
    -shm beside it, and a read-only connection cannot take them away again.
    Those two scratch files are the whole footprint: the database file is
    not rewritten, and nothing else in the directory changes."""
    src = tmp_path / "state"
    src.mkdir()
    con = sqlite3.connect(src / "posture.db")
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("CREATE TABLE life (id INTEGER PRIMARY KEY, note TEXT)")
    con.execute("INSERT INTO life (note) VALUES ('settled')")
    con.commit()
    con.close()   # last connection: SQLite folds the WAL in and removes it
    (src / "weights.pt").write_bytes(b"\x80w")
    before = _listing(src)
    assert sorted(before) == ["posture.db", "weights.pt"]
    _copy_directory(src, tmp_path / "out")
    after = _listing(src)
    assert after["posture.db"] == before["posture.db"]
    assert after["weights.pt"] == before["weights.pt"]
    assert set(after) - set(before) <= {"posture.db-wal", "posture.db-shm"}
    assert after.get("posture.db-wal", b"") == b"", "the backup wrote into the live WAL"
    assert sorted(p.name for p in (tmp_path / "out").iterdir()) == ["posture.db", "weights.pt"]
    assert _rows(tmp_path / "out" / "posture.db") == ["settled"]


def test_symlinks_are_never_followed_out_of_the_directory(tmp_path, caplog):
    secret_dir = tmp_path / "elsewhere"
    secret_dir.mkdir()
    (secret_dir / "token.txt").write_text("do-not-copy", encoding="utf-8")
    src, dst = tmp_path / "workshop", tmp_path / "out"
    src.mkdir()
    (src / "garden.py").write_text("print('mine')\n", encoding="utf-8")
    os.symlink(secret_dir / "token.txt", src / "link_to_file")
    os.symlink(secret_dir, src / "link_to_dir", target_is_directory=True)
    os.symlink(src / "missing", src / "dangling")
    with caplog.at_level(logging.WARNING, logger=backup_module.logger.name):
        _copy_directory(src, dst)
    copied = sorted(str(p.relative_to(dst)) for p in dst.rglob("*"))
    assert copied == ["garden.py"], f"a symlink leaked into the snapshot: {copied}"
    assert not any(b"do-not-copy" in p.read_bytes() for p in dst.rglob("*") if p.is_file())
    assert "symlink" in caplog.text.lower(), "a skipped symlink must be visible in the log, not silent"


def _during_the_database_snapshot(monkeypatch, action):
    """Run ``action`` once, at the moment the copier snapshots a database.

    That moment is after the directory has been listed and before its plain
    files are copied, whichever way the copier does either: the window a
    concurrent writer has. Returns a list that becomes non-empty once it ran.
    """
    real = backup_module.backup_sqlite
    fired = []

    def racing(source, destination, **kwargs):
        if not fired:
            fired.append(True)
            action()
        return real(source, destination, **kwargs)

    monkeypatch.setattr(backup_module, "backup_sqlite", racing)
    return fired


def test_a_file_that_vanishes_mid_backup_does_not_abort_the_snapshot(tmp_path, monkeypatch, caplog):
    src, dst = tmp_path / "plastic", tmp_path / "out"
    src.mkdir()
    writer = _live_wal_db(src / "a_ledger.db", ["kept"])
    (src / "keep.pt").write_bytes(b"keep")
    (src / "checkpoint.pt.tmp").write_bytes(b"temp")
    fired = _during_the_database_snapshot(monkeypatch, (src / "checkpoint.pt.tmp").unlink)
    try:
        with caplog.at_level(logging.WARNING, logger=backup_module.logger.name):
            _copy_directory(src, dst)
    finally:
        writer.close()
    assert fired
    assert sorted(p.name for p in dst.iterdir()) == ["a_ledger.db", "keep.pt"]
    assert "checkpoint.pt.tmp" in caplog.text


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read anything")
def test_an_unreadable_file_still_fails_the_backup_loudly(tmp_path):
    """Only disappearance is forgiven. Any other failure to copy is a failed backup."""
    src = tmp_path / "plastic"
    src.mkdir()
    (src / "keep.pt").write_bytes(b"keep")
    (src / "locked.pt").write_bytes(b"locked")
    (src / "locked.pt").chmod(0o000)
    try:
        with pytest.raises(PermissionError):
            _copy_directory(src, tmp_path / "out")
    finally:
        (src / "locked.pt").chmod(0o600)


# ── cross-family audit, 2026-12-17: what SQLite refuses must not be lost ──────────


def _sealed_wal_database(tmp_path, name, notes):
    """A read-only directory holding ``name`` and ``name-wal`` but no ``-shm``:
    the shape SQLite cannot open read-only, because it may not create the -shm."""
    staging = tmp_path / "staging"
    staging.mkdir()
    writer = _live_wal_db(staging / name, notes)
    archive = tmp_path / "archive"
    shutil.copytree(staging, archive)
    writer.close()
    (archive / f"{name}-shm").unlink()
    for path in archive.iterdir():
        path.chmod(0o444)
    archive.chmod(0o555)
    return archive


def test_a_sealed_sqlite3_database_keeps_its_wal_when_sqlite_cannot_snapshot_it(tmp_path, caplog):
    """Reproduced by Codex: SQLite refused, the copier said it was copying the
    database "and its companions", and then dropped the ``.sqlite3-wal`` by
    suffix. The backup succeeded with none of the committed rows."""
    archive = _sealed_wal_database(tmp_path, "history.sqlite3", ["first", "second"])
    before = _listing(archive)
    try:
        with caplog.at_level(logging.WARNING, logger=backup_module.logger.name):
            _copy_directory(archive, tmp_path / "out")
        assert _listing(archive) == before
    finally:
        archive.chmod(0o755)
    assert _rows(tmp_path / "out" / "history.sqlite3") == ["first", "second"]


def test_a_sealed_chroma_database_does_not_abort_the_backup_or_lose_its_wal(tmp_path):
    """``chroma.sqlite3`` inside the sealed gestation archive is not the live
    store: it must be read without being opened for writing, and when SQLite
    refuses it is copied whole instead of failing the entire snapshot."""
    archive = _sealed_wal_database(tmp_path, "chroma.sqlite3", ["embedded"])
    before = _listing(archive)
    try:
        _copy_directory(archive, tmp_path / "out")
        assert _listing(archive) == before
    finally:
        archive.chmod(0o755)
    assert _rows(tmp_path / "out" / "chroma.sqlite3") == ["embedded"]


def test_an_orphan_wal_with_no_database_beside_it_is_still_copied(tmp_path):
    src = tmp_path / "state"
    src.mkdir()
    (src / "gone.sqlite3-wal").write_bytes(b"frames")
    _copy_directory(src, tmp_path / "out")
    assert (tmp_path / "out" / "gone.sqlite3-wal").read_bytes() == b"frames"


# ── cross-family audit, 2026-12-17: a link swapped in after the check ─────────────


def _snapshot_bytes(dst: Path) -> bytes:
    return b"".join(p.read_bytes() for p in sorted(dst.rglob("*")) if p.is_file())


def test_a_file_swapped_for_a_symlink_after_listing_is_not_followed(tmp_path, monkeypatch, caplog):
    """Reproduced by Codex and flagged by Claude: the copier checked for
    symlinks while listing and followed whatever was there when it copied."""
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (outside / "token.txt").write_text("do-not-copy", encoding="utf-8")
    src, dst = tmp_path / "workshop", tmp_path / "out"
    src.mkdir()
    writer = _live_wal_db(src / "a_ledger.db", ["kept"])
    (src / "notes.md").write_text("mine", encoding="utf-8")

    def swap():
        (src / "notes.md").unlink()
        os.symlink(outside / "token.txt", src / "notes.md")

    fired = _during_the_database_snapshot(monkeypatch, swap)
    try:
        with caplog.at_level(logging.WARNING, logger=backup_module.logger.name):
            _copy_directory(src, dst)
    finally:
        writer.close()
    assert fired
    assert b"do-not-copy" not in _snapshot_bytes(dst), "a file outside the directory was pulled into the snapshot"
    assert not (dst / "notes.md").exists()
    assert "notes.md" in caplog.text and "symlink" in caplog.text.lower()


def test_a_directory_swapped_for_a_symlink_after_listing_is_not_entered(tmp_path, monkeypatch):
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (outside / "notes.md").write_text("do-not-copy", encoding="utf-8")
    src, dst = tmp_path / "workshop", tmp_path / "out"
    (src / "sub").mkdir(parents=True)
    writer = _live_wal_db(src / "a_ledger.db", ["kept"])
    (src / "sub" / "notes.md").write_text("mine", encoding="utf-8")

    def swap():
        (src / "sub").rename(tmp_path / "moved_away")
        os.symlink(outside, src / "sub", target_is_directory=True)

    fired = _during_the_database_snapshot(monkeypatch, swap)
    try:
        _copy_directory(src, dst)
    finally:
        writer.close()
    assert fired
    assert b"do-not-copy" not in _snapshot_bytes(dst)


def test_a_database_swapped_for_a_symlink_is_not_snapshotted_from_outside(tmp_path, monkeypatch, caplog):
    """SQLite opens by path and follows links, so checking first is not enough:
    what it actually opened has to be the file that was checked."""
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    foreign = sqlite3.connect(outside / "cookies.db")
    foreign.execute("CREATE TABLE life (id INTEGER PRIMARY KEY, note TEXT)")
    foreign.execute("INSERT INTO life (note) VALUES ('do-not-copy')")
    foreign.commit()
    foreign.close()
    src, dst = tmp_path / "workshop", tmp_path / "out"
    src.mkdir()
    mine = sqlite3.connect(src / "inner.db")
    mine.execute("CREATE TABLE life (id INTEGER PRIMARY KEY, note TEXT)")
    mine.execute("INSERT INTO life (note) VALUES ('mine')")
    mine.commit()
    mine.close()

    real_connect = sqlite3.connect
    fired = []

    def racing_connect(database, *args, **kwargs):
        if not fired and "inner.db" in str(database):
            fired.append(True)
            (src / "inner.db").rename(tmp_path / "moved_away.db")
            os.symlink(outside / "cookies.db", src / "inner.db")
        return real_connect(database, *args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", racing_connect)
    with caplog.at_level(logging.WARNING, logger=backup_module.logger.name):
        _copy_directory(src, dst)
    monkeypatch.undo()
    assert fired
    assert b"do-not-copy" not in _snapshot_bytes(dst), "a database outside the directory was snapshotted"
    assert "inner.db" in caplog.text


def test_run_backup_records_one_verified_file_per_database_in_a_directory_entry(tmp_path):
    root, backups = tmp_path / "maez", tmp_path / "backups"
    (root / "memory" / "plastic").mkdir(parents=True)
    writer = _live_wal_db(root / "memory" / "plastic" / "recall_utility.db", ["a", "b"])
    try:
        result = run_backup(
            source_root=root, backup_root=backups, timestamp="2026-12-17T00-00-00",
            manifest={"entries": [{"type": "directory", "path": "memory/plastic", "required": True}]},
        )
    finally:
        writer.close()
    import hashlib
    import json

    snapshot = Path(result["snapshot_path"])
    recorded = {f["path"]: f for f in json.loads((snapshot / "manifest.json").read_text())["files"]}
    assert sorted(recorded) == ["memory/plastic/recall_utility.db"]
    copied = snapshot / "memory" / "plastic" / "recall_utility.db"
    assert recorded["memory/plastic/recall_utility.db"]["sha256"] == hashlib.sha256(copied.read_bytes()).hexdigest()
    assert _rows(copied) == ["a", "b"]


# ── cross-family audit, 2026-12-17: a directory and the record of what is tainted in it ──

_WORKSHOP_MANIFEST = {"entries": [
    {"type": "file", "path": "memory/.workshop_shared_taint", "required": False, "provenance_of": "memory/workshop",
     "whole_directory_marker": True},
    {"type": "file", "path": "memory/.workshop_taint.json", "required": False, "provenance_of": "memory/workshop"},
    {"type": "directory", "path": "memory/workshop", "required": True},
]}


def _workshop(tmp_path):
    root = tmp_path / "maez"
    (root / "memory" / "workshop").mkdir(parents=True)
    (root / "memory" / "workshop" / "garden.py").write_text("print('mine')\n", encoding="utf-8")
    return root


def _snapshot_taint(snapshot: Path):
    import json

    taint = snapshot / "memory" / ".workshop_taint.json"
    listed = json.loads(taint.read_text(encoding="utf-8")) if taint.exists() else None
    return listed, (snapshot / "memory" / ".workshop_shared_taint").exists()


def test_taint_recorded_after_the_inventory_was_taken_still_reaches_the_snapshot(tmp_path, monkeypatch):
    """Reproduced by Codex: the inventory is resolved once, up front. A taint
    record that did not exist yet was never copied, so the web-derived file it
    describes was restored as if Maez had written it unprompted."""
    import json

    root = _workshop(tmp_path)
    real_resolve = backup_module.resolve_inventory

    def resolve_then_maez_writes(*args, **kwargs):
        resolved = real_resolve(*args, **kwargs)
        # The workshop runtime publishes provenance first, then the content.
        (root / "memory" / ".workshop_taint.json").write_text(json.dumps(["from_web.md"]), encoding="utf-8")
        (root / "memory" / ".workshop_shared_taint").write_bytes(b"")
        (root / "memory" / "workshop" / "from_web.md").write_text("fetched", encoding="utf-8")
        return resolved

    monkeypatch.setattr(backup_module, "resolve_inventory", resolve_then_maez_writes)
    result = run_backup(source_root=root, backup_root=tmp_path / "backups",
                        timestamp="2026-12-17T00-00-00", manifest=_WORKSHOP_MANIFEST)
    snapshot = Path(result["snapshot_path"])
    assert (snapshot / "memory" / "workshop" / "from_web.md").exists()
    listed, shared = _snapshot_taint(snapshot)
    assert listed == ["from_web.md"] and shared, "a tainted file was backed up without its taint record"
    recorded = {f["path"] for f in json.loads((snapshot / "manifest.json").read_text())["files"]}
    assert {"memory/.workshop_taint.json", "memory/.workshop_shared_taint"} <= recorded


def test_taint_recorded_while_the_workshop_is_being_copied_is_not_left_stale(tmp_path, monkeypatch):
    """The taint file sorts before the directory it describes, so it used to be
    copied first and could be older than the files copied after it."""
    import json

    root = _workshop(tmp_path)
    (root / "memory" / ".workshop_taint.json").write_text("[]", encoding="utf-8")
    real_copy = backup_module._copy_directory
    calls = []

    def maez_writes_as_the_copy_starts(src, dst):
        if not calls:
            (root / "memory" / ".workshop_taint.json").write_text(json.dumps(["from_web.md"]), encoding="utf-8")
            (root / "memory" / "workshop" / "from_web.md").write_text("fetched", encoding="utf-8")
        calls.append(src)
        return real_copy(src, dst)

    monkeypatch.setattr(backup_module, "_copy_directory", maez_writes_as_the_copy_starts)
    result = run_backup(source_root=root, backup_root=tmp_path / "backups",
                        timestamp="2026-12-17T00-00-00", manifest=_WORKSHOP_MANIFEST)
    snapshot = Path(result["snapshot_path"])
    assert (snapshot / "memory" / "workshop" / "from_web.md").exists()
    assert _snapshot_taint(snapshot)[0] == ["from_web.md"]


def test_a_workshop_that_changes_under_the_copy_is_captured_again_as_a_matching_pair(tmp_path, monkeypatch):
    """Capturing the taint record after the directory is not enough when a file
    is rewritten clean in between: the tainted bytes would sit beside a record
    that no longer names them. The pair is taken again until nothing moved."""
    import json

    root = _workshop(tmp_path)
    page = root / "memory" / "workshop" / "page.md"
    page.write_text("fetched from the web", encoding="utf-8")
    (root / "memory" / ".workshop_taint.json").write_text(json.dumps(["page.md"]), encoding="utf-8")
    real_copy = backup_module._copy_directory
    calls = []

    def maez_rewrites_it_clean_after_the_copy(src, dst):
        real_copy(src, dst)
        if not calls:
            fresh = page.with_name(".page.md.tmp")
            fresh.write_text("rewritten by Maez", encoding="utf-8")
            fresh.replace(page)
            (root / "memory" / ".workshop_taint.json").write_text("[]", encoding="utf-8")
        calls.append(src)

    monkeypatch.setattr(backup_module, "_copy_directory", maez_rewrites_it_clean_after_the_copy)
    result = run_backup(source_root=root, backup_root=tmp_path / "backups",
                        timestamp="2026-12-17T00-00-00", manifest=_WORKSHOP_MANIFEST)
    snapshot = Path(result["snapshot_path"])
    content = (snapshot / "memory" / "workshop" / "page.md").read_text(encoding="utf-8")
    listed, _shared = _snapshot_taint(snapshot)
    assert (content, listed) == ("rewritten by Maez", []), "tainted bytes were stored beside a record that clears them"
    assert len(calls) == 2
    recorded = [f["path"] for f in json.loads((snapshot / "manifest.json").read_text())["files"]]
    assert len(recorded) == len(set(recorded)), "a file copied twice was recorded twice"


def test_a_taint_record_that_is_not_a_plain_file_fails_the_backup(tmp_path):
    """The record exists but cannot be copied as what it is. Publishing the
    workshop without it would present tainted files as clean."""
    root = _workshop(tmp_path)
    os.symlink(tmp_path / "nowhere", root / "memory" / ".workshop_shared_taint")
    with pytest.raises(backup_module.BackupInventoryError):
        run_backup(source_root=root, backup_root=tmp_path / "backups",
                   timestamp="2026-12-17T00-00-00", manifest=_WORKSHOP_MANIFEST)


def test_a_workshop_that_never_settles_is_still_backed_up_with_its_record_taken_last(tmp_path, monkeypatch, caplog):
    import json

    root = _workshop(tmp_path)
    real_copy = backup_module._copy_directory
    calls = []

    def maez_keeps_writing(src, dst):
        calls.append(src)
        (root / "memory" / ".workshop_taint.json").write_text(json.dumps([f"page{len(calls)}.md"]), encoding="utf-8")
        (root / "memory" / "workshop" / f"page{len(calls)}.md").write_text("fetched", encoding="utf-8")
        return real_copy(src, dst)

    monkeypatch.setattr(backup_module, "_copy_directory", maez_keeps_writing)
    with caplog.at_level(logging.WARNING, logger=backup_module.logger.name):
        result = run_backup(source_root=root, backup_root=tmp_path / "backups",
                            timestamp="2026-12-17T00-00-00", manifest=_WORKSHOP_MANIFEST)
    snapshot = Path(result["snapshot_path"])
    assert len(calls) == backup_module._PROVENANCE_ATTEMPTS, "the retry must be bounded"
    last = f"page{len(calls)}.md"
    assert (snapshot / "memory" / "workshop" / last).exists()
    assert _snapshot_taint(snapshot)[0] == [last]
    assert "kept changing" in caplog.text
    assert _snapshot_taint(snapshot)[1], "an unsettled workshop must restore as wholly tainted"


def test_a_taint_record_is_kept_even_when_its_workshop_is_not_in_the_backup(tmp_path):
    root = tmp_path / "maez"
    (root / "memory").mkdir(parents=True)
    (root / "memory" / "kept.txt").write_text("x", encoding="utf-8")
    (root / "memory" / ".workshop_shared_taint").write_bytes(b"")
    manifest = {"entries": [
        {"type": "file", "path": "memory/kept.txt", "required": True},
        {"type": "file", "path": "memory/.workshop_shared_taint", "required": False,
         "provenance_of": "memory/workshop"},
        {"type": "directory", "path": "memory/workshop", "required": False},
    ]}
    result = run_backup(source_root=root, backup_root=tmp_path / "backups",
                        timestamp="2026-12-17T00-00-00", manifest=manifest)
    assert (Path(result["snapshot_path"]) / "memory" / ".workshop_shared_taint").exists()


# ── second audit pass, 2026-12-17 ────────────────────────────────────


def test_an_ordinary_file_named_like_a_sqlite_companion_is_still_watched(tmp_path, monkeypatch):
    """``notes-journal`` is a workshop file, not SQLite's journal. Leaving every
    ``*-journal`` name out of the change check let it be rewritten clean under
    the copy without the pair being taken again."""
    import json

    root = _workshop(tmp_path)
    notes = root / "memory" / "workshop" / "notes-journal"
    notes.write_text("fetched from the web", encoding="utf-8")
    (root / "memory" / ".workshop_taint.json").write_text(json.dumps(["notes-journal"]), encoding="utf-8")
    real_copy = backup_module._copy_directory
    calls = []

    def maez_rewrites_it_clean_after_the_copy(src, dst):
        real_copy(src, dst)
        if not calls:
            fresh = notes.with_name(".notes-journal.tmp")
            fresh.write_text("rewritten by Maez", encoding="utf-8")
            fresh.replace(notes)
            (root / "memory" / ".workshop_taint.json").write_text("[]", encoding="utf-8")
        calls.append(src)

    monkeypatch.setattr(backup_module, "_copy_directory", maez_rewrites_it_clean_after_the_copy)
    result = run_backup(source_root=root, backup_root=tmp_path / "backups",
                        timestamp="2026-12-17T00-00-00", manifest=_WORKSHOP_MANIFEST)
    snapshot = Path(result["snapshot_path"])
    content = (snapshot / "memory" / "workshop" / "notes-journal").read_text(encoding="utf-8")
    assert (content, _snapshot_taint(snapshot)) == ("rewritten by Maez", ([], False))
    assert len(calls) == 2


def test_reading_a_database_for_the_backup_does_not_count_as_the_workshop_changing(tmp_path, monkeypatch):
    """The backup's own read of a WAL database at rest creates its -wal and
    -shm. That is not Maez writing, and must not cost a second capture or a
    conservative taint marker."""
    root = _workshop(tmp_path)
    (root / "memory" / "workshop" / "data").mkdir()
    con = sqlite3.connect(root / "memory" / "workshop" / "data" / "index.db")
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("CREATE TABLE life (id INTEGER PRIMARY KEY, note TEXT)")
    con.execute("INSERT INTO life (note) VALUES ('settled')")
    con.commit()
    con.close()
    real_copy = backup_module._copy_directory
    calls = []

    def counting(src, dst):
        calls.append(src)
        return real_copy(src, dst)

    monkeypatch.setattr(backup_module, "_copy_directory", counting)
    result = run_backup(source_root=root, backup_root=tmp_path / "backups",
                        timestamp="2026-12-17T00-00-00", manifest=_WORKSHOP_MANIFEST)
    snapshot = Path(result["snapshot_path"])
    assert len(calls) == 1
    assert _snapshot_taint(snapshot) == (None, False)
    assert _rows(snapshot / "memory" / "workshop" / "data" / "index.db") == ["settled"]


def _laundering_workshop(tmp_path, monkeypatch):
    """Every capture copies web-derived bytes, after which Maez rewrites the
    file clean and clears its taint record. No capture ever settles, and the
    last one holds tainted bytes beside a record that says nothing is tainted."""
    import json

    root = _workshop(tmp_path)
    page = root / "memory" / "workshop" / "page.md"
    taint = root / "memory" / ".workshop_taint.json"
    real_copy = backup_module._copy_directory
    calls = []

    def churn(src, dst):
        calls.append(src)
        taint.write_text(json.dumps(["page.md"]), encoding="utf-8")
        page.write_text(f"fetched from the web {len(calls)}", encoding="utf-8")
        real_copy(src, dst)
        page.write_text("rewritten by Maez", encoding="utf-8")
        taint.write_text("[]", encoding="utf-8")

    monkeypatch.setattr(backup_module, "_copy_directory", churn)
    return root, calls


def test_an_unsettled_workshop_is_published_as_wholly_tainted_never_as_clean(tmp_path, monkeypatch, caplog):
    import json

    root, calls = _laundering_workshop(tmp_path, monkeypatch)
    assert not (root / "memory" / ".workshop_shared_taint").exists()
    with caplog.at_level(logging.WARNING, logger=backup_module.logger.name):
        result = run_backup(source_root=root, backup_root=tmp_path / "backups",
                            timestamp="2026-12-17T00-00-00", manifest=_WORKSHOP_MANIFEST)
    snapshot = Path(result["snapshot_path"])
    assert len(calls) == backup_module._PROVENANCE_ATTEMPTS
    assert "fetched from the web" in (snapshot / "memory" / "workshop" / "page.md").read_text(encoding="utf-8")
    listed, shared = _snapshot_taint(snapshot)
    assert listed == []          # the per-file record really was cleared when it was captured
    assert shared, "web-derived bytes were published beside a record that clears them"
    assert (snapshot / "memory" / ".workshop_shared_taint").read_bytes() == b""
    assert not (root / "memory" / ".workshop_shared_taint").exists(), "the marker belongs to the snapshot only"
    recorded = {f["path"]: f for f in json.loads((snapshot / "manifest.json").read_text())["files"]}
    assert recorded["memory/.workshop_shared_taint"]["source_type"] == "conservative_marker", \
        "a file the backup wrote itself must not be recorded as a copy"
    assert "wholly tainted" in caplog.text


def test_an_unsettled_directory_with_no_whole_directory_marker_fails_the_backup(tmp_path, monkeypatch):
    root, _calls = _laundering_workshop(tmp_path, monkeypatch)
    manifest = {"entries": [
        {"type": "file", "path": "memory/.workshop_taint.json", "required": False, "provenance_of": "memory/workshop"},
        {"type": "directory", "path": "memory/workshop", "required": True},
    ]}
    with pytest.raises(backup_module.BackupInventoryError):
        run_backup(source_root=root, backup_root=tmp_path / "backups",
                   timestamp="2026-12-17T00-00-00", manifest=manifest)
    assert not (tmp_path / "backups" / "2026-12-17T00-00-00").exists(), "nothing unverifiable may be finalized"


def test_plastic_backup_skips_codex_credentials_but_keeps_usage(tmp_path):
    from scripts.backup.inventory import load_default_manifest

    root = tmp_path / "maez"
    plastic = root / "memory/plastic"
    home = plastic / "codex_home"
    home.mkdir(parents=True)
    (home / "auth.json").write_text("dummy credentials")
    (home / "installation_id").write_text("fixture")
    (plastic / "frontier_allowance.sqlite3").write_text("fixture-ledger")
    entry = next(e for e in load_default_manifest()["entries"] if e["path"] == "memory/plastic")
    result = run_backup(source_root=root, backup_root=tmp_path / "backups", manifest={"entries": [entry]})
    copied = Path(result["snapshot_path"]) / "memory/plastic"
    assert not (copied / "codex_home").exists()
    assert (copied / "frontier_allowance.sqlite3").read_text() == "fixture-ledger"
