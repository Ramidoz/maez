# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""`target_ref (browser_body.v0)` — a proposal bound to an observed generation.

A locator recipe re-resolves; a target reference does not. Immediately before
execution the harness re-observes and every check below must hold, or the
answer is STALE_OBSERVATION naming the first failed check, and nothing is
performed. A recipe that still matches something is not enough: it must match
exactly one node whose subtree bytes and browser-native identity are the ones
the proposal was made from.
"""
from __future__ import annotations

import hashlib
import json

SCHEMA = "browser_body.target_ref@0"
STALE_OBSERVATION = "STALE_OBSERVATION"


def make_target_ref(*, observation, descriptor, target_subtree_sha256, source_node_identity,
                    proposed_action) -> dict:
    ref = {
        "schema_version": SCHEMA,
        "observation_id": observation["observation_id"],
        "body_node_id": observation["body_node_id"],
        "context_id": observation["context_id"],
        "page_id": observation["page_id"],
        "frame_id": observation["frame_id"],
        "navigation_epoch": observation["navigation_epoch"],
        "native_document_identity": observation.get("native_document_identity"),
        "descriptor": dict(descriptor),
        "target_subtree_sha256": target_subtree_sha256,
        "source_node_identity": (dict(source_node_identity)
                                 if source_node_identity is not None else None),
        "proposed_action": dict(proposed_action),
    }
    ref["target_ref_id"] = hashlib.sha256(
        json.dumps(ref, sort_keys=True).encode("utf-8")).hexdigest()
    return ref


def verify_binding(ref, *, observation, match_count, target_subtree_sha256,
                   source_node_identity) -> tuple:
    """(True, None) or (False, "STALE_OBSERVATION:<check>")."""
    def stale(check):
        return False, f"{STALE_OBSERVATION}:{check}"

    for field in ("page_id", "frame_id", "navigation_epoch"):
        if observation.get(field) != ref.get(field):
            return stale(field)
    if observation.get("native_document_identity") != ref.get("native_document_identity"):
        return stale("native_document_identity")
    if int(match_count) == 0:
        return stale("descriptor_unmatched")
    if int(match_count) != 1:
        return stale("descriptor_ambiguous")
    if target_subtree_sha256 != ref.get("target_subtree_sha256"):
        return stale("target_subtree_sha256")
    if ref.get("source_node_identity") is None or source_node_identity is None:
        return stale("source_node_identity_unknown")
    if dict(source_node_identity) != dict(ref["source_node_identity"]):
        return stale("source_node_identity")
    return True, None
