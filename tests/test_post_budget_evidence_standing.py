"""Post-budget evidence standing (owner-authorized 2026-09-11).

Invariant: anything rendered to cognition about evidence standing describes
exactly the final delivered evidence set. Pre-budget working-set membership
is not model-visible evidence.

Natural RED witnesses: owner turns 2026-09-11 14:58 CDT (a5faa4a17da8, two
ancestry references to budget-dropped items) and 16:47 CDT (225d05926e1d,
three). Their delivered rows, the dropped ancestors, and the producing-turn
receipts are frozen in tests/fixtures/post_budget_standing_witnesses.json.
"""
from __future__ import annotations

import json
import os
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

from core.routing import focused_cognition as fc

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tests"))
FX = json.load((REPO / "tests" / "fixtures" / "post_budget_standing_witnesses.json").open(encoding="utf-8"))
HELD_NOW = {"MAEZ_HELD_NOW_ENABLED": "1", "MAEZ_LIVE_THREAD_ANCHOR": ""}
FRESH = "[fresh evidence]\nsearched: community gardens thrive with compost"
_LABEL = re.compile(r"\[(E\d+)\]")


def _items_for(turn: dict):
    from core.brain.brain_loop import recall_partitions_to_items
    out = []
    for rid, row in turn["rows"].items():
        (item,) = recall_partitions_to_items(
            {row["store"]: [{"id": rid, "content": row["content"], "metadata": dict(row["metadata"])}]},
            role_source_type=row["source_type"],
        )
        out.append(item)
    return out


def _index_for(turn: dict):
    from core.cognition.evidence_ancestry_index import TraceAncestryIndex
    rows = [{
        "trace_id": t["trace_id"], "created_at": t["created_at"],
        "history_stored_text_hash": t["history_stored_text_hash"],
        "prompt_delivery_receipts": [{"items": [{"item_id": i, "delivered": True} for i in t["delivered_item_ids"]]}],
    } for t in turn["producing_traces"]]
    return TraceAncestryIndex(rows=rows)


def _anchors():
    # the real stored exchanges used by the R2 tests: the allocator only
    # takes its cutting path (memory_context -> memory_evidence -> ...)
    # when dialogue anchors are present, exactly as on the live turns
    from test_dialogue_anchor_provenance import ROW_2143, ROW_2144
    return [ROW_2143, ROW_2144]


def _assemble(turn: dict, budget: int | None):
    with mock.patch.dict(os.environ, HELD_NOW):
        return fc.assemble_working_set(
            transcript=FRESH, web_context="", owner_question=turn["user_text"],
            chat_history=_anchors(), recall_items=_items_for(turn), ancestry_index=_index_for(turn),
            max_working_set_chars=budget,
        )


def _dropped_ancestor_shape(turn: dict):
    """Deterministic descent over budgets until the allocator has dropped at
    least one item that some delivered item was produced with. The natural
    turns guarantee such a shape exists; the search only finds the budget."""
    full = _assemble(turn, None)
    assert full is not None
    top = full.working_set_chars
    for budget in range(top - 1, 1800, -256):
        ws = _assemble(turn, budget)
        if ws is None:
            continue
        present = {i.durable_id for i in ws.items}
        for i in ws.items:
            if i.ancestry_resolution in ("exposure_linked", "exposure_linked_undelivered") and any(
                v not in present for v in (i.in_view_ids or ())
            ):
                return ws, budget
    raise AssertionError("no budget produced a delivered item whose in-view ancestor was dropped")


def _dangling_labels(ws) -> list[tuple[str, str]]:
    present = {i.local_label for i in ws.items}
    out = []
    for line in fc._render_evidence_lines(ws.items, render_version=ws.citation_render_version):
        head = line.split(") ", 1)[0]
        for lab in _LABEL.findall(head):
            if lab not in present and not line.startswith(f"[{lab}]"):
                out.append((line[:40], lab))
    return out


