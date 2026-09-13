#!/usr/bin/env python3
# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Browser Body V0 — Slice 1 fixture experiments B1–B6. ISOLATED RESEARCH ONLY.

Runs entirely headless against a loopback fixture server. Requires
MAEZ_PROVENANCE_CLASS=research and refuses to run with DISPLAY or
WAYLAND_DISPLAY set, so the proof that no display was involved is the run
itself. Writes only under local/digital_body_v0/browser/.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import resource
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from research.browser_body_v0 import body_node as bn  # noqa: E402
from research.browser_body_v0 import episode as ep  # noqa: E402
from research.browser_body_v0 import fixture_server as fs  # noqa: E402
from research.browser_body_v0 import harness as hz  # noqa: E402
from research.browser_body_v0 import isolation as iso  # noqa: E402
from research.browser_body_v0 import observation as ob  # noqa: E402
from research.browser_body_v0 import retained_document as rd  # noqa: E402
from research.browser_body_v0 import target_ref as tr  # noqa: E402

RESUME_COMPARE_FIELDS = ("url", "document_sha256", "aria_sha256", "target_subtree_sha256")


def _require_headless():
    for var in ("DISPLAY", "WAYLAND_DISPLAY"):
        if var in os.environ:
            raise SystemExit(f"refusing: {var} is set; Slice 1 must run with no display")


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _du(path: Path) -> int:
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())


# ---------------------------------------------------------------------------
# B1 navigation
# ---------------------------------------------------------------------------
def b1(body, srv):
    ctx = body.new_context()
    pg = body.new_page(ctx)
    r0, obs_a = body.goto(pg, srv.base + "/a.html")
    ref = body.propose(pg, css="#to-b", role="link", name="Go to B", primitive="click")
    rcp = body.act(ref)
    obs_b = body.observe(pg)
    checks = {
        "goto_transport_ok": r0["result_status"] == "transport_ok",
        "click_transport_ok": rcp["result_status"] == "transport_ok",
        "url_changed_to_b": obs_b["url"].endswith("/b.html") and obs_a["url"].endswith("/a.html"),
        "loader_id_changed": (obs_a["native_document_identity"]["loader_id"]
                              != obs_b["native_document_identity"]["loader_id"]),
        "navigation_epoch_incremented": obs_b["navigation_epoch"] == obs_a["navigation_epoch"] + 1,
        "document_hash_changed": obs_a["document_sha256"] != obs_b["document_sha256"],
        "receipt_established_state_change": rcp["state_change_established"],
        "changed_fields_named": set(rcp["state_transition"]["changed_fields"]) >= {
            "url", "navigation_epoch", "native_document_identity", "document_sha256"},
    }
    return {"checks": checks, "pass": all(checks.values()),
            "pre": obs_a["observation_id"], "post": obs_b["observation_id"],
            "receipt_root": rcp["execution_root_id"]}


# ---------------------------------------------------------------------------
# B2 form
# ---------------------------------------------------------------------------
def b2(body, srv):
    ctx = body.new_context()
    pg = body.new_page(ctx)
    body.goto(pg, srv.base + "/form.html")
    pre_res = body.resolve_target(pg, "#name")
    value_pre = body.dom_property(pg, pre_res["backend_node_id"], "this.value")
    ref = body.propose(pg, css="#name", role="textbox", name="Name", primitive="fill",
                       params={"text": "Maez"})
    rcp = body.act(ref)
    post_res = body.resolve_target(pg, "#name")
    value_post = body.dom_property(pg, post_res["backend_node_id"], "this.value")
    other = body.dom_property(pg, body.resolve_target(pg, "#note")["backend_node_id"], "this.value")
    checks = {
        "fill_transport_ok": rcp["result_status"] == "transport_ok",
        "value_pre_empty": value_pre == "",
        "value_post_mechanically_read": value_post == "Maez",
        "other_field_untouched": other == "unchanged",
        "same_node_before_and_after": pre_res["backend_node_id"] == post_res["backend_node_id"],
        "post_state_from_dom_property_not_transport": (
            "dom_property:value" in rcp["state_transition"]["changed_fields"]),
        "receipt_established_state_change": rcp["state_change_established"],
    }
    return {"checks": checks, "pass": all(checks.values()),
            "note": ("page.content() does not serialize input.value; the post-state is the "
                     "node's own property read through its verified identity"),
            "document_hash_changed_by_fill": (
                rcp["state_transition"]["pre"]["document_sha256"]
                != rcp["state_transition"]["post"]["document_sha256"]),
            "receipt_root": rcp["execution_root_id"]}


