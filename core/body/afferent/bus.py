# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
# PROMOTED 2026-09-13 from research/afferent_bus_v0/bus.py (research-qualified donor; contracts preserved).
# The research module remains the reference fixture; this copy is the canonical runtime.
"""The research bus: bounded ingestion with explicit loss, segments, restart.

Ingestion pushes references through the Subscribed Body `BoundedIngest`;
whatever it evicts becomes `bus.loss@1` naming the organ, its segment and the
dropped sequence span, and the bus segment turns `gapped`. A bus that opens
and finds an unclosed previous segment records an interruption and chains.
"""
from __future__ import annotations

import secrets
import time
from pathlib import Path

from core.body.subscribed import event_stream as es
from core.body.afferent import ref as rf
from core.body.afferent import io as iso


class BusPredecessorAmbiguous(RuntimeError):
    pass


def select_predecessor(segs) -> "dict | None":
    """The one segment a fresh bus start must record as interrupted, or None.

    A segment is TERMINATED for predecessor selection once a later row closes
    it OR once a `bus_interruption` row names it: an interruption already in
    history is a historical fact and must never be emitted twice. A genuinely
    unclosed, never-interrupted segment stays historical too — it is selected
    once, its interruption is written once, and from then on it is terminated.
    More than one un-terminated open segment is ambiguous and fails closed.
    """
    terminated = {r["segment_id"] for r in segs if r.get("record_kind") == "bus_segment" and r.get("closed")}
    terminated |= {r.get("interrupted_segment_id") for r in segs if r.get("record_kind") == "bus_interruption"}
    open_rows = {}
    for r in segs:
        if r.get("record_kind") == "bus_segment" and not r.get("closed") and r["segment_id"] not in terminated:
            open_rows[r["segment_id"]] = r
    if len(open_rows) > 1:
        raise BusPredecessorAmbiguous(f"{len(open_rows)} un-terminated open segments: {sorted(open_rows)}; refusing to guess")
    return next(iter(open_rows.values()), None)


class Bus:
    def __init__(self, *, node, store, capacity=256, drain_every=64, writer=None):
        """`writer(record, path)` appends one record. The research default refuses any
        path outside the research root; a canonical caller supplies its own guarded
        writer for its own evidence root, so neither guard is ever bypassed."""
        self.node = node
        self.store = Path(store)
        self._write = writer or iso.write_jsonl
        self.capacity = capacity
        self.drain_every = drain_every
        self.segment = None
        self._seq = 0
        self._ingest = es.BoundedIngest(capacity=capacity)
        self._pending_evictions = []
        self._since_drain = 0

    def _stamp(self):
        return {"mono_ns": time.monotonic_ns(), "clock_domain": self.node["clock_domains"]["mono"]}

    def open(self, *, reason="start") -> dict:
        segs = iso.read_jsonl(self.store / "segments.jsonl")
        prev = select_predecessor(segs)          # None, a segment row, or raises on ambiguity
        if prev is not None:
            self._write({"record_kind": "bus_interruption", "interrupted_segment_id": prev["segment_id"],
                         "observed_mono": self._stamp(), "standing": "MECHANICAL", "provenance_class": "research",
                         "coverage": {"kind": "gap", "refs_during_interruption": "UNKNOWN"}}, self.store / "segments.jsonl")
            reason = "restart_after_interruption"
        self.segment = {"record_kind": "bus_segment", "segment_id": f"bus_{secrets.token_hex(6)}",
                        "body_node_id": self.node["body_node_id"], "boot_id": self.node["boot_id"],
                        "opened_mono": self._stamp(), "open_reason": reason,
                        "previous_segment_id": prev["segment_id"] if prev else None, "coverage": "complete",
                        "closed": False, "provenance_class": "research"}
        self._write(self.segment, self.store / "segments.jsonl")
        return self.segment

    def ingest(self, record, *, organ_id, location, life_stage=None, links=None) -> dict:
        ref = rf.make_ref(record, organ_id=organ_id, location=location, bus_segment_id=self.segment["segment_id"],
                          bus_sequence=self._seq, node=self.node, life_stage=life_stage, links=links)
        self._seq += 1
        evicted = self._ingest.push(ref)
        if evicted is not None:
            self._pending_evictions.append(evicted)
        self._since_drain += 1
        if self._since_drain >= self.drain_every:
            self.drain()
        return ref

    def drain(self):
        for ref in self._ingest.held():
            self._write(ref, self.store / "refs.jsonl")
        self._ingest = es.BoundedIngest(capacity=self.capacity)
        self._since_drain = 0
        if self._pending_evictions:
            by = {}
            for r in self._pending_evictions:
                by.setdefault((r["organ_id"], r["organ_segment_id"]), []).append(r)
            for (organ, oseg), rows in by.items():
                seqs = [r["organ_sequence"] for r in rows if r.get("organ_sequence") is not None]
                loss = {"kind": "bus.loss@1", "bus_segment_id": self.segment["segment_id"], "organ_id": organ,
                        "channel_id": rows[0].get("channel_id"), "organ_segment_id": oseg,
                        "first_dropped_sequence": min(seqs) if seqs else None, "last_dropped_sequence": max(seqs) if seqs else None,
                        "count": len(rows), "dropped_evidence_ids": [r["evidence_id"] for r in rows],
                        "observed_mono": self._stamp(), "standing": "MECHANICAL", "provenance_class": "research",
                        "note": "references dropped under capacity pressure; the organ evidence itself is untouched"}
                self._write(loss, self.store / "losses.jsonl")
            self.segment["coverage"] = "gapped"
            self._pending_evictions = []

    def close(self, *, reason):
        self.drain()
        self.segment = dict(self.segment, closed=True, closed_mono=self._stamp(), close_reason=reason)
        self._write(self.segment, self.store / "segments.jsonl")
        return self.segment
