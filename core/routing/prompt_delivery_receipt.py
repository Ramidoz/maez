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

# Mechanical reasons an item was not delivered. Each names a property of
# the RENDERER, never a judgement about the item's usefulness — the
# renderer is not entitled to an opinion about evidence value.
UNDELIVERED_NO_SLOT = "renderer_has_no_slot_for_source_type"
UNDELIVERED_ANCHOR_CAP = "beyond_renderer_anchor_slot_count"
UNDELIVERED_EMPTY = "empty_representation"

# Reasons that do not break the delivery promise. An item with no text
# has no model-visible bytes to lose, so its absence withholds nothing.
NON_BLOCKING_REASONS = frozenset({UNDELIVERED_EMPTY})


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
    # sha256 of the item's model-visible CONTENT bytes. Renderer
    # decoration (labels, authority tags, containment wrapper) is
    # captured by the component hashes, not here — so this field is
    # never mistaken for a hash of the rendered block.
    content_sha256: str | None
    undelivered_reason: str | None


@dataclass(frozen=True)
class PromptDeliveryReceipt:
    renderer: str
    prompt_sha256: str
    component_sha256: dict
    selected_count: int
    delivered_count: int
    complete: bool
    items: tuple

    def as_dict(self) -> dict:
        payload = asdict(self)
        payload["items"] = [asdict(i) if not isinstance(i, dict) else i for i in self.items]
        return payload


def build_receipt(
    *,
    renderer: str,
    prompt: str,
    components: dict,
    delivered_items,
    undelivered_items,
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
            source_type=getattr(item, "source_type", "") or "",
            selected=True,
            delivered=True,
            content_sha256=sha256_hex((getattr(item, "text", "") or "").strip()),
            undelivered_reason=None,
        ))
    for item, reason in undelivered_items:
        item_id, basis = item_identity(item)
        rows.append(ItemDelivery(
            item_id=item_id,
            id_basis=basis,
            local_label=getattr(item, "local_label", None),
            source_type=getattr(item, "source_type", "") or "",
            selected=True,
            delivered=False,
            content_sha256=None,
            undelivered_reason=reason,
        ))
    blocking = [r for r in rows if not r.delivered
                and r.undelivered_reason not in NON_BLOCKING_REASONS]
    return PromptDeliveryReceipt(
        renderer=renderer,
        prompt_sha256=sha256_hex(prompt),
        component_sha256={k: sha256_hex(v) for k, v in (components or {}).items()},
        selected_count=len(rows),
        delivered_count=sum(1 for r in rows if r.delivered),
        complete=not blocking,
        items=tuple(rows),
    )


def emit(receipt: PromptDeliveryReceipt, *, surface: str = "", turn_kind: str = "") -> None:
    """One machine-parsable line. Hashes, not prompt bytes."""
    try:
        undelivered = [
            {"item_id": r.item_id, "source_type": r.source_type,
             "reason": r.undelivered_reason}
            for r in receipt.items if not r.delivered
        ]
        logger.info(
            "prompt_delivery_receipt renderer=%s complete=%s selected=%d delivered=%d "
            "prompt_sha256=%s components=%s undelivered=%s surface=%s turn_kind=%s",
            receipt.renderer,
            receipt.complete,
            receipt.selected_count,
            receipt.delivered_count,
            receipt.prompt_sha256[:16],
            json.dumps({k: v[:16] for k, v in receipt.component_sha256.items()},
                       sort_keys=True),
            json.dumps(undelivered, sort_keys=True)[:600],
            surface,
            turn_kind,
        )
    except Exception:  # pragma: no cover - a receipt must never break a turn
        logger.debug("prompt_delivery_receipt emit failed", exc_info=True)
