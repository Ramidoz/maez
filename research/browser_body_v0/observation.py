# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""`browser.observation@1` — what the browser reported, as identity.

The observation id hashes identity fields only: which page and frame, which
document generation, which URL, which retained bytes, which ARIA snapshot.
Network evidence travels with the record as evidence and is not identity.
"""
from __future__ import annotations

import hashlib
import json

SCHEMA = "browser.observation@1"
ARIA_STANDING = ("source-provided human interface ontology, SENSED as browser accessibility "
                 "state; not a Maez-acquired concept and not visual ground truth")
IDENTITY_FIELDS = ("body_node_id", "context_id", "page_id", "frame_id", "navigation_epoch",
                   "url", "native_document_identity", "document_sha256", "aria_sha256")


def observation_id(fields: dict) -> str:
    canonical = json.dumps({k: fields.get(k) for k in IDENTITY_FIELDS}, sort_keys=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def browser_observation(*, body_node_id, context_id, page_id, frame_id, navigation_epoch,
                        url, native_document_identity, document_sha256, aria_sha256,
                        network_evidence, observed_mono, observed_wall, title=None,
                        document_size=None) -> dict:
    rec = {
        "schema_version": SCHEMA,
        "provenance_class": "research",
        "standing": "SENSED",
        "body_node_id": body_node_id,
        "context_id": context_id,
        "page_id": page_id,
        "frame_id": frame_id,
        "navigation_epoch": int(navigation_epoch),
        "url": url,
        "title": title,
        "native_document_identity": native_document_identity,
        "document_sha256": document_sha256,
        "document_size": document_size,
        "aria_sha256": aria_sha256,
        "aria_standing": ARIA_STANDING,
        "network_evidence": list(network_evidence or []),
        "observed_mono": dict(observed_mono),
        "observed_wall": dict(observed_wall),
    }
    rec["observation_id"] = observation_id(rec)
    return rec
