# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Canonical body-evidence I/O — the only writer the promoted machinery uses.

A body-evidence sink resolves strictly beneath the body evidence root
(`logs/body/`, or `MAEZ_BODY_EVIDENCE_ROOT` for a qualification run) and never
inside a trace, memory, receipt or egress store. Reading is unguarded.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
FORBIDDEN_PARTS = ("traces", "memory", "execution_receipts.jsonl", "telegram_egress_sent.jsonl",
                   "telegram_egress_diagnostics.jsonl", "subscribed_body.jsonl", "consequence")


class SinkOutsideBodyRoot(RuntimeError):
    pass


def evidence_root() -> Path:
    override = os.environ.get("MAEZ_BODY_EVIDENCE_ROOT")
    return Path(override).resolve() if override else (REPO_ROOT / "logs" / "body").resolve()


def sink(path) -> Path:
    resolved = Path(path).resolve()
    root = evidence_root()
    if resolved == root or root not in resolved.parents:
        raise SinkOutsideBodyRoot(f"body evidence may only be written beneath {root}: {resolved}")
    if any(p in FORBIDDEN_PARTS for p in resolved.parts) or resolved.name in FORBIDDEN_PARTS:
        raise SinkOutsideBodyRoot(f"body evidence may never reach {resolved}")
    return resolved


class ShortRecordAppend(RuntimeError):
    pass


def append_durably(path, line: str) -> None:
    """One record: one atomic O_APPEND write, on disk before this returns.

    A record a crash can erase was never evidence. Buffered appends are durable
    only after page-cache writeback, up to `vm.dirty_expire_centisecs` later; two
    kernel panics on 2026-09-16 left seven NUL gaps in this tree, each one the
    records written since the last writeback. See
    research/body_log_corruption_investigation_2026_09_17.

    O_APPEND makes the write atomic against any other appender, and one write()
    carries the whole record, so a reader never sees half of one.
    """
    p = Path(path)
    data = line.encode("utf-8")
    existed = p.exists()
    fd = os.open(p, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_CLOEXEC, 0o644)
    try:
        written = os.write(fd, data)
        while written < len(data):          # a signal can shorten a write; never leave a torn record
            more = os.write(fd, data[written:])
            if more <= 0:
                raise ShortRecordAppend(f"{p}: {written} of {len(data)} bytes")
            written += more
        os.fdatasync(fd)
    finally:
        os.close(fd)
    if not existed:                         # the directory entry must survive the crash too
        dir_fd = os.open(p.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)


def write_jsonl(record: dict, path) -> Path:
    p = sink(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    append_durably(p, json.dumps(record, ensure_ascii=False, sort_keys=True, default=str) + "\n")
    return p


def read_jsonl(path) -> list:
    p = Path(path)
    if not p.is_file():
        return []
    return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]
