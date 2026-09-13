#!/usr/bin/env python3
# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Read-only mechanical replay of a retained segment. ISOLATED RESEARCH ONLY.

A segment recorded what its sensor could promise at the time. When the
canonicalizer is later corrected, the honest move is not to go back and edit
what the sensor said — it is to read the retained bytes again, under the
corrected contract, and mint a SEPARATE artifact that says so.

So this module:

* opens the source segment **read-only** and writes nothing into it;
* re-derives geometry from the recorded negotiated format under
  `spa.fixated_value@1`, and stride from the recorded `spa_chunk`;
* proves each retained payload still reproduces its historical
  `transport_payload_sha256` before deriving anything from it;
* packs `mech.canon_pack@1(rgb8)` and hashes it, then repeats the whole
  read-and-pack independently to show the identity is stable;
* writes `standing: MECHANICAL` derivative records into a DIFFERENT directory,
  each naming the SENSED record it came from.

The original records keep `standing: SENSED` and the promises they made at
capture time, including `canonical_pack_reason` recording that the canonical
identity was unavailable then. History is append-only. Nothing here inspects
pixel content, and nothing here is MAEZ-ACQUIRED.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from research.digital_body_v0 import screen_nerve as sn  # noqa: E402
from research.digital_body_v0 import direct_acquisition as da  # noqa: E402
from research.digital_body_v0 import direct_pipewire_probe as dp  # noqa: E402
from research.digital_body_v0 import pw_transport as pt  # noqa: E402

REPLAY_CONTRACT = "mech.canonical_replay@1"


def segment_fingerprint(segment_dir: Path) -> dict:
    """Every file in the segment, by sha256. Taken before and after, so
    "read-only" is a measured claim rather than an intention."""
    out = {}
    for path in sorted(Path(segment_dir).rglob("*")):
        if path.is_file():
            h = hashlib.sha256()
            with path.open("rb") as fh:
                for block in iter(lambda: fh.read(1 << 20), b""):
                    h.update(block)
            out[str(path.relative_to(segment_dir))] = h.hexdigest()
    return out


def _pack_from_disk(path: Path, *, geom, stride) -> tuple:
    """(payload_sha256, canonical_bytes, canonical_sha256, reason). One full
    independent pass: re-read the file, re-hash it, re-pack it."""
    payload = path.read_bytes()
    payload_sha = pt.transport_payload_sha256(payload)
    packed, reason = sn.canonical_pack(
        payload, width=geom["width"], height=geom["height"],
        stride=stride, pixel_format=geom["pixel_format"])
    if packed is None:
        return payload_sha, None, None, reason
    return payload_sha, packed, hashlib.sha256(packed).hexdigest(), None


def replay_frame(rec, *, segment_dir: Path, negotiated, out_dir: Path,
                 write_png: bool, replay_id: str) -> dict:
    """One SENSED record → one MECHANICAL derivative, or a refusal."""
    seq = rec.get("delivery_sequence")
    verified = {"transport_payload_reproduced": False,
                "canonical_stable_across_second_replay": False,
                "png_roundtrip_reproduces_canonical": None,
                "canonical_bytes_as_expected": False}
    refs = (rec.get("stored_ref") or {})
    src_name = refs.get("transport")
    if not src_name:
        return {"delivery_sequence": seq, "status": "refused",
                "reason": "no_retained_transport_payload", "verified": verified}
    src = segment_dir / str(src_name)
    if not src.is_file():
        return {"delivery_sequence": seq, "status": "refused",
                "reason": "transport_stored_ref_missing", "verified": verified}

    geom, why = da.negotiated_geometry(negotiated)
    if geom is None:
        return {"delivery_sequence": seq, "status": "refused",
                "reason": f"geometry:{why}", "verified": verified}
    blocks = rec.get("spa_data_blocks") or []
    chunk = (blocks[0].get("chunk") if blocks else None) or {}
    stride, stride_source, why = da.stride_from_chunk(chunk)
    if stride is None:
        return {"delivery_sequence": seq, "status": "refused",
                "reason": f"stride:{why}", "verified": verified}

    payload_sha, packed, canonical_sha, reason = _pack_from_disk(
        src, geom=geom, stride=stride)
    verified["transport_payload_reproduced"] = (
        payload_sha == rec.get("transport_payload_sha256"))
    if not verified["transport_payload_reproduced"]:
        return {"delivery_sequence": seq, "status": "refused",
                "reason": "transport_payload_sha256_mismatch",
                "recorded": rec.get("transport_payload_sha256"),
                "recomputed": payload_sha, "verified": verified}
    if packed is None:
        return {"delivery_sequence": seq, "status": "refused",
                "reason": reason, "verified": verified}

    expected_bytes = geom["width"] * geom["height"] * 3
    verified["canonical_bytes_as_expected"] = (len(packed) == expected_bytes)

    # a second, fully independent pass over the same file
    payload_sha2, packed2, canonical_sha2, _ = _pack_from_disk(
        src, geom=geom, stride=stride)
    verified["canonical_stable_across_second_replay"] = (
        canonical_sha2 == canonical_sha and payload_sha2 == payload_sha)
    del packed2

    stored = {}
    png_codec = None
    if write_png:
        name = f"canonical/{int(rec.get('sample_slot_sequence') or 0):06d}.png"
        target = out_dir / name
        target.parent.mkdir(parents=True, exist_ok=True)
        sn.assert_isolated(target)
        blob = sn.encode_canonical_png(packed, width=geom["width"], height=geom["height"])
        target.write_bytes(blob)
        recovered = sn.decode_canonical_png(target.read_bytes())
        verified["png_roundtrip_reproduces_canonical"] = (
            hashlib.sha256(recovered).hexdigest() == canonical_sha)
        del recovered, blob
        stored["canonical"] = name
        png_codec = sn.CANON_PNG_CODEC_ID
    del packed

    record = sn.mechanical_derivative_record(
        segment_id=str(rec.get("segment_id")),
        source_delivery_sequence=int(seq),
        source_sample_slot_sequence=rec.get("sample_slot_sequence"),
        transport_payload_sha256=payload_sha,
        transport_payload_contract=rec.get("transport_payload_contract")
        or pt.TRANSPORT_PAYLOAD_CONTRACT,
        width=geom["width"], height=geom["height"],
        pixel_format=geom["pixel_format"],
        stride_bytes=stride, stride_source=stride_source,
        canonical_pixel_sha256=canonical_sha,
        canonical_bytes=expected_bytes,
        geometry_source=geom["geometry_source"],
        framerate=geom["framerate"],
        source_stored_ref=dict(refs),
        stored_ref=stored or None,
        png_codec_id=png_codec,
        replay_id=replay_id,
        verified=dict(verified),
    )
    return {"delivery_sequence": seq, "status": "ok", "record": record,
            "verified": verified, "canonical_pixel_sha256": canonical_sha}