class TheNaturalShapes(unittest.TestCase):
    def _check(self, tid):
        turn = FX["turns"][tid]
        ws, budget = _dropped_ancestor_shape(turn)
        self.assertLessEqual(ws.working_set_chars, budget, "frame exceeds the budget it was given")
        # 1. zero dangling model-visible references
        self.assertEqual(_dangling_labels(ws), [])
        # 2. the summary describes exactly the delivered rows
        s = ws.evidence_standing
        stamped = sum(1 for i in ws.items if i.authorship is not None)
        self.assertEqual(s["standing_bearing_items"], stamped)
        self.assertEqual(s["exposure_linked_items"], sum(1 for i in ws.items if i.ancestry_resolution in ("exposure_linked", "exposure_linked_undelivered")))
        self.assertEqual(s["proven_independent_roots"], sum(1 for i in ws.items if i.ancestry_resolution == "independent_by_class"))
        # 3. dropped ancestors survive by durable id, without a label
        present = {i.durable_id for i in ws.items}
        linked = [i for i in ws.items if i.ancestry_resolution in ("exposure_linked", "exposure_linked_undelivered")]
        with_drop = [i for i in linked if any(v not in present for v in i.in_view_ids)]
        self.assertTrue(with_drop)
        for i in with_drop:
            self.assertTrue(set(i.in_view_undelivered_ids) - present == set(i.in_view_undelivered_ids))
            self.assertTrue(set(i.in_view_delivered_ids) <= present)
            self.assertEqual(set(i.in_view_delivered_ids) | set(i.in_view_undelivered_ids), set(i.in_view_ids))
            self.assertEqual(set(i.in_view_labels), {j.local_label for j in ws.items if j.durable_id in i.in_view_delivered_ids})
            line = fc._render_evidence_lines([i])[0]
            self.assertIn("independence not established", line)
            if not i.in_view_delivered_ids:
                self.assertEqual(i.ancestry_resolution, "exposure_linked_undelivered")
                self.assertIn("produced with an earlier artifact in view", line)
        # 4. exposure stays exposure; promoted_from stays the only derivation contract
        for i in ws.items:
            self.assertNotIn(i.ancestry_resolution, ("proven_derivative",)) if not i.derivation_contract else None
            if i.derivation_contract:
                self.assertEqual(i.derivation_contract, "promoted_from")
        # 5. authorship is unchanged by budgeting
        full = _assemble(turn, None)
        auth_full = {i.durable_id: (i.authorship, i.maez_line_authorship) for i in full.items}
        for i in ws.items:
            self.assertEqual((i.authorship, i.maez_line_authorship), auth_full[i.durable_id])
        # 6. owner/tool evidence untouched
        fresh = [i for i in ws.items if i.source_type == "fresh_evidence"][0]
        self.assertEqual(fc._render_evidence_lines([fresh])[0],
                         "[E1] (observed (fresh) — current-state authority) searched: community gardens thrive with compost")
        return ws

    def test_1458_turn_two_dropped_ancestors(self):
        self._check("a5faa4a17da8")

    def test_1647_turn_three_dropped_ancestors(self):
        self._check("225d05926e1d")

    def test_the_recorded_summaries_were_wrong_about_the_delivered_population(self):
        # the natural receipts: pre-budget count ≠ delivered stamped rows
        for tid, turn in FX["turns"].items():
            self.assertNotEqual(turn["standing_summary_recorded"]["standing_bearing_items"], turn["delivered_stamped_rows"], tid)


class ByteBudgetSafety(unittest.TestCase):
    def test_final_standing_text_is_never_longer_than_provisional(self):
        from core.cognition.evidence_standing import ancestry_segment
        for n in (1, 9, 10, 99, 100):
            provisional = ancestry_segment("exposure_linked", (f"E{n}",))
            final = ancestry_segment("exposure_linked_undelivered")
            self.assertLessEqual(len(final), len(provisional), (n, final, provisional))
            provisional = ancestry_segment("proven_derivative", (), (f"E{n}",), "promoted_from")
            final = ancestry_segment("derivative_sources_undelivered", (), (), "promoted_from")
            self.assertLessEqual(len(final), len(provisional), (n, final, provisional))
        # fewer delivered labels can only shorten the text
        self.assertLess(len(ancestry_segment("exposure_linked", ("E2",))), len(ancestry_segment("exposure_linked", ("E2", "E7"))))

    def test_finalize_never_adds_items_and_is_idempotent(self):
        turn = FX["turns"]["a5faa4a17da8"]
        ws, _ = _dropped_ancestor_shape(turn)
        again = fc._finalize_evidence_standing(list(ws.items))
        self.assertEqual([i.durable_id for i in again], [i.durable_id for i in ws.items])
        self.assertEqual(again, list(ws.items))

    def test_no_result_conditioned_selection(self):
        src = (REPO / "core/routing/focused_cognition.py").read_text()
        i = src.index("def _finalize_evidence_standing(")
        body = src[i: src.index("\ndef ", i + 10)]
        for banned in ("sort(", "sorted(", "score", "rank", "if len(items) <"):
            self.assertNotIn(banned, body)


