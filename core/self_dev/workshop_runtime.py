# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Maez's self-owned Workshop runtime & persisted WakeScheduleStore (Pass 4).

Gives Maez genuine hands — persistent files, arbitrary code execution inside an
airtight Linux `bwrap` sandbox, and self-scheduled wakeups — while enforcing
physical survival boundaries:
- Allowlisted minimal root mounts ONLY (never `--ro-bind / /`, zero visibility
  into `/home/rohit`, `config/.env`, `~/.ssh`, or `memory/` outside workshop).
- Strictly offline execution (`--unshare-all --cap-drop ALL`); browsing happens
  through `web_search` / `fetch_url` with untrusted provenance.
- True `dir_fd` (`O_NOFOLLOW | O_DIRECTORY`) directory-relative file operations
  (eliminates symlink TOCTOU races), live filesystem reserves, and
  revision snapshots + web-taint manifest stored OUTSIDE the bind-mounted root
  so sandboxed code can never tamper with or symlink-redirect host metadata.
- Bounded 64 KiB incremental stdout/stderr capture, shared cgroup and
  host-derived file-size and address limits, 30s default timeout (max 60s), and instant
  `os.killpg` cancellation on `cancel_event` (used by `BrainPreempted`).
- Fail-closed if `bwrap` is unavailable — NEVER falls back to unsandboxed host
  execution.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, replace
import errno
import fcntl
import hashlib
from itertools import islice
import json
import logging
import os
from pathlib import Path
import re
import selectors
import shutil
import signal
import sqlite3
import stat
import subprocess
import sys
import threading
import time
import uuid

from core.self_dev import workshop_scope

logger = logging.getLogger("maez.workshop")

try:
    from core import paths as _paths

    DEFAULT_WORKSHOP_DIR = _paths.memory_dir() / "workshop"
    DEFAULT_WAKES_DB = _paths.memory_dir() / "workshop_wakes.db"
except Exception:
    _ROOT_FALLBACK = Path(__file__).resolve().parents[2]
    DEFAULT_WORKSHOP_DIR = _ROOT_FALLBACK / "memory" / "workshop"
    DEFAULT_WAKES_DB = _ROOT_FALLBACK / "memory" / "workshop_wakes.db"

# Legacy boundary for byte versus character read offsets. No write-size limit.
MAX_WRITE_BYTES: int = 2 * 1024 * 1024
MAX_CAPTURE_BYTES: int = 65_536                     # 64 KiB stdout/stderr capture cap
_POLL_INTERVAL = 0.05                                # Output / disk / cancellation poll
_LIST_PAGE = 200
DEFAULT_TIMEOUT_S: int = 30
MAX_TIMEOUT_S: int = 60

MAX_PENDING_WAKES: int = 50
MAX_PENDING_OWNER_DELIVERIES: int = 16
MIN_WAKE_DELAY_S: float = 5.0
MAX_WAKE_DELAY_S: float = 30.0 * 86400.0
MAX_WAKE_NOTE_CHARS: int = 1000
STALE_CLAIM_RECOVERY_S: float = 180.0

_ACTIVE_CANCEL_LOCK = threading.Lock()
_ACTIVE_CANCEL_EVENTS: set[threading.Event] = set()
_BG_CANCEL_EVENTS: set[threading.Event] = set()
_BG_THREAD_STATE = threading.local()
_TAINT_LOCK = threading.RLock()


def result_is_web_tainted(action: str, output: str) -> bool:
    """The host puts provenance before potentially truncated guest text."""
    return action in ("workshop_skill", "schedule_wake", "workshop_process", "workshop_read", "workshop_write", "workshop_list", "workshop_exec") and (
        '"web_tainted": true' in str(output)
    )


class WorkshopError(ValueError):
    """Raised on invalid paths, quota breaches, symlink escapes, or sandbox failure."""


class WorkshopMissing(WorkshopError):
    """A missing component inside the workshop, distinct from unsafe or unreadable."""


class WorkshopReadOutput(str):
    """The handler completed a native workshop read and serialized its result."""


class WorkshopWriteResult(dict):
    """Plain dict return carrying an optional sealed OS FileTransitionWitness."""

    def __init__(self, data: dict[str, object], *, witness: object = None) -> None:
        super().__init__(data)
        self.witness = witness


@contextmanager
def background_workshop_scope():
    """Mark workshop executions in this thread as preemptible background work."""
    prev = getattr(_BG_THREAD_STATE, "is_background", False)
    _BG_THREAD_STATE.is_background = True
    try:
        yield
    finally:
        _BG_THREAD_STATE.is_background = prev


def cancel_active_workshop_jobs() -> int:
    """Signal all running workshop executions to terminate immediately."""
    with _ACTIVE_CANCEL_LOCK:
        events = list(_ACTIVE_CANCEL_EVENTS)
    for ev in events:
        ev.set()
    return len(events)


def cancel_background_workshop_jobs() -> int:
    """Signal ONLY background autonomous workshop executions to terminate immediately."""
    with _ACTIVE_CANCEL_LOCK:
        events = list(_BG_CANCEL_EVENTS)
    for ev in events:
        ev.set()
    return len(events)


def _ensure_root(root: Path | str) -> Path:
    p = Path(root)
    if p.is_symlink():
        raise WorkshopError("workshop root cannot be a symlink")
    p.mkdir(parents=True, exist_ok=True)
    resolved = p.resolve()
    if resolved.is_symlink():
        raise WorkshopError("workshop root cannot be a symlink")
    return resolved


def _host_versions_dir(root: Path) -> Path:
    """Host-side revision archive strictly OUTSIDE the bind-mounted workshop root."""
    return root.parent / f".{root.name}_versions"


def _host_taint_path(root: Path) -> Path:
    """Host-side web-taint manifest strictly OUTSIDE the bind-mounted workshop root."""
    return root.parent / f".{root.name}_taint.json"


def _living_lock(root: Path) -> Path:
    return root.parent / f".{root.name}_living.lock"


def _guest_can_read(root: Path) -> bool:
    # A stale supervisor lock file alone is no evidence of an active sandbox.
    with _ACTIVE_CANCEL_LOCK:
        if _ACTIVE_CANCEL_EVENTS:
            return True
    try:
        with _living_lock(root).open("rb") as fd:
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except FileNotFoundError:
        return False
    except BlockingIOError:
        return True
    return False


def shared_taint(root: Path) -> bool:
    """Arbitrary code can copy, rename, import or rewrite any file in the mount."""
    return os.path.lexists(root.parent / f".{root.name}_shared_taint")


