# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Hardware-failure backup driver (Decision 22 v1).

Implements the v1 spec from the 2026-04-30 design conversation:

- One backup inventory file as source of truth (``inventory.py``).
- SQLite databases backed up via ``sqlite3.Connection.backup`` (NOT
  rsync of live files — would corrupt under WAL).
- Atomic snapshot staging: builds under
  ``$BACKUP_ROOT/.in-progress/<timestamp>/``, renames to
  ``$BACKUP_ROOT/<timestamp>/`` only on success.
- Manifest with sha256 of every backed-up file, written before the
  rename so corruption can be detected at restore time.
- ``logs/last_backup.json`` updated for owner observability.

Chroma consistency note for v1: the backup runs against live files.
Chroma uses SQLite (covered by the SQLite-safe path) plus binary
HNSW indexes (rsync'd as files). Restore reopens them; if they're
inconsistent, restore fails and falls back to the previous snapshot.
The owner is expected to briefly stop the daemon for the highest
covenant load (manual run before risky ops); the 6h cadence accepts
that 6h of lived state can replay if a snapshot was caught mid-write.
"""

from __future__ import annotations

import errno
import hashlib
import json
import logging
import os
import shutil
import sqlite3
import stat
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote

from scripts.backup.inventory import (
    BackupInventoryError,
    load_default_manifest,
    resolve_inventory,
)

logger = logging.getLogger(__name__)

_BACKUP_VERSION = 1
_DEFAULT_TIMESTAMP_FMT = "%Y-%m-%dT%H-%M-%S"


# ── path helpers ────────────────────────────────────────────────────


def _staging_path(backup_root: Path, timestamp: str) -> Path:
    return backup_root / ".in-progress" / timestamp


def _final_path(backup_root: Path, timestamp: str) -> Path:
    return backup_root / timestamp


def _now_timestamp() -> str:
    return datetime.now(timezone.utc).strftime(_DEFAULT_TIMESTAMP_FMT)


def _git_commit() -> str:
    """Best-effort current commit hash. Returns empty string on
    failure; the manifest still works without it."""
    import subprocess

    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=Path(__file__).resolve().parent.parent.parent,
            capture_output=True, text=True, timeout=5, check=False,
        )
        if result.returncode == 0:
            return result.stdout.strip()
    except Exception:
        pass
    return ""


def _sha256_of_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(64 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


# ── SQLite-safe backup ──────────────────────────────────────────────


def backup_sqlite(
    src: Path,
    dst: Path,
    *,
    read_only: bool = False,
    opened_ok: Callable[[], None] | None = None,
) -> None:
    """Use SQLite's online backup API to copy ``src`` to ``dst``.

    This is safe under concurrent writes: SQLite's backup() acquires
    appropriate page-level locks and produces a consistent snapshot.
    rsync of a live SQLite file in WAL mode would capture an
    inconsistent state; this is the only correct path.

    ``read_only`` opens the source with ``mode=ro`` so the copy cannot
    change it. Directory entries use it: they may hold sealed archives.
    The path is handed to SQLite as written, never resolved here.

    ``opened_ok`` is called after the pages are copied, while the source
    connection is still open. SQLite opens by path and follows symlinks, so
    a caller that cannot trust the directory uses it to check what SQLite
    really has open, and raises to reject the copy.
    """
    dst.parent.mkdir(parents=True, exist_ok=True)
    if read_only:
        src_con = sqlite3.connect(f"file:{quote(os.path.abspath(src))}?mode=ro", uri=True)
    else:
        src_con = sqlite3.connect(str(src))
    try:
        dst_con = sqlite3.connect(str(dst))
        try:
            src_con.backup(dst_con)
        finally:
            dst_con.close()
        if opened_ok is not None:
            opened_ok()
    finally:
        src_con.close()


# ── per-entry copy logic ────────────────────────────────────────────


def _copy_file(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)


# SQLite filenames we must route through sqlite3 .backup() even
# when they appear INSIDE a directory entry. Chroma stores its
# core state at memory/db/chroma.sqlite3; flat-copying a live
# WAL-mode SQLite file can capture an inconsistent state Chroma
# refuses to reopen. Both audits flagged this as the single
# biggest correctness gap in the v1 design.
_SQLITE_FILENAMES_INSIDE_DIRS: frozenset[str] = frozenset({
    "chroma.sqlite3",
})

# Every SQLite database file begins with these 16 bytes
# (https://www.sqlite.org/fileformat.html#the_database_header). Recognising
# a database by content rather than by name or suffix means a new store
# inside a backed-up directory is handled correctly without anyone
# remembering to list it.
_SQLITE_MAGIC = b"SQLite format 3\x00"
# Companions SQLite keeps beside a database that is, or was, being written.
_SQLITE_SIDECAR_SUFFIXES: tuple[str, ...] = ("-wal", "-shm", "-journal")


# Every open inside a backed-up directory refuses a symlink in the final
# component and is made relative to a directory descriptor that was itself
# opened that way. A link swapped in after the listing therefore cannot
# redirect a copy: there is no moment at which a name is looked up again
# through a path Maez's own code could have changed.
_OPEN_FILE_NOFOLLOW = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
_OPEN_DIR_NOFOLLOW = os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY | os.O_CLOEXEC
# O_NOFOLLOW on a symlink: ELOOP on Linux, EMLINK on some BSDs. With
# O_DIRECTORY as well, Linux may answer ENOTDIR instead.
_SYMLINK_ERRNOS = (errno.ELOOP, errno.EMLINK)

_WARN_SYMLINK = "backup: symlink not followed and not copied: %s"
_WARN_VANISHED = "backup: file vanished before it could be copied, skipped: %s"


class BackupSourceNotVerified(RuntimeError):
    """SQLite did not open exactly the database file that was checked."""


def _open_regular_nofollow(dir_fd: int, name: str, label: Path) -> int | None:
    """Open ``name`` inside ``dir_fd`` for reading, or log why not and return None.

    Never follows a symlink. Returns a descriptor only for a regular file.
    A file that vanished or turned into a link is skipped with a warning;
    any other failure (unreadable, I/O error) is raised and fails the backup.
    """
    try:
        fd = os.open(name, _OPEN_FILE_NOFOLLOW, dir_fd=dir_fd)
    except FileNotFoundError:
        logger.warning(_WARN_VANISHED, label)
        return None
    except OSError as exc:
        if exc.errno in _SYMLINK_ERRNOS:
            logger.warning(_WARN_SYMLINK, label)
            return None
        raise
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        logger.warning("backup: no longer a regular file, not copied: %s", label)
        return None
    return fd


def _copy_from_fd(fd: int, dst_path: Path) -> None:
    """Byte-copy an already-open regular file, keeping its mode and times."""
    info = os.fstat(fd)
    os.lseek(fd, 0, os.SEEK_SET)
    with open(dst_path, "wb") as out:
        while chunk := os.read(fd, 1 << 20):
            out.write(chunk)
    os.chmod(dst_path, stat.S_IMODE(info.st_mode))
    os.utime(dst_path, ns=(info.st_atime_ns, info.st_mtime_ns))


def _open_fd_identities() -> dict[int, tuple[int, int]] | None:
    """(device, inode) of every descriptor this process holds; None if it cannot be listed."""
    for listing in ("/proc/self/fd", "/dev/fd"):
        try:
            numbers = os.listdir(listing)
        except OSError:
            continue
        held = {}
        for number in numbers:
            try:
                info = os.fstat(int(number))
            except (OSError, ValueError):
                continue   # the descriptor used for the listing itself, already closed
            held[int(number)] = (info.st_dev, info.st_ino)
        return held
    return None


def _snapshot_database_in_dir(
    dir_fd: int, dir_path: Path, name: str, fd: int, dst_path: Path, *, read_only: bool,
) -> None:
    """Snapshot ``dir_path/name`` through SQLite and prove SQLite read the right file.

    ``fd`` is the database, already opened without following a link. SQLite
    takes a path, resolves symlinks in it, and offers no way to forbid that,
    so the path cannot be made safe. What can be checked is the result:
    every file SQLite opened for this connection must be the checked
    database itself or a regular ``-wal`` / ``-shm`` / ``-journal`` file
    sitting beside it. Anything else raises ``BackupSourceNotVerified`` and
    the caller discards the copy.
    """
    info = os.fstat(fd)
    database = (info.st_dev, info.st_ino)
    held_before = _open_fd_identities()

    def opened_ok() -> None:
        allowed = {database}
        for suffix in _SQLITE_SIDECAR_SUFFIXES:
            try:
                beside = os.stat(name + suffix, dir_fd=dir_fd, follow_symlinks=False)
            except OSError:
                continue
            if stat.S_ISREG(beside.st_mode):
                allowed.add((beside.st_dev, beside.st_ino))
        held_now = _open_fd_identities()
        if held_before is None or held_now is None:
            # No descriptor table to inspect: the weaker check that the name
            # still is the file that was opened.
            try:
                current = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
            except OSError as exc:
                raise BackupSourceNotVerified(f"{name}: {exc}") from exc
            if (current.st_dev, current.st_ino) != database or not stat.S_ISREG(current.st_mode):
                raise BackupSourceNotVerified(f"{name} was replaced while it was being snapshotted")
            return
        opened = {ident for number, ident in held_now.items() if held_before.get(number) != ident}
        if database not in opened or not opened <= allowed:
            raise BackupSourceNotVerified(
                f"{name}: SQLite opened something other than the checked database and its companions"
            )

    backup_sqlite(dir_path / name, dst_path, read_only=read_only, opened_ok=opened_ok)


def _writable_in(dir_fd: int, name: str) -> bool:
    """Could this process write ``name``? Only chooses HOW it is copied, never whether."""
    try:
        return os.access(name, os.W_OK, dir_fd=dir_fd)
    except (OSError, NotImplementedError):
        return False


def _lexists_in(dir_fd: int, name: str) -> bool:
    try:
        os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
    except OSError:
        return False
    return True


def _copy_directory(src: Path, dst: Path, *, exclude_children=()) -> None:
    """Copy a directory tree without changing it and without leaving it.

    * Nothing is ever read through a symlink. The tree is walked with
      directory descriptors and every file is opened ``O_NOFOLLOW`` relative
      to one, so the rule holds even when a file or a directory is swapped
      for a link between being listed and being copied. A link is logged and
      skipped. (``src`` itself is the path the manifest names and is opened
      as given.)
    * A SQLite database that could be written while it is being copied is
      snapshotted through SQLite's online backup API from a read-only
      connection: one that has a ``-wal`` / ``-shm`` / ``-journal``
      companion (being written, or left mid-write), and one that is
      writable even though it is at rest right now. The copy is one
      consistent, self-contained file that includes what was still in the
      WAL, and its companions are not copied. The read-only connection
      never rewrites the database; for a WAL-mode database at rest SQLite
      does leave an empty ``-wal`` and a ``-shm`` beside it, which its next
      ordinary close removes.
    * If SQLite cannot take that snapshot, or did not open exactly the file
      that was checked, the database is byte-copied instead and so is every
      companion beside it, and a warning names it. A companion is left out
      of the copy only when its database really was snapshotted.
    * A SQLite database that is at rest and not writable (a sealed
      archive) is byte-copied. No connection is opened on it, so nothing
      can appear beside it.
    * ``chroma.sqlite3`` always goes through the backup API. The live,
      writable store is strict as before: a failure there fails the backup.
      A read-only one (inside a sealed archive) is opened read-only and
      falls back to a byte copy with its companions like any other.
    * A file that disappears between listing and copying is skipped and
      logged. Any other failure to copy fails the backup.
    """
    if dst.exists():
        shutil.rmtree(dst)
    dst.mkdir(parents=True, exist_ok=True)
    root_fd = os.open(src, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        _copy_directory_fd(root_fd, src, dst, exclude_children=exclude_children)
    finally:
        os.close(root_fd)


def _copy_directory_fd(dir_fd: int, dir_path: Path, dst_dir: Path, *, exclude_children=()) -> None:
    """Copy one directory level; ``dir_path`` names it for SQLite and for the log."""
    regular: list[str] = []
    subdirectories: list[str] = []
    for name in sorted(os.listdir(dir_fd)):
        if name in exclude_children:
            continue  # Never stage host-local credentials, even temporarily.
        try:
            info = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
        except FileNotFoundError:
            logger.warning(_WARN_VANISHED, dir_path / name)
            continue
        if stat.S_ISLNK(info.st_mode):
            logger.warning(_WARN_SYMLINK, dir_path / name)
        elif stat.S_ISDIR(info.st_mode):
            subdirectories.append(name)
        elif stat.S_ISREG(info.st_mode):
            regular.append(name)
        # Sockets, pipes and devices are not state and were never copied.

    # Databases before companions, so it is known which companions a snapshot made redundant.
    companions = {n for n in regular
                  if n.endswith(_SQLITE_SIDECAR_SUFFIXES) and n not in _SQLITE_FILENAMES_INSIDE_DIRS}
    snapshotted: set[str] = set()
    for name in regular:
        if name in companions:
            continue
        fd = _open_regular_nofollow(dir_fd, name, dir_path / name)
        if fd is None:
            continue
        try:
            if _should_snapshot(dir_fd, name, fd):
                strict = name in _SQLITE_FILENAMES_INSIDE_DIRS and _writable_in(dir_fd, name)
                try:
                    _snapshot_database_in_dir(
                        dir_fd, dir_path, name, fd, dst_dir / name, read_only=not strict,
                    )
                    snapshotted.add(name)
                    continue
                except (sqlite3.Error, BackupSourceNotVerified) as exc:
                    (dst_dir / name).unlink(missing_ok=True)
                    if strict:
                        raise
                    logger.warning(
                        "backup: %s could not be snapshotted through SQLite (%s); "
                        "copying it and its companions byte for byte instead", dir_path / name, exc,
                    )
            _copy_from_fd(fd, dst_dir / name)
        finally:
            os.close(fd)

    for name in sorted(companions):
        if any(name.endswith(suffix) and name[: -len(suffix)] in snapshotted
               for suffix in _SQLITE_SIDECAR_SUFFIXES):
            continue   # the snapshot of its database already holds what it held
        fd = _open_regular_nofollow(dir_fd, name, dir_path / name)
        if fd is None:
            continue
        try:
            _copy_from_fd(fd, dst_dir / name)
        finally:
            os.close(fd)

    for name in subdirectories:
        try:
            sub_fd = os.open(name, _OPEN_DIR_NOFOLLOW, dir_fd=dir_fd)
        except FileNotFoundError:
            logger.warning(_WARN_VANISHED, dir_path / name)
            continue
        except OSError as exc:
            if exc.errno in _SYMLINK_ERRNOS or exc.errno == errno.ENOTDIR:
                logger.warning(_WARN_SYMLINK, dir_path / name)
                continue
            raise
        try:
            (dst_dir / name).mkdir(exist_ok=True)
            _copy_directory_fd(sub_fd, dir_path / name, dst_dir / name)
        finally:
            os.close(sub_fd)


def _should_snapshot(dir_fd: int, name: str, fd: int) -> bool:
    if name in _SQLITE_FILENAMES_INSIDE_DIRS:
        return True
    if os.pread(fd, len(_SQLITE_MAGIC), 0) != _SQLITE_MAGIC:
        return False
    return _writable_in(dir_fd, name) or any(
        _lexists_in(dir_fd, name + suffix) for suffix in _SQLITE_SIDECAR_SUFFIXES
    )


# ── a directory and the record that describes it ────────────────────


def _whole_directory_markers(manifest: dict) -> set[str]:
    """Paths of provenance files flagged ``whole_directory_marker`` in the manifest."""
    return {
        str(entry["path"]) for entry in manifest.get("entries") or []
        if isinstance(entry, dict) and entry.get("provenance_of") and entry.get("whole_directory_marker")
    }


def _provenance_entries(manifest: dict) -> dict[str, list[str]]:
    """``{directory entry path: [paths of the files that describe it]}``."""
    described: dict[str, list[str]] = {}
    for entry in manifest.get("entries") or []:
        if not isinstance(entry, dict) or not entry.get("provenance_of"):
            continue
        if entry.get("type") != "file":
            raise BackupInventoryError(
                f"manifest entry {entry.get('path')!r}: provenance_of is only supported on 'file' entries"
            )
        described.setdefault(str(entry["provenance_of"]), []).append(str(entry["path"]))
    return described

# How many times a directory and its provenance files are captured again
# when the directory changed during the capture, before the last one is kept.
_PROVENANCE_ATTEMPTS = 4


def _tree_stamp(root: Path) -> frozenset:
    """What is in ``root`` right now, cheaply: identity, size and times of every entry.

    ``ctime`` is included because code running inside a directory can set a
    file's mtime but not its ctime.

    Two things the backup causes itself are left out, because reading a
    database is what produces them: a ``-wal`` / ``-shm`` / ``-journal`` that
    really is the companion of a SQLite database beside it, and a
    directory's own times (they move when such a companion appears). An
    ordinary file that merely ends in ``-journal`` is watched like any other,
    and a file added to or removed from a directory still shows up as itself.
    """
    stamp = set()
    for current, directories, files in os.walk(root):
        for name in directories:
            path = os.path.join(current, name)
            try:
                info = os.lstat(path)
            except FileNotFoundError:
                continue
            stamp.add((os.path.relpath(path, root), info.st_mode, info.st_ino))
        for name in files:
            path = os.path.join(current, name)
            if _is_companion_of_a_database(path):
                continue
            try:
                info = os.lstat(path)
            except FileNotFoundError:
                continue
            stamp.add((
                os.path.relpath(path, root), info.st_mode, info.st_ino,
                info.st_size, info.st_mtime_ns, info.st_ctime_ns,
            ))
    return frozenset(stamp)


def _is_companion_of_a_database(path: str) -> bool:
    """True only for ``X-wal`` / ``X-shm`` / ``X-journal`` where ``X`` is a SQLite file beside it."""
    for suffix in _SQLITE_SIDECAR_SUFFIXES:
        if not path.endswith(suffix):
            continue
        try:
            fd = os.open(path[: -len(suffix)], _OPEN_FILE_NOFOLLOW)
        except OSError:
            return False
        try:
            return (
                stat.S_ISREG(os.fstat(fd).st_mode)
                and os.pread(fd, len(_SQLITE_MAGIC), 0) == _SQLITE_MAGIC
            )
        except OSError:
            return False
        finally:
            os.close(fd)
    return False


def _capture_provenance_file(src: Path, dst: Path) -> bool:
    """Copy a provenance file as it is NOW. True if it exists and was copied.

    It is looked for at this moment, not at inventory time: a taint record
    that did not exist when the backup started still belongs with the files
    it describes. Something at that path which is not a plain file cannot be
    copied as what it is, and the directory may not be published without it.
    """
    dst.unlink(missing_ok=True)
    try:
        info = os.lstat(src)
    except FileNotFoundError:
        return False
    if not stat.S_ISREG(info.st_mode):
        raise BackupInventoryError(
            f"provenance file {src} exists but is not a regular file; "
            "refusing to back up what it describes without it"
        )
    parent_fd = os.open(src.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        fd = _open_regular_nofollow(parent_fd, src.name, src)
        if fd is None:
            return False
        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            _copy_from_fd(fd, dst)
        finally:
            os.close(fd)
    finally:
        os.close(parent_fd)
    return True


def _copy_directory_with_provenance(
    src: Path,
    dst: Path,
    provenance: list[tuple[Path, Path]],
    *,
    whole_directory_marker: Path | None = None,
) -> list[tuple[Path, str]]:
    """Copy ``src`` and then the files that say where its contents came from.

    The workshop runtime publishes a taint record BEFORE it writes the
    tainted content (core/self_dev/workshop_runtime.py), so a record taken
    after the directory always covers what the directory copy holds. The one
    way that breaks is a file rewritten clean, and its record cleared, in
    between. So the directory is stamped before the copy and again after the
    records are taken, and the pair is captured again if anything in it moved.

    If it never settles, which contents are tainted cannot be established,
    and the snapshot may not present them as clean. ``whole_directory_marker``
    is the snapshot path of the provenance file whose mere existence taints
    everything in the directory (the manifest flags it): it is written empty
    into the snapshot, never into the source, so the directory restores as
    wholly tainted. With no such marker configured the backup fails.

    Returns ``(snapshot path, source_type)`` for each provenance file in the
    snapshot. A marker this function wrote itself is ``conservative_marker``,
    so the snapshot's own manifest never records it as a copy.
    """
    captured: list[Path] = []
    for attempt in range(1, _PROVENANCE_ATTEMPTS + 1):
        before = _tree_stamp(src)
        _copy_directory(src, dst)
        captured = [d for s, d in provenance if _capture_provenance_file(s, d)]
        if _tree_stamp(src) == before:
            return [(d, "file") for d in captured]
        logger.info(
            "backup: %s changed while it was being copied (capture %d of %d); "
            "taking it and its provenance files again", src, attempt, _PROVENANCE_ATTEMPTS,
        )
    if whole_directory_marker is None:
        raise BackupInventoryError(
            f"{src} kept changing across {_PROVENANCE_ATTEMPTS} captures and no "
            "whole_directory_marker is configured for it; refusing to publish contents "
            "whose provenance could not be matched to them"
        )
    recorded = [(d, "file") for d in captured]
    if whole_directory_marker not in captured:
        whole_directory_marker.parent.mkdir(parents=True, exist_ok=True)
        os.close(os.open(whole_directory_marker, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        recorded.append((whole_directory_marker, "conservative_marker"))
    logger.warning(
        "backup: %s kept changing across %d captures, so which of its contents are tainted "
        "could not be established. The last capture is kept and the snapshot marks it wholly "
        "tainted (%s).", src, _PROVENANCE_ATTEMPTS, whole_directory_marker.name,
    )
    return recorded


def _walk_files(path: Path) -> list[Path]:
    if path.is_file():
        return [path]
    out: list[Path] = []
    for p in path.rglob("*"):
        if p.is_file():
            out.append(p)
    return out


# ── main backup driver ─────────────────────────────────────────────


def run_backup(
    *,
    source_root: Path | str,
    backup_root: Path | str,
    manifest: dict | None = None,
    include_secrets: bool = False,
    timestamp: str | None = None,
) -> dict:
    """Build a backup snapshot atomically under ``backup_root``.

    Returns a dict describing the result with ``snapshot_path``,
    ``timestamp``, ``status``, ``duration_seconds``, ``byte_count``.
    Raises if any required entry is missing, if the SQLite backup
    fails, or if the manifest write fails. On exception the partial
    snapshot is left under ``.in-progress/<timestamp>/`` for the
    operator to inspect; ``<timestamp>/`` (the final path) is never
    created on failure.
    """
    src_root = Path(source_root).resolve()
    bk_root = Path(backup_root).resolve()
    if manifest is None:
        manifest = load_default_manifest()
    ts = timestamp or _now_timestamp()
    staging = _staging_path(bk_root, ts)
    final = _final_path(bk_root, ts)

    started = time.monotonic()
    log_status = "failure"
    log_error = ""
    snapshot_size = 0

    try:
        # Validate inventory before touching disk.
        resolved = resolve_inventory(
            manifest, src_root, include_secrets=include_secrets,
        )
        if not resolved:
            raise BackupInventoryError(
                "backup inventory resolved zero paths; refusing successful empty backup"
            )

        staging.mkdir(parents=True, exist_ok=True)

        # An entry marked ``provenance_of: <directory entry>`` records where
        # that directory's contents came from (the workshop's web-taint
        # files). It is not copied in manifest order, and not from the
        # inventory taken above: it is captured after its directory, as it
        # is at that moment, so a file can never be backed up ahead of the
        # record that says it is tainted.
        provenance_for = _provenance_entries(manifest)
        whole_directory_markers = _whole_directory_markers(manifest)

        # Per-entry copy. Track manifest entries as we go.
        manifest_files: list[dict[str, Any]] = []

        def record(dst: Path, etype: str) -> None:
            # Manifest entries: walk the destination tree to capture
            # one record per actual file (directories expand here).
            nonlocal snapshot_size
            for f in _walk_files(dst):
                rel_f = f.relative_to(staging)
                size = f.stat().st_size
                manifest_files.append({
                    "path": str(rel_f),
                    "size": size,
                    "sha256": _sha256_of_file(f),
                    "source_type": etype,
                })
                snapshot_size += size

        captured_with_directory: set[str] = set()
        for entry in resolved:
            etype = entry["type"]
            if entry.get("provenance_of"):
                continue   # captured with, or after, the directory it describes
            for src in entry["resolved_paths"]:
                rel = src.relative_to(src_root)
                dst = staging / rel
                described_by = provenance_for.get(entry["path"], []) if etype == "directory" else []
                if etype == "sqlite_db":
                    backup_sqlite(src, dst)
                elif described_by:
                    captured_with_directory.update(described_by)
                    marker = next((r for r in described_by if r in whole_directory_markers), None)
                    for late, late_type in _copy_directory_with_provenance(
                        src, dst, [(src_root / r, staging / r) for r in described_by],
                        whole_directory_marker=staging / marker if marker else None,
                    ):
                        record(late, late_type)
                elif etype == "directory":
                    _copy_directory(src, dst, exclude_children=entry.get("exclude_children", ()))
                elif etype in {"file", "secret_file"}:
                    _copy_file(src, dst)
                elif etype == "glob":
                    _copy_file(src, dst)
                else:  # pragma: no cover — guarded by inventory validation
                    raise BackupInventoryError(
                        f"unknown type {etype!r} reached backup driver"
                    )
                record(dst, etype)

        # Provenance whose directory was not part of this backup (absent, or
        # not a directory entry) is still state: take it now, last.
        for rels in provenance_for.values():
            for rel in rels:
                if rel not in captured_with_directory and _capture_provenance_file(
                    src_root / rel, staging / rel,
                ):
                    record(staging / rel, "file")

        # Manifest.
        manifest_doc = {
            "backup_version": _BACKUP_VERSION,
            "timestamp": ts,
            "source_root": str(src_root),
            "git_commit": _git_commit(),
            "include_secrets": include_secrets,
            "secret_warning": manifest.get("secret_warning", ""),
            "files": manifest_files,
        }
        (staging / "manifest.json").write_text(
            json.dumps(manifest_doc, indent=2, sort_keys=True),
            encoding="utf-8",
        )

        # Atomic rename to the final destination. If this ever becomes
        # cross-device, fail loudly instead of publishing a non-atomic
        # finalized snapshot that could masquerade as covenant-safe.
        final.parent.mkdir(parents=True, exist_ok=True)
        staging.rename(final)
        log_status = "success"
    except Exception as e:
        log_error = f"{type(e).__name__}: {e}"
        raise
    finally:
        elapsed = time.monotonic() - started
        _update_last_backup_log(
            source_root=src_root,
            status=log_status,
            timestamp=ts,
            snapshot_path=final if log_status == "success" else staging,
            duration_seconds=elapsed,
            byte_count=snapshot_size,
            error=log_error,
        )

    return {
        "status": log_status,
        "timestamp": ts,
        "snapshot_path": final,
        "duration_seconds": elapsed,
        "byte_count": snapshot_size,
    }


def _update_last_backup_log(
    *,
    source_root: Path,
    status: str,
    timestamp: str,
    snapshot_path: Path,
    duration_seconds: float,
    byte_count: int,
    error: str,
) -> None:
    """Owner observability: a single JSON file the cockpit can read
    to display latest-backup state. Best-effort — log write failures
    must not mask the actual backup failure (if any)."""
    try:
        log_dir = source_root / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        log_path = log_dir / "last_backup.json"
        log_path.write_text(
            json.dumps({
                "status": status,
                "timestamp": timestamp,
                "snapshot_path": str(snapshot_path),
                "duration_seconds": round(duration_seconds, 3),
                "byte_count": byte_count,
                "git_commit": _git_commit(),
                "error": error,
            }, indent=2),
            encoding="utf-8",
        )
    except Exception as e:  # pragma: no cover — observability best-effort
        logger.warning(
            "last_backup.json write failed (ignored): %s", e,
        )


__all__ = [
    "backup_sqlite",
    "run_backup",
    "_staging_path",
    "_final_path",
]
