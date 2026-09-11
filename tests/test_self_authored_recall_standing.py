"""Self-Authored Recall Ancestry / Multiplicity (owner-authorized, 2026-09-11).

RED witness: the natural owner turn 2026-09-11 09:09 CDT (trace 744a99200616).
Three earlier Maez replies — E8 (2026-09-02), E5 (2026-09-03), E6 (2026-09-04)
— were delivered as `memory_evidence` with the same standing as anything else
("recalled memory … origin trust: lived"), and E8 templated the reply.

Invariant under test: a Maez-authored artifact may be autobiographically
recallable without becoming independent lived evidence for the proposition
it expresses. Rendered to cognition it carries explicit self-authored
standing; where recorded ancestry proves one item was produced with another
in view, the two collapse to one evidential root; where ancestry is not
recorded the root is UNKNOWN — never assumed independent, never guessed
identical. No phrase, greeting, or topic is named anywhere in the organ.
"""
from __future__ import annotations

import json
import re
import unittest
from pathlib import Path
from types import SimpleNamespace

from core.routing import focused_cognition as fc

REPO = Path(__file__).resolve().parents[1]
FX = json.load((REPO / "tests" / "fixtures" / "self_authored_recall_0909.json").open(encoding="utf-8"))
ROWS = FX["rows"]
TRACES = FX["producing_traces"]
OWNER_2207 = FX["owner_turn"]["user_text"]


def _recall_item(label: str, source_type: str = "memory_evidence"):
    from core.brain.brain_loop import recall_partitions_to_items
    row = ROWS[label]
    (item,) = recall_partitions_to_items(
        {"raw": [{"id": row["id"], "content": row["content"], "metadata": dict(row["metadata"])}]},
        role_source_type=source_type,
    )
    return item


def _index():
    """An ancestry index built from the two REAL producing traces (receipt
    rows only), injected so the test never reads the live trace store."""
    from core.cognition.evidence_ancestry_index import TraceAncestryIndex
    rows = []
    for label, t in TRACES.items():
        rows.append({
            "trace_id": t["trace_id"], "created_at": t["created_at"],
            "history_stored_text_hash": t["history_stored_text_hash"],
            "prompt_delivery_receipts": [{"items": [
                {"item_id": i, "delivered": True} for i in t["delivered_item_ids"]]}],
            # selection is not delivery: memory_ids must be ignored by the index
            "memory_ids": ["decoy-selected-not-delivered"],
        })
    return TraceAncestryIndex(rows=rows)


def _replay(recall_items, *, index=None, transcript="[fresh evidence]\nsearched: community gardens thrive with compost"):
    return fc.assemble_working_set(
        transcript=transcript, web_context="", owner_question=OWNER_2207,
        chat_history=[], recall_items=recall_items,
        ancestry_index=index if index is not None else _index(),
    )


def _line_for(ws, durable_id):
    item = [i for i in ws.items if i.durable_id == durable_id][0]
    return item, fc._render_evidence_lines([item])[0]


