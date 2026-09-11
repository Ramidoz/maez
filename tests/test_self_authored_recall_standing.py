"""Self-Authored Recall Standing (owner-authorized 2026-09-11; revised the
same day on the owner's causal-standing correction).

RED witness: the natural owner turn 2026-09-11 09:09 CDT (trace 744a99200616).
Three earlier Maez replies — E8 (2026-09-02), E5 (2026-09-03), E6 (2026-09-04)
— were delivered as `memory_evidence` with the same standing as anything else
and E8 templated the reply.

Three relations, kept apart:
  * authorship — from the row's own metadata; never from text;
  * exposure ancestry — what was DELIVERED into the cognition that produced
    the row (a delivery receipt establishes exposure, not derivation);
  * proven derivation — only a producer contract that names its source
    artifacts (e.g. a daily consolidation's `promoted_from`).
Only proven derivation collapses an item into a parent root. Exposure links
render as "produced while [E#] was in view; evidential independence not
established". No record → "exposure ancestry: unknown". Nothing here names
a phrase, a topic, or a style.
"""
from __future__ import annotations

import json
import unittest
from dataclasses import replace
from pathlib import Path

from core.routing import focused_cognition as fc

REPO = Path(__file__).resolve().parents[1]
FX = json.load((REPO / "tests" / "fixtures" / "self_authored_recall_0909.json").open(encoding="utf-8"))
ROWS = FX["rows"]
TRACES = FX["producing_traces"]
OWNER_2207 = FX["owner_turn"]["user_text"]
FRESH = "[fresh evidence]\nsearched: community gardens thrive with compost"


def _items(rows, source_type="memory_evidence"):
    from core.brain.brain_loop import recall_partitions_to_items
    return list(recall_partitions_to_items({"raw": rows}, role_source_type=source_type))


def _recall_item(label: str):
    row = ROWS[label]
    return _items([{"id": row["id"], "content": row["content"], "metadata": dict(row["metadata"])}])[0]


def _trace_row(trace_id, history_hash, delivered):
    return {
        "trace_id": trace_id, "created_at": "2026-09-01T00:00:00+00:00",
        "history_stored_text_hash": history_hash,
        "prompt_delivery_receipts": [{"items": [{"item_id": i, "delivered": True} for i in delivered]}],
        "memory_ids": ["decoy-selected-not-delivered"],
    }


def _index(extra_rows=()):
    """The two REAL producing traces (receipt rows only), injected so the
    test never reads the live trace store."""
    from core.cognition.evidence_ancestry_index import TraceAncestryIndex
    rows = [_trace_row(t["trace_id"], t["history_stored_text_hash"], t["delivered_item_ids"]) for t in TRACES.values()]
    return TraceAncestryIndex(rows=rows + list(extra_rows))


def _replay(recall_items, *, index=None, transcript=FRESH):
    return fc.assemble_working_set(
        transcript=transcript, web_context="", owner_question=OWNER_2207,
        chat_history=[], recall_items=recall_items,
        ancestry_index=index if index is not None else _index(),
    )


def _by_id(ws, durable_id):
    item = [i for i in ws.items if i.durable_id == durable_id][0]
    return item, fc._render_evidence_lines([item])[0]


def _synthetic(row_id, text, **meta):
    from core.turn_traces.trace_schema import hash_text
    row = {"id": row_id, "content": text, "metadata": meta}
    return row, hash_text(text)


