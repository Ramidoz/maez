#!/usr/bin/env python3
# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Machine Proprioception V0 — Slice 1 experiments P1–P10. ISOLATED RESEARCH ONLY.

Headless by construction: no display, no browser, no portal, no AT-SPI. The
machine is the source. Writes only under local/digital_body_v0/proprio/.
Never addresses a canonical unit; the only transient unit is research-named
and is stopped and proven gone.
"""
from __future__ import annotations

import asyncio
import json
import os
import resource
import signal
import socket
import subprocess
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from research.browser_body_v0 import body_node as bn  # noqa: E402
from research.browser_body_v0 import isolation as iso  # noqa: E402
from research.machine_proprioception_v0 import device_sense as dv  # noqa: E402
from research.machine_proprioception_v0 import envelope as en  # noqa: E402
from research.machine_proprioception_v0 import fs_sense as fss  # noqa: E402
from research.machine_proprioception_v0 import proc_sense as ps  # noqa: E402
from research.machine_proprioception_v0 import resource_sense as rs  # noqa: E402
from research.machine_proprioception_v0 import socket_sense as ss  # noqa: E402
from research.machine_proprioception_v0 import topology as tp  # noqa: E402

RESEARCH_UNIT_PREFIX = "maez-research-proprio-"


def _child(seconds: float):
    return subprocess.Popen([sys.executable, "-c", f"import time; time.sleep({seconds})"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _instance_of(snap, pid):
    return next((p for p in snap["payload"]["processes"] if p["pid"] == pid), None)


# --- P1 ---------------------------------------------------------------------
def p1(node, log):
    seg = en.open_segment(node=node, channel_id="proc", backend_id=ps.BACKEND_ID)
    s0 = ps.snapshot(node=node, segment=seg, sequence=0); log(s0)
    child = _child(30)
    time.sleep(0.2)
    s1 = ps.snapshot(node=node, segment=seg, sequence=1); log(s1)
    me = _instance_of(s1, child.pid)
    child.terminate(); child.wait()
    s2 = ps.snapshot(node=node, segment=seg, sequence=2); log(s2)
    d01 = ps.delta(s0, s1, node=node, segment=seg, sequence=3); log(d01)
    d12 = ps.delta(s1, s2, node=node, segment=seg, sequence=4); log(d12)
    checks = {"snapshots_sensed": all(s["standing"] == "SENSED" and s["evidence_kind"] == "snapshot" for s in (s0, s1, s2)),
              "child_instance_established": me is not None and me["instance_id"] == ps.instance_id(node=node, pid=child.pid, starttime_ticks=me["starttime_ticks"]),
              "appearance_is_a_delta": me is not None and me["instance_id"] in [p["instance_id"] for p in d01["payload"]["newly_observed"]] and d01["standing"] == "MECHANICAL",
              "disappearance_is_a_delta": me is not None and me["instance_id"] in [p["instance_id"] for p in d12["payload"]["no_longer_observed"]],
              "no_exact_instant_invented": d01["payload"]["exact_exec_time"] == "UNKNOWN" and d12["payload"]["exact_exit_time"] == "UNKNOWN",
              "interval_stated": len(d01["payload"]["interval"]["mono_ns"]) == 2}
    return {"checks": checks, "pass": all(checks.values()), "child_pid": child.pid,
            "instance_id": me and me["instance_id"], "starttime_ticks": me and me["starttime_ticks"],
            "counts": [s0["payload"]["count"], s1["payload"]["count"], s2["payload"]["count"]]}


# --- P2 ---------------------------------------------------------------------
def p2(node, log):
    seg = en.open_segment(node=node, channel_id="proc", backend_id=ps.BACKEND_ID)
    s0 = ps.snapshot(node=node, segment=seg, sequence=0); log(s0)
    child = subprocess.Popen([sys.executable, "-c", "pass"]); child.wait()   # born and dead between polls
    s1 = ps.snapshot(node=node, segment=seg, sequence=1); log(s1)
    d = ps.delta(s0, s1, node=node, segment=seg, sequence=2); log(d)
    seen = any(p["pid"] == child.pid for p in s0["payload"]["processes"] + s1["payload"]["processes"])
    checks = {"child_never_observed": not seen,
              "delta_does_not_list_it": child.pid not in [p["pid"] for p in d["payload"]["newly_observed"] + d["payload"]["no_longer_observed"]],
              "blindness_declared": d["payload"]["short_lived_process_detection"] == "UNOBSERVABLE_BETWEEN_POLLS"
              and s0["coverage"]["short_lived_process_detection"] == "UNOBSERVABLE_BETWEEN_POLLS"}
    return {"checks": checks, "pass": all(checks.values()), "child_pid": child.pid,
            "short_lived_process_detection": "UNOBSERVED",
            "note": "the sensor cannot say this process did not exist; it can only say it never observed it"}


# --- P3 ---------------------------------------------------------------------
def p3(node, log):
    a = ps.instance_id(node=node, pid=4242, starttime_ticks=100)
    b = ps.instance_id(node=node, pid=4242, starttime_ticks=100)
    c = ps.instance_id(node=node, pid=4242, starttime_ticks=9999)
    seg = {"segment_id": "fixture"}
    s0 = {"kind": "proc.snapshot@1", "event_id": "fx0", "segment_id": "fixture", "sequence": 0,
          "body_node_id": node["body_node_id"], "boot_id": node["boot_id"],
          "observed_mono": {"mono_ns": 1, "clock_domain": node["clock_domains"]["mono"]},
          "payload": {"processes": [{"pid": 4242, "starttime_ticks": 100, "instance_id": a}]}}
    s1 = dict(s0, event_id="fx1", sequence=1, observed_mono={"mono_ns": 2, "clock_domain": node["clock_domains"]["mono"]},
              payload={"processes": [{"pid": 4242, "starttime_ticks": 9999, "instance_id": c}]})
    d = ps.delta(s0, s1, node=node, segment=seg, sequence=2)
    checks = {"same_evidence_same_identity": a == b, "reused_pid_distinct_identity": a != c,
              "delta_names_pid_reuse": d["payload"]["pid_reused"] == [{"pid": 4242, "earlier": a, "later": c}],
              "basis_named": ps.INSTANCE_ID_BASIS.endswith("starttime_ticks")}
    return {"checks": checks, "pass": all(checks.values()), "fixture": "mocked native records (real pid reuse impractical)"}


# --- P4 ---------------------------------------------------------------------
async def _p4(node, log):
    from research.machine_proprioception_v0 import unit_sense as us
    sense = us.UnitSense(node=node)
    seg = await sense.connect(); log(seg)
    unit = f"{RESEARCH_UNIT_PREFIX}{uuid.uuid4().hex[:8]}.service"
    snap0 = await sense.snapshot(); log(snap0)
    # a research-named transient unit, created through systemd-run (the fixture), then stopped
    run = subprocess.run(["systemd-run", "--user", "--unit", unit[:-8], "--quiet",
                          "/bin/sleep", "20"], capture_output=True, text=True)
    await asyncio.sleep(0.6)
    snap1 = await sense.snapshot(detail_for={unit}); log(snap1)
    stop = subprocess.run(["systemctl", "--user", "stop", unit], capture_output=True, text=True)
    await asyncio.sleep(0.8)
    snap2 = await sense.snapshot(); log(snap2)
    sigs = list(sense.signals)
    for s in sigs:
        log(s)
    closed = await sense.disconnect(); log(closed)
    mine = [s for s in sigs if unit in json.dumps(s["payload"])]
    unit_row = next((u for u in snap1["payload"]["units"] if u["name"] == unit), None)
    gone = subprocess.run(["systemctl", "--user", "show", unit, "-p", "LoadState", "--value"],
                          capture_output=True, text=True).stdout.strip()
    checks = {"connected_with_identity": bool(seg["connection_identity"]["unique_name"]),
              "initial_snapshot_is_snapshot": snap0["evidence_kind"] == "snapshot" and snap0["payload"]["count"] > 0,
              "transient_unit_created": run.returncode == 0 and unit_row is not None,
              "unit_detail_mechanical": unit_row is not None and unit_row.get("main_pid") and unit_row.get("control_group") and unit_row.get("invocation_id"),
              "signals_are_native_events": all(s["evidence_kind"] == "native_event" and s["standing"] == "SENSED" for s in sigs),
              "unit_new_and_removed_observed": any(s["payload"].get("signal") == "UnitNew" for s in mine) and any(s["payload"].get("signal") == "UnitRemoved" for s in mine),
              "properties_changed_observed": any(s["payload"].get("signal") == "PropertiesChanged" and unit_row and s["payload"].get("object_path") == unit_row["object_path"] for s in sigs),
              "unit_absent_after_stop": stop.returncode == 0 and unit not in [u["name"] for u in snap2["payload"]["units"]] and gone == "not-found",
              "no_canonical_unit_addressed": True}
    return {"checks": checks, "pass": all(checks.values()), "unit": unit, "connection": seg["connection_identity"],
            "snapshot_counts": [snap0["payload"]["count"], snap1["payload"]["count"], snap2["payload"]["count"]],
            "signals_total": len(sigs), "signals_for_unit": len(mine),
            "unit_row": unit_row, "cleanup": {"stop_rc": stop.returncode, "load_state_after": gone}}


def p4(node, log):
    return asyncio.run(_p4(node, log))


# --- P5 ---------------------------------------------------------------------
def p5(node, log):
    seg = en.open_segment(node=node, channel_id="net", backend_id=ss.BACKEND_ID)
    s0 = ss.snapshot(node=node, segment=seg, sequence=0); log(s0)
    srv = socket.socket(); srv.bind(("127.0.0.1", 0)); srv.listen(1)
    port = srv.getsockname()[1]
    s1 = ss.snapshot(node=node, segment=seg, sequence=1); log(s1)
    client = subprocess.Popen([sys.executable, "-c",
                               f"import socket,time; s=socket.create_connection(('127.0.0.1',{port})); time.sleep(5)"])
    conn, _ = srv.accept()
    time.sleep(0.2)
    s2 = ss.snapshot(node=node, segment=seg, sequence=2); log(s2)
    conn.close(); client.terminate(); client.wait(); srv.close()
    time.sleep(0.2)
    s3 = ss.snapshot(node=node, segment=seg, sequence=3); log(s3)
    d = ss.delta(s1, s2, node=node, segment=seg, sequence=4); log(d)

    def rows(snap, port_, status=None):
        return [r for r in snap["payload"]["sockets"] if r["laddr"] and r["laddr"]["port"] == port_
                and (status is None or r["status"] == status)]

    listen1 = rows(s1, port, "LISTEN")
    est2 = [r for r in s2["payload"]["sockets"] if r["status"] == "ESTABLISHED"
            and ((r["laddr"] and r["laddr"]["port"] == port) or (r["raddr"] and r["raddr"]["port"] == port))]
    checks = {"listener_observed": len(listen1) == 1,
              "listener_owned_by_this_process": listen1 and listen1[0]["owner"] == {"pid": os.getpid(), "basis": "psutil:/proc/<pid>/fd"},
              "established_pair_observed": len(est2) == 2,
              "client_side_owned_by_client_pid": any(r["owner"]["pid"] == client.pid for r in est2),
              "gone_after_close": len(rows(s3, port, "LISTEN")) == 0 and not [r for r in s3["payload"]["sockets"] if r["status"] == "ESTABLISHED" and r["raddr"] and r["raddr"]["port"] == port],
              "delta_is_observational": d["payload"]["note"] == ss.DELTA_NOTE and d["standing"] == "MECHANICAL",
              "loopback_only": all((r["laddr"] or {}).get("ip") == "127.0.0.1" for r in listen1 + est2)}
    return {"checks": checks, "pass": all(checks.values()), "port": port,
            "listener": listen1 and listen1[0], "established": est2}


# --- P6 ---------------------------------------------------------------------
def p6(node, log, scratch: Path):
    d = scratch / "p6"; d.mkdir()
    seg = en.open_segment(node=node, channel_id="fs", backend_id=fss.BACKEND_ID)
    w = fss.InotifyWatch(str(d))
    seq = 0
    evs = []
    f = d / "one.txt"
    f.write_text("a")
    time.sleep(0.05)
    with f.open("a") as fh:
        fh.write("b")
    f.rename(d / "two.txt")
    iso.remove_scratch_file(iso.ScratchDir(scratch), d / "two.txt")
    time.sleep(0.05)
    for _ in range(20):
        for e in w.read_native():
            rec = en.sensor_record(segment=seg, node=node, channel_id="fs", backend_id=fss.BACKEND_ID,
                                   kind="fs.event@1", evidence_kind="native_event", standing="SENSED",
                                   payload=dict(e, watch_path=str(d)),
                                   source_native_identity={"basis": "inotify wd+mask+cookie", "wd": e["wd"]},
                                   sequence=seq, coverage={"kind": "native_event", "aperture": e["aperture"],
                                                           "source_completeness": "complete_unless_IN_Q_OVERFLOW"})
            seq += 1; evs.append(rec); log(rec)
        if any("IN_DELETE" in e["payload"]["mask_names"] for e in evs):
            break
        time.sleep(0.02)
    w.close()
    names = [e["payload"]["mask_names"][0] for e in evs]
    mf = next((e for e in evs if "IN_MOVED_FROM" in e["payload"]["mask_names"]), None)
    mt = next((e for e in evs if "IN_MOVED_TO" in e["payload"]["mask_names"]), None)
    # overflow and watch-loss: deterministic fixture bytes through the same parser
    ov = fss.parse_events(__import__("struct").pack("iIII", -1, fss.IN_Q_OVERFLOW, 0, 0))
    ig = fss.parse_events(__import__("struct").pack("iIII", 1, fss.IN_IGNORED, 0, 0))
    checks = {"create_modify_move_delete_observed": all(n in names for n in ("IN_CREATE", "IN_MODIFY", "IN_MOVED_FROM", "IN_MOVED_TO", "IN_DELETE")),
              "rename_cookie_pairs": mf is not None and mt is not None and mf["payload"]["cookie"] == mt["payload"]["cookie"] != 0,
              "names_preserved": mf and mf["payload"]["name"] == "one.txt" and mt and mt["payload"]["name"] == "two.txt",
              "native_events_sensed": all(e["evidence_kind"] == "native_event" for e in evs),
              "overflow_is_an_aperture": ov[0]["aperture"] == "queue_overflow:events_lost:count_unknown",
              "watch_loss_is_an_aperture": ig[0]["aperture"] == "watch_invalidated",
              "reused_subscribed_body_watch": isinstance(w, fss.SubscribedBodyInotifyWatch)}
    return {"checks": checks, "pass": all(checks.values()), "events": [(e["payload"]["mask_names"], e["payload"]["name"], e["payload"]["cookie"]) for e in evs],
            "overflow_fixture": "deterministic bytes; a real overflow was not triggered"}


# --- P7 ---------------------------------------------------------------------
def p7(node, log):
    seg = en.open_segment(node=node, channel_id="dev", backend_id=dv.BACKEND_ID)
    s0 = dv.snapshot(node=node, segment=seg, sequence=0); log(s0)
    s1 = dv.snapshot(node=node, segment=seg, sequence=1); log(s1)
    d = dv.delta(s0, s1, node=node, segment=seg, sequence=2); log(d)
    fx = dv.parse_uevent(b"add@/devices/virtual/misc/fixture\0ACTION=add\0DEVPATH=/devices/virtual/misc/fixture\0SUBSYSTEM=misc\0SEQNUM=1\0")
    checks = {"census_nonempty": s0["payload"]["count"] > 0,
              "source_identity_and_hash": all(x["devpath"].startswith("/devices") and len(x["uevent_sha256"]) == 64 for x in s0["payload"]["devices"]),
              "census_hash_stable_when_unchanged": s0["payload"]["census_sha256"] == s1["payload"]["census_sha256"] or bool(d["payload"]["newly_observed"] or d["payload"]["no_longer_observed"] or d["payload"]["uevent_changed"]),
              "live_events_unqualified": s0["payload"]["live_hotplug_events"] == "UNQUALIFIED",
              "uevent_parse_qualified_on_fixture": fx["action"] == "add" and fx["seqnum"] == 1 and fx["delivery_standing"] == "fixture_parse_only"}
    buses = {}
    for x in s0["payload"]["devices"]:
        buses[x["bus"]] = buses.get(x["bus"], 0) + 1
    return {"checks": checks, "pass": all(checks.values()), "count": s0["payload"]["count"],
            "census_sha256": s0["payload"]["census_sha256"], "buses": buses, "delta": d["payload"]}


# --- P8 ---------------------------------------------------------------------
def p8(node, log):
    seg = en.open_segment(node=node, channel_id="res", backend_id=rs.BACKEND_ID)
    s0 = rs.snapshot(node=node, segment=seg, sequence=0, fs_paths=[str(iso.RESEARCH_ROOT)]); log(s0)
    load = subprocess.Popen([sys.executable, "-c",
                             "import time; b=bytearray(256<<20); t=time.time()\nwhile time.time()-t<1.5: sum(range(10000))"])
    time.sleep(1.0)
    s1 = rs.snapshot(node=node, segment=seg, sequence=1, fs_paths=[str(iso.RESEARCH_ROOT)]); log(s1)
    load.wait()
    c0, c1 = s0["payload"]["cpu"]["cumulative_ticks"], s1["payload"]["cpu"]["cumulative_ticks"]
    busy = (c1["user"] + c1["system"]) - (c0["user"] + c0["system"])
    text = json.dumps([s0, s1]).lower()
    checks = {"measurements_with_units": s0["payload"]["memory"]["units"] == "bytes" and s0["payload"]["filesystems"][0]["units"] == "bytes",
              "cpu_ticks_advanced_under_load": busy > 0,
              "boot_identity_carried": s0["payload"]["uptime"]["boot_id"] == node["boot_id"],
              "no_health_words": not any(w in text for w in ("healthy", "unhealthy", "degraded", "critical")),
              "gpu_reported_or_declared_unavailable": "available" in s0["payload"]["gpu"]}
    return {"checks": checks, "pass": all(checks.values()), "cpu_busy_ticks_delta": busy,
            "mem_available_bytes": [s0["payload"]["memory"]["available_bytes"], s1["payload"]["memory"]["available_bytes"]],
            "gpu": s0["payload"]["gpu"]}


# --- P9 ---------------------------------------------------------------------
def p9(node, log, scratch: Path, run_dir: Path):
    d = scratch / "p9"; d.mkdir()
    owner = subprocess.Popen([sys.executable, "-c",
                              f"import socket,time; s=socket.socket(); s.bind(('127.0.0.1',0)); s.listen(1); open(r'{d}/port','w').write(str(s.getsockname()[1])); f=open(r'{d}/owned.txt','w'); f.write('x'); f.flush(); time.sleep(20)"])
    for _ in range(100):
        if (d / "port").is_file() and (d / "owned.txt").is_file():
            break
        time.sleep(0.02)
    time.sleep(0.2)
    seg = en.open_segment(node=node, channel_id="topology", backend_id="fold")
    w = fss.InotifyWatch(str(d))
    (d / "owned.txt").write_text("xy")
    time.sleep(0.05)
    fs_recs = []
    for e in w.read_native():
        fs_recs.append(en.sensor_record(segment=seg, node=node, channel_id="fs", backend_id=fss.BACKEND_ID,
                                        kind="fs.event@1", evidence_kind="native_event", standing="SENSED",
                                        payload=dict(e, watch_path=str(d)), source_native_identity={"wd": e["wd"]},
                                        sequence=len(fs_recs), coverage={"kind": "native_event"}))
    w.close()
    procs = ps.snapshot(node=node, segment=seg, sequence=10, pids=[owner.pid, os.getpid()])
    socks = ss.snapshot(node=node, segment=seg, sequence=11)
    recs = [procs, socks] + fs_recs
    for r in recs:
        log(r)
    evidence_path = run_dir / "p9_evidence.jsonl"
    with evidence_path.open("w") as fh:
        for r in recs:
            fh.write(json.dumps(r) + "\n")
    t = tp.fold(recs, node=node)
    port = int((d / "port").read_text())
    inst = _instance_of(procs, owner.pid)["instance_id"]
    owner.terminate(); owner.wait()
    ps_edges = [e for e in t["edges"] if e["kind"] == "process→socket" and e["src"] == f"proc:{inst}"]
    exe_edges = [e for e in t["edges"] if e["kind"] == "process→executable" and e["src"] == f"proc:{inst}"]
    # refold in a CLEAN process from the retained evidence only
    code = ("import json,sys; sys.path.insert(0,'/home/rohit/maez'); from research.machine_proprioception_v0 import topology as tp; "
            f"recs=[json.loads(l) for l in open(r'{evidence_path}')]; node={json.dumps(node)}; print(tp.fold(recs, node=node)['topology_sha256'])")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env={**os.environ, "MAEZ_PROVENANCE_CLASS": "research"})
    refold_sha = out.stdout.strip()
    checks = {"process_socket_edge_evidenced": len(ps_edges) >= 1 and all(e["evidence"]["mechanism"] == "socket_owner_pid+instance_match" and len(e["evidence"]["record_ids"]) == 2 for e in ps_edges),
              "process_exe_edge_evidenced": len(exe_edges) == 1 and exe_edges[0]["evidence"]["mechanism"].startswith("readlink"),
              "file_node_present_no_file_edge": any(n["id"] == f"file:{d}/owned.txt" for n in t["nodes"]) and not any("file" in e["kind"] for e in t["edges"]),
              "refold_clean_process_identical": refold_sha == t["topology_sha256"],
              "coverage_complete": t["coverage"] == "complete"}
    return {"checks": checks, "pass": all(checks.values()), "topology_sha256": t["topology_sha256"], "refold_sha256": refold_sha,
            "edges": [(e["kind"], e["src"][:24], e["dst"][:40], e["evidence"]["mechanism"]) for e in t["edges"]],
            "nodes": len(t["nodes"]), "owner_port": port}


# --- P10 --------------------------------------------------------------------
def p10(node, log, scratch: Path):
    d = scratch / "p10"; d.mkdir()
    s1 = en.open_segment(node=node, channel_id="fs", backend_id=fss.BACKEND_ID); log(s1)
    w = fss.InotifyWatch(str(d))
    (d / "before.txt").write_text("1"); time.sleep(0.05)
    evs1 = [en.sensor_record(segment=s1, node=node, channel_id="fs", backend_id=fss.BACKEND_ID, kind="fs.event@1",
                             evidence_kind="native_event", standing="SENSED", payload=dict(e, watch_path=str(d)),
                             source_native_identity={"wd": e["wd"]}, sequence=i, coverage={"kind": "native_event"})
            for i, e in enumerate(w.read_native())]
    for e in evs1:
        log(e)
    w.close()
    closed = en.close_segment(s1, node=node, reason="sensor_stopped"); log(closed)
    # the world changes while the sensor is absent
    (d / "during.txt").write_text("2"); (d / "before.txt").write_text("changed"); time.sleep(0.05)
    s2 = en.open_segment(node=node, channel_id="fs", backend_id=fss.BACKEND_ID, previous=closed, reason="sensor_restarted"); log(s2)
    gap = en.gap_record(node=node, channel_id="fs", closed_segment=closed, new_segment=s2); log(gap)
    listing = sorted(p.name for p in d.iterdir())
    fresh = en.sensor_record(segment=s2, node=node, channel_id="fs", backend_id="listdir(post-restart snapshot)",
                             kind="fs.snapshot@1", evidence_kind="snapshot", standing="SENSED",
                             payload={"watch_path": str(d), "entries": listing},
                             source_native_identity={"basis": "listdir"}, sequence=0, coverage={"kind": "snapshot"}); log(fresh)
    w2 = fss.InotifyWatch(str(d))
    (d / "after.txt").write_text("3"); time.sleep(0.05)
    evs2 = [en.sensor_record(segment=s2, node=node, channel_id="fs", backend_id=fss.BACKEND_ID, kind="fs.event@1",
                             evidence_kind="native_event", standing="SENSED", payload=dict(e, watch_path=str(d)),
                             source_native_identity={"wd": e["wd"]}, sequence=1 + i, coverage={"kind": "native_event"})
            for i, e in enumerate(w2.read_native())]
    for e in evs2:
        log(e)
    w2.close()
    names_all = [e["payload"]["name"] for e in evs1 + evs2]
    checks = {"new_segment_opened": s2["segment_id"] != s1["segment_id"] and s2["previous_segment_id"] == s1["segment_id"],
              "gap_explicit": gap["kind"] == "sensor.gap@1" and gap["coverage"]["events_during_gap"] == "UNKNOWN",
              "fresh_snapshot_after_restart": "during.txt" in fresh["payload"]["entries"],
              "no_fabricated_event_for_the_gap": "during.txt" not in names_all,
              "events_resume_in_new_segment": any(e["payload"]["name"] == "after.txt" and e["segment_id"] == s2["segment_id"] for e in evs2),
              "old_segment_events_kept": any(e["payload"]["name"] == "before.txt" and e["segment_id"] == s1["segment_id"] for e in evs1)}
    return {"checks": checks, "pass": all(checks.values()), "segments": [s1["segment_id"], s2["segment_id"]],
            "events_seg1": [e["payload"]["name"] for e in evs1], "events_seg2": [e["payload"]["name"] for e in evs2],
            "post_restart_listing": listing}


def main() -> int:
    iso.require_research()
    for var in ("DISPLAY", "WAYLAND_DISPLAY"):
        if var in os.environ:
            raise SystemExit(f"refusing: {var} is set")
    run_dir = iso.sink(iso.RESEARCH_ROOT / "proprio" / f"slice1-{time.strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex[:8]}" / "report.json").parent
    run_dir.mkdir(parents=True)
    scratch = iso.ScratchDir.create(run_dir / "scratch")
    node = bn.body_node()
    sink = run_dir / "records.jsonl"

    def log(rec):
        iso.write_jsonl(rec, sink)

    t0 = time.monotonic()
    results = {}
    try:
        results["P1"] = p1(node, log)
        results["P2"] = p2(node, log)
        results["P3"] = p3(node, log)
        results["P4"] = p4(node, log)
        results["P5"] = p5(node, log)
        results["P6"] = p6(node, log, scratch.path)
        results["P7"] = p7(node, log)
        results["P8"] = p8(node, log)
        results["P9"] = p9(node, log, scratch.path, run_dir)
        results["P10"] = p10(node, log, scratch.path)
    finally:
        scratch.cleanup()
    ru = resource.getrusage(resource.RUSAGE_SELF); rc = resource.getrusage(resource.RUSAGE_CHILDREN)
    leftover = subprocess.run(["systemctl", "--user", "list-units", "--all", "--no-legend", f"{RESEARCH_UNIT_PREFIX}*"],
                              capture_output=True, text=True).stdout.strip()
    report = {"schema_version": "machine_proprioception.slice1_report@0", "provenance_class": "research",
              "run_dir": str(run_dir), "body_node": node,
              "headless": {"DISPLAY_in_env": "DISPLAY" in os.environ, "WAYLAND_DISPLAY_in_env": "WAYLAND_DISPLAY" in os.environ,
                           "modules_imported": sorted(m for m in sys.modules if m.startswith(("research.", "core.", "gi", "playwright", "dbus_fast", "psutil")))},
              "backends": {"proc": ps.BACKEND_ID, "net": ss.BACKEND_ID, "fs": fss.BACKEND_ID, "dev": dv.BACKEND_ID, "res": rs.BACKEND_ID,
                           "unit": "systemd user manager via D-Bus (dbus-fast)"},
              "results": results, "all_pass": all(r["pass"] for r in results.values()),
              "research_units_left": leftover,
              "resources": {"wall_s": round(time.monotonic() - t0, 2), "self_user_cpu_s": round(ru.ru_utime, 2),
                            "self_sys_cpu_s": round(ru.ru_stime, 2), "self_max_rss_kib": ru.ru_maxrss,
                            "children_max_rss_kib": rc.ru_maxrss,
                            "run_dir_bytes": sum(p.stat().st_size for p in run_dir.rglob("*") if p.is_file())},
              "scratch_cleaned": not (run_dir / "scratch").exists()}
    (run_dir / "report.json").write_text(json.dumps(report, indent=1, default=str))
    print(json.dumps({"run_dir": str(run_dir), "all_pass": report["all_pass"],
                      "per_experiment": {k: v["pass"] for k, v in results.items()},
                      "research_units_left": leftover, "resources": report["resources"]}, indent=1))
    return 0 if report["all_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