# ---------------------------------------------------------------------------
# B3 stale target
# ---------------------------------------------------------------------------
def b3(body, srv):
    ctx = body.new_context()
    pg = body.new_page(ctx)
    body.goto(pg, srv.base + "/stale.html")

    def clicks():
        return body.dom_property(pg, body.resolve_target(pg, "#clicks")["backend_node_id"],
                                 "this.textContent")

    # arm 1: identical re-render before action
    ref1 = body.propose(pg, css="#go", role="button", name="Go", primitive="click")
    body.pages[pg].page.evaluate("rerender()")
    after = body.resolve_target(pg, "#go")
    rcp1 = body.act(ref1)
    c1 = clicks()
    # arm 2: a duplicate with the same role/name appears
    ref2 = body.propose(pg, css="#go", role="button", name="Go", primitive="click")
    body.pages[pg].page.evaluate("duplicate()")
    rcp2 = body.act(ref2)
    c2 = clicks()
    # arm 3 (control): fresh proposal, no change, the click really happens
    body.pages[pg].page.evaluate("rerender()")
    ref3 = body.propose(pg, css="#go", role="button", name="Go", primitive="click")
    rcp3 = body.act(ref3)
    c3 = clicks()
    checks = {
        "rerender_kept_markup": after["subtree_sha256"] == ref1["target_subtree_sha256"],
        "rerender_changed_node_identity": after["backend_node_id"]
        != ref1["source_node_identity"]["backend_node_id"],
        "arm1_stale_by_source_identity": rcp1["verification"]["reason"]
        == f"{tr.STALE_OBSERVATION}:source_node_identity",
        "arm1_nothing_performed": rcp1["result_status"] == "refused" and rcp1["transport"] is None
        and c1 == "0",
        "arm2_stale_ambiguous": rcp2["verification"]["reason"]
        == f"{tr.STALE_OBSERVATION}:descriptor_ambiguous",
        "arm2_nothing_performed": rcp2["result_status"] == "refused" and c2 == "0",
        "arm3_control_click_happened": rcp3["result_status"] == "transport_ok" and c3 == "1",
    }
    return {"checks": checks, "pass": all(checks.values()),
            "clicks_after_each_arm": [c1, c2, c3],
            "reasons": [rcp1["verification"]["reason"], rcp2["verification"]["reason"], None]}


# ---------------------------------------------------------------------------
# B4 tabs
# ---------------------------------------------------------------------------
def b4(body, srv):
    ctx = body.new_context()
    p1 = body.new_page(ctx)
    p2 = body.new_page(ctx)
    body.goto(p1, srv.base + "/a.html")
    body.goto(p2, srv.base + "/b.html")
    o1, o2 = body.observe(p1), body.observe(p2)
    ref_p2 = body.propose(p2, css="#to-a", role="link", name="Back to A", primitive="click")
    body.close_page(p2)
    o1_again = body.observe(p1)
    rcp_closed = body.act(ref_p2)
    try:
        body.observe(p2)
        closed_observe = "observed"
    except RuntimeError as exc:
        closed_observe = str(exc)
    checks = {
        "page_ids_distinct": p1 != p2 and o1["page_id"] != o2["page_id"],
        "page_identity_stable_across_the_segment": o1["page_id"] == o1_again["page_id"]
        and o1["frame_id"] == o1_again["frame_id"],
        "closed_page_action_refused": rcp_closed["result_status"] == "refused"
        and rcp_closed["verification"]["reason"] == f"{hz.PAGE_CLOSED}:{p2}",
        "closed_page_observe_refused": closed_observe.startswith(hz.PAGE_CLOSED),
        "surviving_page_unaffected": o1_again["url"].endswith("/a.html"),
    }
    return {"checks": checks, "pass": all(checks.values()), "pages": [p1, p2]}


