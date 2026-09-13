#!/usr/bin/env python3
# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Sensor Truth over the direct PipeWire backend. ISOLATED RESEARCH ONLY.

The smallest experiment that actually reads and retains pixels:

    direct PipeWire connects → source buffers flow → N scheduled opportunities
    → at most N selected buffers copied → transport identity
    → canonical RGB8 identity → lossless retention → offline recoverability

Everything heavy — hashing, canonical packing, PNG encoding, disk I/O — happens
here, on the main thread, over copies the process callback already owned. The
source never waits for compression.

Records carry `standing: SENSED` with `provenance_class: research`. That is
research sensory evidence: the sensor genuinely received and retained the
selected signal. It is not MAEZ-ACQUIRED, not ordinary-life experience, and
goes nowhere near canonical memory.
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
from research.digital_body_v0 import direct_pipewire_probe as dp  # noqa: E402
from research.digital_body_v0 import direct_acquisition as da  # noqa: E402
from research.digital_body_v0 import pw_transport as pt  # noqa: E402

RETENTION_POLICY_ID = "policy.direct_sensor_truth@1"


def run(*, allow_prompt, slots, cadence_hz, slot_window_fraction, retain,
        settle_seconds, out_dir: Path) -> dict:
    segment_id = out_dir.name
    report = {
        "schema_version": "screen_nerve.direct_sensor_truth@1",
        "provenance_class": sn.PROVENANCE_RESEARCH,
        "segment_id": segment_id,
        "acquisition_backend": da.ACQUISITION_BACKEND,
        "sampling_policy": pt.SAMPLING_POLICY_ID,
        "transport_payload_contract": pt.TRANSPORT_PAYLOAD_CONTRACT,
        "canon_pack_id": sn.CANON_PACK_ID,
        "canon_png_codec_id": sn.CANON_PNG_CODEC_ID,
        "retention_policy_id": RETENTION_POLICY_ID,
        "planned_slots": int(slots), "cadence_hz": cadence_hz,
        "started_wall_ns": time.time_ns(),
        "standing_note": ("research SENSED evidence; not MAEZ-ACQUIRED, not "
                          "ordinary-life experience, not canonical memory"),
    }
    session = cs.open_portal_session(allow_prompt=allow_prompt)
    acq = None
    fd = None
    records: list = []
    try:
        report["portal"] = {"node_id": session.node_id,
                            "screencast_version": session.screencast_version,
                            "stream_props": session.stream_props}
        fd = session.open_remote_fd()
        if not isinstance(fd, int) or fd < 0:
            report["status"] = "refused:no_independent_remote"
            return _finish(report, out_dir, records)

        acq = da.DirectAcquisition(fd)
        report["core_sync"] = acq.sync(timeout_s=3.0)
        formats = acq.enum_formats(session.node_id, timeout_s=3.0)
        report["source_formats"] = {
            "count": len(formats),
            "entries": [{"index": f["index"], "pod_size_bytes": f["pod_size_bytes"],
                         "summary": f["summary"]} for f in formats]}
        offer, refusal = dp.choose_raw_offer(formats)
        if offer is None:
            report["status"] = f"refused:{refusal}"
            report["available_formats"] = report["source_formats"]
            return _finish(report, out_dir, records)
        report["offer"] = {"pod_size_bytes": offer["pod_size_bytes"],
                           "summary": offer["summary"]}

        conn = acq.connect(node_id=session.node_id,
                           offer_pod=bytes.fromhex(offer["pod_hex"]))
        report["stream_connect"] = conn
        if not conn.get("created") or conn.get("connect_return", 0) < 0:
            report["status"] = "refused:stream_connect_failed"
            return _finish(report, out_dir, records)

        # let the stream reach streaming before the first slot opens
        deadline = time.monotonic() + float(settle_seconds)
        while time.monotonic() < deadline:
            if any(s["to"] == "streaming" for s in acq.stream_states):
                break
            if acq.terminal_error():
                break
            time.sleep(0.02)
        report["settled"] = any(s["to"] == "streaming" for s in acq.stream_states)
        if acq.terminal_error():
            report["status"] = "terminal_stream_fault"
            report["stream_states"] = acq.stream_states
            return _finish(report, out_dir, records)

        (out_dir / "transport").mkdir(parents=True, exist_ok=True)
        (out_dir / "canonical").mkdir(parents=True, exist_ok=True)
        sensor_id = f"pw:node{session.node_id}"
        period_ns = int(1e9 / float(cadence_hz))
        window_ns = max(1, int(period_ns * float(slot_window_fraction)))
        t0 = time.monotonic_ns()
        slots_opened = 0
        taken = 0

        for slot in range(int(slots)):
            scheduled = t0 + slot * period_ns
            now = time.monotonic_ns()
            if now < scheduled:
                time.sleep((scheduled - now) / 1e9)
            slot_deadline = scheduled + window_ns
            slots_opened += 1
            acq.open_slot(slot, open_mono_ns=time.monotonic_ns(),
                          deadline_mono_ns=slot_deadline)
            while time.monotonic_ns() < slot_deadline:
                if len(acq.selected) > taken:
                    break
                time.sleep(0.002)
            acq.close_slot()

            if len(acq.selected) > taken:
                frame = acq.selected[taken]
                taken += 1
                records.append(_retain(frame, acq=acq, out_dir=out_dir,
                                       sensor_id=sensor_id, segment_id=segment_id,
                                       scheduled=scheduled, slot_deadline=slot_deadline,
                                       retain=retain))
            else:
                records.append(sn.missed_sample_record(
                    sensor_id=sensor_id, segment_id=segment_id,
                    sample_slot_sequence=slot, slot_scheduled_mono_ns=scheduled,
                    slot_deadline_mono_ns=slot_deadline,
                    slot_opened_mono_ns=scheduled, slot_closed_mono_ns=time.monotonic_ns(),
                    miss_class=("stream_fault_during_slot" if acq.terminal_error()
                                else "missed_sample")))
                if acq.terminal_error():
                    report["status"] = "terminal_stream_fault"
                    break

        report["negotiated"] = acq.negotiated
        report["stream_states"] = acq.stream_states
        report["source_accounting"] = {
            "source_buffers_delivered": acq.source_buffers_delivered,
            "uncounted_by_policy": acq.uncounted_by_policy,
            "uncounted_note": ("source buffers outside an open slot or after it was "
                               "answered; not dropped sensory observations"),
            "rejected": acq.rejected,
            "slots_planned": int(slots), "slots_opened": slots_opened,
            "slots_answered": taken,
            "slots_missed_while_viable": sum(
                1 for r in records if r.get("miss_class") == "missed_sample"),
            "source_frame_loss": sn.UNKNOWN,
        }
        report.setdefault("status", "ok")
        report["core_errors"] = acq.core_errors
    finally:
        if acq is not None:
            acq.close()
        session.close()
        if isinstance(fd, int) and fd >= 0:
            try:
                os.close(fd)
            except Exception:
                pass
    return _finish(report, out_dir, records)


