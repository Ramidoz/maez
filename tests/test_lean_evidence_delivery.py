# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Selection is a promise to cognition.

Frozen from the live incident of 2026-08-31: trace
20905560f23397c6740fe455 assembled 13 items and delivered 2, dropping the
one anchor that proved the meal had already been eaten. These tests hold
the renderer to the evidence set it was handed.
"""
from __future__ import annotations

import unittest

from core.routing.focused_cognition import (
    EvidenceItem,
    WorkingSet,
    _lean_anchor_items,
    _lean_dialogue_anchor_text,
    lean_delivery_complete,
)
from core.routing import prompt_delivery_receipt as pdr


def _item(label, source_type, text, durable_id=""):
    return EvidenceItem(
        local_label=label,
        source_type=source_type,
        text=text,
        durable_id=durable_id,
    )


def _ws(items):
    return WorkingSet(
        items=list(items),
        ordered_evidence_text="\n".join(i.text for i in items),
        owner_question="I meant the lunch you helped me cook",
        working_set_chars=sum(len(i.text) for i in items),
        working_set_tokens_est=0,
    )


def _turn28_set():
    """Two dialogue anchors, no memory. Lean can carry this whole set."""
    return _ws([
        _item("E1", "dialogue_anchor",
              "User: I'll text when I'm done having my lunch. Latersss\n"
              "Maez: Sounds good. I'll be here when you're back.", "d_t27"),
        _item("E2", "dialogue_anchor",
              "User: Yes it came out amazing. I owe it to you ;)\n"
              "Maez: Ha! I accept 'amazing chicken' as payment.", "d_t26"),
    ])


def _turn29_set():
    """The frozen shape: 3 dialogue anchors + 10 memory items = 13."""
    items = [
        _item("E1", "dialogue_anchor", "User: Uff that was heavy\nMaez: the mental load...", "d_t28"),
        _item("E2", "dialogue_anchor", "User: I'll text when I'm done having my lunch.\nMaez: Sounds good.", "d_t27"),
        _item("E3", "dialogue_anchor", "User: Yes it came out amazing.\nMaez: amazing chicken as payment.", "d_t26"),
    ]
    for n in range(10):
        kind = "memory_evidence" if n % 2 else "memory_context"
        items.append(_item(f"E{4 + n}", kind, f"recalled fragment {n}", f"m_{n}"))
    return _ws(items)


class LeanDeclinesRatherThanWithholds(unittest.TestCase):
    def test_frozen_turn29_working_set_makes_lean_decline(self):
        """THE incident. 13 selected, lean has slots for 2 -> it must decline."""
        complete, reason = lean_delivery_complete(_turn29_set())
        self.assertFalse(complete)
        self.assertIn("11_undelivered", reason)
        self.assertIn(pdr.UNDELIVERED_NO_SLOT, reason)
        self.assertIn(pdr.UNDELIVERED_ANCHOR_CAP, reason)

    def test_declining_hands_every_selected_item_to_the_focused_renderer(self):
        """Outcome (b): the focused renderer receives all thirteen."""
        ws = _turn29_set()
        receipt = pdr.build_receipt(
            renderer=pdr.RENDERER_FOCUSED,
            prompt="<focused prompt>",
            components={"evidence_block": ws.ordered_evidence_text},
            delivered_items=list(ws.items),
            undelivered_items=[],
        )
        self.assertTrue(receipt.complete)
        self.assertEqual(receipt.selected_count, 13)
        self.assertEqual(receipt.delivered_count, 13)

    def test_lean_still_carries_a_set_it_can_fully_represent(self):
        """Turn 28's shape. The repair must not disable lean wholesale."""
        complete, reason = lean_delivery_complete(_turn28_set())
        self.assertTrue(complete)
        self.assertEqual(reason, "complete")

    def test_three_anchors_alone_still_decline(self):
        """Not repaired by bumping the cap to three.

        A three-anchor, zero-memory set fits no better than the frozen one:
        the renderer has two slots, so it declines. If someone 'fixes' this
        by widening the cap, this test fails and says why.
        """
        ws = _ws([
            _item("E1", "dialogue_anchor", "User: a\nMaez: a", "d1"),
            _item("E2", "dialogue_anchor", "User: b\nMaez: b", "d2"),
            _item("E3", "dialogue_anchor", "User: c\nMaez: c", "d3"),
        ])
        complete, reason = lean_delivery_complete(ws)
        self.assertFalse(complete)
        self.assertIn(pdr.UNDELIVERED_ANCHOR_CAP, reason)


