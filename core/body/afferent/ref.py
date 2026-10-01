# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
# PROMOTED 2026-09-13 from research/afferent_bus_v0/ref.py (research-qualified donor; contracts preserved).
# The research module remains the reference fixture; this copy is the canonical runtime.
"""`afferent.ref@1` — a reference to organ-local evidence, and its re-verification.

A reference copies identity and semantics, never payload. `content_location`
is a locator; resolving it re-verifies the immutable (evidence id and content
hash) and refuses whatever else now occupies the same path.
"""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

from core.body.subscribed import event_stream as es

SCHEMA = "afferent.ref@1"
REFERENCE_CONTENT_MISMATCH = "REFERENCE_CONTENT_MISMATCH"
REFERENCE_UNRESOLVABLE = "REFERENCE_UNRESOLVABLE"
# `shadow` entered the canonical vocabulary as a prepared class on 2026-09-13
# (AMENDMENT C4); it is distinct from ordinary_life. `womb` is a life stage, never a provenance.
PROVENANCE_CLASSES = ("ordinary_life", "research", "test", "smoke", "canary", "maintenance", "shadow", "unknown")
EVIDENCE_KINDS = ("snapshot", "native_event", "delta", "observation", "receipt", "artifact", "segment", "gap")
STANDING_FOR = {"snapshot": "SENSED", "native_event": "SENSED", "delta": "MECHANICAL", "observation": "SENSED",
                "artifact": "SENSED", "receipt": "MECHANICAL", "segment": "MECHANICAL", "gap": "MECHANICAL"}


def _stamp(node):
    return {"mono_ns": time.monotonic_ns(), "clock_domain": node["clock_domains"]["mono"]}


def _identity_of(record: dict) -> tuple:
    """(evidence_id, evidence_kind, content_sha256, observed_mono, observed_wall, segment, sequence)."""
    if "event_id" in record and "kind" in record:                       # proprioception envelope
        return (record["event_id"], record.get("evidence_kind"), record.get("payload_sha256"),
                record.get("observed_mono"), record.get("observed_wall"), record.get("segment_id"), record.get("sequence"))
    if record.get("schema_version") == "browser.observation@1":
        return (record["observation_id"], "observation", record.get("document_sha256"),
                record.get("observed_mono"), record.get("observed_wall"), record.get("context_id"), record.get("navigation_epoch"))
    if record.get("schema_version") == "artifact.bytes@1":
        return (record["acquisition_id"], "artifact", record.get("artifact_id"),
                record.get("acquired_mono"), record.get("acquired_wall"), record.get("source_kind"), None)
    if record.get("record_kind") == "frame":                             # screen nerve
        return (f"{record.get('segment_id')}:{record.get('delivery_sequence')}", "observation",
                record.get("transport_payload_sha256") or record.get("transport_buffer_sha256"),
                {"mono_ns": record.get("dequeue_mono_ns"), "clock_domain": "screen_nerve:host_monotonic"},
                {"wall_utc": record.get("dequeue_wall_ns"), "clock_domain": "wall:ns"},
                record.get("segment_id"), record.get("delivery_sequence"))
    if "execution_root_id" in record:                                    # a receipt
        return (record["execution_root_id"], "receipt",
                hashlib.sha256(json.dumps(record, sort_keys=True, default=str).encode()).hexdigest(),
                None, None, record.get("episode_id"), None)
    raise ValueError("unrecognised organ record shape")


def make_ref(record: dict, *, organ_id, location, bus_segment_id, bus_sequence, node, life_stage=None,
             links=None) -> dict:
    eid, ekind, content_sha, mono, wall, seg, seq = _identity_of(record)
    ekind = ekind or "observation"
    if ekind not in EVIDENCE_KINDS:
        raise ValueError(f"unknown evidence kind {ekind!r}")
    standing = record.get("standing") or STANDING_FOR[ekind]
    if standing != STANDING_FOR[ekind]:
        raise ValueError(f"{ekind} evidence stands {STANDING_FOR[ekind]}; the record claims {standing}")
    prov = record.get("provenance_class", "unknown")
    if prov not in PROVENANCE_CLASSES:
        raise ValueError(f"{prov!r} is not a provenance class (womb is a life stage, not a provenance)")
    return {
        "schema_version": SCHEMA,
        "bus_segment_id": bus_segment_id, "bus_sequence": int(bus_sequence),
        "body_node_id": record.get("body_node_id", node["body_node_id"]), "boot_id": record.get("boot_id", node["boot_id"]),
        "organ_id": organ_id, "channel_id": record.get("channel_id") or organ_id.split(".")[-1],
        "backend_id": record.get("backend_id"), "source_schema_version": record.get("schema_version"),
        "kind": record.get("kind") or record.get("schema_version"),
        "evidence_id": eid, "evidence_kind": ekind, "standing": standing,
        "provenance_class": prov, "life_stage": life_stage,
        "observed_wall": wall, "observed_mono": mono, "bus_received_mono": _stamp(node),
        "organ_segment_id": seg, "organ_sequence": seq, "source_sequence": record.get("source_sequence"),
        "content_sha256": content_sha,
        "content_location": dict(location, role="locator_only"),
        "coverage": dict(record.get("coverage") or {}),
        "gap_ref": record.get("gap_ref"),
        "source_native_identity": record.get("source_native_identity"),
        "links": list(links or []),
    }


