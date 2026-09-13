#!/usr/bin/env python3
# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Serial-target diagnostic. ISOLATED RESEARCH ONLY.

One variable changes from the previous run: the target property.

    pipewiresrc fd=<fd> path=<portal node id>          (failed, Case B)
    pipewiresrc fd=<fd> target-object="<object.serial>" (this experiment)

Nothing else moves — same portal session, same monitor selection, same fd
ownership, same pipeline lifecycle, same debug scope, same bus supervision,
same no-retention policy.

**Serial provenance.** The serial is read from the permission-scoped PipeWire
remote of the CURRENT session and nowhere else. It is never taken from the
host-global graph, never synthesised, never reinterpreted from another numeric
field, and never carried over from a previous session — every run rediscovers
its own node and its own serial. The portal node id and the object serial stay
separate identities in the record.

**Cross-remote preflight.** Two independently returned portal remotes are each
enumerated and synchronised, and must agree on node id, serial, name and media
class. Disagreement, absence or ambiguity stops the experiment before GStreamer
is touched at all (Case S5).

This is a research compatibility experiment. Even if it succeeds it does not
mean portal v5 supplies a serial, and it changes nothing in canonical Maez.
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
from research.digital_body_v0 import portal_remote_probe as prp  # noqa: E402

GST_DEBUG_SPEC = "pipewiresrc:7,GST_STATES:4"


def _fd_ok(fd) -> bool:
    return isinstance(fd, int) and fd >= 0


def _observe(fd, *, portal_node_id, label: str) -> dict:
    """Enumerate one portal remote and report the single target identity it
    exposes, or refuse. The observer is closed before returning; this is a
    preflight reading, not a live watch."""
    observer = prp.PortalRemoteObserver(fd)
    try:
        sync = observer.sync(timeout_s=3.0)
        snapshot = observer.snapshot()
        identity, refusal = prp.target_identity(snapshot, portal_node_id=portal_node_id)
        return {
            "remote": label,
            "sync": sync,
            "globals_visible": len(snapshot),
            "visible_node_ids": sorted(
                g["global_id"] for g in snapshot if g["type_short"] == "Node"
            ),
            "identity": identity,
            "refusal": refusal,
            "core_errors": observer.errors,
            "observed_mono_ns": time.monotonic_ns(),
        }
    finally:
        observer.close()


def _attempt(Gst, *, fd, serial, seconds: float) -> dict:
    """Minimum pipeline, serial target only. Buffers are counted, never touched."""
    desc = (
        f'pipewiresrc fd={int(fd)} target-object="{serial}" '
        f"! fakesink name=sink sync=false"
    )
    pipeline = Gst.parse_launch(desc)
    bus = pipeline.get_bus()
    sink = pipeline.get_by_name("sink")
    count = {"n": 0, "first_mono_ns": None, "last_mono_ns": None}

    def _on_buffer(_pad, _info):
        # counts only: the buffer is never mapped, decoded, hashed or stored
        count["n"] += 1
        now = time.monotonic_ns()
        if count["first_mono_ns"] is None:
            count["first_mono_ns"] = now
        count["last_mono_ns"] = now
        return Gst.PadProbeReturn.OK

    try:
        sink.get_static_pad("sink").add_probe(Gst.PadProbeType.BUFFER, _on_buffer)
    except Exception:
        pass

    bus_records: list = []
    terminal = None
    t0 = time.monotonic_ns()
    pipeline.set_state(Gst.State.PLAYING)
    deadline = time.monotonic() + float(seconds)
    states: list = []
    while time.monotonic() < deadline:
        for r in cs.drain_bus(bus, Gst, sensor_id="serial-diag", segment_id="diagnostic",
                              slot=None, pipeline=pipeline):
            bus_records.append(r)
            if r["bus_message_type"] == "STATE_CHANGED":
                states.append(f"{r['state_old']}->{r['state_new']}")
            if r["terminal"] and terminal is None:
                terminal = r
        if terminal is not None:
            break
        time.sleep(0.05)
    for r in cs.drain_bus(bus, Gst, sensor_id="serial-diag", segment_id="diagnostic",
                          slot=None, pipeline=pipeline):
        bus_records.append(r)
        if r["bus_message_type"] == "STATE_CHANGED":
            states.append(f"{r['state_old']}->{r['state_new']}")
        if r["terminal"] and terminal is None:
            terminal = r
    ret, cur, pending = pipeline.get_state(0)
    current = str(cur.value_nick if hasattr(cur, "value_nick") else cur)
    pipeline.set_state(Gst.State.NULL)

    return {
        "attempted": True,
        "pipeline": desc,
        "target_method_used": "target_object_serial",
        "selected_fd": int(fd),
        "selected_target_object": str(serial),
        "elapsed_ms": (time.monotonic_ns() - t0) // 10**6,
        "buffers_observed": count["n"],
        "first_buffer_mono_ns": count["first_mono_ns"],
        "last_buffer_mono_ns": count["last_mono_ns"],
        "reached_streaming": current == "playing" and terminal is None,
        "final_state": current,
        "state_return": str(ret.value_nick if hasattr(ret, "value_nick") else ret),
        "pipeline_state_transitions": states,
        "bus_records": bus_records,
        "terminal": terminal,
    }


