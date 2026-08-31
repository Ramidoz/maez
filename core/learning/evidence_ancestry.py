# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Which evidence was actually in front of cognition when an outcome happened.

THE GAP (consolidation census, 2026-08-31)

Maez already computes two things and never joins them:

  * which memories a recall pulled — `trace.memory_ids`,
    `trace.lived_recall_ids`;
  * whether the resulting turn was grounded — `core.routing.recall_outcome`,
    which is content-free by design and carries NO memory identity.

So the substrate can say "this turn was ungrounded" and can say "these
memories were recalled", and can never say the two are about each other.
Every learning experiment downstream of that gap is unfalsifiable: if
behaviour improves, nothing can distinguish a memory that helped from a
model that happened to reason well.

WHAT THIS MODULE DOES, AND DELIBERATELY DOES NOT

It records ancestry: evidence identity + the surface that delivered it +
the outcome that followed. It assigns NO credit. A grounded turn does not
make its evidence good; an ungrounded turn does not make its evidence
bad. Five items exposed before a grounded answer means five items were
exposed before a grounded answer — nothing more is known, and the record
must not imply otherwise.

    An outcome can tell Maez what happened after evidence was present.
    It cannot, by itself, tell Maez what the evidence meant.

SELECTED IS NOT DELIVERED

`memory_manager.format_for_prompt` drops whole raw blocks from the tail
when the recall block exceeds its char budget, so `trace.memory_ids`
(captured before that trim) lists items cognition never saw. Linking
those would fabricate ancestry — the same slice-mistaken-for-world error
this substrate has been repairing all week, committed against its own
causal record.

PRESENTATION MAY ABBREVIATE IDENTITY. CAUSALITY MAY NOT.

The first attempt read delivered identity back out of the rendered
block. That failed live (trace cf46885a3dcda2e1cd9c8f96): the renderer
writes `id="..."` as `str(full_id)[:16]`, a DISPLAY form, so a full
selected id never matched its own rendered name. 179 real memories were
recorded as 336 exposures — each one simultaneously "selected but not
delivered" under its true id and "delivered but never selected" under
its prefix. The record was false in both directions, and the fixtures
that should have caught it used ids short enough to survive truncation.

Delivery is therefore reported by the RENDERER, which knew the full
identity before it shortened it, and never reconstructed from the
presentation. `build_turn_ancestry` takes delivery receipts.

A compatibility path exists for legacy rows where only a display id
survives, and it refuses to guess: a display id that matches exactly one
authoritative selected id resolves; zero matches stays unresolved; more
than one is AMBIGUOUS and is never joined.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

# Evidence surfaces, closed vocabulary. A surface is WHERE an item was
# rendered, not a judgement about it.
SURFACE_CHROMA_RECALL = "chroma_recall"
SURFACE_LIVED_RECALL = "lived_recall"
SURFACE_TEMPORAL_ANCHOR = "temporal_anchor"
SURFACE_UNKNOWN = "unknown_surface"

EVIDENCE_SURFACES = frozenset({
    SURFACE_CHROMA_RECALL,
    SURFACE_LIVED_RECALL,
    SURFACE_TEMPORAL_ANCHOR,
    SURFACE_UNKNOWN,
})

# `<RECALLED tier="core" id="core-6008b0457676" ...>` — the renderer's own
# attribution envelope, which is why it is the trustworthy delivery record.
_ID_ATTR = re.compile(r'\bid="([^"]+)"')


def delivered_ids_from_block(block: str) -> tuple[str, ...]:
    """Identities present in a block that actually reached the prompt.

    Order-preserving, de-duplicated. Parsing the artifact rather than
    trusting the selection list is the whole point: a trimmed entry
    leaves no id behind, so it cannot be linked.
    """
    seen: dict[str, None] = {}
    for match in _ID_ATTR.finditer(block or ""):
        seen.setdefault(match.group(1), None)
    return tuple(seen)


# How this exposure's identity was established.
RESOLUTION_RECEIPT = "renderer_receipt"          # authoritative
RESOLUTION_UNIQUE_PREFIX = "unique_prefix_resolution"   # legacy fallback
RESOLUTION_AMBIGUOUS = "ambiguous_prefix_unjoined"      # refused
RESOLUTION_UNRESOLVED = "unresolved"


@dataclass(frozen=True)
class EvidenceExposure:
    """One item of evidence, and whether cognition actually received it.

    `resolution` records HOW the identity was established, so a reader
    can tell an authoritative receipt link from a legacy prefix
    resolution from a refusal to guess.
    """

    evidence_id: str
    surface: str
    delivered: bool
    resolution: str = RESOLUTION_RECEIPT

    def __post_init__(self) -> None:
        if self.surface not in EVIDENCE_SURFACES:
            object.__setattr__(self, "surface", SURFACE_UNKNOWN)