def _retain(frame, *, acq, out_dir, sensor_id, segment_id, scheduled, slot_deadline, retain):
    """Heavy work, on the main thread, over memory the sensor already owns."""
    refs = {}
    keep_t = retain in ("transport", "both")
    packed, canonical_sha, reason = da.canonical_from_selected(
        frame, negotiated=acq.negotiated)
    keep_c = retain in ("canonical", "both") and packed is not None
    if keep_t:
        name = f"transport/{frame.slot:06d}.bin"
        (out_dir / name).write_bytes(frame.payload)
        refs["transport"] = name
    if keep_c:
        # the SAME resolved geometry the packing used; never re-read raw
        geom, _ = da.negotiated_geometry(acq.negotiated)
        name = f"canonical/{frame.slot:06d}.png"
        (out_dir / name).write_bytes(sn.encode_canonical_png(
            packed, width=geom["width"], height=geom["height"]))
        refs["canonical"] = name
    return da.sensed_record(
        frame, sensor_id=sensor_id, segment_id=segment_id, negotiated=acq.negotiated,
        slot_scheduled_mono_ns=scheduled, slot_deadline_mono_ns=slot_deadline,
        canonical_sha256=canonical_sha, canonical_reason=reason,
        retained_transport=keep_t, retained_canonical=keep_c, stored_ref=refs,
        retention_policy_id=RETENTION_POLICY_ID)


def _finish(report, out_dir: Path, records) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    sink = out_dir / "frames.jsonl"
    for rec in records:
        sn.write_record(rec, sink_path=sink)
    report["ended_wall_ns"] = time.time_ns()
    report["frames_recorded"] = sum(
        1 for r in records if r.get("record_kind", "frame") == "frame")
    verification = sn.verify_segment(out_dir)
    report["recoverability"] = {
        "transport_verified": verification["transport_verified"],
        "canonical_verified": verification["canonical_verified"],
        "failures": verification["failures"]}
    report["standings"] = sn.segment_standings(records, verification)
    sizes = {}
    for kind in ("transport", "canonical"):
        files = sorted((out_dir / kind).glob("*")) if (out_dir / kind).is_dir() else []
        if files:
            b = [f.stat().st_size for f in files]
            sizes[kind] = {"files": len(files), "total_bytes": sum(b),
                           "mean_bytes": sum(b) // len(b), "min": min(b), "max": max(b)}
    report["storage_measured"] = sizes
    path = out_dir / "report.json"
    sn.assert_isolated(path)
    path.write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
    report["out_dir"] = str(out_dir)
    return report


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Direct-backend Sensor Truth (research only)")
    p.add_argument("--slots", type=int, default=5)
    p.add_argument("--cadence-hz", type=float, default=1.0)
    p.add_argument("--slot-window-fraction", type=float, default=0.8)
    p.add_argument("--settle-seconds", type=float, default=3.0)
    p.add_argument("--retain", choices=("transport", "canonical", "both", "none"),
                   default="both")
    p.add_argument("--grant", action="store_true")
    args = p.parse_args(argv)
    try:
        cs.preflight()
        out_dir = (sn.default_sink_dir()
                   / f"direct-{time.strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex[:8]}")
        sn.assert_isolated(out_dir / "frames.jsonl")
        report = run(allow_prompt=args.grant, slots=args.slots, cadence_hz=args.cadence_hz,
                     slot_window_fraction=args.slot_window_fraction, retain=args.retain,
                     settle_seconds=args.settle_seconds, out_dir=out_dir)
    except cs.Refused as exc:
        print(json.dumps({"status": "refused", "reason": str(exc)}))
        return 2
    print(json.dumps({
        "status": report.get("status"), "segment_id": report["segment_id"],
        "out_dir": report["out_dir"], "frames": report.get("frames_recorded"),
        "recoverability": report.get("recoverability"),
        "standings": report.get("standings", {}).get("sensor_truth_pass"),
        "storage": report.get("storage_measured")}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
