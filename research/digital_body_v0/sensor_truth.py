#!/usr/bin/env python3
# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Sensor Truth — the preregistered qualification run and its read-only report.

ISOLATED RESEARCH ONLY. Runs the bounded segment, then proves from the
receipts alone what the retained bytes can reproduce. The checks and the
falsifiers are fixed in
`docs/superpowers/specs/2026-09-12-screen-nerve-v0-sensor-truth-PREREGISTRATION.md`
before any owner-screen frame exists, so they cannot be tuned to the outcome.

The report NEVER upgrades a refusal into a success. If the real PipeWire
buffer turns out to be row-padded, the stride is unreadable on this host and
the canonical identity is refused for every frame — that is a recorded
outcome about the instrument, not a failure of the run and not a reason to
guess a layout.

    MAEZ_PROVENANCE_CLASS=research /usr/bin/python3 \\
        research/digital_body_v0/sensor_truth.py --report <segment_dir>
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from research.digital_body_v0 import screen_nerve as sn  # noqa: E402

PREREGISTRATION_ID = "screen_nerve_v0.sensor_truth@1"


def clock_availability(records) -> dict:
    """Which clock fields the source ACTUALLY provided, counted, never inferred."""
    fields = (
        "buffer_pts_ns", "buffer_dts_ns", "buffer_duration_ns", "running_time_ns",
        "base_time_ns", "pipeline_clock_type", "source_clock_meta",
        "buffer_offset", "buffer_offset_end", "dequeue_mono_ns", "dequeue_wall_ns",
        "capture_mono_ns_derived",
    )
    return {f: sum(1 for r in records if r.get(f) is not None) for f in fields}


def source_signals(records) -> dict:
    """What the SOURCE said, reported without interpretation.

    The delivery index is contiguous by construction and is evidence about the
    consumer's ordering, nothing else. The source's own counter and its DISCONT
    flag are published as raw observations: their semantics for `pipewiresrc`
    have not been demonstrated on this host, so no frame loss is concluded from
    them, and `inferred_source_loss` stays UNKNOWN.
    """
    frames = [r for r in records if r.get("record_kind", "frame") == "frame"]
    discont = [
        r.get("delivery_sequence") for r in frames
        if "DISCONT" in (r.get("buffer_flags") or [])
    ]
    obs = sn.source_offset_observations(frames)
    obs.update(
        {
            "discont_delivery_sequences": discont,
            "discont_after_first_buffer": [d for d in discont if d not in (0, None)],
            "note": (
                "the source provided no sequence signal; source-side gaps are UNKNOWN"
                if not obs["offsets_available"] else
                "source counter deltas published as observations; semantics not demonstrated"
            ),
        }
    )
    return obs


def report(segment_dir) -> dict:
    segment_dir = Path(segment_dir)
    records = sn.read_records(segment_dir / "frames.jsonl")
    manifest = {}
    mpath = segment_dir / "manifest.json"
    if mpath.is_file():
        manifest = json.loads(mpath.read_text(encoding="utf-8"))

    verification = sn.verify_segment(segment_dir)
    frames = [r for r in records if r.get("record_kind", "frame") == "frame"]
    missed = [r for r in records if r.get("record_kind") == "missed_sample"]

    # preregistered falsifiers, evaluated mechanically
    falsified = []
    for rec in frames:
        seq = rec.get("delivery_sequence")
        if rec.get("capture_mono_ns_derived") is not None and not rec.get("capture_time_derivation_id"):
            falsified.append({"sequence": seq, "falsifier": "capture_instant_without_derivation_contract"})
        if rec.get("canonical_pixel_sha256") and not rec.get("stride_source"):
            falsified.append({"sequence": seq, "falsifier": "canonical_identity_without_a_known_stride"})
        if rec.get("stride_source") and rec.get("stride_source") not in sn.STRIDE_SOURCES:
            falsified.append({"sequence": seq, "falsifier": "stride_source_outside_the_vocabulary"})
        if rec.get("provenance_class") != sn.PROVENANCE_RESEARCH:
            falsified.append({"sequence": seq, "falsifier": "record_not_research_class"})
        if rec.get("buffer_pts_ns") == 0 and rec.get("buffer_pts_valid") is False:
            falsified.append({"sequence": seq, "falsifier": "invalid_pts_rendered_as_zero"})
    falsified.extend(
        {"sequence": f.get("sequence"), "falsifier": f.get("reason")} for f in verification["failures"]
    )

    sizes = {}
    for kind, sub in (("transport", "transport"), ("canonical", "canonical")):
        files = sorted((segment_dir / sub).glob("*")) if (segment_dir / sub).is_dir() else []
        if files:
            byte_sizes = [f.stat().st_size for f in files]
            sizes[kind] = {
                "files": len(files),
                "total_bytes": sum(byte_sizes),
                "mean_bytes_per_frame": sum(byte_sizes) // len(byte_sizes),
                "min_bytes": min(byte_sizes),
                "max_bytes": max(byte_sizes),
            }

    canonical_refused = [
        r.get("canonical_pack_reason") for r in frames if not r.get("canonical_pixel_sha256")
    ]
    sampling = manifest.get("sampling_account") or sn.sampling_account(
        records, cadence_hz=manifest.get("cadence_hz"),
        planned_slots=manifest.get("requested_slots", len(records)),
    )
    standings = sn.segment_standings(records, verification)
    bus = [r for r in records if r.get("record_kind") == "bus_message"]
    fault = sn.terminal_fault(records)
    return {
        "preregistration_id": PREREGISTRATION_ID,
        "segment_dir": str(segment_dir),
        "segment_id": manifest.get("segment_id"),
        "sensor_id": manifest.get("sensor_id"),
        "source": manifest.get("source"),
        "pipeline": manifest.get("pipeline"),
        "gst_version": manifest.get("gst_version"),
        "frames_recorded": len(frames),
        "missed_samples": len(missed),
        "standings": standings,
        "bus_messages": len(bus),
        "bus_evidence": bus,
        "terminal_fault": fault,
        "gst_video_namespace_available": manifest.get("gst_video_namespace_available"),
        "sampling_account": sampling,
        "negotiated_caps": frames[0].get("negotiated_caps") if frames else None,
        "pixel_format": frames[0].get("pixel_format") if frames else None,
        "geometry": (
            {"width": frames[0].get("width"), "height": frames[0].get("height")}
            if frames else None
        ),
        "stride_bytes": frames[0].get("stride_bytes") if frames else None,
        "stride_source": frames[0].get("stride_source") if frames else None,
        "buffer_size_bytes": frames[0].get("buffer_size_bytes") if frames else None,
        "clock_availability": clock_availability(frames),
        "source_signals": source_signals(records),
        "interval": verification["interval"],
        "recoverability": {
            "transport_verified": verification["transport_verified"],
            "canonical_verified": verification["canonical_verified"],
            "canonical_refused": len(canonical_refused),
            "canonical_refusal_reasons": sorted({r for r in canonical_refused if r}),
        },
        "storage_measured": sizes,
        "falsifiers_tripped": falsified,
        "claim_scope": sn.CONTINUITY_CLAIM_SCOPE,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Sensor Truth report (read-only)")
    parser.add_argument("--report", required=True, help="segment directory to verify")
    args = parser.parse_args(argv)
    out = report(args.report)
    print(json.dumps(out, indent=1, ensure_ascii=False))
    return 0 if out["standings"]["sensor_truth_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
