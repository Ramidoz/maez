# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
# PROMOTED 2026-09-13 from research/machine_proprioception_v0/topology.py (research-qualified donor; contracts preserved).
# The research module remains the reference fixture; this copy is the canonical runtime.
"""Mechanically evidenced topology, composing the Subscribed Body fold.

Nodes come from snapshots and native events. An edge exists only when one
record mechanically establishes both ends: a socket row whose owner pid
matches a process instance in a snapshot, a `/proc/<pid>/exe` readlink, a
unit whose MainPID (and cgroup, when both are present) match a process. Every
edge carries the record ids and the mechanism. Temporal proximity creates
nothing. The Subscribed Body's `fold_topology` is applied to the native
events (mapped onto its own event kinds) and embedded, gaps included, so the
existing coverage semantics govern this fold too.
"""
from __future__ import annotations

import hashlib
import json

from core.body.subscribed import event_stream as es

SCHEMA = "machine_proprioception.topology@1"


def _latest(records, kind):
    rows = [r for r in records if r.get("kind") == kind]
    return max(rows, key=lambda r: (r["observed_mono"]["mono_ns"], r.get("sequence", 0))) if rows else None


def _body_events(records) -> list:
    out = []
    for r in records:
        if r.get("kind") != "fs.event@1":
            continue
        p = r["payload"]
        subject = p.get("watch_path", "") + "/" + p.get("name", "")
        out.append({"segment_id": r["segment_id"], "event_id": r["event_id"],
                    "sequence": r["sequence"], "monotonic_ns": r["observed_mono"]["mono_ns"],
                    "wall_clock_utc": r.get("observed_wall", {}).get("wall_utc", ""),
                    "source": "inotify", "kind": es.KIND_FILE_CHANGED, "subject": subject,
                    "payload_sha256": r.get("payload_sha256", "")})
    return out


def fold(records, *, node) -> dict:
    records = list(records)
    nodes, edges = {}, []

    def add_node(nid, kind, evidence_id, **attrs):
        n = nodes.setdefault(nid, {"id": nid, "kind": kind, "evidence": [], **attrs})
        if evidence_id not in n["evidence"]:
            n["evidence"].append(evidence_id)

    def add_edge(kind, src, dst, record_ids, mechanism, mono):
        edges.append({"kind": kind, "src": src, "dst": dst,
                      "evidence": {"record_ids": record_ids, "mechanism": mechanism},
                      "body_node_id": node["body_node_id"], "observed_mono": mono,
                      "validity": "last_observed"})

    add_node(f"body:{node['body_node_id']}", "body_node", "body_node")
    proc = _latest(records, "proc.snapshot@1")
    by_pid = {}
    if proc:
        for p in proc["payload"]["processes"]:
            pid_node = f"proc:{p['instance_id']}"
            add_node(pid_node, "process_instance", proc["event_id"], pid=p["pid"],
                     starttime_ticks=p.get("starttime_ticks"))
            by_pid[p["pid"]] = p
            if p.get("exe"):
                add_node(f"exe:{p['exe']}", "executable", proc["event_id"])
                add_edge("process→executable", pid_node, f"exe:{p['exe']}", [proc["event_id"]],
                         p.get("exe_basis", "readlink(/proc/<pid>/exe)"), proc["observed_mono"])
    sock = _latest(records, "net.socket_snapshot@1")
    if sock:
        for s in sock["payload"]["sockets"]:
            sid = f"socket:{s.get('inode') or s['socket_key']}"
            add_node(sid, "socket", sock["event_id"], key=s["socket_key"])
            owner = s.get("owner") or {}
            if owner.get("pid") and owner["pid"] in by_pid and owner.get("basis") != "unknown":
                add_edge("process→socket", f"proc:{by_pid[owner['pid']]['instance_id']}", sid,
                         [sock["event_id"], proc["event_id"]], "socket_owner_pid+instance_match",
                         sock["observed_mono"])
    unit = _latest(records, "unit.snapshot@1")
    if unit:
        for u in unit["payload"]["units"]:
            uid = f"unit:{u['name']}"
            add_node(uid, "systemd_unit", unit["event_id"], object_path=u.get("object_path"))
            mp = u.get("main_pid")
            if mp and mp in by_pid:
                p = by_pid[mp]
                cg_ok = (u.get("control_group") and p.get("cgroup")
                         and u["control_group"].endswith(p["cgroup"]) or u.get("control_group") == p.get("cgroup"))
                if cg_ok or not u.get("control_group"):
                    add_edge("unit→process", uid, f"proc:{p['instance_id']}",
                             [unit["event_id"], proc["event_id"]],
                             "unit_main_pid+cgroup_match" if cg_ok else "unit_main_pid_only",
                             unit["observed_mono"])
    dev = _latest(records, "dev.snapshot@1")
    if dev:
        for d in dev["payload"]["devices"]:
            add_node(f"device:{d['devpath']}", "device", dev["event_id"], bus=d.get("bus"))
    for r in records:
        if r.get("kind") == "fs.event@1":
            p = r["payload"]
            add_node(f"file:{p.get('watch_path', '')}/{p.get('name', '')}", "file", r["event_id"])

    sb = es.fold_topology(_body_events(records))
    topo = {"schema_version": SCHEMA, "body_node_id": node["body_node_id"],
            "nodes": sorted(nodes.values(), key=lambda n: n["id"]),
            "edges": sorted(edges, key=lambda e: (e["kind"], e["src"], e["dst"])),
            "edge_rule": "an edge exists only with a mechanism and record ids; proximity is never one",
            "subscribed_body_fold": sb,
            "coverage": sb["coverage"], "gaps": sb["gaps"],
            "records_folded": sorted(r["event_id"] for r in records)}
    topo["topology_sha256"] = hashlib.sha256(
        json.dumps(topo, sort_keys=True, default=str).encode("utf-8")).hexdigest()
    return topo
