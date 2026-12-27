"""Focused evidence packet for daemon cognition cycles.

This module selects sourced evidence for reflection. It does not summarize or
conclude; the daemon brain produces any reflection from the rendered items.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import hashlib
import re
from typing import Iterable

from core.routing.focused_cognition import (
    EvidenceItem,
    WorkingSet,
    _render_evidence_lines,
)


CYCLE_REFLECTION_INSTRUCTION = (
    "Reflect over the evidence below. Notice what matters, connect, wonder. "
    "Ground what you say in the [E#] items and their authority labels; treat a "
    "signal_absence item as absent, never inferred present. If nothing here is "
    "worth a thought, say so plainly."
)

_CRITICAL_SOURCE_TYPES = ("signal_absence", "action_outcome", "open_loop")
_SOURCE_PRIORITY = {
    "signal_absence": 0,
    "action_outcome": 1,
    "open_loop": 2,
    "builder_event": 3,
    "quality_signal": 4,
    "fresh_evidence": 5,
    "memory_evidence": 6,
    "memory_context": 7,
    "web_context": 8,
}
_RECALLED_BLOCK_RE = re.compile(r"<RECALLED\b[^>]*>.*?</RECALLED>", re.DOTALL)
_MAX_CANDIDATE_CHARS = 1200


class ProvenanceRefused(ValueError):
    """External material tried to enter cognition without declaring its origin.

    2026-09-04: a snippet fetched by the proactive-search reflex reached the
    model and became a durable row of type=reasoning with no trust tier and
    no provenance source — indistinguishable from Maez's own thought. The
    refusal is the class-level fix: web material cannot be CONSTRUCTED
    without saying where it came from, so a future call site cannot
    reintroduce the defect by omission.
    """


# Source types whose material is external to Maez and to the owner, and
# which therefore may never enter without an explicit untrusted origin.
_EXTERNAL_SOURCE_TYPES = frozenset({"web_context"})
_EXTERNAL_TRUST = frozenset({"untrusted"})


@dataclass(frozen=True)
class CycleEvidenceCandidate:
    source_type: str
    text: str
    durable_id: str = ""
    temporal_provenance: dict | None = None
    # WHERE this came from and how far it may be trusted. Empty for ordinary
    # internal candidates; mandatory for external ones.
    provenance_source: str = ""
    trust_tier: str = ""
    salience: int = 0


def _content_hash(text: str) -> str:
    return "ch_" + hashlib.sha256(text.encode("utf-8", errors="ignore")).hexdigest()[:16]


def _token_est(text: str) -> int:
    return max(1, len(text or "") // 4)


def _item_token_est(item: EvidenceItem) -> int:
    return _token_est(item.text)


def _candidate_sort_key(candidate: CycleEvidenceCandidate) -> tuple[int, int, str]:
    return (
        _SOURCE_PRIORITY.get(candidate.source_type, 99),
        -int(candidate.salience or 0),
        candidate.durable_id or candidate.text,
    )


def _to_item(candidate: CycleEvidenceCandidate, index: int) -> EvidenceItem:
    text = str(candidate.text or "").strip()
    return EvidenceItem(
        local_label=f"E{index}",
        source_type=str(candidate.source_type or "memory_context"),
        text=text,
        durable_id=candidate.durable_id or _content_hash(text),
        temporal_provenance=candidate.temporal_provenance,
        # The seam where provenance was previously dropped. EvidenceItem and
        # the renderer already understood origin_trust/origin_provenance;
        # nothing populated them, so external material rendered bare.
        origin_provenance=(candidate.provenance_source or None),
        origin_trust=(candidate.trust_tier or None),
    )


def _chunk_text(text: str, *, max_chars: int = _MAX_CANDIDATE_CHARS) -> list[str]:
    clean = str(text or "").strip()
    if not clean:
        return []
    recalled = [match.group(0).strip() for match in _RECALLED_BLOCK_RE.finditer(clean)]
    units = recalled or [part.strip() for part in clean.splitlines() if part.strip()]
    chunks: list[str] = []
    current = ""
    for unit in units:
        if len(unit) > max_chars:
            if current:
                chunks.append(current)
                current = ""
            for start in range(0, len(unit), max_chars):
                chunks.append(unit[start : start + max_chars].strip())
            continue
        if not current:
            current = unit
        elif len(current) + 1 + len(unit) <= max_chars:
            current += "\n" + unit
        else:
            chunks.append(current)
            current = unit
    if current:
        chunks.append(current)
    return chunks


def candidates_from_text(
    source_type: str,
    text: str,
    *,
    durable_prefix: str,
    salience: int,
    temporal_provenance: dict | None = None,
    max_chars: int = _MAX_CANDIDATE_CHARS,
    provenance_source: str = "",
    trust_tier: str = "",
) -> list[CycleEvidenceCandidate]:
    if source_type in _EXTERNAL_SOURCE_TYPES:
        if not provenance_source:
            raise ProvenanceRefused(
                f"{source_type!r} material must declare provenance_source; "
                "external evidence may not enter cognition bare"
            )
        if trust_tier not in _EXTERNAL_TRUST:
            raise ProvenanceRefused(
                f"{source_type!r} material may not claim trust_tier {trust_tier!r}; "
                f"expected one of {sorted(_EXTERNAL_TRUST)}"
            )
    # A replay is already framed as one untrusted observation. Splitting
    # by line would let the selector drop its provenance or closing marker.
    chunks = ([text] if source_type == "web_context" and durable_prefix == "cycle_capability_result"
              else _chunk_text(text, max_chars=max_chars))
    return [
        CycleEvidenceCandidate(
            source_type=source_type,
            text=chunk,
            durable_id=f"{durable_prefix}:{index}:{_content_hash(chunk)}",
            temporal_provenance=temporal_provenance,
            salience=salience,
            provenance_source=provenance_source,
            trust_tier=trust_tier,
        )
        for index, chunk in enumerate(chunks)
    ]


def select_cycle_evidence(
    candidates: Iterable[CycleEvidenceCandidate],
    *,
    budget_tokens: int,
) -> list[EvidenceItem]:
    """Select a bounded, provenance-preserving cycle evidence set.

    The selector reserves room for anti-fabrication rails and recent failures,
    then fills the remaining budget with a balanced pass over source types so a
    memory dump cannot crowd out other evidence classes.
    """

    clean_candidates = [
        candidate
        for candidate in candidates
        if str(getattr(candidate, "text", "") or "").strip()
    ]
    if not clean_candidates:
        return []

    budget = max(int(budget_tokens or 0), 1)
    selected: list[CycleEvidenceCandidate] = []
    selected_ids: set[str] = set()
    used_tokens = 0

    def maybe_add(candidate: CycleEvidenceCandidate) -> bool:
        nonlocal used_tokens
        identity = candidate.durable_id or candidate.text
        if identity in selected_ids:
            return False
        cost = _token_est(candidate.text)
        if used_tokens + cost > budget and selected:
            return False
        selected.append(candidate)
        selected_ids.add(identity)
        used_tokens += cost
        return True

    grouped: dict[str, list[CycleEvidenceCandidate]] = defaultdict(list)
    for candidate in clean_candidates:
        grouped[candidate.source_type].append(candidate)
    for group in grouped.values():
        group.sort(key=_candidate_sort_key)

    for source_type in _CRITICAL_SOURCE_TYPES:
        if grouped.get(source_type):
            maybe_add(grouped[source_type][0])

    per_source_soft_cap = max(budget // max(len(grouped), 1), 1)
    source_used: dict[str, int] = defaultdict(int)
    for candidate in selected:
        source_used[candidate.source_type] += _token_est(candidate.text)

    remaining = [
        candidate
        for candidate in sorted(clean_candidates, key=_candidate_sort_key)
        if (candidate.durable_id or candidate.text) not in selected_ids
    ]
    for candidate in remaining:
        cost = _token_est(candidate.text)
        if source_used[candidate.source_type] + cost > per_source_soft_cap:
            other_sources_available = any(
                (
                    other.source_type != candidate.source_type
                    and (other.durable_id or other.text) not in selected_ids
                    and used_tokens + _token_est(other.text) <= budget
                )
                for other in remaining
            )
            if other_sources_available:
                continue
        if maybe_add(candidate):
            source_used[candidate.source_type] += cost

    items = [_to_item(candidate, index + 1) for index, candidate in enumerate(selected)]
    return items


def build_cycle_packet(items: Iterable[EvidenceItem]) -> WorkingSet:
    """Render cycle evidence into the shared focused-cognition WorkingSet type."""

    item_list = list(items)
    render_version = "v2"
    ordered = "\n".join(_render_evidence_lines(item_list, render_version=render_version))
    total_chars = len(ordered) + len(CYCLE_REFLECTION_INSTRUCTION)
    return WorkingSet(
        items=item_list,
        ordered_evidence_text=ordered,
        owner_question=CYCLE_REFLECTION_INSTRUCTION,
        working_set_chars=total_chars,
        working_set_tokens_est=total_chars // 4,
        citation_render_version=render_version,
    )


def append_permissioned_history(ordinary_packet, result, budget_tokens=3000):
    """Complete optional second pass. Never enters ordinary grouped selection."""
    from core.cognition import permissioned_history as history
    try:
        if not isinstance(result,history.Result):return None
        history._valid(result.grant)
        items=list(ordinary_packet.items)
        item=EvidenceItem(local_label=f'E{len(items)+1}',source_type='technical_history_recorded',
            text=result.text,durable_id='history:'+result.projection_sha256,
            origin_trust='unknown',origin_provenance='recorded_technical_snapshot',
            authorship='unknown',ancestry_resolution='exposure_unknown')
        if item.durable_id in {i.durable_id for i in items}:return None
        optional=build_cycle_packet([item])
        if len(optional.ordered_evidence_text.encode())>4096:return None
        if sum(_item_token_est(i) for i in items+[item])>budget_tokens:return None
        joined=build_cycle_packet(items+[item])
        if joined.working_set_tokens_est>budget_tokens or len(joined.ordered_evidence_text.encode())>16384:return None
        if joined.items[:len(items)]!=items:return None
        return joined
    except Exception:return None