class AuthorshipIsMechanical(unittest.TestCase):
    def test_classes_come_from_metadata_only(self):
        from core.cognition.evidence_standing import authorship_of
        a = authorship_of(row_type="reasoning", provenance_source="introspection", delivered_text_origin=None)
        self.assertEqual(a.kind, "self_authored")
        a = authorship_of(row_type="telegram_exchange", provenance_source="user_utterance", delivered_text_origin="model_output")
        self.assertEqual((a.kind, a.maez_line), ("mixed", "self_authored"))
        a = authorship_of(row_type="telegram_exchange", provenance_source="user_utterance", delivered_text_origin=None)
        self.assertEqual((a.kind, a.maez_line), ("mixed", "unknown"))
        a = authorship_of(row_type="telegram_exchange", provenance_source="user_utterance", delivered_text_origin="substrate_error_fallback")
        self.assertEqual((a.kind, a.maez_line), ("mixed", "substrate"))
        a = authorship_of(row_type="speaker_segment", provenance_source="user_utterance", delivered_text_origin=None)
        self.assertEqual(a.kind, "owner_authored")
        self.assertEqual(authorship_of(row_type="reddit_post", provenance_source="external_web", delivered_text_origin=None).kind, "external")
        self.assertEqual(authorship_of(row_type="core_memory", provenance_source="system", delivered_text_origin=None).kind, "covenant")
        self.assertEqual(authorship_of(row_type="daily_consolidation", provenance_source=None, delivered_text_origin=None).kind, "self_authored")
        self.assertEqual(authorship_of(row_type="telegram_exchange", provenance_source="totally_new", delivered_text_origin=None).kind, "unknown")
        self.assertIsNone(authorship_of(row_type=None, provenance_source=None, delivered_text_origin=None))

    def test_recall_items_carry_the_row_facts_they_need(self):
        item = _recall_item("E8")
        self.assertEqual(item.row_type, "telegram_exchange")
        self.assertEqual(item.delivered_text_origin, "model_output")
        self.assertEqual(item.content_hash16, ROWS["E8"]["content_hash16"])
        self.assertIsNone(item.derivation_contract)

    def test_derivation_contract_is_read_from_the_row(self):
        row, _ = _synthetic("daily-x", "**Daily** summary", type="daily_consolidation",
                            provenance_source="introspection", promoted_from="a-1,b-2, c-3")
        (item,) = _items([row])
        self.assertEqual(item.derivation_contract, "promoted_from")
        self.assertEqual(item.derivation_source_ids, ("a-1", "b-2", "c-3"))

    def test_the_organ_names_no_phrase_and_reads_no_prose(self):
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
            item, line = _by_id(self.ws, ROWS[label]["id"])
            self.assertEqual(item.authorship, "mixed")
            self.assertEqual(item.maez_line_authorship, "self_authored")
            self.assertIn("authorship:", line)
            self.assertIn("owner-authored testimony", line)
            self.assertIn("self-authored historical speech", line)
            self.assertIn("not independent evidence", line)

    def test_a_delivered_parent_is_exposure_not_derivation(self):
        e8, l8 = _by_id(self.ws, ROWS["E8"]["id"])
        e5, l5 = _by_id(self.ws, ROWS["E5"]["id"])
        self.assertEqual(e5.ancestry_resolution, "exposure_linked")
        self.assertEqual(e5.in_view_labels, (e8.local_label,))
        self.assertIn(f"produced while [{e8.local_label}] was in view; evidential independence not established", l5)
        for forbidden in ("same root", "derived from", "one evidential root"):
            self.assertNotIn(forbidden, l5)
        self.assertEqual(e5.derived_from_labels, ())
        # E8's producing turn is recorded but none of its parents are in this set
        self.assertEqual(e8.ancestry_resolution, "exposure_recorded_unlinked")
        self.assertIn("exposure ancestry: recorded; none of this set was in view", l8)

    def test_no_producing_trace_means_exposure_unknown(self):
        e6, l6 = _by_id(self.ws, ROWS["E6"]["id"])
        self.assertEqual(e6.ancestry_resolution, "exposure_unknown")
        self.assertIn("exposure ancestry: unknown", l6)
        self.assertNotIn("in view", l6)

    def test_independent_evidence_is_untouched(self):
        fresh = [i for i in self.ws.items if i.source_type == "fresh_evidence"][0]
        line = fc._render_evidence_lines([fresh])[0]
        self.assertIsNone(fresh.authorship)
        self.assertNotIn("authorship:", line)
        self.assertNotIn("ancestry", line)
        self.assertEqual(fresh.ancestry_resolution, "independent_by_class")
        self.assertEqual(line, "[E1] (observed (fresh) — current-state authority) searched: community gardens thrive with compost")

    def test_counts_are_reported_separately_never_as_one_root_total(self):
        s = self.ws.evidence_standing
        self.assertEqual(s["proven_independent_roots"], 1)
        self.assertEqual(s["self_authored_items"], 3)
        self.assertEqual(s["exposure_linked_items"], 1)       # E5 (E8 in view)
        self.assertEqual(s["proven_derivative_items"], 0)
        self.assertEqual(s["independence_unknown_items"], 2)  # E8 (unlinked), E6 (no trace)
        self.assertEqual(s["no_producing_trace_items"], 1)    # E6
        for gone in ("evidential_roots", "collapsed_into_ancestor", "self_authored_roots"):
            self.assertNotIn(gone, s)

    def test_the_instruction_explains_the_standing_only_when_present(self):
        prompt = fc._full_focused_system_prompt(self.ws, surface="telegram_surface")
        self.assertIn("records exposure only", prompt)
        self.assertIn("independence is not established", prompt)
        plain = _replay([])
        self.assertIsNotNone(plain)
        self.assertNotIn("exposure", fc._full_focused_system_prompt(plain, surface="telegram_surface"))


