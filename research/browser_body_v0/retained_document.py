# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""A4 — a retained document is a byte identity; a URL is a locator.

`retain` stores the exact bytes once and records their sha256. `read_chunk`
serves successive apertures from the retained bytes, re-verifying the hash on
every read and performing no fetch. Two different answers are kept apart:
`end_of_document` (the aperture reached the last byte) and
`partial:limit_reached` (the reader returned only part of the document).
"""
from __future__ import annotations

import hashlib
from pathlib import Path

from research.browser_body_v0 import isolation as iso

SCHEMA = "artifact.bytes@1"


class RetainedBytesMismatch(RuntimeError):
    pass


def _kind(locator: str) -> str:
    if locator.startswith(("http://", "https://")):
        return "url"
    if locator.startswith("file:") or locator.startswith("/"):
        return "path"
    return "opaque"


def retain(data: bytes, *, locator: str, response_evidence, root) -> dict:
    digest = hashlib.sha256(data).hexdigest()
    path = iso.sink(Path(root) / f"{digest}.bytes")
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_bytes(data)
    return {
        "schema_version": SCHEMA,
        "provenance_class": "research",
        "standing": "SENSED",
        "artifact_sha256": digest,
        "size": len(data),
        "locator": locator,
        "locator_kind": _kind(locator),
        "locator_note": "a locator, not an identity; it may later resolve to different bytes",
        "response_evidence": dict(response_evidence or {}),
        "retained_path": str(path),
    }


def read_chunk(artifact: dict, *, offset: int, limit: int) -> dict:
    data = Path(artifact["retained_path"]).read_bytes()
    got = hashlib.sha256(data).hexdigest()
    if got != artifact["artifact_sha256"] or len(data) != artifact["size"]:
        raise RetainedBytesMismatch(
            f"retained bytes no longer match {artifact['artifact_sha256'][:12]}…")
    offset, limit = max(0, int(offset)), max(0, int(limit))
    chunk = data[offset:offset + limit]
    next_offset = offset + len(chunk)
    end = next_offset >= len(data)
    return {
        "artifact_sha256": artifact["artifact_sha256"],
        "offset": offset,
        "limit": limit,
        "returned": len(chunk),
        "next_offset": next_offset,
        "remaining": len(data) - next_offset,
        "end_of_document": end,
        "aperture": "end_of_document" if end else "partial:limit_reached",
        "fetches_performed": 0,
        "bytes": chunk,
    }
