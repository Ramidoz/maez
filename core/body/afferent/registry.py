# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
# PROMOTED 2026-09-13 from research/afferent_bus_v0/registry.py (research-qualified donor; contracts preserved).
# The research module remains the reference fixture; this copy is the canonical runtime.
"""`body.organ@1` as a fold over append-only registry events.

configured, armed, last liveness witness, last opportunity and last output
are five facts. None is derived from another and there is no `alive`.
"""
from __future__ import annotations

SCHEMA = "body.organ@1"
ADMISSION_STAGES = ("research_qualified", "canonical_shadow", "canonical_body", "retired")


def _stamp(node, at_mono):
    return {"mono_ns": int(at_mono), "clock_domain": node["clock_domains"]["mono"]}


def registered(*, organ_id, node, backend_id, backend_version, channels, requires_gui, requires_owner_grant,
               requires_privilege, config_sha256, at_mono) -> dict:
    return {"kind_record": "organ.registered", "organ_id": organ_id, "body_node_id": node["body_node_id"],
            "backend_id": backend_id, "backend_version": backend_version, "channels": list(channels),
            "requires_gui": bool(requires_gui), "requires_owner_grant": requires_owner_grant,
            "requires_privilege": requires_privilege, "config_sha256": config_sha256, "at": _stamp(node, at_mono),
            "admission_stage": "research_qualified"}


def armed(*, organ_id, node, at_mono, armed_state=True) -> dict:
    return {"kind_record": "organ.armed", "organ_id": organ_id, "armed": bool(armed_state), "at": _stamp(node, at_mono)}


def liveness(*, organ_id, node, at_mono, basis) -> dict:
    return {"kind_record": "organ.liveness@1", "organ_id": organ_id, "at": _stamp(node, at_mono), "basis": basis,
            "note": "proves the witness occurred then; not liveness at any later instant"}


def fold(events, *, opportunities, outputs, uses, coverage_now, now_mono, clock_domain) -> dict:
    rows = {}
    for e in events:
        oid = e["organ_id"]
        row = rows.setdefault(oid, {"schema_version": SCHEMA, "organ_id": oid, "configured": False, "armed": False,
                                    "last_liveness_witness": None, "last_opportunity": None, "last_output": None,
                                    "coverage_now": {}, "admission_stage": "research_qualified"})
        k = e["kind_record"]
        if k == "organ.registered":
            row.update({"body_node_id": e["body_node_id"], "backend_id": e["backend_id"], "backend_version": e["backend_version"],
                        "channels": e["channels"], "requires_gui": e["requires_gui"], "requires_owner_grant": e["requires_owner_grant"],
                        "requires_privilege": e["requires_privilege"], "configured": bool(e.get("config_sha256")),
                        "admission_stage": e.get("admission_stage", "research_qualified")})
        elif k == "organ.armed":
            row["armed"] = e["armed"]
        elif k == "organ.liveness@1":
            age = (now_mono - e["at"]["mono_ns"]) if e["at"]["clock_domain"] == clock_domain else "UNKNOWN"
            row["last_liveness_witness"] = {"at_mono": e["at"]["mono_ns"], "age_ns": age, "basis": e["basis"],
                                            "clock_domain": e["at"]["clock_domain"]}
    for o in opportunities:
        if o["organ_id"] in rows:
            cur = rows[o["organ_id"]]["last_opportunity"]
            if cur is None or o["at"]["mono_ns"] > cur["at_mono"]:
                rows[o["organ_id"]]["last_opportunity"] = {"at_mono": o["at"]["mono_ns"], "kind": o["kind"], "basis": o["basis"]}
    for o in outputs:
        if o["organ_id"] in rows:
            cur = rows[o["organ_id"]]["last_output"]
            if cur is None or o["at"]["mono_ns"] > cur["at_mono"]:
                rows[o["organ_id"]]["last_output"] = {"at_mono": o["at"]["mono_ns"], "evidence_id": o["evidence_id"]}
    for oid, row in rows.items():
        row["coverage_now"] = {ch["channel_id"]: coverage_now.get(ch["channel_id"], {"standing": "unknown"})
                               for ch in row.get("channels", [])}
    return rows
