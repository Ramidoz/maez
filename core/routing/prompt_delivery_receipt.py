# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Which selected evidence actually crossed the seam into the model's context.

THE DEFECT (proven live, 2026-08-31, trace 20905560f23397c6740fe455)

    owner said "I meant the lunch you helped me cook"
    -> focused assembly selected 13 items (3 dialogue anchors + 10 memory)
    -> the lean renderer has two anchor slots and no memory slot at all
    -> 2 items reached the model; 11 selected items disappeared
    -> the dropped anchor was the one proving the meal was already eaten
    -> no receipt named a single omission

Nothing malfunctioned by its own lights. The lean path was introduced as
a prompt-RENDERING change, and it rendered. But a renderer that keeps
only the item classes it happens to have slots for is not rendering —
it is a second, hidden selector running after selection is finished.

THE INVARIANT

    Selection is a promise to cognition. A renderer may change
    representation; it may not silently change the evidence set.

Corollary, learned the same day: an optimization that changes the
organism's evidence is a cognition policy, not an optimization. Lean may
make representation cheaper. It may not quietly make Maez know less.

WHAT THIS MODULE DOES AND DOES NOT DO

    does       — record, per selected item, whether the renderer emitted
                 it, and if not, the mechanical reason
    does       — hash the final prompt and its components so model-visible
                 coverage is reconstructable without dumping prompts
    does NOT   — rank, select, reorder, or drop anything

`selected` is always True here: everything this receipt describes came
out of the working set. The question the receipt answers is the second
one — `delivered`.