class Controls(unittest.TestCase):
    def test_explicit_source_id_derivation_is_proven_derivative(self):
        e8 = _recall_item("E8")
        daily, _ = _synthetic("daily-d", "**Daily** consolidation", type="daily_consolidation",
                              provenance_source="introspection", promoted_from=f"{ROWS['E8']['id']},zzz-absent")
        orphan, _ = _synthetic("daily-o", "**Daily** other", type="daily_consolidation",
                               provenance_source="introspection", promoted_from="nope-1,nope-2")
        ws = _replay([e8] + _items([daily, orphan]))
        d, ld = _by_id(ws, "daily-d")
        head, _ = _by_id(ws, ROWS["E8"]["id"])
        self.assertEqual(d.ancestry_resolution, "proven_derivative")
        self.assertEqual(d.derived_from_labels, (head.local_label,))
        self.assertEqual(d.derivation_contract, "promoted_from")
        self.assertIn(f"derived from [{head.local_label}] (contract: promoted_from); one evidential root with [{head.local_label}]", ld)
        o, lo = _by_id(ws, "daily-o")
        self.assertEqual(o.ancestry_resolution, "derivative_sources_absent")
        self.assertIn("proven derivation recorded (contract: promoted_from); sources not in this set", lo)
        s = ws.evidence_standing
        self.assertEqual(s["proven_derivative_items"], 1)
        self.assertEqual(s["exposure_linked_items"], 0)

    def test_siblings_sharing_a_parent_stay_distinct(self):
        p, _ = _synthetic("p-1", "parent reasoning", type="reasoning", provenance_source="introspection")
        a, ha = _synthetic("a-1", "reply a", type="reasoning", provenance_source="introspection")
        b, hb = _synthetic("b-1", "reply b", type="reasoning", provenance_source="introspection")
        idx = _index([_trace_row("ta", ha, ["p-1", "other"]), _trace_row("tb", hb, ["p-1"])])
        ws = _replay(_items([p, a, b]), index=idx)
        pa, _ = _by_id(ws, "p-1"); ia, la = _by_id(ws, "a-1"); ib, lb = _by_id(ws, "b-1")
        self.assertEqual(ia.ancestry_resolution, "exposure_linked")
        self.assertEqual(ib.ancestry_resolution, "exposure_linked")
        self.assertEqual(ia.in_view_labels, (pa.local_label,))
        self.assertEqual(ib.in_view_labels, (pa.local_label,))
        self.assertNotIn(f"[{ib.local_label}]", la)
        self.assertNotIn(f"[{ia.local_label}]", lb)
        self.assertEqual(pa.ancestry_resolution, "exposure_unknown")
        self.assertEqual(ws.evidence_standing["exposure_linked_items"], 2)
        self.assertEqual(ws.evidence_standing["proven_derivative_items"], 0)

    def test_owner_authored_and_external_rows_are_not_self(self):
        o, _ = _synthetic("o-1", "the owner said x", type="speaker_segment", provenance_source="user_utterance")
        w, _ = _synthetic("w-1", "web page text", type="reddit_post", provenance_source="external_web", trust_tier="untrusted")
        ws = _replay(_items([o, w]))
        io_, lo = _by_id(ws, "o-1"); iw, lw = _by_id(ws, "w-1")
        self.assertEqual(io_.authorship, "owner_authored")
        self.assertIn("authorship: owner-authored testimony", lo)
        self.assertEqual(io_.ancestry_resolution, "independent_by_class")
        self.assertEqual(iw.authorship, "external")
        self.assertNotIn("authorship:", lw)   # already carried by the origin-trust label
        self.assertEqual(iw.ancestry_resolution, "independent_by_class")
        self.assertEqual(ws.evidence_standing["proven_independent_roots"], 3)  # fresh + owner + web

    def test_model_visible_delta_is_only_standing_language(self):
        ws = _replay([_recall_item("E8"), _recall_item("E5"), _recall_item("E6")])
        for item in ws.items:
            after = fc._render_evidence_lines([item])[0]
            bare = replace(item, authorship=None, maez_line_authorship=None, ancestry_resolution=None,
                           in_view_labels=(), derived_from_labels=(), derivation_contract=None)
            before = fc._render_evidence_lines([bare])[0]
            seg = fc._standing_segment(item)
            self.assertEqual(after.replace(seg, "", 1), before)