class FullyUndeliveredAncestors(unittest.TestCase):
    """Control: an item whose ONLY in-view ancestor (or only named
    derivation source) is budgeted out keeps the fact without a label."""

    def _rows(self):
        from core.turn_traces.trace_schema import hash_text
        from core.cognition.evidence_ancestry_index import TraceAncestryIndex
        anc = {"id": "p-anc", "content": "parent reasoning " + "y" * 900, "metadata": {"type": "reasoning", "provenance_source": "introspection"}}
        desc = {"id": "d-desc", "content": "descendant reasoning " + "z" * 200, "metadata": {"type": "reasoning", "provenance_source": "introspection"}}
        src = {"id": "s-src", "content": "source reasoning " + "w" * 900, "metadata": {"type": "reasoning", "provenance_source": "introspection"}}
        daily = {"id": "daily-t", "content": "**Daily** consolidation " + "q" * 200, "metadata": {"type": "daily_consolidation", "provenance_source": "introspection", "promoted_from": "s-src"}}
        idx = TraceAncestryIndex(rows=[{"trace_id": "t-desc", "history_stored_text_hash": hash_text(desc["content"]),
                                        "prompt_delivery_receipts": [{"items": [{"item_id": "p-anc", "delivered": True}]}]}])
        return anc, desc, src, daily, idx

    def _assemble(self, budget):
        from core.brain.brain_loop import recall_partitions_to_items
        anc, desc, src, daily, idx = self._rows()
        items = list(recall_partitions_to_items({"raw": [anc, src]}, role_source_type="memory_context"))
        items += list(recall_partitions_to_items({"raw": [desc], "daily": [daily]}, role_source_type="memory_evidence"))
        with mock.patch.dict(os.environ, HELD_NOW):
            return fc.assemble_working_set(transcript=FRESH, web_context="", owner_question="q", chat_history=_anchors(),
                                           recall_items=items, ancestry_index=idx, max_working_set_chars=budget)

    def test_exposure_and_derivation_survive_by_id_without_labels(self):
        full = self._assemble(None)
        by = {i.durable_id: i for i in full.items}
        self.assertEqual(by["d-desc"].ancestry_resolution, "exposure_linked")
        self.assertEqual(by["daily-t"].ancestry_resolution, "proven_derivative")
        found = None
        for budget in range(full.working_set_chars - 1, 1800, -64):
            ws = self._assemble(budget)
            if ws is None:
                continue
            ids = {i.durable_id for i in ws.items}
            if "d-desc" in ids and "daily-t" in ids and "p-anc" not in ids and "s-src" not in ids:
                found = (ws, budget); break
        self.assertIsNotNone(found, "the allocator never cut both context ancestors while keeping the evidence items")
        ws, budget = found
        self.assertLessEqual(ws.working_set_chars, budget)
        by = {i.durable_id: i for i in ws.items}
        d, t = by["d-desc"], by["daily-t"]
        self.assertEqual(d.ancestry_resolution, "exposure_linked_undelivered")
        self.assertEqual((d.in_view_ids, d.in_view_delivered_ids, d.in_view_undelivered_ids, d.in_view_labels), (("p-anc",), (), ("p-anc",), ()))
        self.assertEqual(t.ancestry_resolution, "derivative_sources_undelivered")
        self.assertEqual((t.derived_from_ids, t.derived_from_undelivered_ids, t.derived_from_labels), (("s-src",), ("s-src",), ()))
        ld = fc._render_evidence_lines([d])[0]; lt = fc._render_evidence_lines([t])[0]
        self.assertIn("produced with an earlier artifact in view; independence not established", ld)
        self.assertIn("derived (contract: promoted_from) from an artifact not in this frame", lt)
        self.assertEqual(_dangling_labels(ws), [])
        s = ws.evidence_standing
        self.assertEqual(s["exposure_ancestor_undelivered_items"], 1)
        self.assertEqual(s["derivative_source_undelivered_items"], 1)
        self.assertEqual(s["proven_derivative_items"], 0)
        self.assertEqual(s["standing_bearing_items"], sum(1 for i in ws.items if i.authorship is not None))


class ReceiptsCarryDroppedAncestry(unittest.TestCase):
    def test_rows_split_in_view_by_delivery(self):
        from core.routing import prompt_delivery_receipt as pdr
        turn = FX["turns"]["225d05926e1d"]
        ws, _ = _dropped_ancestor_shape(turn)
        r = pdr.build_receipt(renderer="focused", prompt="p", components={}, delivered_items=list(ws.items),
                              undelivered_items=[], standing=ws.evidence_standing)
        present = {row.item_id for row in r.items}
        rows = [row for row in r.items if row.in_view_undelivered_ids]
        self.assertTrue(rows)
        for row in rows:
            self.assertTrue(set(row.in_view_undelivered_ids).isdisjoint(present))
            self.assertTrue(set(row.in_view_delivered_ids) <= present)
            self.assertEqual(set(row.in_view_ids), set(row.in_view_delivered_ids) | set(row.in_view_undelivered_ids))
        self.assertEqual(r.standing["standing_bearing_items"], sum(1 for row in r.items if row.authorship is not None))


if __name__ == "__main__":
    unittest.main()