def run(*, allow_prompt: bool, seconds: float, out_dir: Path) -> dict:
    import gi

    gi.require_version("Gst", "1.0")
    from gi.repository import Gst

    Gst.init(None)

    report: dict = {
        "schema_version": "screen_nerve.serial_target@1",
        "provenance_class": sn.PROVENANCE_RESEARCH,
        "diagnostic_id": out_dir.name,
        "started_wall_ns": time.time_ns(),
        "gst_version": Gst.version_string(),
        "gst_debug_spec": os.environ.get("GST_DEBUG", ""),
        "gst_debug_file": os.environ.get("GST_DEBUG_FILE", ""),
        "pixel_retention": "none — fakesink, pad-probe count only, no map/decode/store",
        "serial_provenance": (
            "read from the permission-scoped PipeWire remote of THIS session; "
            "never the host-global graph, never synthesised, never carried over"
        ),
    }

    session = cs.open_portal_session(allow_prompt=allow_prompt)
    fds_to_close: list = []
    try:
        report["portal"] = {
            "node_id": session.node_id,
            "screencast_version": session.screencast_version,
            "stream_props": session.stream_props,
        }

        # ---- cross-remote preflight: two independently returned remotes -----
        remote_b = session.open_remote_fd()
        if not _fd_ok(remote_b):
            report["preflight"] = {"matched": False,
                                   "reason": "portal_declined_a_second_remote"}
        else:
            a = _observe(session.fd, portal_node_id=session.node_id, label="A")
            b = _observe(remote_b, portal_node_id=session.node_id, label="B")
            comparison = prp.compare_remote_identities(a["identity"], b["identity"])
            report["preflight"] = {
                "remote_A": a, "remote_B": b, **comparison,
            }

        matched = bool(report["preflight"].get("matched"))
        serial = None
        if matched:
            serial = report["preflight"]["a"]["object_serial"]
        report["serial_observed"] = serial

        # ---- the one changed variable ---------------------------------------
        if not matched:
            report["attempt"] = {"attempted": False,
                                 "reason": "stopped_before_gstreamer_preflight_mismatch"}
        elif not serial:
            report["attempt"] = {"attempted": False,
                                 "reason": "no_object_serial_exposed_by_the_remote"}
        else:
            gst_fd = session.open_remote_fd()
            if not _fd_ok(gst_fd):
                report["attempt"] = {"attempted": False,
                                     "reason": "portal_declined_a_third_remote"}
            else:
                fds_to_close.append(gst_fd)
                report["attempt"] = _attempt(Gst, fd=gst_fd, serial=serial, seconds=seconds)
    finally:
        session.close()
        for fd in fds_to_close:
            try:
                os.close(fd)
            except Exception:
                pass

    attempt = report.get("attempt") or {}
    report["outcome"] = prp.classify_serial_outcome(
        preflight_matched=bool(report.get("preflight", {}).get("matched")),
        buffers=int(attempt.get("buffers_observed") or 0),
        terminal=attempt.get("terminal"),
        reached_streaming=bool(attempt.get("reached_streaming")),
    )
    report["ended_wall_ns"] = time.time_ns()
    path = out_dir / "diagnostic.json"
    sn.assert_isolated(path)
    path.write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
    report["out_dir"] = str(out_dir)
    return report


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Serial-target diagnostic (research only)")
    parser.add_argument("--seconds", type=float, default=8.0)
    parser.add_argument("--grant", action="store_true")
    args = parser.parse_args(argv)
    try:
        cs.preflight()
        out_dir = (
            sn.default_sink_dir().parent / "diagnostics"
            / f"serial-{time.strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex[:8]}"
        )
        sn.assert_isolated(out_dir / "diagnostic.json")
        out_dir.mkdir(parents=True, exist_ok=True)
        os.environ["GST_DEBUG"] = GST_DEBUG_SPEC
        os.environ["GST_DEBUG_FILE"] = str(out_dir / "gst_debug.log")
        os.environ["GST_DEBUG_NO_COLOR"] = "1"
        report = run(allow_prompt=args.grant, seconds=args.seconds, out_dir=out_dir)
    except cs.Refused as exc:
        print(json.dumps({"status": "refused", "reason": str(exc)}))
        return 2
    print(json.dumps({
        "status": "ok",
        "diagnostic_id": report["diagnostic_id"],
        "out_dir": report["out_dir"],
        "serial_observed": report.get("serial_observed"),
        "outcome": report["outcome"],
        "buffers": (report.get("attempt") or {}).get("buffers_observed"),
    }))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