def resolve_display_id(display_id: str, selected: list[str]) -> tuple[str, str]:
    """Legacy fallback only. Never used when a receipt is present.

    Returns (resolved_id, resolution). More than one candidate is
    refused rather than picked — an ancestry record that guesses is
    worse than one that admits it cannot tell.
    """
    display_id = str(display_id or "")
    matches = [s for s in selected if str(s).startswith(display_id)]
    if len(matches) == 1:
        return matches[0], RESOLUTION_UNIQUE_PREFIX
    if len(matches) > 1:
        return display_id, RESOLUTION_AMBIGUOUS
    return display_id, RESOLUTION_UNRESOLVED


@dataclass(frozen=True)
class TurnAncestry:
    """Evidence exposure joined to the outcome that followed it.

    Carries no credit field, by construction. `outcome_class` describes
    the TURN. It is never attributed to any item in `exposures`.
    """

    schema_version: str = "evidence_ancestry.v1"
    trace_id: str = ""
    surface: str = ""
    outcome_class: str = ""
    reply_path: str = ""
    citation_coverage: float | None = None
    reply_grounding: float | None = None
    exposures: tuple[EvidenceExposure, ...] = field(default_factory=tuple)

    @property
    def delivered_ids(self) -> tuple[str, ...]:
        return tuple(e.evidence_id for e in self.exposures if e.delivered)

    @property
    def selected_not_delivered_ids(self) -> tuple[str, ...]:
        return tuple(e.evidence_id for e in self.exposures if not e.delivered)

    def to_rows(self) -> list[dict]:
        """One row per exposure, each carrying the turn's outcome as
        CONTEXT — never as a verdict about the item."""
        return [
            {
                "schema_version": self.schema_version,
                "trace_id": self.trace_id,
                "surface_turn": self.surface,
                "evidence_id": e.evidence_id,
                "evidence_surface": e.surface,
                "delivered": e.delivered,
                "resolution": e.resolution,
                "turn_outcome_class": self.outcome_class,
                "turn_reply_path": self.reply_path,
                "turn_citation_coverage": self.citation_coverage,
                "turn_reply_grounding": self.reply_grounding,
            }
            for e in self.exposures
        ]

    def to_dict(self) -> dict:
        return asdict(self)


def build_turn_ancestry(
    *,
    trace_id: str,
    surface: str,
    selected: dict[str, list[str]] | None,
    receipts: dict[str, dict] | None = None,
    outcome_class: str = "",
    reply_path: str = "",
    citation_coverage: float | None = None,
    reply_grounding: float | None = None,
) -> TurnAncestry:
    """Join what was selected, what the renderer says it delivered, and
    what followed.

    `selected` maps evidence surface -> ids retrieval produced.
    `receipts` maps the same surfaces -> the renderer's delivery receipt
    (`delivered_ids` / `trimmed_ids`, both FULL identities).

    Identity comes from the receipt, never from the delivered prose. A
    surface with no receipt contributes its selected ids as
    `delivered=False, resolution=unresolved` — unknown delivery is
    recorded as unknown, never assumed either way.
    """
    selected = selected or {}
    receipts = receipts or {}
    exposures: list[EvidenceExposure] = []
    seen: set[tuple[str, str]] = set()

    def _add(surface_name: str, evidence_id: str, delivered: bool,
             resolution: str) -> None:
        evidence_id = str(evidence_id or "")
        key = (surface_name, evidence_id)
        if not evidence_id or key in seen:
            return
        seen.add(key)
        exposures.append(EvidenceExposure(
            evidence_id=evidence_id, surface=surface_name,
            delivered=delivered, resolution=resolution,
        ))

    for surface_name in {*selected, *receipts}:
        receipt = receipts.get(surface_name) or {}
        sel = [str(x) for x in (selected.get(surface_name) or [])]
        if receipt:
            delivered = [str(x) for x in (receipt.get("delivered_ids") or [])]
            trimmed = [str(x) for x in (receipt.get("trimmed_ids") or [])]
            for evidence_id in delivered:
                _add(surface_name, evidence_id, True, RESOLUTION_RECEIPT)
            for evidence_id in trimmed:
                _add(surface_name, evidence_id, False, RESOLUTION_RECEIPT)
            # Selected but named by neither list: the renderer did not
            # account for it, so its delivery is genuinely unknown.
            for evidence_id in sel:
                _add(surface_name, evidence_id, False, RESOLUTION_UNRESOLVED)
        else:
            for evidence_id in sel:
                _add(surface_name, evidence_id, False, RESOLUTION_UNRESOLVED)

    return TurnAncestry(
        trace_id=str(trace_id or ""),
        surface=str(surface or ""),
        outcome_class=str(outcome_class or ""),
        reply_path=str(reply_path or ""),
        citation_coverage=citation_coverage,
        reply_grounding=reply_grounding,
        exposures=tuple(exposures),
    )
