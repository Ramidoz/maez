# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""Candidate Delivery activation — the seam an envelope crosses into cognition.

    Delivery changes WHAT ACCOMPANIES an already-selected candidate,
    never WHICH candidate is selected.

C1 nominates first. This seam takes the identity C1 already returned and
carries that artifact's recorded conditions to the model beside it. It has
no recognizer, no ranking, no scoring and no store: the candidate row is
resolved by exact identity out of the rows the recogniser was itself given,
so nothing is looked up twice and nothing is looked up differently.

WHY AN ENVELOPE AT ALL. A once-grounded formulation became an unsupported
self-authored precedent and later beat the contradicting lived fact
delivered beside it. It was never false. Its REACH was the problem.

    A memory may remain historically true while becoming contextually
    inapplicable.

So the packet states the conditions as RECORDED and refuses to interpret
them. `still_current` is permanently unknown. An unknown provenance or
trust prints the word unknown rather than nothing, because a silent field
reads as "nothing to say" instead of "we do not know".

Activation is a runtime flag, off unless the daemon's environment says
otherwise. Pre-registered across 8c40bb4 / 84e2f62 / f876b00 and the
speaker-segment amendment 0df131d.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from core.cognition.candidate_delivery import (
    DeliveryRefused,
    build_context_envelope,
    build_delivered_candidate,
)

DELIVERY_FLAG = "MAEZ_CANDIDATE_DELIVERY_ENABLED"
_TRUE = ("1", "true", "yes", "on")

_LIVE_SINK = None


def set_live_sink(path=None) -> None:
    """Armed by the daemon at startup. Importing this module grants nothing."""
    global _LIVE_SINK
    _LIVE_SINK = Path(path) if path else None


def live_sink():
    return _LIVE_SINK


def enabled_by_env(env=None) -> bool:
    import os

    source = os.environ if env is None else env
    return str(source.get(DELIVERY_FLAG, "") or "").strip().lower() in _TRUE


def _sha(text: str) -> str:
    return hashlib.sha256(str(text).encode("utf-8")).hexdigest()


def _row_for(candidate_rows, artifact_id: str):
    """Exact identity, out of the rows already in hand. Never a lookup."""
    for row in candidate_rows or ():
        if str(row.get("candidate_id") or "") == artifact_id:
            return row
    return None


def _render(delivered: dict, *, content: str) -> str:
    """The model-visible block. States conditions; explains nothing."""
    env = delivered["original_context_envelope"]
    lines = [
        "[recalled candidate — delivered with the conditions recorded at the time]",
        f"id: {delivered['artifact_id']}",
        f"produced: {env['produced_at']} · producer: {delivered['original_producer']}",
        f"provenance: {delivered['provenance_source']} · "
        f"origin trust: {delivered['trust_tier']}",
        f"authorship: {delivered['authorship']} · "
        f"segment coverage: {delivered['segment_coverage']}",
        f"may be a causal root: {'yes' if delivered['may_be_causal_root'] else 'no'}",
        "independently grounded evidence: "
        f"{'yes' if delivered['is_independently_grounded_evidence'] else 'no'}",
        f"still current: {env['still_current']} · referent: {env['referent']}",
        f"promotion: {delivered['promotion_status']}",
        f"content sha256: {delivered['content_sha256']}",
    ]
    if delivered["revision_envelope"]:
        for rev in delivered["revision_envelope"]:
            lines.append(
                f"revision: {rev.get('relation_to_target', 'unknown')} "
                f"({rev.get('revision_id', 'unknown')})"
            )
    else:
        lines.append("revision ancestry: none recorded")
    lines.append(
        f"content: {content}" if content
        else "content: not recorded in the candidate store"
    )
    return "\n".join(lines)


def _write(receipt: dict, sink_path) -> None:
    target = sink_path if sink_path is not None else _LIVE_SINK
    if target is None:
        return
    try:
        target = Path(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(receipt, ensure_ascii=False, sort_keys=True) + "\n")
    except OSError:
        # Never raise into a turn. An unwritten receipt is a lost witness,
        # not a reason to fail the owner's message.
        pass


def deliver_nominated(*, receipt, candidate_rows, sink_path, revision_lookup=None):
    """Carry the already-nominated candidate's envelope, or carry nothing.

    Returns ``{"packet": str, "receipt": dict}``, or None when C1 nominated
    nothing at all. An empty packet is a real outcome — a refusal is not a
    failure, and the receipt says which refusal it was.
    """
    if not receipt:
        return None
    nominations = list(receipt.get("nominations") or ())
    if not nominations:
        return None
    top = nominations[0]
    artifact_id = str(top.get("artifact_id") or "")

    out = {
        "stage": "pre_planner_delivery",
        "percept_trace_id": receipt.get("percept_trace_id", ""),
        "percept_text_sha256": receipt.get("percept_text_sha256", ""),
        "recognizer": receipt.get("recognizer", ""),
        "nominated_artifact_id": artifact_id,
        "nomination": {"artifact_id": artifact_id,
                       "rank": top.get("rank"),
                       "score": top.get("score")},
        "outcome": "unresolved_candidate",
        "may_be_causal_root": False,
        "is_independently_grounded_evidence": False,
    }

    row = _row_for(candidate_rows, artifact_id)
    if row is None:
        _write(out, sink_path)
        return {"packet": "", "receipt": out}

    inner = dict(row.get("candidate") or {})
    revisions = tuple(revision_lookup(artifact_id)) if (
        revision_lookup is not None and top.get("has_revision_ancestry")) else ()

    try:
        delivered = build_delivered_candidate(
            artifact_id=artifact_id,
            content_sha256=str(inner.get("content_digest") or ""),
            original_producer=str(row.get("nominator_identity") or ""),
            # Absent stays absent. Nothing here invents a provenance from a
            # producer label, a type or a piece of text.
            source_type=str(row.get("source_type") or ""),
            provenance_source=str(row.get("provenance_source") or ""),
            trust_tier=str(row.get("trust_tier") or ""),
            has_revision_ancestry=bool(top.get("has_revision_ancestry")),
            revision_envelope=revisions,
            context_envelope=build_context_envelope(
                produced_at=str(inner.get("derived_at") or row.get("nominated_at") or ""),
                producer=str(row.get("nominator_identity") or ""),
                # A structural edge the store already recorded, never a guess.
                structural_referent_id=str(row.get("source_artifact_id") or ""),
            ),
            delivery_reason=f"{receipt.get('recognizer', '')} rank {top.get('rank')}",
        )
    except DeliveryRefused:
        # R10: a challenged claim may not travel dressed as a pristine one.
        out["outcome"] = "refused_r10"
        _write(out, sink_path)
        return {"packet": "", "receipt": out}

    packet = _render(delivered, content=str(row.get("detail") or ""))
    out.update({
        "outcome": "delivered",
        "authorship": delivered["authorship"],
        "segment_coverage": delivered["segment_coverage"],
        "may_be_causal_root": delivered["may_be_causal_root"],
        "is_independently_grounded_evidence":
            delivered["is_independently_grounded_evidence"],
        "still_current": delivered["original_context_envelope"]["still_current"],
        "provenance_source": delivered["provenance_source"],
        "trust_tier": delivered["trust_tier"],
        "revision_count": len(delivered["revision_envelope"]),
        "packet_sha256": _sha(packet),
        "packet_chars": len(packet),
    })
    _write(out, sink_path)
    return {"packet": packet, "receipt": out}
