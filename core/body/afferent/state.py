# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
# PROMOTED 2026-09-13 from research/afferent_bus_v0/state.py (research-qualified donor; contracts preserved).
# The research module remains the reference fixture; this copy is the canonical runtime.
"""`body.state@1` — derived, refoldable current state; never the life record.

A snapshot establishes observed-at-T. A young snapshot is
`last_observed_within_freshness_window`, never "current"."""
from __future__ import annotations

import hashlib
import json

SCHEMA = "body.state@1"
FOLD_VERSION = "body.state@1"
VALIDITY = ("current_under_event_coverage", "last_observed_within_freshness_window", "last_observed_at", "unavailable", "gap_open")
SNAPSHOT_NOTE = "a snapshot establishes observed-at-T; it is not known true until the next poll"


def _latest(records, kind):
    rows = [r for r in records if r.get("kind") == kind]
    return max(rows, key=lambda r: (r["observed_mono"]["mono_ns"], r.get("sequence", 0))) if rows else None


def fold(records, *, gaps, losses, node, now_mono, clock_domain, freshness_windows, channel_kinds) -> dict:
    records = list(records)
    channels = {}
    for ch, kind in channel_kinds.items():
        segs = [r for r in records if r.get("record_kind") == "sensor_segment" and r.get("channel_id") == ch]
        open_segs = [s for s in segs if not s.get("closed_mono")]
        ch_gaps = [g for g in gaps if g.get("channel_id") == ch]
        ch_losses = [l for l in losses if l.get("channel_id") == ch or (l.get("organ_id") or "").endswith(ch)]
        last = max((r for r in records if r.get("channel_id") == ch and r.get("observed_mono")),
                   key=lambda r: r["observed_mono"]["mono_ns"], default=None)
        row = {"kind": kind, "gaps": ch_gaps, "losses": ch_losses, "last_observed_mono": None, "age_ns": None}
        if last is not None:
            row["last_observed_mono"] = last["observed_mono"]["mono_ns"]
            row["age_ns"] = (now_mono - last["observed_mono"]["mono_ns"]) if last["observed_mono"]["clock_domain"] == clock_domain else "UNKNOWN"
        open_loss = [l for l in ch_losses if any(s["segment_id"] == l.get("organ_segment_id") for s in open_segs)]
        if open_loss:
            row["validity"] = "gap_open"
        elif kind == "event_driven" and open_segs:
            row["validity"] = "current_under_event_coverage"
        elif kind == "unavailable" or last is None:
            row["validity"] = "unavailable"
        elif isinstance(row["age_ns"], int) and row["age_ns"] <= freshness_windows.get(ch, -1):
            row["validity"] = "last_observed_within_freshness_window"; row["note"] = SNAPSHOT_NOTE
        else:
            row["validity"] = "last_observed_at"
        channels[ch] = row
    proc = _latest(records, "proc.snapshot@1")
    sock = _latest(records, "net.socket_snapshot@1")
    unit = _latest(records, "unit.snapshot@1")
    pages = {}
    for r in records:
        if r.get("schema_version") == "browser.observation@1":
            pages[r["page_id"]] = {"page_id": r["page_id"], "context_id": r["context_id"], "url": r["url"],
                                   "document_sha256": r["document_sha256"], "observed_mono": r["observed_mono"]["mono_ns"]}
    state = {"schema_version": SCHEMA, "fold_version": FOLD_VERSION, "body_node_id": node["body_node_id"],
             "now_mono": now_mono, "clock_domain": clock_domain, "channels": channels,
             "process_instances": ([{"pid": p["pid"], "instance_id": p["instance_id"], "observed_mono": proc["observed_mono"]["mono_ns"]}
                                    for p in proc["payload"]["processes"]] if proc else []),
             "sockets": ([s.get("socket_key") for s in sock["payload"]["sockets"]] if sock else []),
             "units": ([u["name"] for u in unit["payload"]["units"]] if unit else []),
             "browser_pages": sorted(pages.values(), key=lambda p: p["page_id"]),
             "note": "derived current state; the life record is the retained evidence"}
    state["state_sha256"] = hashlib.sha256(json.dumps(state, sort_keys=True, default=str).encode()).hexdigest()
    return state