def replay_segment(segment_dir, *, out_dir=None, write_png: bool = True) -> dict:
    segment_dir = Path(segment_dir).resolve()
    replay_id = f"replay-{time.strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex[:8]}"
    if out_dir is None:
        out_dir = sn.default_sink_dir().parent / "derivatives" / f"{segment_dir.name}--{replay_id}"
    out_dir = Path(out_dir)
    sn.assert_isolated(out_dir / "derivatives.jsonl")

    before = segment_fingerprint(segment_dir)
    source_report = json.loads((segment_dir / "report.json").read_text(encoding="utf-8"))
    negotiated = source_report.get("negotiated") or {}
    records = sn.read_records(segment_dir / "frames.jsonl")
    frames = [r for r in records if r.get("record_kind", "frame") == "frame"]

    out_dir.mkdir(parents=True, exist_ok=True)
    results = []
    for rec in frames:
        results.append(replay_frame(rec, segment_dir=segment_dir, negotiated=negotiated,
                                    out_dir=out_dir, write_png=write_png,
                                    replay_id=replay_id))

    sink = out_dir / "derivatives.jsonl"
    for res in results:
        if res.get("record"):
            sn.write_record(res["record"], sink_path=sink)

    after = segment_fingerprint(segment_dir)
    ok = [r for r in results if r["status"] == "ok"]
    geom, geom_reason = da.negotiated_geometry(negotiated)
    report = {
        "schema_version": "screen_nerve.canonical_replay@1",
        "provenance_class": sn.PROVENANCE_RESEARCH,
        "replay_contract": REPLAY_CONTRACT,
        "replay_id": replay_id,
        "standing": sn.MECH_DERIVATIVE_STANDING,
        "source_segment_id": source_report.get("segment_id"),
        "source_segment_dir": str(segment_dir),
        "source_records_read": len(frames),
        "source_standing_untouched": "SENSED",
        "fixation_contract": dp.FIXATION_CONTRACT,
        "resolved_geometry": geom,
        "resolved_geometry_reason": geom_reason,
        "canon_pack_id": sn.CANON_PACK_ID,
        "canon_png_codec_id": sn.CANON_PNG_CODEC_ID if write_png else None,
        "derivatives_written": len(ok),
        "refused": [r for r in results if r["status"] != "ok"],
        "verification_counts": {
            key: sum(1 for r in ok if r["verified"].get(key) is True)
            for key in ("transport_payload_reproduced",
                        "canonical_stable_across_second_replay",
                        "png_roundtrip_reproduces_canonical",
                        "canonical_bytes_as_expected")
        },
        "canonical_pixel_sha256": {
            str(r["delivery_sequence"]): r["canonical_pixel_sha256"] for r in ok},
        "distinct_canonical_hashes": len({r["canonical_pixel_sha256"] for r in ok}),
        "source_segment_unchanged": before == after,
        "source_segment_files": len(before),
        "source_fingerprint_before": before,
        "source_fingerprint_after": after,
        "out_dir": str(out_dir),
        "note": ("MECHANICAL derivatives of already-SENSED bytes. The source "
                 "records were read and not modified; no canonical identity "
                 "was backfilled into them."),
    }
    path = out_dir / "report.json"
    sn.assert_isolated(path)
    path.write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
    return report


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Read-only mechanical replay (research only)")
    ap.add_argument("segment_dir")
    ap.add_argument("--out-dir", default=None)
    ap.add_argument("--no-png", action="store_true")
    args = ap.parse_args(argv)
    report = replay_segment(args.segment_dir, out_dir=args.out_dir,
                            write_png=not args.no_png)
    print(json.dumps({k: report[k] for k in (
        "replay_id", "source_segment_id", "source_records_read", "derivatives_written",
        "verification_counts", "distinct_canonical_hashes", "source_segment_unchanged",
        "refused", "out_dir")}, indent=1))
    return 0 if (report["derivatives_written"] == report["source_records_read"]
                 and report["source_segment_unchanged"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
