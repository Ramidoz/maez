#!/usr/bin/env python3
# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Portal-remote node-visibility diagnostic. ISOLATED RESEARCH ONLY.

One question: **is the node id the portal handed us visible inside the
permission-scoped remote that same portal gave us, at the moment GStreamer
tries to connect to it?**

Three moments are recorded for ONE ScreenCast session:

* **T0** — after `Start`, before GStreamer: the returned node id, the complete
  stream properties, the ScreenCast interface version.
* **T1** — the restricted remote's registry, after a core sync completes, so
  the census is not a race against initial registry delivery.
* **T2** — the GStreamer connection result using the currently selected target
  (no targeting change), with bus evidence, followed by a re-census if the
  observer is still valid.

This is about source attachment, not Sensor Truth. The pipeline ends in
`fakesink`: nothing is retained, no frame is decoded, read or stored, and a
buffer arriving is counted only as proof that the source connected.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from research.digital_body_v0 import screen_nerve as sn  # noqa: E402
from research.digital_body_v0 import capture_segment as cs  # noqa: E402
from research.digital_body_v0.portal_remote_probe import PortalRemoteObserver  # noqa: E402

#: Narrow, and only for this diagnostic: the pipewiresrc connection path and
#: pipeline state transitions. No daemon-wide logging is enabled anywhere.
GST_DEBUG_SPEC = "pipewiresrc:7,GST_STATES:4"


def _fd_ok(fd) -> bool:
    return isinstance(fd, int) and fd >= 0


def run(*, allow_prompt: bool, connect_seconds: float, out_dir: Path) -> dict:
    import gi

    gi.require_version("Gst", "1.0")
    from gi.repository import Gst

    Gst.init(None)

    diag_id = out_dir.name
    sn.assert_isolated(out_dir / "diagnostic.json")

    report: dict = {
        "schema_version": "screen_nerve.node_visibility@1",
        "provenance_class": sn.PROVENANCE_RESEARCH,
        "diagnostic_id": diag_id,
        "started_wall_ns": time.time_ns(),
        "gst_version": Gst.version_string(),
        "gst_debug_spec": os.environ.get("GST_DEBUG", ""),
        "gst_debug_file": os.environ.get("GST_DEBUG_FILE", ""),
        "pixel_retention": "none — fakesink, no decode, no storage",
    }

    session = cs.open_portal_session(allow_prompt=allow_prompt)
    observer = None
    observer_fd = None
    gst_fd = None
    try:
        # ---- T0 ------------------------------------------------------------
        report["T0"] = {
            "portal_node_id": session.node_id,
            "portal_stream_props": session.stream_props,
            "screencast_version": session.screencast_version,
            "target_addressing": sn.choose_target(
                screencast_version=session.screencast_version,
                stream_props=session.stream_props,
                node_id=session.node_id,
                supports_target_object=cs.supports_target_object(Gst),
            ),
            "observed_mono_ns": time.monotonic_ns(),
        }

        # ---- census method -------------------------------------------------
        # Method A: ask the portal for a genuinely independent second remote.
        # A dup() of one socket would be a second descriptor onto ONE remote,
        # which is not two clients; it is never used here.
        second = session.open_remote_fd()
        if _fd_ok(second):
            method = "A_separate_portal_remotes"
            observer_fd, gst_fd = second, session.fd
        else:
            # Method B: enumerate the one remote we have, close it cleanly,
            # then ask the still-live session for a fresh fd for GStreamer.
            method = "B_sequential_probe"
            observer_fd, gst_fd = session.fd, None
        report["census_method"] = method

        # ---- T1 ------------------------------------------------------------
        observer = PortalRemoteObserver(observer_fd)
        sync = observer.sync(timeout_s=3.0)
        snapshot = observer.snapshot()
        node_ids = sorted(g["global_id"] for g in snapshot if g["type_short"] == "Node")
        present = session.node_id in node_ids
        match = next((g for g in snapshot if g["global_id"] == session.node_id), None)
        report["T1"] = {
            "sync": sync,
            "globals_visible": len(snapshot),
            "visible_node_ids": node_ids,
            "visible_globals_by_type": _by_type(snapshot),
            "portal_node_id_present": present,
            "portal_node_record": match,
            "core_errors": observer.errors,
            "observed_mono_ns": time.monotonic_ns(),
        }

        if method == "B_sequential_probe":
            observer.close()
            observer = None
            gst_fd = session.open_remote_fd()
            report["T1"]["sequential_second_fd"] = _fd_ok(gst_fd)

        # ---- T2 ------------------------------------------------------------
        if not _fd_ok(gst_fd):
            report["T2"] = {"attempted": False, "reason": "no_fd_for_gstreamer"}
        else:
            report["T2"] = _attempt_connection(
                Gst, fd=gst_fd, node_id=session.node_id,
                connect_seconds=connect_seconds, observer=observer,
            )

        if observer is not None:
            observer.pump(seconds=0.2)
            post = observer.snapshot()
            report["T2"]["post_census"] = {
                "globals_visible": len(post),
                "visible_node_ids": sorted(g["global_id"] for g in post if g["type_short"] == "Node"),
                "portal_node_id_present": session.node_id in {g["global_id"] for g in post},
            }
            report["registry_events"] = observer.events
            report["registry_removes"] = [
                e for e in observer.events if e["record_kind"] == "pw_global_remove"
            ]
    finally:
        if observer is not None:
            observer.close()
        session.close()
        for fd in (gst_fd,):
            if _fd_ok(fd):
                try:
                    os.close(fd)
                except Exception:
                    pass

    report["ended_wall_ns"] = time.time_ns()
    report["case"] = _classify(report)
    path = out_dir / "diagnostic.json"
    sn.assert_isolated(path)
    path.write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
    report["out_dir"] = str(out_dir)
    return report