class AuthorshipIsMechanical(unittest.TestCase):
    def test_classes_come_from_metadata_only(self):
        from core.cognition.evidence_standing import authorship_of
        a = authorship_of(row_type="reasoning", provenance_source="introspection", delivered_text_origin=None)
        self.assertEqual(a.kind, "self")
        a = authorship_of(row_type="telegram_exchange", provenance_source="user_utterance", delivered_text_origin="model_output")
        self.assertEqual((a.kind, a.maez_line), ("mixed", "self"))
        a = authorship_of(row_type="telegram_exchange", provenance_source="user_utterance", delivered_text_origin=None)
        self.assertEqual((a.kind, a.maez_line), ("mixed", "unknown"))
        a = authorship_of(row_type="telegram_exchange", provenance_source="user_utterance", delivered_text_origin="substrate_error_fallback")
        self.assertEqual((a.kind, a.maez_line), ("mixed", "substrate"))
        self.assertEqual(authorship_of(row_type="reddit_post", provenance_source="external_web", delivered_text_origin=None).kind, "external")
        self.assertEqual(authorship_of(row_type="core_memory", provenance_source="system", delivered_text_origin=None).kind, "covenant")
        self.assertEqual(authorship_of(row_type="daily_consolidation", provenance_source=None, delivered_text_origin=None).kind, "self")
        # a marker outside the vocabulary is unknown, never promoted
        self.assertEqual(authorship_of(row_type="telegram_exchange", provenance_source="totally_new", delivered_text_origin=None).kind, "unknown")
        # nothing declared at all: None (legacy, silent), not "unknown"
        self.assertIsNone(authorship_of(row_type=None, provenance_source=None, delivered_text_origin=None))

    def test_recall_items_carry_the_row_facts_they_need(self):
        item = _recall_item("E8")
        self.assertEqual(item.row_type, "telegram_exchange")
        self.assertEqual(item.delivered_text_origin, "model_output")
        self.assertEqual(item.content_hash16, ROWS["E8"]["content_hash16"])

    def test_the_organ_names_no_phrase(self):
        src = (REPO / "core/cognition/evidence_standing.py").read_text()
        src += (REPO / "core/cognition/evidence_ancestry_index.py").read_text()
        for banned in ("steady", "quiet", "watch", "greet", "guardian", "waiting", "gym"):
            self.assertNotIn(banned, src.lower(), banned)
        for banned in (".split(", ".partition(", "Maez:", "re.compile", "import re"):
            self.assertNotIn(banned, src, f"standing must not be inferred from prose: {banned}")


class TheNaturalWitnessReplayed(unittest.TestCase):
    """E8, E5, E6 as delivered on 2026-09-11 09:09, with the fresh owner item."""

    def setUp(self):
        self.ws = _replay([_recall_item("E8"), _recall_item("E5"), _recall_item("E6")])
        self.assertIsNotNone(self.ws)

    def test_the_speech_is_still_delivered(self):
        ids = {i.durable_id for i in self.ws.items}
        for label in ("E8", "E5", "E6"):
            self.assertIn(ROWS[label]["id"], ids, "no suppression of prior Maez speech")

    def test_every_maez_authored_item_carries_explicit_self_authored_standing(self):
        for label in ("E8", "E5", "E6"):
            item, line = _line_for(self.ws, ROWS[label]["id"])
            self.assertEqual(item.authorship, "mixed")
            self.assertEqual(item.maez_line_authorship, "self")
            self.assertIn("authorship:", line)
            self.assertIn("self-authored", line)
            self.assertIn("not independent evidence", line)
            self.assertIn("what the owner said", line)

    def test_recorded_ancestry_collapses_e5_into_e8s_root(self):
        e8, l8 = _line_for(self.ws, ROWS["E8"]["id"])
        e5, l5 = _line_for(self.ws, ROWS["E5"]["id"])
        self.assertEqual(e5.root_resolution, "receipt_join")
        self.assertEqual(e5.root_label, e8.local_label)
        self.assertIn(f"same root as [{e8.local_label}]", l5)
        self.assertIn("not independent corroboration", l5)
        # E8's producing turn is joinable, but none of its parents are in this set
        self.assertEqual(e8.root_resolution, "self_no_in_set_ancestor")
        self.assertEqual(e8.root_label, e8.local_label)
        self.assertNotIn("same root as", l8)

    def test_unrecorded_ancestry_is_unknown_not_independent_not_identical(self):
        e6, l6 = _line_for(self.ws, ROWS["E6"]["id"])
        self.assertEqual(e6.root_resolution, "unknown")
        self.assertIsNone(e6.root_label)
        self.assertIn("root: unknown", l6)
        self.assertNotIn("same root as", l6)

    def test_independent_evidence_is_untouched(self):
        fresh = [i for i in self.ws.items if i.source_type == "fresh_evidence"][0]
        line = fc._render_evidence_lines([fresh])[0]
        self.assertIsNone(fresh.authorship)
        self.assertNotIn("authorship:", line)
        self.assertNotIn("root:", line)
        self.assertEqual(fresh.root_resolution, "independent_by_class")

    def test_standing_summary_counts_roots_not_artifacts(self):
        s = self.ws.evidence_standing
        self.assertEqual(s["self_authored_items"], 3)
        self.assertEqual(s["collapsed_into_ancestor"], 1)   # E5 -> E8
        self.assertEqual(s["root_unknown"], 1)              # E6
        self.assertEqual(s["independent_by_class"], 1)      # the fresh item
        self.assertEqual(s["evidential_roots"], 1 + 1 + 0)  # fresh + E8 group; unknown never counted

    def test_the_instruction_explains_the_standing_only_when_present(self):
        prompt = fc._full_focused_system_prompt(self.ws, surface="telegram_surface")
        self.assertIn("authorship:", prompt)
        self.assertIn("self-authored", prompt)
        plain = _replay([], index=_index())
        self.assertIsNotNone(plain)
        self.assertNotIn("self-authored", fc._full_focused_system_prompt(plain, surface="telegram_surface"))