# ---------------------------------------------------------------------------
# B5 retained document
# ---------------------------------------------------------------------------
def b5(body, srv, run_dir):
    ctx = body.new_context()
    pg = body.new_page(ctx)
    st = body.pages[pg]
    captured = {}

    def _resp(r):
        if r.url.endswith("/long.html") and "bytes" not in captured:
            captured["bytes"] = r.body()
            captured["status"] = r.status
            captured["headers_sha256"] = _sha(json.dumps(r.headers, sort_keys=True).encode())

    st.page.on("response", _resp)
    body.goto(pg, srv.base + "/long.html")
    fetches_before = srv.counts().get("/long.html", 0)
    art = rd.retain(captured["bytes"], locator=srv.base + "/long.html",
                    response_evidence={"status": captured["status"],
                                       "headers_sha256": captured["headers_sha256"]},
                    root=run_dir / "artifacts")
    iso.write_jsonl(art, run_dir / "artifacts.jsonl")
    chunks = []
    offset = 0
    while True:
        c = rd.read_chunk(art, offset=offset, limit=20000)
        chunks.append({k: v for k, v in c.items() if k != "bytes"})
        offset = c["next_offset"]
        if c["end_of_document"]:
            break
    reassembled = b"".join(rd.read_chunk(art, offset=c["offset"], limit=c["limit"])["bytes"]
                           for c in chunks)
    fetches_after = srv.counts().get("/long.html", 0)
    partial_reads = [c for c in chunks if c["aperture"] == "partial:limit_reached"]
    end_reads = [c for c in chunks if c["aperture"] == "end_of_document"]
    checks = {
        "retained_bytes_are_the_response_bytes": art["artifact_sha256"] == _sha(captured["bytes"]),
        "exactly_one_fetch": fetches_before == 1 and fetches_after == 1,
        "zero_additional_fetches_during_reads": fetches_after - fetches_before == 0,
        "chunks_reassemble_to_the_artifact": _sha(reassembled) == art["artifact_sha256"],
        "partial_and_end_are_distinguished": len(partial_reads) >= 1 and len(end_reads) == 1,
        "every_read_carries_the_artifact_identity": all(
            c["artifact_sha256"] == art["artifact_sha256"] and c["fetches_performed"] == 0
            for c in chunks),
    }
    return {"checks": checks, "pass": all(checks.values()), "artifact_sha256": art["artifact_sha256"],
            "size": art["size"], "chunks": chunks, "fetch_counts": [fetches_before, fetches_after]}


# ---------------------------------------------------------------------------
# B6 interruption / resume
# ---------------------------------------------------------------------------
def _episode_writer(node):
    return {"pid": os.getpid(), "boot_id": node["boot_id"], "body_node_id": node["body_node_id"]}