def make_bytes_ref(*, path, sha256, organ_id, evidence_id, kind, standing, evidence_kind, coverage,
                   bus_segment_id, bus_sequence, node, observed_mono, observed_wall, links=None) -> dict:
    return {
        "schema_version": SCHEMA, "bus_segment_id": bus_segment_id, "bus_sequence": int(bus_sequence),
        "body_node_id": node["body_node_id"], "boot_id": node["boot_id"], "organ_id": organ_id,
        "channel_id": organ_id.split(".")[-1], "backend_id": None, "source_schema_version": kind, "kind": kind,
        "evidence_id": evidence_id, "evidence_kind": evidence_kind, "standing": standing,
        "provenance_class": "research", "life_stage": None,
        "observed_wall": observed_wall, "observed_mono": observed_mono, "bus_received_mono": _stamp(node),
        "organ_segment_id": None, "organ_sequence": None, "source_sequence": None,
        "content_sha256": sha256, "content_location": {"kind": "bytes_file", "path": str(path), "role": "locator_only"},
        "coverage": dict(coverage or {}), "gap_ref": None, "source_native_identity": None, "links": list(links or []),
    }


def _recomputed_hash(rec: dict):
    """Recompute the content identity from the record's own content."""
    if "payload" in rec and "kind" in rec:
        return es.payload_hash(rec["payload"])
    if rec.get("schema_version") == "browser.observation@1":
        # browser.observation@1 identity fields, recomputed locally (same contract)
        fields = ("body_node_id", "context_id", "page_id", "frame_id", "navigation_epoch", "url",
                  "native_document_identity", "document_sha256", "aria_sha256")
        oid = hashlib.sha256(json.dumps({k: rec.get(k) for k in fields}, sort_keys=True).encode("utf-8")).hexdigest()
        return rec.get("document_sha256") if oid == rec.get("observation_id") else None
    if rec.get("schema_version") == "artifact.bytes@1":
        ref_ = rec.get("retained_ref") or {}
        try:
            data = Path(ref_["path"]).read_bytes()
        except (KeyError, OSError):
            return None
        ok = hashlib.sha256(data).hexdigest() == rec.get("artifact_id") and len(data) == rec.get("byte_length")
        return rec.get("artifact_id") if ok else None
    return _identity_of(rec)[2]


def resolve(ref: dict) -> tuple:
    """(record_or_bytes, None) or (None, REFERENCE_*). Never consumes a stranger."""
    loc = ref["content_location"]
    path = Path(loc["path"])
    if loc["kind"] == "jsonl_record" and not path.is_file():
        # R3: a rolled channel segment may since have been archived losslessly; the
        # same logical record is read from its archive and verified exactly as before
        from core.body.afferent import segments as _sg
        found = _sg.locate_record_file(path)
        if found is None:
            return None, REFERENCE_UNRESOLVABLE
        return _resolve_archived(ref, path)
    if not path.is_file():
        return None, REFERENCE_UNRESOLVABLE
    if loc["kind"] == "bytes_file":
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != ref["content_sha256"]:
            return None, REFERENCE_CONTENT_MISMATCH
        return data, None
    if loc["kind"] == "jsonl_record":
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError:                       # archived between the check and the read
            from core.body.afferent import segments as _sg
            if _sg.locate_record_file(path) is None:
                return None, REFERENCE_UNRESOLVABLE
            return _resolve_archived(ref, path)
        return _resolve_jsonl_lines(ref, text.splitlines())
    return None, REFERENCE_UNRESOLVABLE


def _resolve_archived(ref: dict, path: Path) -> tuple:
    """Resolve from a segment's archive; an archive that vanished or fails to decode is
    unresolvable, never an exception."""
    from compression import zstd
    from core.body.afferent import segments as _sg
    try:
        return _resolve_jsonl_lines(ref, _sg.iter_segment_lines(path.parent, _sg.segment_index_of(path)))
    except (OSError, EOFError, zstd.ZstdError):
        return None, REFERENCE_UNRESOLVABLE


def _resolve_jsonl_lines(ref: dict, lines) -> tuple:
    for line in lines:
        if isinstance(line, bytes):
            line = line.decode("utf-8")
        if not line.strip():
            continue
        rec = json.loads(line)
        try:
            eid, _, sha, *_ = _identity_of(rec)
        except ValueError:
            continue
        if eid == ref["evidence_id"]:
            # the hash is RECOMPUTED from what the locator now holds; a stale
            # hash field inside a tampered record proves nothing
            if sha != ref["content_sha256"] or _recomputed_hash(rec) != ref["content_sha256"]:
                return None, REFERENCE_CONTENT_MISMATCH
            return rec, None
    return None, REFERENCE_UNRESOLVABLE
