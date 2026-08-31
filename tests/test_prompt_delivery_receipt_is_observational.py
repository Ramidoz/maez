# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Instrumentation must not become cognition policy.

The telemetry patch of 2026-08-31 exists to make prompt delivery coverage
provable. If it changed which renderer ran, or added a single byte to what
the model saw, it would have become the thing it was built to audit.
"""
from __future__ import annotations

import hashlib
import os
import unittest
from unittest import mock

from core.routing import focused_cognition as fc
from core.routing import prompt_delivery_receipt as pdr


class _Msg:
    def __init__(self, content): self.content = content


class _Resp:
    def __init__(self, content): self.message = _Msg(content)


def _item(label, source_type, text, durable_id=""):
    return fc.EvidenceItem(local_label=label, source_type=source_type,
                           text=text, durable_id=durable_id)


def _ws(items, question="How was it?"):
    ordered = "\n".join(f"[{i.local_label}] {i.text}" for i in items)
    return fc.WorkingSet(items=list(items), ordered_evidence_text=ordered,
                         owner_question=question,
                         working_set_chars=len(ordered) + len(question),
                         working_set_tokens_est=0)


def _lean_shaped():
    return _ws([
        _item("E1", "dialogue_anchor", "User: a\nMaez: a", "d1"),
        _item("E2", "dialogue_anchor", "User: b\nMaez: b", "d2"),
    ])


def _fallback_shaped():
    items = [_item(f"E{n+1}", "dialogue_anchor", f"User: {n}\nMaez: {n}", f"d{n}")
             for n in range(3)]
    items += [_item(f"E{4+n}", "memory_context", f"recalled {n}", f"m{n}")
              for n in range(10)]
    return _ws(items)


# The production configuration these paths run under (read from the live
# daemon's /proc environ, 2026-08-31). Pinned so the test exercises the
# same branch the incident did, not a flag-off fallback.
_PROD_FLAGS = {
    "MAEZ_LEAN_CONVERSATION_ENABLED": "1",
    "MAEZ_LEAN_CONVERSATION_SHADOW": "1",
    "MAEZ_HELD_NOW_ENABLED": "1",
    "MAEZ_HELD_NOW_SHADOW": "1",
}


def _run(ws):
    """Return (captured_system, result). Nothing real is called."""
    seen = {}

    def chat_fn(**kw):
        seen["messages"] = kw["messages"]
        return _Resp("ok")

    with mock.patch.dict(os.environ, _PROD_FLAGS):
        result = fc.focused_synthesize(ws, surface="test_surface", chat_fn=chat_fn,
                                       model="test-model", turn_kind="ordinary")
    system = next(m["content"] for m in seen["messages"] if m["role"] == "system")
    return system, result


class RendererChoiceIsUnchanged(unittest.TestCase):
    def test_a_set_lean_can_carry_still_uses_lean(self):
        _system, result = _run(_lean_shaped())
        used = [r for r in result.prompt_delivery_receipts
                if r.disposition == pdr.DISPOSITION_USED]
        self.assertEqual(len(used), 1)
        self.assertEqual(used[0].renderer, pdr.RENDERER_LEAN)
        self.assertTrue(used[0].complete)

    def test_a_set_lean_cannot_carry_falls_back_to_focused(self):
        _system, result = _run(_fallback_shaped())
        rec = result.prompt_delivery_receipts
        self.assertEqual([r.disposition for r in rec],
                         [pdr.DISPOSITION_DECLINED, pdr.DISPOSITION_USED])
        self.assertEqual(rec[0].renderer, pdr.RENDERER_LEAN)
        self.assertFalse(rec[0].complete)
        self.assertEqual(rec[1].renderer, pdr.RENDERER_FOCUSED)
        self.assertTrue(rec[1].complete)


class ModelVisibleBytesAreUnchanged(unittest.TestCase):
    def test_lean_prompt_is_exactly_card_role_anchors_and_nothing_else(self):
        ws = _lean_shaped()
        system, _result = _run(ws)
        anchors = fc._lean_dialogue_anchor_text(ws)
        # The prompt must decompose EXACTLY into the three known parts.
        # Any byte the receipt code contributed would break this.
        self.assertTrue(system.endswith("\n\n" + anchors))
        head = system[: -len("\n\n" + anchors)]
        self.assertTrue(head.endswith("\n\n" + fc._ROLE_STATEMENT))
        card = head[: -len("\n\n" + fc._ROLE_STATEMENT)]
        self.assertEqual(system, "\n\n".join([card, fc._ROLE_STATEMENT, anchors]))

    def test_focused_fallback_prompt_still_ends_in_the_full_evidence_block(self):
        ws = _fallback_shaped()
        system, _result = _run(ws)
        self.assertTrue(system.endswith(ws.ordered_evidence_text))
        for item in ws.items:
            self.assertIn(item.text, system, "every selected item is model-visible")

    def test_no_receipt_vocabulary_leaks_into_the_prompt(self):
        for ws in (_lean_shaped(), _fallback_shaped()):
            system, _ = _run(ws)
            for token in ("prompt_delivery_receipt", "receipt_trace_ref",
                          "declined_incomplete_delivery", "undelivered",
                          "content_sha256", "delivered=true"):
                self.assertNotIn(token, system)

    def test_the_prompt_is_byte_identical_across_repeated_runs(self):
        ws = _fallback_shaped()
        a, _ = _run(ws)
        b, _ = _run(ws)
        self.assertEqual(a, b)


class ReceiptDescribesTheActualPrompt(unittest.TestCase):
    def test_used_receipt_hash_is_the_hash_of_what_was_sent(self):
        for ws in (_lean_shaped(), _fallback_shaped()):
            system, result = _run(ws)
            used = [r for r in result.prompt_delivery_receipts
                    if r.disposition == pdr.DISPOSITION_USED][0]
            self.assertEqual(used.prompt_sha256,
                             hashlib.sha256(system.encode()).hexdigest())

    def test_same_selected_set_is_asserted_not_inferred_from_counts(self):
        ws = _fallback_shaped()
        _system, result = _run(ws)
        declined, used = result.prompt_delivery_receipts
        self.assertTrue(used.same_selected_set_as_attempt)
        self.assertEqual({i.item_id for i in declined.items},
                         {i.item_id for i in used.items})
        # counts alone must not be the proof
        self.assertNotEqual(declined.delivered_count, used.delivered_count)


class TraceRecordIsComplete(unittest.TestCase):
    def test_every_selected_item_carries_full_identity_and_hash(self):
        ws = _fallback_shaped()
        _system, result = _run(ws)
        for receipt in result.prompt_delivery_receipts:
            d = receipt.to_trace_dict()
            self.assertEqual(len(d["items"]), len(ws.items))
            for row in d["items"]:
                self.assertTrue(row["selected"])
                self.assertEqual(len(row["content_sha256"]), 64, "FULL hash, not abbreviated")
                self.assertTrue(row["item_id"])
                self.assertIn("delivered", row)
                if not row["delivered"]:
                    self.assertTrue(row["undelivered_reason"])

    def test_declined_receipt_records_the_withheld_items_by_identity(self):
        ws = _fallback_shaped()
        _system, result = _run(ws)
        declined = result.prompt_delivery_receipts[0]
        withheld = {i.item_id for i in declined.items if not i.delivered}
        self.assertEqual(len(withheld), 11)          # 1 anchor over cap + 10 memory
        self.assertIn("m0", withheld)
        self.assertEqual(declined.undelivered_count, 11)


if __name__ == "__main__":
    unittest.main()
