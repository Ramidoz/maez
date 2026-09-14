# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
# PROMOTED 2026-09-13 from research/afferent_bus_v0/topology.py (research-qualified donor; contracts preserved).
# The research module remains the reference fixture; this copy is the canonical runtime.
"""`body.topology@2` — the qualified proprioception fold plus browser, artifact
and rendered-surface contributors. Edges need a mechanism; coincidence is
refused and the refusal is recorded."""
from __future__ import annotations

import hashlib
import json

from core.body.senses import topology as proprio

SCHEMA = "body.topology@2"
REFUSED_JOINS = ({"kind": "surface→page", "reason": "no qualified identity mechanism joins a rendered surface to a browser page; timing is not one"},)


def fold(records, *, node) -> dict:
    records = list(records)
    proprio_records = [r for r in records if r.get("record_kind") == "sensor_record" or (r.get("kind") or "").startswith(("proc.", "net.", "unit.", "dev.", "fs."))]
    base = proprio.fold(proprio_records, node=node)
    nodes = {n["id"]: n for n in base["nodes"]}
    edges = list(base["edges"])

    def add_node(nid, kind, ev, **attrs):
        n = nodes.setdefault(nid, {"id": nid, "kind": kind, "evidence": [], **attrs})
        if ev not in n["evidence"]:
            n["evidence"].append(ev)

    def add_edge(kind, src, dst, ids, mechanism, mono):
        edges.append({"kind": kind, "src": src, "dst": dst, "evidence": {"record_ids": ids, "mechanism": mechanism},
                      "body_node_id": node["body_node_id"], "observed_mono": mono, "validity": "last_observed"})

    obs_by_id = {}
    for r in records:
        if r.get("schema_version") == "browser.observation@1":
            oid = r["observation_id"]; obs_by_id[oid] = r
            c, p, f = f"browser_context:{r['context_id']}", f"browser_page:{r['page_id']}", f"browser_frame:{r['frame_id']}"
            add_node(c, "browser_context", oid); add_node(p, "browser_page", oid); add_node(f, "browser_frame", oid, loader_id=r["native_document_identity"].get("loader_id"))
            add_edge("context→page", c, p, [oid], "browser_native_ids:context_id+page_id", r["observed_mono"])
            add_edge("page→frame", p, f, [oid], "browser_native_ids:frame_id+loaderId", r["observed_mono"])
    for r in records:
        if r.get("schema_version") == "artifact.bytes@1":
            aid = f"artifact:{r['artifact_id']}"
            add_node(aid, "artifact", r["acquisition_id"], byte_length=r.get("byte_length"))
            pr = r.get("production_relation") or {}
            if pr.get("kind") == "browser_response" and pr.get("page_id") and pr.get("observation_id") in obs_by_id:
                add_edge("browser_response→artifact", f"browser_page:{pr['page_id']}", aid,
                         [r["acquisition_id"], pr["observation_id"]], "production_relation:browser_response", r["acquired_mono"])
    for r in records:
        if r.get("record_kind") == "frame" and r.get("sensor_id"):
            s, f = f"surface:{r['sensor_id']}", f"frame:{r.get('transport_payload_sha256') or r.get('transport_buffer_sha256')}"
            fid = f"{r.get('segment_id')}:{r.get('delivery_sequence')}"
            add_node(s, "rendered_surface", fid); add_node(f, "sensed_frame", fid, segment_id=r.get("segment_id"))
            add_edge("surface→sensed_frame", s, f, [fid], "screen_nerve_record:segment+delivery_sequence",
                     {"mono_ns": r.get("dequeue_mono_ns"), "clock_domain": "screen_nerve:host_monotonic"})
    topo = {"schema_version": SCHEMA, "body_node_id": node["body_node_id"],
            "nodes": sorted(nodes.values(), key=lambda n: n["id"]),
            "edges": sorted(edges, key=lambda e: (e["kind"], e["src"], e["dst"])),
            "refused_joins": list(REFUSED_JOINS), "edge_rule": base["edge_rule"],
            "subscribed_body_fold": base["subscribed_body_fold"], "coverage": base["coverage"], "gaps": base["gaps"],
            "records_folded": sorted(str(r.get("event_id") or r.get("observation_id") or r.get("acquisition_id")
                                         or f"{r.get('segment_id')}:{r.get('delivery_sequence')}") for r in records)}
    topo["topology_sha256"] = hashlib.sha256(json.dumps(topo, sort_keys=True, default=str).encode()).hexdigest()
    return topo
