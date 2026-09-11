# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Producing-turn index: which artifacts were DELIVERED into the turn that
stored a given conversation row.

Join, entirely mechanical:

    hash_text(stored row content) == trace.history_stored_text_hash

The daemon hashes the exact bytes it writes as the autobiographical row
(`_history_stored_hash`, hashed where the payload is chosen), and the row
carries those same bytes. Parents are the `delivered: true` rows of the
turn's prompt-delivery receipts — what crossed the seam, not what was
selected (`memory_ids` is selection and is ignored). Two traces claiming
the same hash is ambiguity and resolves to None, never to a guess.

Read-only over `logs/traces/*.jsonl`; rescans a file only when its size or
mtime changed. Tests inject `rows=` and never touch the live store.
"""
from __future__ import annotations

import json
import logging
import os
import threading
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger("maez.cognition.evidence_ancestry_index")


@dataclass(frozen=True)
class Parents:
    trace_id: str
    created_at: str
    delivered_ids: tuple


def _delivered_ids(trace: dict) -> tuple:
    pdr = trace.get("prompt_delivery_receipts") or []
    receipts = pdr if isinstance(pdr, list) else [pdr]
    ids = []
    for r in receipts:
        for it in (r or {}).get("items") or []:
            if it.get("delivered") and it.get("item_id"):
                ids.append(str(it["item_id"]))
    return tuple(dict.fromkeys(ids))


class TraceAncestryIndex:
    def __init__(self, *, rows=None, traces_dir: "str | Path | None" = None):
        self._lock = threading.Lock()
        self._by_hash: dict[str, list[Parents]] = {}
        self._file_state: dict[str, tuple] = {}
        self._dir = Path(traces_dir) if traces_dir else None
        self._static = rows is not None
        if rows is not None:
            for r in rows:
                self._add(r)

    def _add(self, trace: dict) -> None:
        h = str(trace.get("history_stored_text_hash") or "")
        if not h:
            return
        self._by_hash.setdefault(h, []).append(Parents(
            trace_id=str(trace.get("trace_id") or ""),
            created_at=str(trace.get("created_at") or ""),
            delivered_ids=_delivered_ids(trace),
        ))

    def _refresh(self) -> None:
        if self._static:
            return
        d = self._dir
        if d is None:
            try:
                from core.paths import home
                d = Path(home()) / "logs" / "traces"
            except Exception:  # pragma: no cover
                d = Path(__file__).resolve().parents[2] / "logs" / "traces"
        if not d.is_dir():
            return
        changed = []
        for p in sorted(d.glob("*.jsonl")):
            try:
                st = p.stat()
            except OSError:
                continue
            sig = (st.st_size, st.st_mtime_ns)
            if self._file_state.get(str(p)) != sig:
                changed.append((p, sig))
        if not changed:
            return
        # a changed file is re-read whole; its previous entries are dropped
        for p, sig in changed:
            keep = {}
            for h, lst in self._by_hash.items():
                kept = [x for x in lst if not x.trace_id or x.trace_id not in self._file_state.get(str(p) + "#ids", ())]
                if kept:
                    keep[h] = kept
            self._by_hash = keep
            ids = []
            try:
                with p.open(encoding="utf-8") as fh:
                    for line in fh:
                        if '"history_stored_text_hash"' not in line:
                            continue
                        try:
                            t = json.loads(line)
                        except Exception:
                            continue
                        self._add(t)
                        ids.append(str(t.get("trace_id") or ""))
            except OSError as exc:  # pragma: no cover
                logger.debug("ancestry index: %s unreadable: %s", p, exc)
            self._file_state[str(p)] = sig
            self._file_state[str(p) + "#ids"] = tuple(ids)

    def parents_of(self, content_hash16: "str | None") -> "Parents | None":
        key = str(content_hash16 or "")
        if not key:
            return None
        with self._lock:
            self._refresh()
            hits = self._by_hash.get(key) or []
        if len(hits) != 1:
            return None  # absent, or ambiguous: both are "unknown"
        return hits[0]


_default: "TraceAncestryIndex | None" = None


def default_index() -> TraceAncestryIndex:
    global _default
    if _default is None:
        _default = TraceAncestryIndex()
    return _default
