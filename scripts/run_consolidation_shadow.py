# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""Manual runner for the B2 consolidation shadow witness ceremony."""
from __future__ import annotations

import argparse
from contextlib import ExitStack, contextmanager
import fcntl
import json
import os
import stat
import sys
import weakref
from pathlib import Path

from core.consolidation.shadow_dashboard import build_shadow_metrics
from core.consolidation.span_planner import (
    ConsolidationPaths, _runtime_enabled, default_paths, run_consolidation_pass,
)
from core.infra.env_flags import strict_env_flag


_DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC


def _output_root(paths: ConsolidationPaths) -> Path:
    return paths.receipts_path.parent.parent


class SleepReservation:
    """Keep manual callers out even before the first poll and while paused.

    The physical data directory carries scheduler intent. A separate lock on
    memory/ serializes actual writers. An earlier manual pass can finish while
    a starting scheduler immediately reserves the next opportunity.
    """

    def __init__(self, paths: ConsolidationPaths):
        self._pid = os.getpid()
        self._fd = os.open(_output_root(paths), _DIRECTORY)
        self.close = weakref.finalize(self, os.close, self._fd)
        try:
            # Wait out only the CLI's immediate admission probe. A nonblocking
            # miss here would leave the entire startup window unreserved.
            fcntl.flock(self._fd, fcntl.LOCK_SH)
        except BaseException:
            self.close()
            raise

    def check(self, paths: ConsolidationPaths) -> None:
        if (self._pid != os.getpid() or not self.close.alive
                or not os.path.samestat(os.fstat(self._fd), _output_root(paths).stat())):
            raise ValueError("shadow output owner changed")


def _check_manual_admission(root: Path) -> None:
    # Only probe the reservation. Never retain this lock during manual work.
    fd = os.open(root, _DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    finally:
        os.close(fd)


def _store_files(paths: ConsolidationPaths, *, include_sources: bool = False):
    yield paths.receipts_path
    databases = [paths.spine_db_path, paths.episode_digests_db_path]
    if include_sources:
        memory = _output_root(paths) / "memory"
        databases.extend((memory / "ledger.db", memory / "wonderings.db"))
    for db in databases:
        for suffix in ("", "-journal", "-wal", "-shm"):
            yield db.with_name(db.name + suffix)


def _check_layout(paths: ConsolidationPaths) -> None:
    # A different root can still point into these stores via an interior
    # symlink or hard link. Check even dangling links before opening SQLite.
    root = _output_root(paths)
    for directory in (root / "memory", root / "memory/consolidation", root / "logs"):
        try:
            if not stat.S_ISDIR(directory.lstat().st_mode):
                raise ValueError("ambiguous shadow output directory")
        except FileNotFoundError:
            pass
    for path in _store_files(paths):
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError("ambiguous shadow output file")


@contextmanager
def shadow_writer(paths: ConsolidationPaths, *, manual: bool = False):
    root = _output_root(paths)
    if manual:
        resolved = root.resolve()
        if (strict_env_flag("MAEZ_CONSOLIDATION_SCHEDULE_SHADOW_ONLY")
                and resolved == _output_root(default_paths()).resolve()):
            raise ValueError("scheduled output")
        # Never mkdir a future DB, journal or receipt, including through an
        # ancestor alias or a root chosen by another process with its own env.
        for path in _store_files(paths, include_sources=True):
            relative = path.relative_to(root)
            if any(parent.match(str(relative)) for parent in (resolved, *resolved.parents)):
                raise ValueError("output root would displace a shadow file")
    _check_layout(paths)
    memory = root / "memory"
    try:
        fd = os.open(memory, _DIRECTORY | os.O_NOFOLLOW)
    except FileNotFoundError:
        if not manual or ".." in root.parts:
            raise
        try:
            _check_manual_admission(root)
        except FileNotFoundError:
            pass
        if not _runtime_enabled():
            # No writer or directory creation on a fresh, disabled rehearsal.
            yield
            return
        memory.mkdir(parents=True, exist_ok=True)
        fd = os.open(memory, _DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if manual:
            _check_manual_admission(root)
        yield
    finally:
        os.close(fd)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run one dormant consolidation shadow pass.",
    )
    parser.add_argument(
        "--ledger-db",
        type=Path,
        default=None,
        help="Ledger DB path. Defaults to memory/ledger.db via core.infra.paths.",
    )
    parser.add_argument(
        "--min-idle-seconds",
        type=float,
        default=30 * 60,
        help="Minimum manual idle window age to report to the runtime.",
    )
    parser.add_argument(
        "--output-root",
        type=Path,
        default=None,
        help=(
            "Root for shadow output DBs and receipts when using a custom "
            "ledger DB. Required with --ledger-db. Use a separate directory "
            "while scheduled shadow consolidation owns the default stores."
        ),
    )
    return parser


def _paths_for_args(*, ledger_db: Path | None, output_root: Path | None) -> ConsolidationPaths:
    paths = default_paths()
    if output_root is None:
        return ConsolidationPaths(
            ledger_db_path=ledger_db or paths.ledger_db_path,
            spine_db_path=paths.spine_db_path,
            episode_digests_db_path=paths.episode_digests_db_path,
            receipts_path=paths.receipts_path,
            live_wonderings_db_path=paths.live_wonderings_db_path,
        )
    root = output_root
    return ConsolidationPaths(
        ledger_db_path=ledger_db or paths.ledger_db_path,
        spine_db_path=root / "memory" / "consolidation" / "spine.sqlite3",
        episode_digests_db_path=(
            root / "memory" / "consolidation" / "episode_digests.sqlite3"
        ),
        receipts_path=root / "logs" / "consolidation_receipts.jsonl",
        live_wonderings_db_path=root / "memory" / "wonderings.db",
    )


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.ledger_db is not None and args.output_root is None:
        print(
            "error: --ledger-db requires --output-root so a rehearsal ledger "
            "cannot write real consolidation outputs",
            file=sys.stderr,
        )
        return 2
    paths = _paths_for_args(ledger_db=args.ledger_db, output_root=args.output_root)
    with ExitStack() as stack:
        try:
            stack.enter_context(shadow_writer(paths, manual=True))
        except (OSError, ValueError, RuntimeError):
            print("error: select an isolated --output-root for unavailable or scheduled stores",
                  file=sys.stderr)
            return 2
        return _run_manual(paths, args.min_idle_seconds)


def _run_manual(paths: ConsolidationPaths, min_idle_seconds: float) -> int:
    result = run_consolidation_pass(
        paths=paths,
        idle_inputs={
            "no_interaction_secs": float(min_idle_seconds),
            "camera": "absent",
            "active_until_future": False,
            "activity_known": True,
        },
        min_idle_seconds=float(min_idle_seconds),
    )
    payload = dict(result.__dict__)
    payload["shadow_metrics"] = build_shadow_metrics(paths)
    print(json.dumps(payload, sort_keys=True, separators=(",", ":")))
    return 0 if result.status in {"completed", "empty", "disabled", "not_idle"} else 2


if __name__ == "__main__":
    raise SystemExit(main())
