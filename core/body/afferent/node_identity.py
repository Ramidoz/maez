# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
# PROMOTED 2026-09-13 from research/afferent_bus_v0/node_identity.py (research-qualified donor; contracts preserved).
# The research module remains the reference fixture; this copy is the canonical runtime.
"""`body.node.identity_conflict@1` — one node id under overlapping incompatible
substrate evidence. Qualified here with research identities only."""
from __future__ import annotations

import hashlib
from datetime import datetime

RESOLUTIONS = ("migration", "accidental_clone", "succession", "unknown")
NODE_IDENTITY_CONFLICT_OPEN = "NODE_IDENTITY_CONFLICT_OPEN"
NODE_IDENTITY_CONFLICT_UNRESOLVED = "NODE_IDENTITY_CONFLICT_UNRESOLVED"


def _t(s):
    return datetime.fromisoformat(s)


def _incompatible(a, b) -> bool:
    return a["boot_id"] != b["boot_id"] or a.get("machine_attributes") != b.get("machine_attributes")


def detect_conflicts(witnesses) -> list:
    out = []
    ws = sorted(witnesses, key=lambda w: w["first_seen_wall"])
    for i, a in enumerate(ws):
        for b in ws[i + 1:]:
            if a["body_node_id"] != b["body_node_id"] or not _incompatible(a, b):
                continue
            start, end = max(_t(a["first_seen_wall"]), _t(b["first_seen_wall"])), min(_t(a["last_seen_wall"]), _t(b["last_seen_wall"]))
            if start < end:
                cid = hashlib.sha256(f"{a['body_node_id']}|{a['source_record_id']}|{b['source_record_id']}".encode()).hexdigest()[:16]
                out.append({"kind": "body.node.identity_conflict@1", "conflict_id": cid, "body_node_id": a["body_node_id"],
                            "witnesses": [a, b], "overlap": [start.isoformat(), end.isoformat()],
                            "status": "open", "resolution": None,
                            "note": "no mechanism chooses which substrate owns the identity"})
    return out


def resolution(*, conflict_id, resolution, attested_by) -> dict:
    if resolution not in RESOLUTIONS:
        raise ValueError(f"resolution must be one of {RESOLUTIONS}")
    if attested_by != "owner":
        raise ValueError("a conflict is resolved only by owner attestation")
    return {"kind": "body.node.conflict_resolution@1", "conflict_id": conflict_id, "resolution": resolution,
            "attested_by": attested_by}


def participation(body_node_id, *, conflicts, resolutions) -> tuple:
    res = {r["conflict_id"]: r["resolution"] for r in resolutions}
    for c in conflicts:
        if c["body_node_id"] != body_node_id:
            continue
        r = res.get(c["conflict_id"])
        if r is None:
            return False, NODE_IDENTITY_CONFLICT_OPEN
        if r == "unknown":
            return False, NODE_IDENTITY_CONFLICT_UNRESOLVED
    return True, None