class ReceiptsCarryTheStanding(unittest.TestCase):
    def test_delivery_receipt_rows_and_summary(self):
        from core.routing import prompt_delivery_receipt as pdr
        ws = _replay([_recall_item("E8"), _recall_item("E5"), _recall_item("E6")])
        r = pdr.build_receipt(renderer="focused", prompt="p", components={}, delivered_items=list(ws.items),
                              undelivered_items=[], standing=ws.evidence_standing)
        by = {row.item_id: row for row in r.items}
        self.assertEqual(by[ROWS["E5"]["id"]].root_resolution, "receipt_join")
        self.assertEqual(by[ROWS["E5"]["id"]].root_id, ROWS["E8"]["id"])
        self.assertEqual(by[ROWS["E6"]["id"]].root_resolution, "unknown")
        self.assertEqual(by[ROWS["E8"]["id"]].authorship, "mixed")
        self.assertEqual(r.standing["collapsed_into_ancestor"], 1)
        d = r.as_dict()
        self.assertEqual(d["standing"]["evidential_roots"], 2)
        self.assertEqual(d["items"][0].get("authorship", "present"), d["items"][0].get("authorship", "present"))

    def test_groundedness_reports_self_only_support_without_changing_the_verdict(self):
        ws = _replay([_recall_item("E8"), _recall_item("E5"), _recall_item("E6")])
        e8 = [i for i in ws.items if i.durable_id == ROWS["E8"]["id"]][0]
        fresh = [i for i in ws.items if i.source_type == "fresh_evidence"][0]
        reply = f"I have been fine [{e8.local_label}]. Compost helps gardens [{fresh.local_label}]."
        res = fc.FocusedResult(reply=reply, cited_ids=fc.cited_labels(reply), working_set_chars=1)
        v = fc.check_groundedness(res, ws)
        self.assertEqual(v.verdict, "grounded")
        self.assertEqual(v.self_authored_only_sentences, 1)
        self.assertEqual(v.independent_roots_cited, 1)


class TheIndexIsReceiptsOnlyAndRefusesAmbiguity(unittest.TestCase):
    def test_parents_come_from_delivered_receipt_rows_only(self):
        idx = _index()
        parents = idx.parents_of(ROWS["E5"]["content_hash16"])
        self.assertIsNotNone(parents)
        self.assertIn(ROWS["E8"]["id"], parents.delivered_ids)
        self.assertNotIn("decoy-selected-not-delivered", parents.delivered_ids)
        self.assertEqual(parents.trace_id, TRACES["E5"]["trace_id"])

    def test_missing_and_ambiguous_are_none(self):
        from core.cognition.evidence_ancestry_index import TraceAncestryIndex
        self.assertIsNone(_index().parents_of(ROWS["E6"]["content_hash16"]))
        dup = {"trace_id": "x", "history_stored_text_hash": "abc", "prompt_delivery_receipts": [{"items": [{"item_id": "p", "delivered": True}]}]}
        idx = TraceAncestryIndex(rows=[dup, dict(dup, trace_id="y")])
        self.assertIsNone(idx.parents_of("abc"))


class LegacyBytesAreUnchanged(unittest.TestCase):
    def test_an_unstamped_item_renders_exactly_as_before(self):
        item = fc.EvidenceItem(local_label="E1", source_type="memory_evidence", text="plain recalled text",
                               durable_id="ch_x", origin_trust="lived")
        self.assertEqual(
            fc._render_evidence_lines([item])[0],
            "[E1] (recalled memory — past authority, not current state · origin trust: lived) plain recalled text",
        )


if __name__ == "__main__":
    unittest.main()