def _by_type(snapshot) -> dict:
    out: dict = {}
    for g in snapshot:
        out[g["type_short"]] = out.get(g["type_short"], 0) + 1
    return out


def _attempt_connection(Gst, *, fd, node_id, connect_seconds, observer) -> dict:
    """Minimum downstream needed to prove attachment: nothing is retained."""
    desc = (
        f"pipewiresrc fd={int(fd)} path={int(node_id)} "
        f"! fakesink name=sink sync=false signal-handoffs=true"
    )
    pipeline = Gst.parse_launch(desc)
    bus = pipeline.get_bus()
    sink = pipeline.get_by_name("sink")
    handoffs = {"n": 0, "first_mono_ns": None}

    def _on_handoff(*_a):
        # counted only; the buffer is never mapped, decoded, hashed or stored
        handoffs["n"] += 1
        if handoffs["first_mono_ns"] is None:
            handoffs["first_mono_ns"] = time.monotonic_ns()

    try:
        sink.connect("handoff", _on_handoff)
    except Exception:
        pass

    bus_records: list = []
    terminal = None
    t0 = time.monotonic_ns()
    pipeline.set_state(Gst.State.PLAYING)
    deadline = time.monotonic() + float(connect_seconds)
    while time.monotonic() < deadline:
        for r in cs.drain_bus(bus, Gst, sensor_id=f"diag:node{node_id}",
                              segment_id="diagnostic", slot=None, pipeline=pipeline):
            bus_records.append(r)
            if r["terminal"] and terminal is None:
                terminal = r
        if observer is not None:
            observer.pump(seconds=0.05)
        else:
            time.sleep(0.05)
        if terminal is not None:
            break
        if handoffs["n"] > 0:
            break  # viable streaming state reached: terminate promptly
    for r in cs.drain_bus(bus, Gst, sensor_id=f"diag:node{node_id}",
                          segment_id="diagnostic", slot=None, pipeline=pipeline):
        bus_records.append(r)
        if r["terminal"] and terminal is None:
            terminal = r
    state_ret, state_cur, state_pending = pipeline.get_state(0)
    pipeline.set_state(Gst.State.NULL)

    return {
        "attempted": True,
        "pipeline": desc,
        "target_method_used": "legacy_node_path",
        "selected_fd": int(fd),
        "selected_path_node_id": int(node_id),
        "elapsed_ms": (time.monotonic_ns() - t0) // 10**6,
        "buffers_seen": handoffs["n"],
        "first_buffer_mono_ns": handoffs["first_mono_ns"],
        "reached_streaming": handoffs["n"] > 0,
        "final_state": str(state_cur.value_nick if hasattr(state_cur, "value_nick") else state_cur),
        "state_return": str(state_ret.value_nick if hasattr(state_ret, "value_nick") else state_ret),
        "bus_records": bus_records,
        "terminal": terminal,
    }


def _classify(report: dict) -> dict:
    """The decision tree, frozen before the run."""
    t1 = report.get("T1") or {}
    t2 = report.get("T2") or {}
    present = t1.get("portal_node_id_present")
    removes = report.get("registry_removes") or []
    streaming = bool(t2.get("reached_streaming"))
    terminal = t2.get("terminal")

    if removes and present:
        case, meaning = "D", "node appeared then was removed; registry remove events preserved"
    elif present is False:
        case, meaning = "A", "portal node id absent from the restricted remote"
    elif present and streaming:
        case, meaning = "C", "node present and GStreamer connected"
    elif present and terminal is not None:
        case, meaning = "B", "portal exposed the target; GStreamer still failed"
    else:
        case, meaning = "inconclusive", "no terminal evidence and no streaming within the bound"
    return {"case": case, "meaning": meaning,
            "portal_node_id_present": present,
            "reached_streaming": streaming,
            "terminal_type": (terminal or {}).get("bus_message_type"),
            "registry_removes": len(removes)}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Portal-remote node visibility (research only)")
    parser.add_argument("--connect-seconds", type=float, default=6.0)
    parser.add_argument("--grant", action="store_true")
    args = parser.parse_args(argv)
    try:
        cs.preflight()
        out_dir = (
            sn.default_sink_dir().parent / "diagnostics"
            / f"diag-{time.strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex[:8]}"
        )
        sn.assert_isolated(out_dir / "diagnostic.json")
        out_dir.mkdir(parents=True, exist_ok=True)
        # narrow debug, into the research directory only, before Gst.init
        os.environ["GST_DEBUG"] = GST_DEBUG_SPEC
        os.environ["GST_DEBUG_FILE"] = str(out_dir / "gst_debug.log")
        os.environ["GST_DEBUG_NO_COLOR"] = "1"
        report = run(allow_prompt=args.grant, connect_seconds=args.connect_seconds,
                     out_dir=out_dir)
    except cs.Refused as exc:
        print(json.dumps({"status": "refused", "reason": str(exc)}))
        return 2
    print(json.dumps({
        "status": "ok", "diagnostic_id": report["diagnostic_id"],
        "out_dir": report["out_dir"], "case": report["case"],
        "census_method": report["census_method"],
    }))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
