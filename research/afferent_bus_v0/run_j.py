#!/usr/bin/env python3
# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Afferent Bus V0 — experiments J1–J8. ISOLATED RESEARCH ONLY, headless, no model.

Real organ evidence comes from the qualified research senses (process, socket,
filesystem, resource) plus retained records from earlier Browser Body and
Artifact Ingestion runs when present. Writes only under
local/digital_body_v0/bus/. J8 runs the whole loop inside `bwrap --unshare-net`
so the model endpoints (127.0.0.1:8080/8081) are unreachable from the research
process; canonical services are never touched.
"""
from __future__ import annotations

import hashlib
import json
import os
import resource
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from research.afferent_bus_v0 import bus as ab  # noqa: E402
from research.afferent_bus_v0 import coverage as cv  # noqa: E402
from research.afferent_bus_v0 import ledgers as lg  # noqa: E402
from research.afferent_bus_v0 import ref as rf  # noqa: E402
from research.afferent_bus_v0 import registry as rg  # noqa: E402
from research.afferent_bus_v0 import spine_link as sl  # noqa: E402
from research.afferent_bus_v0 import state as st  # noqa: E402
from research.afferent_bus_v0 import topology as tp  # noqa: E402
from research.browser_body_v0 import body_node as bn  # noqa: E402
from research.browser_body_v0 import isolation as iso  # noqa: E402
from research.machine_proprioception_v0 import envelope as en  # noqa: E402
from research.machine_proprioception_v0 import fs_sense as fss  # noqa: E402
from research.machine_proprioception_v0 import proc_sense as ps  # noqa: E402
from research.machine_proprioception_v0 import resource_sense as rs  # noqa: E402
from research.machine_proprioception_v0 import socket_sense as ss  # noqa: E402

CHANNEL_KINDS = {"proc": "snapshot", "net": "snapshot", "fs": "event_driven", "res": "snapshot", "dev": "unavailable"}
FRESHNESS = {"proc": 5_000_000_000, "net": 5_000_000_000, "res": 60_000_000_000}


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _write(records, path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as fh:
        for r in records:
            fh.write(json.dumps(r) + "\n")
    return path


def _fs_events(node, seg, watch: Path, seq0=0, mutate=None):
    w = fss.InotifyWatch(str(watch))
    if mutate:
        mutate()
    time.sleep(0.05)
    evs = []
    for e in w.read_native():
        evs.append(en.sensor_record(segment=seg, node=node, channel_id="fs", backend_id=fss.BACKEND_ID, kind="fs.event@1",
                                    evidence_kind="native_event", standing="SENSED", payload=dict(e, watch_path=str(watch)),
                                    source_native_identity={"wd": e["wd"]}, sequence=seq0 + len(evs),
                                    coverage={"kind": "native_event"}))
    w.close()
    return evs


# --- J1 -------------------------------------------------------------------
def j1(node, store, scratch, log):
    b = ab.Bus(node=node, store=store / "j1", capacity=256)
    b.open()
    seg_fs = en.open_segment(node=node, channel_id="fs", backend_id=fss.BACKEND_ID)
    seg_pr = en.open_segment(node=node, channel_id="proc", backend_id=ps.BACKEND_ID)
    d = scratch / "j1"; d.mkdir()
    fs = _fs_events(node, seg_fs, d, mutate=lambda: [(d / f"f{i}").write_text("x") for i in range(3)])
    pr = [ps.snapshot(node=node, segment=seg_pr, sequence=i, pids=[os.getpid()]) for i in range(2)]
    # a screen-nerve record carries its OWN clock domain (host monotonic of another process)
    frame = {"schema_version": "screen_nerve.v0.1", "record_kind": "frame", "segment_id": "sn-fixture", "delivery_sequence": 0,
             "transport_payload_sha256": "f" * 64, "dequeue_mono_ns": 1, "dequeue_wall_ns": 2, "sensor_id": "pw:node-fixture",
             "standing": "SENSED", "provenance_class": "research"}
    fsp, prp = _write(fs, store / "j1" / "organ_fs.jsonl"), _write(pr, store / "j1" / "organ_proc.jsonl")
    frp = _write([frame], store / "j1" / "organ_frame.jsonl")
    refs = [b.ingest(r, organ_id="proprio.fs", location={"kind": "jsonl_record", "path": str(fsp)}) for r in fs]
    refs += [b.ingest(r, organ_id="proprio.process", location={"kind": "jsonl_record", "path": str(prp)}) for r in pr]
    refs += [b.ingest(frame, organ_id="surface.screen_nerve", location={"kind": "jsonl_record", "path": str(frp)})]
    b.close(reason="j1 done")
    domains = {r["observed_mono"]["clock_domain"] for r in refs}
    fs_refs = [r for r in refs if r["organ_id"] == "proprio.fs"]
    checks = {"per_source_sequences_kept": [r["organ_sequence"] for r in fs_refs] == list(range(len(fs))) and
              all(r["organ_segment_id"] == seg_fs["segment_id"] for r in fs_refs),
              "source_clock_domains_preserved": len(domains) == 2 and any(d.startswith("screen_nerve:") for d in domains),
              "bus_receipt_stamp_is_its_own_clock": all("bus_received_mono" in r and r["bus_received_mono"]["clock_domain"] == node["clock_domains"]["mono"] for r in refs),
              "no_total_order_field": not any(k in refs[0] for k in ("causal_order", "global_sequence", "happens_before")),
              "cross_domain_comparison_refused": _compare_refused(refs)}
    return {"checks": checks, "pass": all(checks.values()), "refs": len(refs), "domains": sorted(domains)}


def _compare_refused(refs):
    a = next(r for r in refs if r["organ_id"] == "proprio.fs")
    f = next(r for r in refs if r["organ_id"] == "surface.screen_nerve")
    try:
        bn.mono_delta_ns(a["observed_mono"], f["observed_mono"])
        return False
    except bn.ClockDomainMismatch:
        return True


# --- J2 -------------------------------------------------------------------
def j2(node, store, scratch, log):
    b = ab.Bus(node=node, store=store / "j2", capacity=256)
    b.open()
    d = scratch / "j2"; d.mkdir()
    s1 = en.open_segment(node=node, channel_id="fs", backend_id=fss.BACKEND_ID)
    ev1 = _fs_events(node, s1, d, mutate=lambda: (d / "a").write_text("1"))
    closed = en.close_segment(s1, node=node, reason="sensor_stopped")
    (d / "during").write_text("2")                       # while absent
    s2 = en.open_segment(node=node, channel_id="fs", backend_id=fss.BACKEND_ID, previous=closed, reason="restart")
    gap = en.gap_record(node=node, channel_id="fs", closed_segment=closed, new_segment=s2)
    ev2 = _fs_events(node, s2, d, seq0=0, mutate=lambda: (d / "after").write_text("3"))
    organ = _write([s1, *ev1, closed, gap, s2, *ev2], store / "j2" / "organ_fs.jsonl")
    for r in ev1 + ev2:
        b.ingest(r, organ_id="proprio.fs", location={"kind": "jsonl_record", "path": str(organ)})
    b.ingest(gap, organ_id="proprio.fs", location={"kind": "jsonl_record", "path": str(organ)}) if "event_id" in gap else None
    b.close(reason="j2 done")
    recs = [s1, *ev1, closed, gap, s2, *ev2]
    now = time.monotonic_ns()
    topo = tp.fold([r for r in recs if r.get("record_kind") == "sensor_record"], node=node)
    state = st.fold(recs, gaps=[gap], losses=[], node=node, now_mono=now, clock_domain=node["clock_domains"]["mono"],
                    freshness_windows=FRESHNESS, channel_kinds={"fs": "event_driven"})
    cov = cv.channel_coverage(channel_id="fs", kind="event_driven", segments=[s1, closed, s2], gaps=[gap], losses=[],
                              interval=(closed["closed_mono"]["mono_ns"] - 1, s2["opened_mono"]["mono_ns"] + 1),
                              clock_domain=node["clock_domains"]["mono"])
    names = [e["payload"]["name"] for e in ev1 + ev2]
    checks = {"gap_visible_in_state": state["channels"]["fs"]["gaps"][0]["closed_segment_id"] == s1["segment_id"],
              "coverage_over_the_interval_is_gapped": cov["standing"] == "gapped",
              "no_fabricated_event": "during" not in names,
              "topology_segments_kept_separate": sorted(topo["subscribed_body_fold"]["segments"]) == sorted([s1["segment_id"], s2["segment_id"]]),
              "bus_did_not_upgrade_coverage": all(r["coverage"]["kind"] == "native_event" for r in iso.read_jsonl(store / "j2" / "refs.jsonl"))}
    return {"checks": checks, "pass": all(checks.values()), "gap": {"closed": s1["segment_id"], "new": s2["segment_id"]}, "events": names}


# --- J3 -------------------------------------------------------------------
def j3(node, store, scratch, log):
    frames = sorted(Path(iso.RESEARCH_ROOT / "segments").glob("direct-*/transport/000000.bin"))
    arts = sorted(Path(iso.RESEARCH_ROOT / "artifacts").glob("slice1-*/store/*/*.bytes"))
    big = frames[-1] if frames else None
    art = arts[-1] if arts else None
    b = ab.Bus(node=node, store=store / "j3", capacity=64)
    b.open()
    before = sum(p.stat().st_size for p in (store / "j3").rglob("*") if p.is_file())
    refs = []
    for path, organ in ((big, "surface.screen_nerve"), (art, "artifact.ingest")):
        if path is None:
            continue
        sha = _sha(path.read_bytes())
        refs.append(rf.make_bytes_ref(path=path, sha256=sha, organ_id=organ, evidence_id=f"{organ}:{sha[:12]}",
                                      kind="bytes", standing="SENSED", evidence_kind="observation" if "screen" in organ else "artifact",
                                      coverage={"kind": "sampled" if "screen" in organ else "request_bound"},
                                      bus_segment_id=b.segment["segment_id"], bus_sequence=len(refs), node=node,
                                      observed_mono={"mono_ns": 0, "clock_domain": "fixture"}, observed_wall={"wall_utc": "t", "clock_domain": "wall:utc"}))
        iso.write_jsonl(refs[-1], store / "j3" / "refs.jsonl")
    b.close(reason="j3 done")
    after = sum(p.stat().st_size for p in (store / "j3").rglob("*") if p.is_file())
    payload_bytes = sum(p.stat().st_size for p in (big, art) if p)
    resolved = [rf.resolve(r) for r in refs]
    # tampered-locator control: a copy of the small artifact with one byte changed, at the locator the ref names
    ctrl = scratch / "j3_control.bytes"
    data = bytearray(art.read_bytes()) if art else bytearray(b"abc")
    ctrl.write_bytes(bytes(data))
    good = rf.make_bytes_ref(path=ctrl, sha256=_sha(bytes(data)), organ_id="artifact.ingest", evidence_id="ctrl", kind="bytes",
                             standing="SENSED", evidence_kind="artifact", coverage={"kind": "request_bound"},
                             bus_segment_id="x", bus_sequence=9, node=node, observed_mono={"mono_ns": 0, "clock_domain": "fixture"},
                             observed_wall={"wall_utc": "t", "clock_domain": "wall:utc"})
    ok_before = rf.resolve(good)[1]
    data[0] ^= 0xFF
    ctrl.write_bytes(bytes(data))
    tampered = rf.resolve(good)[1]
    checks = {"payloads_present": big is not None and art is not None,
              "bus_grew_by_references_only": (after - before) < 8192 and payload_bytes > 1_000_000,
              "resolution_reverifies_hash": all(err is None for _, err in resolved),
              "tampered_locator_refused": ok_before is None and tampered == rf.REFERENCE_CONTENT_MISMATCH}
    return {"checks": checks, "pass": all(checks.values()), "payload_bytes": payload_bytes, "bus_bytes_added": after - before,
            "frame": str(big), "artifact": str(art)}


# --- J4 -------------------------------------------------------------------
def j4(node, store, scratch, log):
    t = time.monotonic_ns()
    reg = [rg.registered(organ_id="proprio.resource", node=node, backend_id=rs.BACKEND_ID, backend_version="stdlib",
                         channels=[{"channel_id": "res", "coverage_kind": "snapshot"}], requires_gui=False, requires_owner_grant="none",
                         requires_privilege="none", config_sha256="c" * 64, at_mono=t),
           rg.armed(organ_id="proprio.resource", node=node, at_mono=t + 1)]
    # stage 1: three opportunities, no output
    opps = [lg.opportunity(organ_id="proprio.resource", kind="poll_due", basis="scheduler", node=node, at_mono=t + 10 + i) for i in range(3)]
    f1 = lg.fold(opps, [], [])["proprio.resource"]["posture"]
    # stage 2: the organ actually produces on the fourth opportunity
    seg = en.open_segment(node=node, channel_id="res", backend_id=rs.BACKEND_ID)
    opp4 = lg.opportunity(organ_id="proprio.resource", kind="poll_due", basis="scheduler", node=node, at_mono=t + 20)
    snap = rs.snapshot(node=node, segment=seg, sequence=0, fs_paths=[str(iso.RESEARCH_ROOT)])
    out = lg.output_link(organ_id="proprio.resource", evidence_id=snap["event_id"], opportunity_id=opp4["opportunity_id"], node=node, at_mono=t + 21)
    f2 = lg.fold(opps + [opp4], [out], [])["proprio.resource"]["posture"]
    # stage 3: a test consumer reads it (no cognition consumer exists)
    use = lg.consumer_use(consumer_id="research.test_consumer", evidence_ids=[snap["event_id"]], node=node, at_mono=t + 30)
    f3 = lg.fold(opps + [opp4], [out], [use])["proprio.resource"]["posture"]
    live = rg.liveness(organ_id="proprio.resource", node=node, at_mono=t + 21, basis="self_written_snapshot")
    row = rg.fold(reg + [live], opportunities=opps + [opp4], outputs=[out], uses=[use], coverage_now={"res": {"standing": "instants_only"}},
                  now_mono=t + 40, clock_domain=node["clock_domains"]["mono"])["proprio.resource"]
    for r in reg + opps + [opp4, snap, out, use, live]:
        log(r)
    checks = {"opportunity_without_output": f1 == "receiving_not_producing",
              "output_without_use": f2 == "producing_unused",
              "use_of_output": f3 == "producing_used",
              "registry_keeps_facts_separate": row["armed"] and row["last_liveness_witness"]["age_ns"] == 19 and "alive" not in row
              and row["last_opportunity"]["at_mono"] == t + 20 and row["last_output"]["evidence_id"] == snap["event_id"]}
    return {"checks": checks, "pass": all(checks.values()), "postures": [f1, f2, f3], "registry_row": {k: row[k] for k in ("configured", "armed", "last_liveness_witness", "last_opportunity", "last_output")}}


# --- J5 -------------------------------------------------------------------
def j5(node, store, scratch, log):
    seg = en.open_segment(node=node, channel_id="proc", backend_id=ps.BACKEND_ID)
    segn = en.open_segment(node=node, channel_id="net", backend_id=ss.BACKEND_ID)
    d = scratch / "j5"; d.mkdir()
    segf = en.open_segment(node=node, channel_id="fs", backend_id=fss.BACKEND_ID)
    fs = _fs_events(node, segf, d, mutate=lambda: (d / "x").write_text("1"))
    recs = [ps.snapshot(node=node, segment=seg, sequence=0, pids=[os.getpid()]), ss.snapshot(node=node, segment=segn, sequence=0), segf, *fs]
    browser = sorted(Path(iso.RESEARCH_ROOT / "browser").glob("slice1-*/observations.jsonl"))
    artifacts = sorted(Path(iso.RESEARCH_ROOT / "artifacts").glob("slice1-*/records.jsonl"))
    if browser:
        recs += iso.read_jsonl(browser[-1])[:6]
    if artifacts:
        arts = [r for r in iso.read_jsonl(artifacts[-1]) if r.get("schema_version") == "artifact.bytes@1" and r.get("production_relation")][:2]
        # the observations those artifacts were produced from live in THAT run's browser store
        obs_path = artifacts[-1].parent / "browser" / "observations.jsonl"
        wanted = {a["production_relation"].get("observation_id") for a in arts}
        recs += [o for o in iso.read_jsonl(obs_path) if o.get("observation_id") in wanted] + arts
    ev = _write(recs, store / "j5" / "evidence.jsonl")
    now = 10 ** 18
    kw = dict(gaps=[], losses=[], node=node, now_mono=now, clock_domain=node["clock_domains"]["mono"], freshness_windows=FRESHNESS,
              channel_kinds=CHANNEL_KINDS)
    t1, s1 = tp.fold(recs, node=node), st.fold(recs, **kw)
    code = ("import json,sys; sys.path.insert(0,'/home/rohit/maez'); from research.afferent_bus_v0 import topology as tp, state as st; "
            f"recs=[json.loads(l) for l in open(r'{ev}')]; node={json.dumps(node)}; "
            f"print(tp.fold(recs, node=node)['topology_sha256']); print(st.fold(recs, gaps=[], losses=[], node=node, now_mono={now}, clock_domain=node['clock_domains']['mono'], freshness_windows={json.dumps(FRESHNESS)}, channel_kinds={json.dumps(CHANNEL_KINDS)})['state_sha256'])")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env={**os.environ, "MAEZ_PROVENANCE_CLASS": "research"})
    lines = out.stdout.split()
    edges = sorted({e["kind"] for e in t1["edges"]})
    checks = {"topology_refold_identical": len(lines) == 2 and lines[0] == t1["topology_sha256"],
              "state_refold_identical": len(lines) == 2 and lines[1] == s1["state_sha256"],
              "browser_and_artifact_edges_present": {"context→page", "page→frame", "browser_response→artifact"} <= set(edges),
              "proprio_edges_present": "process→executable" in edges,
              "surface_page_refused": any(j["kind"] == "surface→page" for j in t1["refused_joins"])}
    return {"checks": checks, "pass": all(checks.values()), "topology_sha256": t1["topology_sha256"], "state_sha256": s1["state_sha256"],
            "edge_kinds": edges, "records": len(recs), "stderr": out.stderr[-300:]}


# --- J6 -------------------------------------------------------------------
def j6(node, store, scratch, log):
    b = ab.Bus(node=node, store=store / "j6", capacity=32, drain_every=10_000)
    b.open()
    d = scratch / "j6"; d.mkdir()
    seg = en.open_segment(node=node, channel_id="fs", backend_id=fss.BACKEND_ID)
    w = fss.InotifyWatch(str(d))
    for i in range(400):
        (d / f"f{i}").write_text("x")
    time.sleep(0.1)
    evs = []
    for _ in range(50):
        for e in w.read_native():
            evs.append(en.sensor_record(segment=seg, node=node, channel_id="fs", backend_id=fss.BACKEND_ID, kind="fs.event@1",
                                        evidence_kind="native_event", standing="SENSED", payload=dict(e, watch_path=str(d)),
                                        source_native_identity={"wd": e["wd"]}, sequence=len(evs), coverage={"kind": "native_event"}))
        if len(evs) >= 400:
            break
        time.sleep(0.01)
    w.close()
    organ = _write(evs, store / "j6" / "organ_fs.jsonl")
    for r in evs:
        b.ingest(r, organ_id="proprio.fs", location={"kind": "jsonl_record", "path": str(organ)})
    b.close(reason="j6 done")
    losses = iso.read_jsonl(store / "j6" / "losses.jsonl")
    refs = iso.read_jsonl(store / "j6" / "refs.jsonl")
    seg_rows = [s for s in iso.read_jsonl(store / "j6" / "segments.jsonl") if s.get("record_kind") == "bus_segment"]
    total_lost = sum(l["count"] for l in losses)
    now = time.monotonic_ns()
    state = st.fold([seg, *evs], gaps=[], losses=losses, node=node, now_mono=now, clock_domain=node["clock_domains"]["mono"],
                    freshness_windows={}, channel_kinds={"fs": "event_driven"})
    checks = {"overloaded": len(evs) > 32,
              "loss_explicit": len(losses) >= 1 and all(l["kind"] == "bus.loss@1" and l["organ_segment_id"] == seg["segment_id"] for l in losses),
              "accounting_exact": total_lost + len(refs) == len(evs),
              "span_named": losses[0]["first_dropped_sequence"] == 0 and losses[0]["last_dropped_sequence"] == len(evs) - 33,
              "bus_segment_gapped": seg_rows[-1]["coverage"] == "gapped",
              "state_shows_gap_open": state["channels"]["fs"]["validity"] == "gap_open",
              "organ_evidence_untouched": len(iso.read_jsonl(organ)) == len(evs)}
    return {"checks": checks, "pass": all(checks.values()), "events": len(evs), "kept": len(refs), "lost": total_lost}


# --- J7 -------------------------------------------------------------------
def j7(node, store, scratch, log):
    code = (f"import sys,os,json; sys.path.insert(0,'/home/rohit/maez'); from research.afferent_bus_v0 import bus as ab; "
            f"from research.machine_proprioception_v0 import envelope as en, resource_sense as rs; node={json.dumps(node)}; "
            f"b=ab.Bus(node=node, store=r'{store / 'j7'}', capacity=8); b.open(); seg=en.open_segment(node=node, channel_id='res', backend_id=rs.BACKEND_ID); "
            f"snap=rs.snapshot(node=node, segment=seg, sequence=0, fs_paths=['/']); "
            f"open(r'{store / 'j7' / 'organ.jsonl'}','a').write(json.dumps(snap)+'\\n'); "
            f"b.ingest(snap, organ_id='proprio.resource', location={{'kind':'jsonl_record','path':r'{store / 'j7' / 'organ.jsonl'}'}}); b.drain(); "
            f"open(r'{store / 'j7' / 'ready'}','w').write('1'); import time\nwhile True: time.sleep(1)")
    (store / "j7").mkdir(parents=True, exist_ok=True)
    p = subprocess.Popen([sys.executable, "-c", code], env={**os.environ, "MAEZ_PROVENANCE_CLASS": "research"}, start_new_session=True)
    for _ in range(200):
        if (store / "j7" / "ready").is_file():
            break
        time.sleep(0.02)
    os.killpg(p.pid, 9); p.wait()
    refs_before = iso.read_jsonl(store / "j7" / "refs.jsonl")
    ok_before = [rf.resolve(r)[1] for r in refs_before]
    b2 = ab.Bus(node=node, store=store / "j7", capacity=8)
    s2 = b2.open()
    b2.close(reason="j7 done")
    segs = iso.read_jsonl(store / "j7" / "segments.jsonl")
    inter = [s for s in segs if s.get("record_kind") == "bus_interruption"]
    checks = {"killed": p.returncode == -9,
              "evidence_preserved_and_verifies": len(refs_before) == 1 and ok_before == [None],
              "new_segment_chained": s2["open_reason"] == "restart_after_interruption" and s2["previous_segment_id"] == inter[0]["interrupted_segment_id"],
              "interruption_standing_retained": inter[0]["coverage"]["refs_during_interruption"] == "UNKNOWN"}
    return {"checks": checks, "pass": all(checks.values()), "segments": [s["segment_id"] for s in segs if s.get("record_kind") == "bus_segment"]}


# --- J8 -------------------------------------------------------------------
def j8_inner(store: Path):
    """Runs INSIDE bwrap --unshare-net: senses, bus, folds; model endpoints unreachable."""
    import socket as _s
    node = bn.body_node()
    probes = {}
    for port in (8080, 8081):
        try:
            c = _s.create_connection(("127.0.0.1", port), timeout=1.0); c.close(); probes[port] = "REACHED"
        except OSError as exc:
            probes[port] = f"unreachable:{type(exc).__name__}"
    b = ab.Bus(node=node, store=store, capacity=64)
    b.open()
    seg = en.open_segment(node=node, channel_id="proc", backend_id=ps.BACKEND_ID)
    recs = [ps.snapshot(node=node, segment=seg, sequence=0, pids=[os.getpid()]),
            rs.snapshot(node=node, segment=en.open_segment(node=node, channel_id="res", backend_id=rs.BACKEND_ID), sequence=0, fs_paths=["/"])]
    organ = _write(recs, store / "organ.jsonl")
    for r in recs:
        b.ingest(r, organ_id="proprio." + r["channel_id"], location={"kind": "jsonl_record", "path": str(organ)})
    b.close(reason="j8 done")
    topo = tp.fold(recs, node=node)
    state = st.fold(recs, gaps=[], losses=[], node=node, now_mono=time.monotonic_ns(), clock_domain=node["clock_domains"]["mono"],
                    freshness_windows=FRESHNESS, channel_kinds={"proc": "snapshot", "res": "snapshot"})
    (store / "inner.json").write_text(json.dumps({"probes": probes, "refs": len(iso.read_jsonl(store / "refs.jsonl")),
                                                   "topology_sha256": topo["topology_sha256"], "state_sha256": state["state_sha256"],
                                                   "modules": sorted(m for m in sys.modules if m.split(".")[0] in ("openai", "anthropic", "llama_cpp", "requests", "httpx", "aiohttp"))}))


def j8(node, store, scratch, log):
    inner = store / "j8"; inner.mkdir(parents=True, exist_ok=True)
    bw = shutil.which("bwrap")
    cmd = [bw, "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp",
           "--bind", str(iso.RESEARCH_ROOT), str(iso.RESEARCH_ROOT), "--unshare-net", "--die-with-parent",
           sys.executable, __file__, "--j8-inner", str(inner)]
    out = subprocess.run(cmd, capture_output=True, text=True, env={**os.environ, "MAEZ_PROVENANCE_CLASS": "research"}, timeout=120)
    res = json.loads((inner / "inner.json").read_text()) if (inner / "inner.json").is_file() else {"error": out.stderr[-500:]}
    checks = {"sandbox_ran": out.returncode == 0,
              "model_endpoints_unreachable": all(v.startswith("unreachable") for v in res.get("probes", {}).values()) and len(res.get("probes", {})) == 2,
              "sensing_and_folding_continued": res.get("refs", 0) == 2 and bool(res.get("topology_sha256")) and bool(res.get("state_sha256")),
              "no_model_client_module_loaded": res.get("modules") == []}
    return {"checks": checks, "pass": all(checks.values()), "inner": res, "isolation": "bwrap --unshare-net (loopback absent)",
            "stderr": out.stderr[-300:]}


def main() -> int:
    if len(sys.argv) > 2 and sys.argv[1] == "--j8-inner":
        iso.require_research(); j8_inner(Path(sys.argv[2])); return 0
    iso.require_research()
    for var in ("DISPLAY", "WAYLAND_DISPLAY"):
        if var in os.environ:
            raise SystemExit(f"refusing: {var} is set")
    run_dir = iso.sink(iso.RESEARCH_ROOT / "bus" / f"j-{time.strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex[:8]}" / "report.json").parent
    run_dir.mkdir(parents=True)
    scratch = iso.ScratchDir.create(run_dir / "scratch")
    node = bn.body_node()
    sink = run_dir / "records.jsonl"

    def log(rec):
        iso.write_jsonl(rec, sink)

    t0 = time.monotonic(); results = {}
    try:
        for name, fn in (("J1", j1), ("J2", j2), ("J3", j3), ("J4", j4), ("J5", j5), ("J6", j6), ("J7", j7), ("J8", j8)):
            results[name] = fn(node, run_dir, scratch.path, log)
    finally:
        scratch.cleanup()
    ru = resource.getrusage(resource.RUSAGE_SELF)
    report = {"schema_version": "afferent_bus.j_report@0", "provenance_class": "research", "run_dir": str(run_dir),
              "body_node_id": node["body_node_id"], "headless": {"DISPLAY_in_env": "DISPLAY" in os.environ},
              "results": results, "all_pass": all(r["pass"] for r in results.values()),
              "resources": {"wall_s": round(time.monotonic() - t0, 2), "self_user_cpu_s": round(ru.ru_utime, 2), "self_max_rss_kib": ru.ru_maxrss,
                            "run_dir_bytes": sum(p.stat().st_size for p in run_dir.rglob("*") if p.is_file())},
              "scratch_cleaned": not (run_dir / "scratch").exists()}
    (run_dir / "report.json").write_text(json.dumps(report, indent=1, default=str))
    print(json.dumps({"run_dir": str(run_dir), "all_pass": report["all_pass"], "per_experiment": {k: v["pass"] for k, v in results.items()},
                      "resources": report["resources"]}, indent=1))
    return 0 if report["all_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