This is the prompt-level form of what Phase 2A earned for recall:
ASSEMBLED IS NOT DELIVERED.
"""
from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass, asdict

logger = logging.getLogger(__name__)

RENDERER_LEAN = "lean"
RENDERER_FOCUSED = "focused"

# What became of an attempted rendering. A turn may legitimately carry two
# receipts: a lean attempt that declined, then the focused fallback that
# was used.
DISPOSITION_USED = "used"
DISPOSITION_DECLINED = "declined_incomplete_delivery"

# Mechanical reasons an item was not delivered. Each names a property of
# the RENDERER, never a judgement about the item's usefulness — the
# renderer is not entitled to an opinion about evidence value.
UNDELIVERED_NO_SLOT = "renderer_has_no_slot_for_source_type"
UNDELIVERED_ANCHOR_CAP = "beyond_renderer_anchor_slot_count"
UNDELIVERED_EMPTY = "empty_representation"
# R2 (2026-09-10): a recalled row that IS an anchored exchange. The anchor
# carries the speech with its authorship framing; the recall copy is not
# rendered, and this row says so. Non-blocking: nothing was lost.
UNDELIVERED_DUPLICATE_ANCHOR = "duplicate_of_dialogue_anchor"

# Reasons that do not break the delivery promise. An item with no text
# has no model-visible bytes to lose, so its absence withholds nothing.
NON_BLOCKING_REASONS = frozenset({UNDELIVERED_EMPTY, UNDELIVERED_DUPLICATE_ANCHOR})


def sha256_hex(text: str | None) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def item_identity(item) -> tuple[str, str]:
    """Stable identity for a working-set item, with its basis declared.

    `durable_id` when the producer supplied one; otherwise a content
    hash, marked as such. The basis travels with the id so a reader is
    never left guessing whether identity was given or derived.
    """
    durable = (getattr(item, "durable_id", None) or "").strip()
    if durable:
        return durable, "durable_id"
    return "ch_" + sha256_hex((getattr(item, "text", "") or "").strip())[:16], "content_hash"


@dataclass(frozen=True)
class ItemDelivery:
    item_id: str
    id_basis: str
    local_label: str | None
    source_type: str
    selected: bool
    delivered: bool
    # sha256 of the item's CONTENT bytes, recorded whether or not the item
    # was delivered — so the trace says what was withheld, not merely that
    # something was. `delivered` is the field that says whether the model
    # saw it. Renderer decoration (labels, authority tags, containment
    # wrapper) is captured by the component hashes, not here.
    content_sha256: str
    undelivered_reason: str | None
    # The exact temporal metadata this item carried into the prompt, so the
    # claim is checkable from the record instead of recomputed later.
    memory_time: dict | None = None
    # R2: the stored artifact this row represents, when the producer knew it.
    canonical_id: str | None = None
    # Self-authored recall standing (2026-09-11): who authored the artifact
    # and which evidential root it belongs to. Observational.
    authorship: str | None = None
    maez_line_authorship: str | None = None
    ancestry_resolution: str | None = None
    in_view_ids: tuple = ()          # exposure: delivered into the producing cognition (complete)
    in_view_delivered_ids: tuple = ()    # ... of which in the final delivered frame
    in_view_undelivered_ids: tuple = ()  # ... of which budgeted out (receipt-only, never a label)
    derived_from_ids: tuple = ()     # proven derivation: named by a producer contract (complete)
    derived_from_delivered_ids: tuple = ()
    derived_from_undelivered_ids: tuple = ()
    derivation_contract: str | None = None


@dataclass(frozen=True)
class PromptDeliveryReceipt:
    renderer: str
    attempted: bool
    disposition: str
    prompt_sha256: str
    component_sha256: dict
    selected_count: int
    delivered_count: int
    undelivered_count: int
    complete: bool
    receipt_id: str
    items: tuple
    # Set on the receipt of the renderer that was USED, when an earlier
    # attempt declined this same turn. Asserted directly rather than
    # reconstructed from counts: equal counts do not prove equal sets.
    same_selected_set_as_attempt: bool | None = None
    # Counts of evidential ROOTS in the delivered set (evidence_standing.v1).
    standing: dict | None = None

    def to_trace_dict(self) -> dict:
        """Canonical form. FULL identities and FULL hashes.

        The daemon log abbreviates for readability; causality may not.
        This is the artifact a later reader reconstructs coverage from.
        """
        payload = asdict(self)
        payload["items"] = [asdict(i) if not isinstance(i, dict) else i for i in self.items]
        return payload

    # Back-compat alias; `to_trace_dict` is the name that says what it is.
    as_dict = to_trace_dict


def same_selected_set(a: PromptDeliveryReceipt, b: PromptDeliveryReceipt) -> bool:
    """Do two receipts describe the SAME selected evidence set?

    The point of the fallback is that declining lean does not change what
    was selected. Counts matching is not that proof — identities are.
    """
    return {i.item_id for i in a.items} == {i.item_id for i in b.items}


@dataclass(frozen=True)
class _SuppressedItem:
    """A recall item the working set dropped as a duplicate of an anchor."""
    durable_id: str
    canonical_id: str
    source_type: str
    text: str = ""
    text_sha256: str = ""
    local_label: str | None = None
    memory_time: dict | None = None


def suppressed_as_undelivered(working_set) -> list:
    """R2: the working set's suppressed duplicates as (item, reason) rows."""
    out = []
    for s in getattr(working_set, "suppressed_duplicates", ()) or ():
        out.append((
            _SuppressedItem(
                durable_id=str(s.get("canonical_id") or ""),
                canonical_id=str(s.get("canonical_id") or ""),
                source_type=str(s.get("source_type") or ""),
                text_sha256=str(s.get("text_sha256") or ""),
            ),
            str(s.get("reason") or UNDELIVERED_DUPLICATE_ANCHOR),
        ))
    return out


