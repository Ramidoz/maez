"""Normalize factual external lineage for recall without scoring authors.

Rows predating 5x.A sometimes have only a transport name. These aliases are
compatibility labels for prompt isolation, never credibility estimates.
"""

from __future__ import annotations

from collections.abc import Callable
from contextvars import ContextVar

from core.egress.gate import UNTRUSTED_EXTERNAL_OUTPUT


_cycle_batch: ContextVar[list[dict] | None] = ContextVar("cycle_batch", default=None)


def capture_ranked_batch(rows: list[dict]) -> None:
    """Only during cycle recall, retain the last ranking until selection returns."""
    batch = _cycle_batch.get()
    if batch is not None:
        batch[:] = rows


def recall_cycle_for_delivery(fetch: Callable[[], dict]) -> dict:
    """Preserve internal slots across the legacy raw diversity pass.

    The selector returns the original row objects. Match by object identity,
    never by a reused memory ID, and never increase the selected count.
    """
    ranked = []
    token = _cycle_batch.set(ranked)
    try:
        recalled = fetch()
    finally:
        _cycle_batch.reset(token)
    raw = recalled.get("raw") or ()
    if len(raw) > 1 and ranked:
        selected = {id(row) for row in raw}
        if selected.issubset(map(id, ranked)):
            external = {
                id(row)
                for row in ranked
                if (row.get("metadata") or {}).get("trust_tier") == "untrusted"
            }
            if external & selected:
                # Keep MMR's order within each partition and refill displaced
                # internal slots from this exact batch in learned rank order.
                inside = [row for row in raw if id(row) not in external]
                excluded = selected | external
                inside.extend(row for row in ranked if id(row) not in excluded)
                outside = [row for row in raw if id(row) in external]
                recalled = {**recalled, "raw": (inside + outside)[: len(raw)]}
    return label_external_recall(recalled)


def external_untrusted(meta: dict | None, *, source_kind: str | None = None) -> bool:
    """Any external marker wins, even on a row claiming to be an anchor."""
    if source_kind in ("external_web", "frontier_consult"):
        return True
    if not meta:
        return False
    origin = str(meta.get("egress_origin_class") or "").strip().lower()
    if (
        meta.get("external_untrusted")
        or meta.get("web_tainted")
        or meta.get("source_kind") in ("external_web", "frontier_consult")
        or str(meta.get("trust_tier") or "").strip().lower() == "untrusted"
        or origin == "untrusted_external_output"
        or origin in UNTRUSTED_EXTERNAL_OUTPUT
    ):
        return True

    lineage = str(meta.get("provenance_source") or "").strip().lower()
    if lineage == "frontier_consult":
        return True
    if lineage:
        from memory.memory_manager import TrustTier, default_tier_for

        try:
            if default_tier_for(lineage) == TrustTier.UNTRUSTED:
                return True
        except ValueError:
            pass  # A new source does not by itself imply external ingress.

    # Retain isolation for old ingests with no explicit tier.
    source = str(meta.get("source") or "").strip().lower()
    return (
        source.startswith("reddit/r/")
        or str(meta.get("type") or "").strip().lower() == "reddit_post"
        or source
        in {"external_web", "web_fetch", "web_search", "fetch_url", "frontier_investigate",
            "consult_frontier", "frontier_consult"}
    )


def label_external_recall(recalled: dict) -> dict:
    """Label the delivery set even when singleton/anchor rows bypass ranking.

    Preserve absent tiers, auxiliary receipts and original stored rows. Duplicate
    IDs across tiers carry the strictest available external lineage.
    """
    tiers = ("core", "daily", "raw")
    outside = [
        row
        for tier in tiers
        for row in recalled.get(tier) or ()
        if external_untrusted(row) or external_untrusted(row.get("metadata"))
    ]
    if not outside:
        return recalled
    ids = {str(r["id"]) for r in outside if r.get("id")}
    marked = {id(r) for r in outside}
    result = dict(recalled)
    for tier in tiers:
        if recalled.get(tier):
            result[tier] = [
                {**row, "metadata": {**(row.get("metadata") or {}), "trust_tier": "untrusted"}}
                if id(row) in marked or str(row.get("id") or "") in ids
                else row
                for row in recalled[tier]
            ]
    return result
