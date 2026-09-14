# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Cross-organ episodes: the Browser Body episode mechanism, with membership
only through an explicit mechanical linkage."""
from __future__ import annotations

import time

from research.browser_body_v0 import episode as bep
from research.browser_body_v0 import isolation as iso

LINKAGE_KINDS = ("execution_root", "operation_id", "browser_context", "production_relation", "carried_episode_id")


class NoMechanicalLinkage(ValueError):
    pass


def _stamps(node):
    return ({"mono_ns": time.monotonic_ns(), "clock_domain": node["clock_domains"]["mono"]},
            {"wall_utc": "n/a", "clock_domain": "wall:utc"})


def open_episode(*, episode_id, operation_id, node, log) -> dict:
    mono, wall = _stamps(node)
    return bep.append(bep.episode_event(episode_id=episode_id, kind="open", sequence=0,
                                        evidence={"operation_id": operation_id},
                                        writer={"pid": 0, "boot_id": node["boot_id"], "body_node_id": node["body_node_id"]},
                                        observed_mono=mono, observed_wall=wall), log)


def link(*, episode_id, record, linkage, node, log, bound_contexts=(), linked_evidence=(), roots=()) -> dict:
    kind = linkage.get("kind")
    if kind not in LINKAGE_KINDS:
        raise NoMechanicalLinkage(f"{kind!r} is not a mechanical linkage")
    ok = False
    if kind == "browser_context":
        ok = record.get("context_id") == linkage.get("context_id") and linkage.get("context_id") in set(bound_contexts)
    elif kind == "production_relation":
        pr = record.get("production_relation") or {}
        ok = pr.get("observation_id") == linkage.get("observation_id") and pr.get("observation_id") in set(linked_evidence)
    elif kind == "execution_root":
        ok = record.get("execution_root_id") == linkage.get("execution_root_id") and linkage.get("execution_root_id") in set(roots)
    elif kind == "operation_id":
        ok = record.get("operation_id") == linkage.get("operation_id")
    elif kind == "carried_episode_id":
        ok = record.get("episode_id") == episode_id
    if not ok:
        raise NoMechanicalLinkage(f"record does not carry the claimed {kind} linkage")
    eid = record.get("observation_id") or record.get("acquisition_id") or record.get("event_id") or record.get("execution_root_id")
    rec = {"kind": "linked", "episode_id": episode_id, "evidence_id": eid, "linkage": dict(linkage),
           "provenance_class": "research", "standing": "MECHANICAL"}
    iso.write_jsonl(rec, log.with_name(log.stem + ".links.jsonl"))
    return rec