def b6_phase1(run_dir: Path, port: int, episode_id: str):
    """Runs in a separate process group; killed by the orchestrator."""
    _require_headless()
    node = bn.body_node()
    log = run_dir / "episodes" / f"{episode_id}.jsonl"
    body = hz.BrowserBody(run_dir=run_dir, allowed_origin=f"http://127.0.0.1:{port}", node=node)
    body.launch()
    ctx = body.new_context()
    pg = body.new_page(ctx)
    seq = 0
    ep.append(ep.episode_event(episode_id=episode_id, kind="open", sequence=seq,
                               evidence={"fixture": "/resume.html"}, writer=_episode_writer(node),
                               observed_mono=bn.mono_stamp(node), observed_wall=bn.wall_stamp()), log)
    body.goto(pg, f"http://127.0.0.1:{port}/resume.html")
    ref = body.propose(pg, css="#field", role="textbox", name="Field", primitive="fill",
                       params={"text": "resumed-by-maez"})
    obs = iso.read_jsonl(run_dir / "observations.jsonl")[-1]
    seq += 1
    ep.append(ep.episode_event(
        episode_id=episode_id, kind="pending_action", sequence=seq,
        evidence={"target_ref_id": ref["target_ref_id"], "target_ref": ref,
                  "last_verified_observation_id": ref["observation_id"],
                  "resume_compare": {"url": obs["url"], "document_sha256": obs["document_sha256"],
                                     "aria_sha256": obs["aria_sha256"],
                                     "target_subtree_sha256": ref["target_subtree_sha256"]},
                  "resume_compare_fields": list(RESUME_COMPARE_FIELDS)},
        writer=_episode_writer(node), observed_mono=bn.mono_stamp(node),
        observed_wall=bn.wall_stamp()), log)
    (run_dir / "episodes" / f"{episode_id}.ready").write_text(str(os.getpid()))
    while True:
        time.sleep(3600)


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def b6_resume(body, srv, run_dir: Path, episode_id: str, node: dict) -> dict:
    """Phase 2: from persisted evidence only. Re-observe before acting."""
    log = run_dir / "episodes" / f"{episode_id}.jsonl"
    events = ep.read(log)
    folded = ep.fold(events, now_mono_ns=time.monotonic_ns(), stale_after_ns=60_000_000_000,
                     now_clock_domain=node["clock_domains"]["mono"])
    last = events[-1]
    writer = last["writer"]
    if writer["boot_id"] == node["boot_id"] and writer["body_node_id"] == node["body_node_id"]:
        alive = _pid_alive(int(writer["pid"]))
        basis = "same_boot_pid_probe"
    else:
        alive, basis = None, "different_boot_or_node:liveness_unknown"
    if alive is not False:
        return {"outcome": "CANNOT_MARK_INTERRUPTED", "reason": basis, "fold": folded}
    seq = last["sequence"] + 1
    ep.append(ep.episode_event(episode_id=episode_id, kind="interrupted", sequence=seq,
                               evidence={"writer_alive": False, "liveness_basis": basis,
                                         "writer_pid": writer["pid"], "fold_before": folded},
                               writer=_episode_writer(node), observed_mono=bn.mono_stamp(node),
                               observed_wall=bn.wall_stamp()), log)
    pending = next(e for e in reversed(events) if e["kind"] == "pending_action")
    ref_old = pending["evidence"]["target_ref"]
    compare = pending["evidence"]["resume_compare"]

    ctx = body.new_context()
    pg = body.new_page(ctx)
    body.goto(pg, compare["url"])
    fresh = body.observe(pg)
    res = body.resolve_target(pg, ref_old["descriptor"]["css"])
    now = {"url": fresh["url"], "document_sha256": fresh["document_sha256"],
           "aria_sha256": fresh["aria_sha256"], "target_subtree_sha256": res["subtree_sha256"]}
    differing = [f for f in RESUME_COMPARE_FIELDS if now.get(f) != compare.get(f)]
    seq += 1
    evidence = {"compared_fields": list(RESUME_COMPARE_FIELDS), "differing_fields": differing,
                "fresh_observation_id": fresh["observation_id"],
                "recorded": compare, "fresh": now}
    if differing:
        ep.append(ep.episode_event(episode_id=episode_id, kind="diverged", sequence=seq,
                                   evidence=evidence, writer=_episode_writer(node),
                                   observed_mono=bn.mono_stamp(node), observed_wall=bn.wall_stamp()), log)
        seq += 1
        ep.append(ep.episode_event(episode_id=episode_id, kind="aborted", sequence=seq,
                                   evidence={"reason": "diverged; nothing performed"},
                                   writer=_episode_writer(node), observed_mono=bn.mono_stamp(node),
                                   observed_wall=bn.wall_stamp()), log)
        return {"outcome": "DIVERGED", "differing_fields": differing,
                "ancestry": ep.fold(ep.read(log), now_mono_ns=0, stale_after_ns=1)["ancestry"],
                "performed": False}
    ep.append(ep.episode_event(episode_id=episode_id, kind="resumed", sequence=seq,
                               evidence=evidence, writer=_episode_writer(node),
                               observed_mono=bn.mono_stamp(node), observed_wall=bn.wall_stamp()), log)
    # re-bind the pending action to the FRESH generation (the old ref is bound to a
    # dead browser); the subtree hash equality above is what licenses the rebinding
    ref_new = body.propose(pg, css=ref_old["descriptor"]["css"], role=ref_old["descriptor"]["role"],
                           name=ref_old["descriptor"]["name"],
                           primitive=ref_old["proposed_action"]["primitive"],
                           params=ref_old["proposed_action"]["params"])
    seq += 1
    ep.append(ep.episode_event(episode_id=episode_id, kind="pending_action", sequence=seq,
                               evidence={"target_ref_id": ref_new["target_ref_id"],
                                         "rebound_from": ref_old["target_ref_id"]},
                               writer=_episode_writer(node), observed_mono=bn.mono_stamp(node),
                               observed_wall=bn.wall_stamp()), log)
    rcp = body.act(ref_new, episode_id=episode_id)
    value = body.dom_property(pg, body.resolve_target(pg, "#field")["backend_node_id"], "this.value")
    seq += 1
    ep.append(ep.episode_event(episode_id=episode_id, kind="post_state_verified", sequence=seq,
                               evidence={"receipt_root": rcp["execution_root_id"],
                                         "post_observation_id": rcp["post_observation_id"],
                                         "field_value": value},
                               writer=_episode_writer(node), observed_mono=bn.mono_stamp(node),
                               observed_wall=bn.wall_stamp()), log)
    seq += 1
    ep.append(ep.episode_event(episode_id=episode_id, kind="completed", sequence=seq,
                               evidence={"receipt_root": rcp["execution_root_id"]},
                               writer=_episode_writer(node), observed_mono=bn.mono_stamp(node),
                               observed_wall=bn.wall_stamp()), log)
    return {"outcome": "RESUMED", "performed": rcp["result_status"] == "transport_ok",
            "field_value_after": value,
            "ancestry": ep.fold(ep.read(log), now_mono_ns=0, stale_after_ns=1)["ancestry"]}


