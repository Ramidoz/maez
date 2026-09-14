# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
# PROMOTED 2026-09-13 from research/machine_proprioception_v0/envelope.py (research-qualified donor; contracts preserved).
# The research module remains the reference fixture; this copy is the canonical runtime.
"""The common sensor envelope, over Subscribed Body identity.

Every record says what kind of evidence it is — a snapshot, a native event
the source itself emitted, or a delta computed between two records — and the
standing follows from that: snapshots and native events are SENSED, deltas
are MECHANICAL. `event_id` and `payload_sha256` are the Subscribed Body's own
functions, so the two bodies share one identity basis.
"""
from __future__ import annotations

import secrets
import time
from datetime import datetime, timezone

from core.body.subscribed import event_stream as es

SCHEMA = "machine_proprioception.envelope@1"
EVIDENCE_KINDS = ("snapshot", "native_event", "delta")
STANDING_FOR = {"snapshot": "SENSED", "native_event": "SENSED", "delta": "MECHANICAL"}


def stamps(node):
    return ({"mono_ns": time.monotonic_ns(), "clock_domain": node["clock_domains"]["mono"]},
            {"wall_utc": datetime.now(timezone.utc).isoformat(), "clock_domain": "wall:utc"})


def open_segment(*, node, channel_id, backend_id, previous=None, reason="start") -> dict:
    mono, wall = stamps(node)
    return {
        "record_kind": "sensor_segment", "schema_version": SCHEMA,
        "segment_id": f"seg_{secrets.token_hex(6)}",
        "channel_id": channel_id, "backend_id": backend_id,
        "body_node_id": node["body_node_id"], "boot_id": node["boot_id"],
        "opened_mono": mono, "opened_wall": wall, "open_reason": reason,
        "previous_segment_id": previous["segment_id"] if previous else None,
        "provenance_class": "research",
    }


def close_segment(segment, *, node, reason) -> dict:
    mono, wall = stamps(node)
    return dict(segment, closed_mono=mono, closed_wall=wall, close_reason=reason)


def gap_record(*, node, channel_id, closed_segment, new_segment) -> dict:
    mono, wall = stamps(node)
    return {
        "record_kind": "sensor_gap", "kind": "sensor.gap@1", "schema_version": SCHEMA,
        "channel_id": channel_id, "body_node_id": node["body_node_id"], "boot_id": node["boot_id"],
        "standing": "MECHANICAL", "provenance_class": "research",
        "closed_segment_id": closed_segment["segment_id"],
        "closed_mono": closed_segment.get("closed_mono"),
        "new_segment_id": new_segment["segment_id"], "opened_mono": new_segment["opened_mono"],
        "observed_mono": mono, "observed_wall": wall,
        "coverage": {"kind": "gap", "events_during_gap": "UNKNOWN",
                     "note": "no event is synthesized for the interval; a fresh snapshot follows"},
    }


def sensor_record(*, segment, node, channel_id, backend_id, kind, evidence_kind, standing,
                  payload, source_native_identity, sequence, coverage, source_sequence=None,
                  derived_from=None) -> dict:
    if evidence_kind not in EVIDENCE_KINDS:
        raise ValueError(f"unknown evidence kind {evidence_kind!r}")
    if STANDING_FOR[evidence_kind] != standing:
        raise ValueError(f"{evidence_kind} evidence stands {STANDING_FOR[evidence_kind]}, not {standing}")
    mono, wall = stamps(node)
    digest = es.payload_hash(payload)
    rec = {
        "schema_version": SCHEMA, "record_kind": "sensor_record", "kind": kind,
        "evidence_kind": evidence_kind, "standing": standing, "provenance_class": "research",
        "body_node_id": node["body_node_id"], "boot_id": node["boot_id"],
        "channel_id": channel_id, "backend_id": backend_id,
        "source_native_identity": source_native_identity,
        "segment_id": segment["segment_id"],
        "sequence": int(sequence), "sequence_basis": "body_delivery_index",
        "source_sequence": source_sequence,
        "source_sequence_basis": "source_supplied" if source_sequence is not None else None,
        "observed_mono": mono, "observed_wall": wall,
        "payload_sha256": digest, "payload": payload,
        "coverage": dict(coverage or {}),
        "derived_from": list(derived_from or []),
    }
    rec["event_id"] = es.event_identity(segment["segment_id"], int(sequence), digest)
    return rec


def require_same_clock(a, b):
    da, db = a["observed_mono"]["clock_domain"], b["observed_mono"]["clock_domain"]
    if da != db:
        raise ValueError(f"records from different clock domains {da!r} vs {db!r} are not an interval")


def delta_record(*, kind, earlier, later, payload, node, segment, sequence, channel_id, backend_id) -> dict:
    require_same_clock(earlier, later)
    payload = dict(payload, interval={
        "mono_ns": [earlier["observed_mono"]["mono_ns"], later["observed_mono"]["mono_ns"]],
        "clock_domain": earlier["observed_mono"]["clock_domain"],
        "note": "the delta establishes only that the difference arose within this interval"})
    return sensor_record(segment=segment, node=node, channel_id=channel_id, backend_id=backend_id,
                         kind=kind, evidence_kind="delta", standing="MECHANICAL", payload=payload,
                         source_native_identity=None, sequence=sequence,
                         coverage={"kind": "delta", "between": [earlier["event_id"], later["event_id"]]},
                         derived_from=[earlier["event_id"], later["event_id"]])