def _mark_shared(root: Path) -> None:
    # Sticky, host-only, independent of the guest-controlled filenames and mtimes.
    path = root.parent / f".{root.name}_shared_taint"
    fd = os.open(path, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    os.close(fd)


def taint_before_execution(root: Path, web_tainted: bool) -> None:
    """Publish provenance before an arbitrary program can expose derived files."""
    with _TAINT_LOCK:
        if web_tainted or _load_taint_set(root):
            _mark_shared(root)


def _load_taint_set(root: Path) -> set[str]:
    tp = _host_taint_path(root)
    if not tp.exists():
        return set()
    try:
        data = json.loads(tp.read_text(encoding="utf-8"))
        if isinstance(data, list) and all(isinstance(x, str) for x in data):
            return set(data)
    except (OSError, ValueError):
        pass
    raise WorkshopError("unreadable workshop taint manifest")


def _save_taint_set(root: Path, tainted: set[str]) -> None:
    tp = _host_taint_path(root)
    try:
        tp.parent.mkdir(parents=True, exist_ok=True)
        tmp = tp.with_suffix(".json.tmp")
        manifest = json.dumps(sorted(tainted), indent=2).encode("utf-8")
        if len(manifest) > _disk_budget(root).bytes_left:
            raise WorkshopError("workshop quota insufficient for taint metadata")
        tmp.write_bytes(manifest)
        tmp.replace(tp)
    except OSError as exc:
        raise WorkshopError("cannot publish workshop taint manifest") from exc


def is_workshop_path_tainted(root: Path | str, rel_path: str) -> bool:
    root_p = _ensure_root(root)
    parts = _validate_rel_parts(rel_path, allow_root=False)
    norm = "/".join(parts)
    with _TAINT_LOCK:
        return shared_taint(root_p) or norm in _load_taint_set(root_p)


def _set_path_taint(root: Path, norm_rel: str, tainted: bool) -> None:
    with _TAINT_LOCK:
        cur = _load_taint_set(root)
        if (norm_rel in cur) == tainted:
            return
        if tainted:
            cur.add(norm_rel)
        else:
            cur.discard(norm_rel)
        _save_taint_set(root, cur)


def _validate_rel_parts(rel_path: str, *, allow_root: bool = False) -> tuple[str, ...]:
    """Validate and normalize a relative workshop path into safe path components."""
    raw = "" if rel_path is None else str(rel_path).strip()
    if "\x00" in raw:
        raise WorkshopError("NUL byte in workshop path")
    if raw in ("/workspace", "/workspace/"):
        raw = ""
    elif raw.startswith("/workspace/"):
        raw = raw[len("/workspace/"):]

    if not raw or raw == ".":
        if allow_root:
            return ()
        raise WorkshopError("workshop path must name a file or subdirectory")
    if raw.startswith("/") or raw.startswith("~"):
        raise WorkshopError(f"absolute or home path forbidden in workshop: {raw!r}")

    parts = Path(raw).parts
    if not parts:
        if allow_root:
            return ()
        raise WorkshopError("empty workshop path")
    for part in parts:
        if part in ("", ".", "..") or "/" in part or "\\" in part:
            raise WorkshopError(f"path traversal forbidden in workshop: {raw!r}")
    return tuple(parts)


@contextmanager
def _open_dir_chain(
    root: Path, dir_parts: tuple[str, ...], *, create: bool = False, free_entries: int = 0,
    web_tainted: bool = False,
):
    """Open `root / dir_parts` strictly via dir_fd + O_NOFOLLOW (zero TOCTOU symlink escape)."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    cur_fd = os.open(root, flags)
    try:
        for index, part in enumerate(dir_parts):
            try:
                nxt = os.open(part, flags, dir_fd=cur_fd)
            except FileNotFoundError:
                if not create:
                    raise WorkshopMissing(f"directory not found in workshop: {'/'.join(dir_parts)!r}")
                # The missing subtree needs every remaining parent plus the file.
                if len(dir_parts) - index + 1 > free_entries:
                    raise WorkshopError("workshop entry limit exceeded")
                if web_tainted:
                    # The directory can survive even if the file write fails.
                    _set_path_taint(root, "/".join(dir_parts[:index + 1]), True)
                    if _guest_can_read(root):
                        _mark_shared(root)
                try:
                    os.mkdir(part, 0o700, dir_fd=cur_fd)
                except FileExistsError:
                    pass
                try:
                    nxt = os.open(part, flags, dir_fd=cur_fd)
                except OSError as exc:
                    raise WorkshopError(f"symlink or non-directory in workshop path: {part!r}") from exc
            except OSError as exc:
                if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                    raise WorkshopError(f"symlink or non-directory forbidden in workshop: {part!r}") from exc
                raise WorkshopError(f"cannot open workshop directory {part!r}: {exc}") from exc
            os.close(cur_fd)
            cur_fd = nxt
        yield cur_fd
    finally:
        os.close(cur_fd)


def iter_workspace_entries(root: Path, *, limit: int | None = None):
    """Stream at most limit + 1 entries, including directories and symlinks.

    Reopen each queued subtree relative to the trusted root without following
    links. Count even disappearing entries so churn cannot extend the scan.
    """
    # Observation window, never an admission limit for experiment files.
    remaining = MAX_CAPTURE_BYTES if limit is None else min(limit, MAX_CAPTURE_BYTES)
    path_budget = MAX_CAPTURE_BYTES
    pending = [()]
    while pending:
        parts = pending.pop()
        # Deep chains would otherwise require quadratic path reopening.
        path_budget -= len(parts)
        if path_budget < 0:
            yield (), None
            return
        try:
            with _open_dir_chain(root, parts) as fd, os.scandir(fd) as entries:
                for entry in entries:
                    path = (*parts, entry.name)
                    remaining -= 1
                    if remaining < 0:
                        yield path, None  # one overflow sentinel, no stat or descent
                        return
                    try:
                        st = entry.stat(follow_symlinks=False)
                    except FileNotFoundError:
                        yield path, None
                        continue
                    if stat.S_ISDIR(st.st_mode):
                        pending.append(path)
                    yield path, st
        except WorkshopError as exc:
            if not isinstance(exc.__cause__, FileNotFoundError):
                raise


def _workspace_usage(root: Path, *, limit: int | None = None) -> tuple[int, int]:
    """Count logical bytes and all entries. An over-quota count is a lower bound."""
    total_bytes = entries = 0
    for path, st in iter_workspace_entries(root, limit=limit):
        if not path:
            return total_bytes, MAX_CAPTURE_BYTES + 1
        entries += 1
        if st is not None and stat.S_ISREG(st.st_mode):
            total_bytes += st.st_size
    return total_bytes, entries


def _disk_budget(root: Path, *, quota_bytes=None, quota_files=None):
    """Production admission is O(1). Respect explicitly smaller caller budgets."""
    from core.plastic import host_body

    budget = host_body.disk_budget(root)
    if quota_bytes is not None or quota_files is not None:
        used, count = _workspace_usage(root, limit=quota_files)
        if count > MAX_CAPTURE_BYTES:
            raise WorkshopError("cannot verify explicit quota from a partial scan")
        remaining, entries = budget.bytes_left, budget.entries_left
        if quota_bytes is not None:
            remaining = min(remaining, int(quota_bytes) - used)
        if quota_files is not None:
            available = max(0, int(quota_files) - count)
            entries = available if entries is None else min(entries, available)
        budget = host_body.DiskBudget(remaining, entries)
    if budget.full:
        raise WorkshopError("workshop quota exhausted (disk or inode reserve)")
    return budget


def _execution_budget(root: Path):
    from core.plastic import host_body

    body = host_body.discover(root)
    if not body.ram_bytes or body.disk.full:
        raise WorkshopError("workshop quota exhausted (memory, disk or inode reserve)")
    return body


def _check_revision(prior, current):
    if (not os.path.samestat(prior, current) or prior.st_size != current.st_size
            or prior.st_mtime_ns != current.st_mtime_ns or prior.st_ctime_ns != current.st_ctime_ns):
        raise WorkshopError("workshop file changed during revision")


def _archive_prior_file(root: Path, source, prior: os.stat_result, norm_rel: str, new_size: int) -> str:
    """Stream the pinned inode into a host-only revision before replacing it."""
    safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", norm_rel.strip("/"))[-80:] or "file"
    vdir = _host_versions_dir(root)
    if vdir.is_symlink():
        raise WorkshopError("host versions directory cannot be a symlink")
    vdir.mkdir(parents=True, exist_ok=True)
    tmp = vdir / f".{uuid.uuid4().hex}.tmp"
    digest = hashlib.sha256()
    remaining = prior.st_size
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "wb") as fh:
            while remaining:
                data = source.read(min(remaining, shutil.COPY_BUFSIZE))
                if not data:
                    raise WorkshopError("workshop file shortened during revision")
                if remaining + new_size > _disk_budget(root).bytes_left:
                    raise WorkshopError("workshop quota insufficient for revision")
                digest.update(data)
                fh.write(data)
                remaining -= len(data)
            fh.flush()
            os.fsync(fh.fileno())
        _check_revision(prior, os.fstat(source.fileno()))
        version = f"{digest.hexdigest()}__{safe_name}"
        os.replace(tmp, vdir / version)
        directory = os.open(vdir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
        return version
    finally:
        tmp.unlink(missing_ok=True)


def _append_chunk(parent_fd: int, filename: str, data: bytes, prior: os.stat_result | None) -> int:
    """Preserve the prefix in place. Never read or recopy the growing file."""
    flags = os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_APPEND
    if prior is None:
        flags |= os.O_CREAT | os.O_EXCL
    try:
        fd = os.open(filename, flags, 0o600, dir_fd=parent_fd)
    except OSError as exc:
        raise WorkshopError(f"cannot safely append workshop file: {exc}") from exc
    written = 0
    try:
        opened = os.fstat(fd)
        if (
            not stat.S_ISREG(opened.st_mode) or opened.st_nlink != 1
            or (prior is not None and not os.path.samestat(prior, opened))
        ):
            raise WorkshopError("append requires an unchanged single-link regular file")
        view = memoryview(data)
        while written < len(data):
            n = os.write(fd, view[written:])
            if not n:
                raise WorkshopError(f"append stalled after {written} bytes; inspect before retrying")
            written += n
        os.fsync(fd)
        return os.fstat(fd).st_size
    except OSError as exc:
        raise WorkshopError(f"append failed after {written} bytes; inspect before retrying: {exc}") from exc
    finally:
        os.close(fd)


def workshop_write(
    root: Path | str,
    path: str,
    content: str,
    *,
    mode: str = "overwrite",
    quota_bytes: int | None = None,
    quota_files: int | None = None,
    web_tainted: bool = False,
) -> dict[str, object]:
    """Atomically replace a file, or append a UTF-8 chunk without losing the prefix."""
    if mode not in ("overwrite", "append"):
        raise WorkshopError("workshop_write mode must be overwrite or append")
    root_p = _ensure_root(root)
    parts = _validate_rel_parts(path, allow_root=False)
    norm_rel = "/".join(parts)
    data = str(content if content is not None else "").encode("utf-8")

    new_sha = hashlib.sha256(data).hexdigest()
    pre_sha256: str | None = None
    prior_version: str | None = None
    filename = parts[-1]

    with _TAINT_LOCK:
        budget = _disk_budget(root_p, quota_bytes=quota_bytes, quota_files=quota_files)
        if len(data) > budget.bytes_left:
            raise WorkshopError("workshop disk quota exceeded")
        free_entries = budget.entries_left if budget.entries_left is not None else len(parts)
        with _open_dir_chain(
            root_p, parts[:-1], create=True, free_entries=free_entries, web_tainted=web_tainted,
        ) as parent_fd:
            existed = False
            try:
                st = os.lstat(filename, dir_fd=parent_fd)
                if stat.S_ISLNK(st.st_mode):
                    raise WorkshopError(f"symlink forbidden in workshop write: {norm_rel!r}")
                if not stat.S_ISREG(st.st_mode):
                    raise WorkshopError(f"non-regular file forbidden in workshop write: {norm_rel!r}")
                existed = True
            except FileNotFoundError:
                pass

            if mode == "append" and existed and st.st_nlink != 1:
                raise WorkshopError("append refuses hard-linked files")
            if existed and mode == "overwrite":
                try:
                    rfd = os.open(filename, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent_fd)
                except OSError as exc:
                    raise WorkshopError(f"cannot read existing file safely: {exc}") from exc
                with os.fdopen(rfd, "rb") as rfh:
                    _check_revision(st, os.fstat(rfd))
                    # An identical overwrite needs no archive. Hash a same-sized
                    # file incrementally, and rewind only if revision is needed.
                    identical = False
                    if st.st_size == len(data):
                        identical = hashlib.file_digest(rfh, "sha256").hexdigest() == new_sha
                        rfh.seek(0)
                    if not identical:
                        if len(data) + st.st_size > budget.bytes_left or (
                            budget.entries_left is not None
                            and budget.entries_left < 2 + int(not _host_versions_dir(root_p).exists())
                        ):
                            raise WorkshopError("workshop quota insufficient for revision")
                        prior_version = _archive_prior_file(root_p, rfh, st, norm_rel, len(data))
                        pre_sha256 = prior_version.split("__", 1)[0]
                    else:
                        pre_sha256 = new_sha

            # Publish provenance before a guest can observe even a temporary file.
            if web_tainted:
                _set_path_taint(root_p, norm_rel, True)
                if _guest_can_read(root_p):
                    _mark_shared(root_p)

            # Parent creation, revisions and taint metadata consume real blocks.
            if len(data) > _disk_budget(root_p).bytes_left:
                raise WorkshopError("workshop disk quota exceeded")
            if mode == "append":
                # Clean suffixes cannot clear the provenance of an existing prefix.
                tainted = is_workshop_path_tainted(root_p, norm_rel)
                append_hasher = hashlib.sha256()
                expected_pre_size = 0
                if existed:
                    try:
                        rfd = os.open(
                            filename,
                            os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                            dir_fd=parent_fd,
                        )
                    except OSError as exc:
                        raise WorkshopError(f"cannot read existing file safely: {exc}") from exc
                    with os.fdopen(rfd, "rb") as rfh:
                        _check_revision(st, os.fstat(rfd))
                        while chunk := rfh.read(65536):
                            append_hasher.update(chunk)
                    pre_sha256 = append_hasher.hexdigest()
                    expected_pre_size = st.st_size
                size = _append_chunk(parent_fd, filename, data, st if existed else None)
                if size == expected_pre_size + len(data):
                    append_hasher.update(data)
                    post_sha256 = append_hasher.hexdigest()
                else:
                    # Fallback if an external writer intervened: hash the exact fsync'd file.
                    pfd = os.open(
                        filename,
                        os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                        dir_fd=parent_fd,
                    )
                    with os.fdopen(pfd, "rb") as pfh:
                        post_sha256 = hashlib.file_digest(pfh, "sha256").hexdigest()
                from core.actions.os_witness import FileTransitionWitness

                witness = FileTransitionWitness.mint(
                    target_path=str(root_p / norm_rel),
                    pre_sha256=pre_sha256,
                    post_sha256=post_sha256,
                    substrate="workshop_write",
                )
                return WorkshopWriteResult(
                    {
                        "ok": True,
                        "mode": mode,
                        "path": norm_rel,
                        "bytes": len(data),
                        "total_bytes": size,
                        "chunk_sha256": new_sha[:16],
                        "prior_version": None,
                        "web_tainted": tainted,
                    },
                    witness=witness,
                )
            tmp_name = f".{filename}.{uuid.uuid4().hex[:8]}.tmp"
            wfd = os.open(
                tmp_name,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                0o600,
                dir_fd=parent_fd,
            )
            try:
                with os.fdopen(wfd, "wb") as fh:
                    fh.write(data)
                    fh.flush()
                    os.fsync(fh.fileno())
                if existed:
                    _check_revision(st, os.lstat(filename, dir_fd=parent_fd))
                os.replace(tmp_name, filename, src_dir_fd=parent_fd, dst_dir_fd=parent_fd)
            except Exception:
                try:
                    os.unlink(tmp_name, dir_fd=parent_fd)
                except OSError:
                    pass
                raise

            if not web_tainted:
                _set_path_taint(root_p, norm_rel, False)
    from core.actions.os_witness import FileTransitionWitness

    witness = FileTransitionWitness.mint(
        target_path=str(root_p / norm_rel),
        pre_sha256=pre_sha256,
        post_sha256=new_sha,
        substrate="workshop_write",
    )
    return WorkshopWriteResult(
        {
            "ok": True,
            "path": norm_rel,
            "bytes": len(data),
            "sha256": new_sha[:16],
            "prior_version": prior_version,
            "web_tainted": bool(web_tainted),
        },
        witness=witness,
    )


def workshop_read(
    root: Path | str,
    path: str,
    *,
    offset: int = 0,
    limit: int | None = None,
) -> dict[str, object]:
    """Read a UTF-8 text file slice strictly inside Maez's workshop via dir_fd + O_NOFOLLOW."""
    root_p = _ensure_root(root)
    parts = _validate_rel_parts(path, allow_root=False)
    norm_rel = "/".join(parts)
    filename = parts[-1]
    off = max(0, int(offset))
    window = None
    if limit is None:
        from core.plastic.bridge import live_plastic_active

        if live_plastic_active():
            from core.routing.generation_boundary import context_window

            window = context_window()

    with _TAINT_LOCK, _open_dir_chain(root_p, parts[:-1], create=False) as parent_fd:
        try:
            st = os.lstat(filename, dir_fd=parent_fd)
        except FileNotFoundError as exc:
            raise WorkshopMissing(f"file not found in workshop: {norm_rel!r}") from exc
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
            raise WorkshopError(f"not a regular file in workshop: {norm_rel!r}")
        try:
            rfd = os.open(filename, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent_fd)
        except OSError as exc:
            raise WorkshopError(f"cannot open workshop file safely: {exc}") from exc
        with os.fdopen(rfd, "rb") as fh:
            current = os.fstat(rfd)
            if not stat.S_ISREG(current.st_mode):
                raise WorkshopError("non-regular workshop file")
            lim = current.st_size if limit is None else max(1, int(limit))
            large = current.st_size > MAX_WRITE_BYTES
            if large:
                # Seek directly in large artifacts. Keep the original character
                # API for inline notes. Never scan GBs under the taint lock.
                from core.plastic.host_body import discover

                # Bound allocations for hostile offsets or enormous sparse files.
                # A code point needs up to 4 UTF-8 bytes and 12 JSON escape
                # bytes. Leave room for decoding and serializing both copies.
                available = discover(root_p).ram_bytes
                lim = min(lim, available // (2 * (4 + 12)))
                if window:
                    lim = min(lim, window)
                if not lim:
                    raise WorkshopError("insufficient memory for a workshop read")
                start = min(off, current.st_size)
                fh.seek(start)
                raw = fh.read(min(current.st_size - start, 4 * (lim + 1)))
            else:
                raw = fh.read(MAX_WRITE_BYTES + 1)
        tainted = is_workshop_path_tainted(root_p, norm_rel)

    if large:
        part = raw.decode("utf-8", errors="surrogateescape")[:lim]
        consumed = part.encode("utf-8", errors="surrogateescape")
        try:
            content = consumed.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise WorkshopError(f"invalid UTF-8 at byte offset {off + exc.start}") from exc
        return {
            "ok": True, "path": norm_rel, "total_chars": None,
            "total_bytes": current.st_size, "offset_unit": "bytes", "offset": off,
            "next_offset": off + len(consumed),
            "content": content,
            "truncated": off + len(consumed) < current.st_size, "web_tainted": tainted,
        }

    text = raw.decode("utf-8", errors="replace")
    sliced = text[off : off + lim]
    return {
        "ok": True,
        "path": norm_rel,
        "total_chars": len(text),
        "total_bytes": len(raw),
        "offset": off,
        "offset_unit": "chars",
        "next_offset": off + len(sliced),
        "omitted_chars": max(0, len(text) - off - len(sliced)),
        "content": sliced,
        "truncated": (off + len(sliced)) < len(text),
        "web_tainted": tainted,
    }


def tainted_names(root: Path) -> set[str]:
    """Include parents of older tainted writes that only recorded the leaf."""
    with _TAINT_LOCK:
        paths = _load_taint_set(root)
        return paths | {str(parent) for item in paths for parent in Path(item).parents}


def workshop_list(root: Path | str, path: str = "") -> dict[str, object]:
    """List files and subdirectories strictly inside Maez's workshop via dir_fd + O_NOFOLLOW."""
    root_p = _ensure_root(root)
    parts = _validate_rel_parts(path, allow_root=True)
    norm_rel = "/".join(parts)
    entries: list[dict[str, object]] = []
    with _TAINT_LOCK, _open_dir_chain(root_p, parts, create=False) as dir_fd:
        taint_set = tainted_names(root_p)
        shared = shared_taint(root_p)
        with os.scandir(dir_fd) as children:
            names = sorted(entry.name for entry in islice(children, _LIST_PAGE + 1))
        for name in names:
            if name.startswith(".") and name.endswith(".tmp"):
                continue
            try:
                st = os.lstat(name, dir_fd=dir_fd)
            except OSError:
                continue
            if stat.S_ISLNK(st.st_mode):
                continue
            is_dir = stat.S_ISDIR(st.st_mode)
            if not is_dir and not stat.S_ISREG(st.st_mode):
                continue
            child_rel = f"{norm_rel}/{name}" if norm_rel else name
            entries.append(
                {
                    "name": name,
                    "kind": "dir" if is_dir else "file",
                    "bytes": 0 if is_dir else int(st.st_size),
                    "mtime": round(float(st.st_mtime), 1),
                    "web_tainted": shared or child_rel in taint_set,
                }
            )

    from core.plastic.host_body import disk_budget

    used_bytes, used_files = _workspace_usage(root_p)
    partial = used_files > MAX_CAPTURE_BYTES
    budget = disk_budget(root_p)
    return {
        "ok": True,
        "path": norm_rel,
        "path_web_tainted": bool(parts) and (
            shared or any("/".join(parts[:i]) in taint_set for i in range(1, len(parts) + 1))
        ),
        "entries": entries[:_LIST_PAGE],
        "total_entries": len(entries) if len(names) <= _LIST_PAGE else None,
        "entries_truncated": len(names) > _LIST_PAGE,
        "total_bytes": None if partial else used_bytes,
        "total_files": None if partial else used_files,
        "usage_truncated": partial,
        "remaining_bytes": budget.bytes_left,
        "remaining_files": budget.entries_left,
        "quota_bytes": None if partial else used_bytes + budget.bytes_left,
        "quota_files": None if partial or budget.entries_left is None else used_files + budget.entries_left,
    }


@dataclass(frozen=True)
class ExecResult:
    ok: bool
    returncode: int
    stdout: str
    stderr: str
    timed_out: bool
    cancelled: bool
    duration_ms: float
    truncated: bool
    witness: object = None

    def to_dict(self) -> dict[str, object]:
        return {
            "ok": self.ok,
            "returncode": self.returncode,
            "stdout": self.stdout,
            "stderr": self.stderr,
            "timed_out": self.timed_out,
            "cancelled": self.cancelled,
            "duration_ms": round(self.duration_ms, 1),
            "truncated": self.truncated,
        }


def _detect_venv_dir() -> Path | None:
    """Locate the Maez Python venv directory for read-only mounting at /opt/venv."""
    candidates = [
        Path(sys.prefix),
        Path(__file__).resolve().parents[2] / ".venv",
    ]
    for c in candidates:
        try:
            r = c.resolve()
            if (r / "bin" / "python3").exists() and (r / "pyvenv.cfg").exists():
                return r
        except OSError:
            continue
    return None


def _build_bwrap_argv(
    *,
    root: Path,
    inner_argv: list[str],
    timeout_s: int | None,
    body,
    bwrap_bin: str = "/usr/bin/bwrap",
    workspace_read_only: bool = False,
    skill_guest: bool = False,
) -> list[str]:
    bwrap_path = shutil.which(bwrap_bin) if "/" not in bwrap_bin else bwrap_bin
    if not bwrap_path or not os.access(bwrap_path, os.X_OK):
        raise WorkshopError(f"fail-closed: bwrap sandbox binary unavailable ({bwrap_bin!r})")

    cmd: list[str] = [
        bwrap_path,
        "--unshare-all",
        "--cap-drop",
        "ALL",
        "--die-with-parent",
        "--new-session",
    ]

    # Strict allowlisted minimal read-only runtime mounts ONLY (never `--ro-bind / /`!)
    runtime = ("/usr", "/lib", "/lib64", "/bin", "/sbin")
    if skill_guest:
        # Dedicated disposable mount. No site packages, host tools, proc,
        # devices or persistent workshop. Only /tmp can be written.
        if not workspace_read_only or timeout_s is None:
            raise WorkshopError("skill requires read-only one-shot sandbox")
        stdlib = "/usr/lib/" + Path("/usr/bin/python3").resolve().name
        # Use the system interpreter's stdlib and platform shared libraries.
        import sysconfig
        multiarch = sysconfig.get_config_var("MULTIARCH")
        if not multiarch:
            raise WorkshopError("platform libraries unavailable")
        runtime = ("/usr/bin/python3", "/usr/bin/prlimit", stdlib, f"/lib/{multiarch}", "/lib64")
        cmd.append("--unshare-net")
    for sys_path in runtime:
        if os.path.exists(sys_path):
            cmd.extend(["--ro-bind", sys_path, sys_path])
    runtime_config = (
        "/etc/alternatives",
        "/etc/ld.so.cache",
        "/etc/ld.so.conf",
        "/etc/ld.so.conf.d",
        "/etc/localtime",
        "/etc/timezone",
    )
    for etc_path in (() if skill_guest else runtime_config):
        if os.path.exists(etc_path):
            cmd.extend(["--ro-bind", etc_path, etc_path])

    venv_dir = None if skill_guest else _detect_venv_dir()
    cmd.extend(["--unshare-user", "--disable-userns"])
    if timeout_s is None:
        if venv_dir is None or not os.access("/usr/bin/nice", os.X_OK):
            raise WorkshopError("living sandbox needs the read-only venv and nice")
    if venv_dir is not None:
        cmd.extend(["--ro-bind", str(venv_dir), "/opt/venv"])

    cmd.extend(
        [
            "--ro-bind" if workspace_read_only else "--bind",
            str(root),
            "/workspace",
            "--size",
            str(body.ram_bytes),
            "--tmpfs",
            "/tmp",
            *(["--remount-ro", "/"] if skill_guest else ["--proc", "/proc", "--dev", "/dev"]),
            "--chdir",
            "/workspace",
            "--clearenv",
            "--setenv",
            "PATH",
            "/opt/venv/bin:/usr/bin:/bin",
            "--setenv",
            "HOME",
            "/workspace",
            "--setenv",
            "TMPDIR",
            "/tmp",
            "--setenv",
            "PYTHONNOUSERSITE",
            "1",
            "--setenv",
            "LANG",
            "C.UTF-8",
            "--setenv",
            "OMP_NUM_THREADS",
            str(body.cpu_pct // 100),
            "--setenv",
            "OPENBLAS_NUM_THREADS",
            str(body.cpu_pct // 100),
            "--setenv",
            "MKL_NUM_THREADS",
            str(body.cpu_pct // 100),
        ]
    )
    if venv_dir is not None:
        cmd.extend(["--setenv", "VIRTUAL_ENV", "/opt/venv"])

    # TasksMax is per cgroup. RLIMIT_NPROC would include unrelated host threads.
    prlimit_bin = "/usr/bin/prlimit"
    if not os.access(prlimit_bin, os.X_OK):
        raise WorkshopError("prlimit unavailable")
    if timeout_s is None:
        cmd.extend(["/usr/bin/nice", "-n", "10"])
    cmd.extend([prlimit_bin, f"--as={body.address_bytes}", f"--fsize={body.disk.bytes_left}",
                f"--nofile={body.open_files}", "--core=0"])
    if timeout_s is not None:
        cmd.append(f"--cpu={(int(timeout_s) + 5) * (body.cpu_pct // 100)}")

    cmd.append("--")
    cmd.extend(inner_argv)
    return cmd


def _kill_proc_group(proc: subprocess.Popen[bytes]) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def workshop_exec(
    root: Path | str,
    *,
    command: str = "",
    argv: list[str] | None = None,
    timeout_s: int = DEFAULT_TIMEOUT_S,
    cancel_event: threading.Event | None = None,
    bwrap_bin: str = "/usr/bin/bwrap",
    quota_bytes: int | None = None,
    quota_files: int | None = None,
    web_tainted: bool = False,
    workspace_read_only: bool = False,
    skill_guest: bool = False,
) -> ExecResult:
    """Execute a program or script strictly inside Maez's offline allowlisted bwrap sandbox."""
    root_p = _ensure_root(root)
    body = _execution_budget(root_p)
    if skill_guest:
        body = replace(body, cpu_pct=100, tasks=min(body.tasks, 16),
                       ram_bytes=min(body.ram_bytes, 256 << 20),
                       address_bytes=min(body.address_bytes, 256 << 20),
                       open_files=min(body.open_files, 64))
    if quota_files is not None or quota_bytes is not None:
        _disk_budget(root_p, quota_files=quota_files, quota_bytes=quota_bytes)

    inner: list[str]
    if argv is not None and len(argv) > 0:
        inner = [str(a) for a in argv if a is not None]
        if not inner or not inner[0].strip():
            raise WorkshopError("empty argv in workshop_exec")
    elif command and str(command).strip():
        inner = ["/bin/bash", "-c", str(command)]
    else:
        raise WorkshopError("workshop_exec requires either `argv` or `command`")

    t_clamped = max(1, min(MAX_TIMEOUT_S, int(timeout_s)))
    full_cmd = _build_bwrap_argv(
        root=root_p,
        inner_argv=inner,
        timeout_s=t_clamped,
        bwrap_bin=bwrap_bin,
        body=body,
        workspace_read_only=workspace_read_only,
        skill_guest=skill_guest,
    )
    full_cmd = workshop_scope.scope_command(
        "proc-" + uuid.uuid4().hex[:16], full_cmd, root=root_p, body=body
    )

    ev = cancel_event if cancel_event is not None else threading.Event()
    is_bg = bool(getattr(_BG_THREAD_STATE, "is_background", False))
    with _TAINT_LOCK:
        taint_before_execution(root_p, web_tainted)
        with _ACTIVE_CANCEL_LOCK:
            _ACTIVE_CANCEL_EVENTS.add(ev)
            if is_bg:
                _BG_CANCEL_EVENTS.add(ev)

    started = time.monotonic()
    deadline = started + float(t_clamped)
    out_buf = bytearray()
    err_buf = bytearray()
    truncated = False
    timed_out = False
    cancelled = False

    proc = sel = None
    try:
        proc = subprocess.Popen(
            full_cmd,
            env={"XDG_RUNTIME_DIR": f"/run/user/{os.getuid()}"},
            cwd="/",
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            close_fds=True,
            start_new_session=True,
        )
        sel = selectors.DefaultSelector()
        assert proc.stdout is not None and proc.stderr is not None
        os.set_blocking(proc.stdout.fileno(), False)
        os.set_blocking(proc.stderr.fileno(), False)
        sel.register(proc.stdout, selectors.EVENT_READ, data="out")
        sel.register(proc.stderr, selectors.EVENT_READ, data="err")

        next_check = 0.0
        while True:
            now = time.monotonic()
            if now >= next_check:
                _disk_budget(root_p, quota_bytes=quota_bytes, quota_files=quota_files)
                next_check = now + _POLL_INTERVAL
            if ev.is_set():
                cancelled = True
                _kill_proc_group(proc)
                break
            now = time.monotonic()
            if now >= deadline:
                timed_out = True
                _kill_proc_group(proc)
                break

            events = sel.select(timeout=min(_POLL_INTERVAL, max(0.005, deadline - now)))
            for key, _mask in events:
                stream = key.fileobj
                try:
                    chunk = os.read(stream.fileno(), 4096)
                except BlockingIOError:
                    continue
                except OSError:
                    chunk = b""
                if not chunk:
                    try:
                        sel.unregister(stream)
                    except Exception:
                        pass
                    continue
                buf = out_buf if key.data == "out" else err_buf
                remaining = MAX_CAPTURE_BYTES - len(buf)
                if remaining > 0:
                    buf.extend(chunk[:remaining])
                if len(chunk) > remaining:
                    truncated = True

            if proc.poll() is not None and not sel.get_map():
                break

        try:
            proc.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            _kill_proc_group(proc)
            proc.wait(timeout=2.0)

        for stream, buf in ((proc.stdout, out_buf), (proc.stderr, err_buf)):
            try:
                while len(buf) < MAX_CAPTURE_BYTES:
                    chunk = os.read(stream.fileno(), 4096)
                    if not chunk:
                        break
                    rem = MAX_CAPTURE_BYTES - len(buf)
                    buf.extend(chunk[:rem])
                    if len(chunk) > rem:
                        truncated = True
                        break
            except (BlockingIOError, OSError):
                pass
        if proc.returncode == 0 and not timed_out and not cancelled:
            _disk_budget(root_p, quota_bytes=quota_bytes, quota_files=quota_files)
    except OSError as exc:
        raise WorkshopError(f"workshop execution unavailable: {exc}") from exc
    finally:
        try:
            if proc is not None and proc.poll() is None:
                _kill_proc_group(proc)
                proc.wait(timeout=2.0)
        finally:
            with _ACTIVE_CANCEL_LOCK:
                _ACTIVE_CANCEL_EVENTS.discard(ev)
                _BG_CANCEL_EVENTS.discard(ev)
            if sel is not None:
                sel.close()
            if proc is not None:
                proc.stdout.close()
                proc.stderr.close()

    dur_ms = (time.monotonic() - started) * 1000.0
    rc = int(proc.returncode if proc.returncode is not None else -9)
    stdout_str = bytes(out_buf).decode("utf-8", errors="replace")
    stderr_str = bytes(err_buf).decode("utf-8", errors="replace")
    witness = None
    if not cancelled and proc is not None:
        from core.actions.os_witness import ProcessChannelWitness

        if timed_out:
            witness = ProcessChannelWitness.from_timeout(
                subprocess.TimeoutExpired(full_cmd, t_clamped),
                stdout=stdout_str,
                stderr=stderr_str,
                substrate="workshop_bwrap",
            )
        else:
            witness = ProcessChannelWitness.from_popen(
                proc,
                stdout=stdout_str,
                stderr=stderr_str,
                timed_out=False,
                substrate="workshop_bwrap",
            )
    return ExecResult(
        ok=(rc == 0 and not timed_out and not cancelled),
        returncode=rc,
        stdout=stdout_str,
        stderr=stderr_str,
        timed_out=timed_out,
        cancelled=cancelled,
        duration_ms=dur_ms,
        truncated=truncated,
        witness=witness,
    )


class WakeScheduleStore:
    """Durable SQLite queue for Maez's self-scheduled future wakeups and deliveries."""

    def __init__(self, db_path: Path | str = DEFAULT_WAKES_DB) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_db()
        self.recover_stale_claims()

    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(str(self.db_path), timeout=5.0, isolation_level=None)
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA synchronous=FULL")
        return con

    def _init_db(self) -> None:
        with self._lock:
            con = self._connect()
            try:
                con.execute("BEGIN IMMEDIATE")
                con.execute(
                    """
                    CREATE TABLE IF NOT EXISTS wakes (
                        id TEXT PRIMARY KEY,
                        created_at REAL NOT NULL,
                        due_at REAL NOT NULL,
                        delay_seconds REAL NOT NULL,
                        note TEXT NOT NULL,
                        deliver_to_owner INTEGER NOT NULL DEFAULT 0,
                        source_surface TEXT NOT NULL DEFAULT 'unknown',
                        web_tainted INTEGER NOT NULL DEFAULT 0,
                        status TEXT NOT NULL DEFAULT 'pending',
                        fired_at REAL
                    )
                    """
                )
                cols = {r[1] for r in con.execute("PRAGMA table_info(wakes)").fetchall()}
                if "web_tainted" not in cols:
                    con.execute(
                        "ALTER TABLE wakes ADD COLUMN web_tainted INTEGER NOT NULL DEFAULT 0"
                    )
                con.execute(
                    "CREATE INDEX IF NOT EXISTS idx_wakes_status_due ON wakes (status, due_at)"
                )
                con.execute("COMMIT")
            finally:
                con.close()

    def recover_stale_claims(
        self, *, stale_after_s: float = STALE_CLAIM_RECOVERY_S, now: float | None = None
    ) -> int:
        """Requeue any wakes orphaned in `claimed` state across a crash or abrupt restart."""
        now_ts = time.time() if now is None else float(now)
        cutoff = now_ts - max(1.0, float(stale_after_s))
        with self._lock:
            con = self._connect()
            try:
                con.execute("BEGIN IMMEDIATE")
                cur = con.execute(
                    "UPDATE wakes SET status = 'pending', fired_at = NULL "
                    "WHERE status = 'claimed' AND COALESCE(fired_at, 0) <= ?",
                    (cutoff,),
                )
                recovered = int(cur.rowcount or 0)
                con.execute("COMMIT")
                return recovered
            finally:
                con.close()

    def requeue_claimed(self, wake_ids: list[str]) -> int:
        """Return preempted/interrupted claimed wakes to `pending` so they are never lost."""
        ids = [str(w) for w in wake_ids if w]
        if not ids:
            return 0
        placeholders = ",".join("?" for _ in ids)
        with self._lock:
            con = self._connect()
            try:
                con.execute("BEGIN IMMEDIATE")
                cur = con.execute(
                    f"UPDATE wakes SET status = 'pending', fired_at = NULL "
                    f"WHERE status = 'claimed' AND id IN ({placeholders})",
                    ids,
                )
                n = int(cur.rowcount or 0)
                con.execute("COMMIT")
                return n
            finally:
                con.close()

    def schedule(
        self,
        *,
        delay_seconds: float,
        note: str,
        deliver_to_owner: bool = False,
        source_surface: str = "unknown",
        web_tainted: bool = False,
        now: float | None = None,
    ) -> dict[str, object]:
        try:
            delay = float(delay_seconds)
        except (TypeError, ValueError) as exc:
            raise WorkshopError("delay_seconds must be a finite number") from exc
        if not (MIN_WAKE_DELAY_S <= delay <= MAX_WAKE_DELAY_S):
            raise WorkshopError(
                f"delay_seconds must be between {int(MIN_WAKE_DELAY_S)}s and {int(MAX_WAKE_DELAY_S)}s"
            )
        if deliver_to_owner and web_tainted:
            raise WorkshopError("owner delivery refused for web-tainted wake")
        clean_note = str(note or "").strip()[:MAX_WAKE_NOTE_CHARS]
        if not clean_note:
            raise WorkshopError("wake note cannot be empty")

        now_ts = time.time() if now is None else float(now)
        due_ts = now_ts + delay
        wid = f"wk-{uuid.uuid4().hex[:12]}"

        with self._lock:
            con = self._connect()
            try:
                con.execute("BEGIN IMMEDIATE")
                pending_total = con.execute(
                    "SELECT COUNT(*) FROM wakes WHERE status = 'pending'"
                ).fetchone()[0]
                if pending_total >= MAX_PENDING_WAKES:
                    con.execute("ROLLBACK")
                    raise WorkshopError(
                        f"pending wake limit reached ({MAX_PENDING_WAKES}); wait for existing wakes to fire"
                    )
                if deliver_to_owner:
                    pending_owner = con.execute(
                        "SELECT COUNT(*) FROM wakes WHERE status = 'pending' AND deliver_to_owner = 1"
                    ).fetchone()[0]
                    if pending_owner >= MAX_PENDING_OWNER_DELIVERIES:
                        con.execute("ROLLBACK")
                        raise WorkshopError(
                            f"pending owner delivery limit reached ({MAX_PENDING_OWNER_DELIVERIES}); "
                            "cancel an existing pending wake first if needed"
                        )
                con.execute(
                    """
                    INSERT INTO wakes (
                        id, created_at, due_at, delay_seconds, note,
                        deliver_to_owner, source_surface, web_tainted, status
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending')
                    """,
                    (
                        wid,
                        now_ts,
                        due_ts,
                        delay,
                        clean_note,
                        1 if deliver_to_owner else 0,
                        str(source_surface or "unknown")[:64],
                        1 if web_tainted else 0,
                    ),
                )
                con.execute("COMMIT")
            finally:
                con.close()

        return {
            "id": wid,
            "created_at": now_ts,
            "due_at": due_ts,
            "delay_seconds": delay,
            "note": clean_note,
            "deliver_to_owner": bool(deliver_to_owner),
            "web_tainted": bool(web_tainted),
            "status": "pending",
        }

    def claim_due(self, *, now: float | None = None, limit: int = 5) -> list[dict[str, object]]:
        """Atomically claim due pending wakes so concurrent callers never double-fire."""
        now_ts = time.time() if now is None else float(now)
        lim = max(1, min(20, int(limit)))
        with self._lock:
            con = self._connect()
            try:
                con.execute("BEGIN IMMEDIATE")
                rows = con.execute(
                    """
                    SELECT id, created_at, due_at, delay_seconds, note,
                           deliver_to_owner, source_surface, web_tainted
                    FROM wakes
                    WHERE status = 'pending' AND due_at <= ?
                    ORDER BY due_at ASC
                    LIMIT ?
                    """,
                    (now_ts, lim),
                ).fetchall()
                if not rows:
                    con.execute("COMMIT")
                    return []
                ids = [r[0] for r in rows]
                placeholders = ",".join("?" for _ in ids)
                con.execute(
                    f"UPDATE wakes SET status = 'claimed', fired_at = ? WHERE id IN ({placeholders})",
                    [now_ts, *ids],
                )
                con.execute("COMMIT")
            finally:
                con.close()

        return [
            {
                "id": str(r[0]),
                "created_at": float(r[1]),
                "due_at": float(r[2]),
                "delay_seconds": float(r[3]),
                "note": str(r[4]),
                "deliver_to_owner": bool(r[5]),
                "source_surface": str(r[6]),
                "web_tainted": bool(r[7]),
            }
            for r in rows
        ]

    def mark_done(self, wake_id: str, *, status: str = "fired") -> None:
        st = status if status in ("fired", "failed", "cancelled") else "fired"
        with self._lock:
            con = self._connect()
            try:
                con.execute("BEGIN IMMEDIATE")
                con.execute(
                    "UPDATE wakes SET status = ?, fired_at = COALESCE(fired_at, ?) WHERE id = ?",
                    (st, time.time(), str(wake_id)),
                )
                con.execute("COMMIT")
            finally:
                con.close()

    def list_pending(self, *, limit: int = 20) -> list[dict[str, object]]:
        lim = max(1, min(100, int(limit)))
        with self._lock:
            con = self._connect()
            try:
                rows = con.execute(
                    """
                    SELECT id, created_at, due_at, delay_seconds, note,
                           deliver_to_owner, source_surface, web_tainted
                    FROM wakes
                    WHERE status = 'pending'
                    ORDER BY due_at ASC
                    LIMIT ?
                    """,
                    (lim,),
                ).fetchall()
            finally:
                con.close()
        return [
            {
                "id": str(r[0]),
                "created_at": float(r[1]),
                "due_at": float(r[2]),
                "delay_seconds": float(r[3]),
                "note": str(r[4]),
                "deliver_to_owner": bool(r[5]),
                "source_surface": str(r[6]),
                "web_tainted": bool(r[7]),
            }
            for r in rows
        ]

    def cancel(self, wake_id: str) -> dict[str, object]:
        """Cancel a pending wake in place (preserves row with status='cancelled')."""
        wid = str(wake_id or "").strip()
        if not wid:
            raise WorkshopError("wake_id is required to cancel a wake")
        with self._lock:
            con = self._connect()
            try:
                con.execute("BEGIN IMMEDIATE")
                row = con.execute(
                    "SELECT id, status, note, web_tainted FROM wakes WHERE id = ?",
                    (wid,),
                ).fetchone()
                if row is None:
                    con.execute("ROLLBACK")
                    raise WorkshopError(f"wake not found: {wid}")
                if str(row[1]) != "pending":
                    con.execute("ROLLBACK")
                    return {
                        "id": wid,
                        "cancelled": False,
                        "status": str(row[1]),
                        "note": str(row[2]),
                    }
                con.execute(
                    "UPDATE wakes SET status = 'cancelled' WHERE id = ?",
                    (wid,),
                )
                con.execute("COMMIT")
                return {
                    "id": wid,
                    "cancelled": True,
                    "status": "cancelled",
                    "web_tainted": bool(row[3]),
                    "note": str(row[2]),
                }
            finally:
                con.close()
