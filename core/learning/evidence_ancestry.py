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

Delivered identity is therefore read back out of the delivered artifact:
every surviving entry carries its own `id="..."` in the rendered block.
What is in the text is what was in front of cognition.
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


@dataclass(frozen=True)
class EvidenceExposure:
    """One item of evidence, and whether cognition actually received it."""

    evidence_id: str
    surface: str
    delivered: bool

    def __post_init__(self) -> None:
        if self.surface not in EVIDENCE_SURFACES:
            object.__setattr__(self, "surface", SURFACE_UNKNOWN)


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
    delivered_blocks: dict[str, str] | None,
    outcome_class: str = "",
    reply_path: str = "",
    citation_coverage: float | None = None,
    reply_grounding: float | None = None,
) -> TurnAncestry:
    """Join what was selected, what was delivered, and what followed.

    `selected` maps evidence surface -> ids the retrieval produced.
    `delivered_blocks` maps the same surfaces -> the text that actually
    reached the prompt. An id is `delivered` only when it appears in its
    own surface's delivered text; anything else is recorded as selected
    and NOT delivered, so a later reader can see the difference rather
    than inherit a false link.
    """
    selected = selected or {}
    delivered_blocks = delivered_blocks or {}
    exposures: list[EvidenceExposure] = []
    seen: set[tuple[str, str]] = set()

    for surface_name, ids in selected.items():
        delivered_here = set(
            delivered_ids_from_block(delivered_blocks.get(surface_name, ""))
        )
        for raw_id in ids or []:
            evidence_id = str(raw_id)
            key = (surface_name, evidence_id)
            if not evidence_id or key in seen:
                continue
            seen.add(key)
            exposures.append(EvidenceExposure(
                evidence_id=evidence_id,
                surface=surface_name,
                delivered=evidence_id in delivered_here,
            ))

    # Delivered-but-unselected: the renderer showed something the
    # selection list did not name. Recording it keeps the account honest
    # in the direction that would otherwise hide evidence.
    for surface_name, block in delivered_blocks.items():
        for evidence_id in delivered_ids_from_block(block):
            key = (surface_name, evidence_id)
            if key in seen:
                continue
            seen.add(key)
            exposures.append(EvidenceExposure(
                evidence_id=evidence_id,
                surface=surface_name,
                delivered=True,
            ))

    return TurnAncestry(
        trace_id=str(trace_id or ""),
        surface=str(surface or ""),
        outcome_class=str(outcome_class or ""),
        reply_path=str(reply_path or ""),
        citation_coverage=citation_coverage,
        reply_grounding=reply_grounding,
        exposures=tuple(exposures),
    )
