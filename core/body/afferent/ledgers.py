# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
# PROMOTED 2026-09-13 from research/afferent_bus_v0/ledgers.py (research-qualified donor; contracts preserved).
# The research module remains the reference fixture; this copy is the canonical runtime.
"""Opportunity, output, use — three ledgers, nothing inferred across them."""
from __future__ import annotations

import secrets

POSTURES = ("idle_no_opportunity", "receiving_not_producing", "producing_unused", "producing_used",
            "producing_without_witnessed_opportunity")


def _stamp(node, at_mono):
    return {"mono_ns": int(at_mono), "clock_domain": node["clock_domains"]["mono"]}


def opportunity(*, organ_id, kind, basis, node, at_mono) -> dict:
    return {"kind_record": "organ.opportunity@1", "opportunity_id": secrets.token_hex(8), "organ_id": organ_id,
            "kind": kind, "basis": basis, "body_node_id": node["body_node_id"], "at": _stamp(node, at_mono),
            "provenance_class": "research", "standing": "MECHANICAL"}


def output_link(*, organ_id, evidence_id, opportunity_id, node, at_mono) -> dict:
    return {"kind_record": "organ.output@1", "organ_id": organ_id, "evidence_id": evidence_id,
            "opportunity_id": opportunity_id, "body_node_id": node["body_node_id"], "at": _stamp(node, at_mono),
            "provenance_class": "research", "standing": "MECHANICAL"}


def consumer_use(*, consumer_id, evidence_ids, node, at_mono) -> dict:
    return {"kind_record": "consumer.use@1", "consumer_id": consumer_id, "evidence_ids": list(evidence_ids),
            "body_node_id": node["body_node_id"], "at": _stamp(node, at_mono),
            "provenance_class": "research", "standing": "MECHANICAL",
            "note": "a use records that a consumer read evidence; it creates no output and no opportunity"}


def fold(opportunities, outputs, uses) -> dict:
    organs = {}
    for o in opportunities:
        organs.setdefault(o["organ_id"], {"opportunities": 0, "outputs": 0, "outputs_used": 0, "outputs_without_opportunity": 0})
        organs[o["organ_id"]]["opportunities"] += 1
    used = {e for u in uses for e in u["evidence_ids"]}
    for o in outputs:
        row = organs.setdefault(o["organ_id"], {"opportunities": 0, "outputs": 0, "outputs_used": 0, "outputs_without_opportunity": 0})
        row["outputs"] += 1
        if o["evidence_id"] in used:
            row["outputs_used"] += 1
        if not o.get("opportunity_id"):
            row["outputs_without_opportunity"] += 1
    for row in organs.values():
        if row["outputs"] == 0:
            row["posture"] = "receiving_not_producing" if row["opportunities"] else "idle_no_opportunity"
        elif row["outputs_without_opportunity"] and row["opportunities"] == 0:
            row["posture"] = "producing_without_witnessed_opportunity"
        else:
            row["posture"] = "producing_used" if row["outputs_used"] else "producing_unused"
    return organs
