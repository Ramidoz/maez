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


def write_jsonl(record: dict, path) -> Path:
    p = sink(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False, sort_keys=True, default=str) + "\n")
    return p


def read_jsonl(path) -> list:
    p = Path(path)
    if not p.is_file():
        return []
    return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]