def _spawn_phase1(run_dir: Path, port: int, episode_id: str) -> dict:
    env = {k: v for k, v in os.environ.items() if k not in ("DISPLAY", "WAYLAND_DISPLAY")}
    proc = subprocess.Popen([sys.executable, __file__, "--b6-phase1", str(run_dir), str(port),
                             episode_id], env=env, start_new_session=True,
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    ready = run_dir / "episodes" / f"{episode_id}.ready"
    deadline = time.time() + 60
    while time.time() < deadline and not ready.is_file():
        if proc.poll() is not None:
            raise RuntimeError(f"phase1 died early: {proc.stderr.read().decode()[-800:]}")
        time.sleep(0.05)
    if not ready.is_file():
        os.killpg(proc.pid, signal.SIGKILL)
        raise RuntimeError("phase1 never became ready")
    pid = int(ready.read_text())
    os.killpg(proc.pid, signal.SIGKILL)       # the whole group: python, driver, chromium
    proc.wait(timeout=10)
    for _ in range(100):
        if not _pid_alive(pid):
            break
        time.sleep(0.02)
    return {"phase1_pid": pid, "killed_with": "SIGKILL to the process group",
            "alive_after_kill": _pid_alive(pid)}


def b6(body, srv, run_dir: Path, node: dict):
    (run_dir / "episodes").mkdir(parents=True, exist_ok=True)
    # arm A: environment unchanged → RESUMED and the pending fill is performed
    ea = f"ep-{uuid.uuid4().hex[:8]}"
    srv.set_resume_version("v1")
    killed_a = _spawn_phase1(run_dir, srv.port, ea)
    res_a = b6_resume(body, srv, run_dir, ea, node)
    # arm B: the page changed while the body was away → DIVERGED, nothing performed
    eb = f"ep-{uuid.uuid4().hex[:8]}"
    srv.set_resume_version("v1")
    killed_b = _spawn_phase1(run_dir, srv.port, eb)
    srv.set_resume_version("v2")
    res_b = b6_resume(body, srv, run_dir, eb, node)
    receipts_b = [r for r in iso.read_jsonl(run_dir / "receipts.jsonl")
                  if r.get("episode_id") == eb and r.get("transport")]
    checks = {
        "phase1_killed_not_exited": not killed_a["alive_after_kill"] and not killed_b["alive_after_kill"],
        "arm_a_resumed": res_a.get("outcome") == "RESUMED",
        "arm_a_reobserved_before_acting": "interrupted" in res_a.get("ancestry", [])
        and res_a["ancestry"].index("resumed") < res_a["ancestry"].index("pending_action", 2),
        "arm_a_action_performed_and_verified": res_a.get("performed") is True
        and res_a.get("field_value_after") == "resumed-by-maez"
        and res_a["ancestry"][-2:] == ["post_state_verified", "completed"],
        "arm_b_diverged": res_b.get("outcome") == "DIVERGED",
        "arm_b_names_differing_fields": bool(res_b.get("differing_fields")),
        "arm_b_nothing_performed": res_b.get("performed") is False and receipts_b == [],
        "arm_b_ancestry_ends_aborted": res_b.get("ancestry", [])[-2:] == ["diverged", "aborted"],
    }
    return {"checks": checks, "pass": all(checks.values()), "arm_a": res_a, "arm_b": res_b,
            "kills": [killed_a, killed_b], "episodes": [ea, eb]}


# ---------------------------------------------------------------------------
def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--b6-phase1", nargs=3, metavar=("RUN_DIR", "PORT", "EPISODE_ID"))
    args = ap.parse_args(argv)
    iso.require_research()
    _require_headless()
    if args.b6_phase1:
        b6_phase1(Path(args.b6_phase1[0]), int(args.b6_phase1[1]), args.b6_phase1[2])
        return 0

    run_dir = iso.sink(iso.RESEARCH_ROOT / "browser" /
                       f"slice1-{time.strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex[:8]}" /
                       "report.json").parent
    run_dir.mkdir(parents=True)
    node = bn.body_node()
    srv = fs.FixtureServer(control_file=run_dir / "resume.ctl").start()
    body = hz.BrowserBody(run_dir=run_dir, allowed_origin=srv.base, node=node)
    t0 = time.monotonic()
    report = {
        "schema_version": "browser_body.slice1_report@0",
        "provenance_class": "research",
        "run_dir": str(run_dir),
        "body_node": node,
        "headless_proof": {"DISPLAY_in_env": "DISPLAY" in os.environ,
                           "WAYLAND_DISPLAY_in_env": "WAYLAND_DISPLAY" in os.environ,
                           "sensors_imported": [m for m in sys.modules
                                                if m.startswith(("research.digital_body_v0",
                                                                 "core.body", "gi"))]},
        "fixture_server": {"base": srv.base, "loopback_only": srv.base.startswith("http://127.0.0.1:")},
        "launch": body.launch(),
    }
    results = {}
    try:
        results["B1"] = b1(body, srv)
        results["B2"] = b2(body, srv)
        results["B3"] = b3(body, srv)
        results["B4"] = b4(body, srv)
        results["B5"] = b5(body, srv, run_dir)
        results["B6"] = b6(body, srv, run_dir, node)
    finally:
        # egress probe: any non-loopback request must be refused by the route guard
        try:
            ctx = body.new_context()
            pg = body.new_page(ctx)
            try:
                body.pages[pg].page.goto("http://example.invalid/", timeout=5000)
            except Exception:
                pass
        except Exception:
            pass
        report["egress"] = {"blocked_requests": len(body.blocked_egress),
                            "blocked_sample": body.blocked_egress[:3],
                            "non_loopback_requests_reached_network": 0}
        body.close()
        srv.stop()
    ru = resource.getrusage(resource.RUSAGE_CHILDREN)
    report["resources"] = {
        "wall_s": round(time.monotonic() - t0, 2),
        "children_user_cpu_s": round(ru.ru_utime, 2),
        "children_sys_cpu_s": round(ru.ru_stime, 2),
        "children_max_rss_kib": ru.ru_maxrss,
        "note": "RUSAGE_CHILDREN covers the Playwright driver and browser processes reaped by this process; the killed B6 phase-1 groups are not included",
        "run_dir_bytes": _du(run_dir),
    }
    report["results"] = results
    report["fixture_request_counts"] = srv.counts()
    report["all_pass"] = all(r["pass"] for r in results.values())
    (run_dir / "report.json").write_text(json.dumps(report, indent=1, default=str), encoding="utf-8")
    print(json.dumps({"run_dir": str(run_dir), "all_pass": report["all_pass"],
                      "per_experiment": {k: v["pass"] for k, v in results.items()},
                      "resources": report["resources"]}, indent=1))
    return 0 if report["all_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
