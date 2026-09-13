# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""`artifact.bytes@1` — the bytes that were acquired, as identity.

`artifact_id` IS the sha256 of the acquired bytes. Two acquisitions with the
same bytes name the same artifact and keep two acquisition provenances; one
locator yielding different bytes at two times names two artifacts. Retained
bytes are content-addressed under the research root so the same artifact is
stored once and every acquisition record points at it.
"""
from __future__ import annotations

import hashlib
import secrets
from pathlib import Path

from research.browser_body_v0 import isolation as iso

SCHEMA = "artifact.bytes@1"
SOURCE_KINDS = ("local_file", "http_response", "browser_download", "bytes_in_memory")


class RetainedBytesMismatch(RuntimeError):
    pass


def new_acquisition_id() -> str:
    return secrets.token_hex(16)


def retain(data: bytes, *, store) -> dict:
    digest = hashlib.sha256(data).hexdigest()
    path = iso.sink(Path(store) / digest[:2] / f"{digest}.bytes")
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        tmp = path.with_suffix(".tmp." + secrets.token_hex(4))
        tmp.write_bytes(data)
        tmp.replace(path)
    return {"path": str(path), "sha256": digest, "byte_length": len(data),
            "addressing": "content:sha256"}


def bytes_record(*, node, acquisition_id, source_kind, source_locator, acquired_mono,
                 acquired_wall, data, acquisition_status, retained_ref, source_native_identity,
                 consistency, type_claims, production_relation=None) -> dict:
    if source_kind not in SOURCE_KINDS:
        raise ValueError(f"unknown source kind {source_kind!r}")
    digest = hashlib.sha256(data).hexdigest() if data is not None else None
    return {
        "schema_version": SCHEMA,
        "provenance_class": "research",
        "standing": "SENSED",
        "standing_note": "the nerve received exactly these bytes; nothing about their meaning",
        "body_node_id": node["body_node_id"],
        "artifact_id": digest,
        "artifact_id_basis": "sha256 of the bytes acquired; immutable; locator-independent",
        "acquisition_id": acquisition_id,
        "source_kind": source_kind,
        "source_locator": dict(source_locator, role="locator_only"),
        "acquired_mono": dict(acquired_mono),
        "acquired_wall": dict(acquired_wall),
        "byte_length": None if data is None else len(data),
        "sha256": digest,
        "acquisition_status": acquisition_status,
        "retained_ref": retained_ref,
        "source_native_identity": source_native_identity,
        "consistency": consistency,
        "type_claims": type_claims,
        "production_relation": production_relation,
    }


def load_retained(record: dict) -> bytes:
    ref = record.get("retained_ref")
    if not ref:
        raise RetainedBytesMismatch("no retained bytes for this record")
    data = Path(ref["path"]).read_bytes()
    if hashlib.sha256(data).hexdigest() != record["artifact_id"] or len(data) != record["byte_length"]:
        raise RetainedBytesMismatch("retained_sha256_mismatch")
    return data


def verify_retained(record: dict) -> tuple:
    try:
        load_retained(record)
    except RetainedBytesMismatch as exc:
        return False, str(exc)
    except OSError as exc:
        return False, f"retained_unreadable:{type(exc).__name__}"
    return True, None