class ReceiptMakesCoverageReconstructable(unittest.TestCase):
    def test_every_selected_item_appears_with_an_explicit_verdict(self):
        ws = _turn29_set()
        delivered, undelivered = _lean_anchor_items(ws)
        receipt = pdr.build_receipt(
            renderer=pdr.RENDERER_LEAN,
            prompt="<lean prompt>",
            components={"anchor_block": _lean_dialogue_anchor_text(ws)},
            delivered_items=delivered,
            undelivered_items=undelivered,
        )
        self.assertEqual(receipt.selected_count, len(ws.items))
        self.assertTrue(all(r.selected for r in receipt.items))
        ids = {r.item_id for r in receipt.items}
        self.assertEqual(len(ids), len(ws.items), "every item distinctly identified")
        for row in receipt.items:
            if row.delivered:
                self.assertIsNotNone(row.content_sha256)
                self.assertIsNone(row.undelivered_reason)
            else:
                self.assertIsNotNone(row.undelivered_reason, "omission needs a reason")

    def test_the_dropped_lunch_anchor_is_named_not_merely_missing(self):
        """The 2026-08-31 defect was silence, not loss alone."""
        ws = _turn29_set()
        delivered, undelivered = _lean_anchor_items(ws)
        receipt = pdr.build_receipt(
            renderer=pdr.RENDERER_LEAN, prompt="p", components={},
            delivered_items=delivered, undelivered_items=undelivered,
        )
        dropped = {r.item_id: r.undelivered_reason for r in receipt.items if not r.delivered}
        self.assertIn("d_t26", dropped)
        self.assertEqual(dropped["d_t26"], pdr.UNDELIVERED_ANCHOR_CAP)
        self.assertFalse(receipt.complete)

    def test_prompt_and_component_hashes_are_recorded(self):
        ws = _turn28_set()
        delivered, undelivered = _lean_anchor_items(ws)
        receipt = pdr.build_receipt(
            renderer=pdr.RENDERER_LEAN,
            prompt="the exact rendered prompt",
            components={"voice_card": "vc", "role_statement": "rs", "anchor_block": "ab"},
            delivered_items=delivered, undelivered_items=undelivered,
        )
        self.assertEqual(receipt.prompt_sha256, pdr.sha256_hex("the exact rendered prompt"))
        self.assertEqual(set(receipt.component_sha256), {"voice_card", "role_statement", "anchor_block"})
        self.assertEqual(receipt.component_sha256["voice_card"], pdr.sha256_hex("vc"))


class SelectionIsUntouched(unittest.TestCase):
    def test_the_gate_does_not_mutate_or_reorder_the_working_set(self):
        ws = _turn29_set()
        before = [(i.local_label, i.durable_id, i.text) for i in ws.items]
        lean_delivery_complete(ws)
        _lean_anchor_items(ws)
        _lean_dialogue_anchor_text(ws)
        after = [(i.local_label, i.durable_id, i.text) for i in ws.items]
        self.assertEqual(before, after)

    def test_rendered_anchor_text_matches_the_reported_delivered_items(self):
        """Receipt and prompt come from one function, so they cannot disagree."""
        ws = _turn29_set()
        delivered, _ = _lean_anchor_items(ws)
        rendered = _lean_dialogue_anchor_text(ws)
        for item in delivered:
            self.assertIn(item.text.strip(), rendered)
        self.assertEqual(len(delivered), 2)


class EmptyItemsDoNotBlock(unittest.TestCase):
    def test_a_blank_item_withholds_nothing_and_does_not_force_decline(self):
        ws = _ws([
            _item("E1", "dialogue_anchor", "User: a\nMaez: a", "d1"),
            _item("E2", "dialogue_anchor", "   ", "d2"),
        ])
        complete, _ = lean_delivery_complete(ws)
        self.assertTrue(complete)


if __name__ == "__main__":
    unittest.main()