class ReceiptsCarryTheStanding(unittest.TestCase):
    def test_delivery_receipt_rows_and_summary(self):
        from core.routing import prompt_delivery_receipt as pdr
        ws = _replay([_recall_item("E8"), _recall_item("E5"), _recall_item("E6")])
        r = pdr.build_receipt(renderer="focused", prompt="p", components={}, delivered_items=list(ws.items),
                              undelivered_items=[], standing=ws.evidence_standing)
        by = {row.item_id: row for row in r.items}
        self.assertEqual(by[ROWS["E5"]["id"]].ancestry_resolution, "exposure_linked")
        self.assertEqual(by[ROWS["E5"]["id"]].in_view_ids, (ROWS["E8"]["id"],))
        self.assertEqual(by[ROWS["E5"]["id"]].derived_from_ids, ())
        self.assertEqual(by[ROWS["E6"]["id"]].ancestry_resolution, "exposure_unknown")
        self.assertEqual(by[ROWS["E8"]["id"]].authorship, "mixed")
        self.assertEqual(by[ROWS["E8"]["id"]].maez_line_authorship, "self_authored")
        d = r.as_dict()
        self.assertEqual(d["standing"]["exposure_linked_items"], 1)
        self.assertEqual(d["standing"]["independence_unknown_items"], 2)
        self.assertNotIn("evidential_roots", d["standing"])

    def test_groundedness_labels_independence_not_established_without_changing_the_verdict(self):
        ws = _replay([_recall_item("E8"), _recall_item("E5"), _recall_item("E6")])
        e8 = [i for i in ws.items if i.durable_id == ROWS["E8"]["id"]][0]
        fresh = [i for i in ws.items if i.source_type == "fresh_evidence"][0]
        reply = f"I have been fine [{e8.local_label}]. Compost helps gardens [{fresh.local_label}]."
        res = fc.FocusedResult(reply=reply, cited_ids=fc.cited_labels(reply), working_set_chars=1)
        v = fc.check_groundedness(res, ws)
        self.assertEqual(v.verdict, "grounded")
        self.assertEqual(v.independence_not_established_sentences, 1)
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
        dup = _trace_row("x", "abc", ["p"])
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