def build_receipt(
    *,
    renderer: str,
    prompt: str,
    components: dict,
    delivered_items,
    undelivered_items,
    disposition: str = DISPOSITION_USED,
    attempted: bool = True,
    standing: dict | None = None,
) -> PromptDeliveryReceipt:
    """Assemble the receipt from PRODUCER-REPORTED delivery.

    `delivered_items` / `undelivered_items` come from the renderer
    itself, which knows what it emitted. Coverage is never inferred by
    searching the prompt for item text: substring presence would confirm
    a match for a reason the renderer never had, and would silently pass
    an item that appeared only as part of some other item's bytes.
    """
    rows: list[ItemDelivery] = []
    for item in delivered_items:
        item_id, basis = item_identity(item)
        rows.append(ItemDelivery(
            item_id=item_id,
            id_basis=basis,
            local_label=getattr(item, "local_label", None),
            memory_time=getattr(item, "memory_time", None),
            source_type=getattr(item, "source_type", "") or "",
            selected=True,
            delivered=True,
            content_sha256=sha256_hex((getattr(item, "text", "") or "").strip()),
            undelivered_reason=None,
            canonical_id=getattr(item, "canonical_id", None),
            authorship=getattr(item, "authorship", None),
            maez_line_authorship=getattr(item, "maez_line_authorship", None),
            ancestry_resolution=getattr(item, "ancestry_resolution", None),
            in_view_ids=tuple(getattr(item, "in_view_ids", ()) or ()),
            in_view_delivered_ids=tuple(getattr(item, "in_view_delivered_ids", ()) or ()),
            in_view_undelivered_ids=tuple(getattr(item, "in_view_undelivered_ids", ()) or ()),
            derived_from_ids=tuple(getattr(item, "derived_from_ids", ()) or ()),
            derived_from_delivered_ids=tuple(getattr(item, "derived_from_delivered_ids", ()) or ()),
            derived_from_undelivered_ids=tuple(getattr(item, "derived_from_undelivered_ids", ()) or ()),
            derivation_contract=getattr(item, "derivation_contract", None),
        ))
    for item, reason in undelivered_items:
        item_id, basis = item_identity(item)
        _sha = getattr(item, "text_sha256", None) or sha256_hex((getattr(item, "text", "") or "").strip())
        rows.append(ItemDelivery(
            item_id=item_id,
            id_basis=basis,
            local_label=getattr(item, "local_label", None),
            memory_time=getattr(item, "memory_time", None),
            source_type=getattr(item, "source_type", "") or "",
            selected=True,
            delivered=False,
            content_sha256=_sha,
            undelivered_reason=reason,
            canonical_id=getattr(item, "canonical_id", None),
        ))
    blocking = [r for r in rows if not r.delivered
                and r.undelivered_reason not in NON_BLOCKING_REASONS]
    prompt_sha = sha256_hex(prompt)
    delivered_count = sum(1 for r in rows if r.delivered)
    receipt_id = "pdr_" + sha256_hex(
        f"{renderer}|{disposition}|{prompt_sha}|{len(rows)}|{delivered_count}"
    )[:16]
    return PromptDeliveryReceipt(
        renderer=renderer,
        attempted=attempted,
        disposition=disposition,
        standing=standing,
        prompt_sha256=prompt_sha,
        component_sha256={k: sha256_hex(v) for k, v in (components or {}).items()},
        selected_count=len(rows),
        delivered_count=delivered_count,
        undelivered_count=len(rows) - delivered_count,
        complete=not blocking,
        receipt_id=receipt_id,
        items=tuple(rows),
    )


# How many undelivered identities the LOG line may preview. The trace
# holds all of them; this only bounds the operator-facing summary.
_LOG_PREVIEW_LIMIT = 5


def emit(receipt: PromptDeliveryReceipt, *, surface: str = "", turn_kind: str = "") -> None:
    """A BOUNDED SUMMARY. The canonical receipt lives in the turn trace.

    Two rules this line obeys, both learned from the defect it exists to
    catch:

    1. The log is never the only place complete coverage exists —
       `receipt_trace_ref` points at the full record.
    2. When the preview is truncated it says so IN-BAND, with returned /
       total / omitted. A bounded view that does not state its own bounds
       is the original defect, one level up.
    """
    try:
        undelivered = [r for r in receipt.items if not r.delivered]
        shown = undelivered[:_LOG_PREVIEW_LIMIT]
        preview = [
            {"item_id": r.item_id[:16], "source_type": r.source_type,
             "reason": r.undelivered_reason}
            for r in shown
        ]
        logger.info(
            "prompt_delivery_receipt renderer=%s attempted=%s disposition=%s "
            "complete=%s selected=%d delivered=%d undelivered=%d "
            "same_selected_set_as_attempt=%s receipt_trace_ref=%s "
            "prompt_sha256=%s components=%s "
            "undelivered_preview=%s preview_returned=%d preview_total=%d preview_omitted=%d "
            "surface=%s turn_kind=%s",
            receipt.renderer,
            receipt.attempted,
            receipt.disposition,
            receipt.complete,
            receipt.selected_count,
            receipt.delivered_count,
            receipt.undelivered_count,
            receipt.same_selected_set_as_attempt,
            receipt.receipt_id,
            receipt.prompt_sha256[:16],
            json.dumps({k: v[:16] for k, v in receipt.component_sha256.items()},
                       sort_keys=True),
            json.dumps(preview, sort_keys=True),
            len(shown),
            len(undelivered),
            len(undelivered) - len(shown),
            surface,
            turn_kind,
        )
    except Exception:  # pragma: no cover - a receipt must never break a turn
        logger.debug("prompt_delivery_receipt emit failed", exc_info=True)
