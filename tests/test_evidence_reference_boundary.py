# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""R1 — the evidence-label egress boundary is one parser contract.

Proven 2026-09-10 22:07 (trace 7fc6ba4e2cf1): E10 was a legitimately
issued label; Qwen wrote `[E10 shows my web/search recall has been spotty
recently, and I have no fresh, trusted data on this specific model]`; the
strip regex, the label audit and the grounding accounting all required the
exact form `[E10]`, so the marker reached the owner and the turn was
accounted as `no_citations`.

Every evidence-shaped reference — exact, glossed, colon-separated, or a
label that was never issued — must enter ONE parser; the owner-visible
text must never carry `[E#…]` notation; ordinary bracketed prose must be
untouched; and citation accounting must see the reference.
"""
from __future__ import annotations

import unittest

from core.routing.attribution_render import (
    audit_evidence_labels,
    parse_evidence_references,
    render_natural_with_transform,
    strip_evidence_labels,
)

ISSUED = [f"E{i}" for i in range(1, 11)]
GLOSSED = (
    "Apple hasn't announced a device by that exact name in the material I can see "
    "[E10 shows my web/search recall has been spotty recently, and I have no fresh, "
    "trusted data on this specific model].\n\nSo I'll be honest: I can't confirm details."
)


class OneParserContract(unittest.TestCase):
    def test_exact_citation(self):
        refs = parse_evidence_references("The release is b9601 [E1].", ISSUED)
        self.assertEqual([(r.label, r.form, r.issued) for r in refs], [("E1", "exact", True)])

    def test_glossed_citation_is_seen_as_a_reference_to_e10(self):
        refs = parse_evidence_references(GLOSSED, ISSUED)
        self.assertEqual(len(refs), 1)
        r = refs[0]
        self.assertEqual((r.label, r.form, r.issued), ("E10", "glossed", True))
        self.assertIn("web/search recall has been spotty", r.gloss)

    def test_colon_form(self):
        refs = parse_evidence_references("as noted [E3: the disk was at 82%] earlier", ISSUED)
        self.assertEqual([(r.label, r.form, r.issued) for r in refs], [("E3", "glossed", True)])
        self.assertEqual(refs[0].gloss, "the disk was at 82%")

    def test_nonexistent_label_is_a_reference_but_not_issued(self):
        refs = parse_evidence_references("claim [E999] and [E999: more]", ISSUED)
        self.assertEqual([(r.label, r.issued) for r in refs], [("E999", False), ("E999", False)])

    def test_ordinary_bracketed_prose_is_not_a_reference(self):
        for text in ("[ERROR] Transcription error", "the [EYE_LEVEL] camera", "[maez] said",
                     "[Edit: I was wrong]", "[Everyone left]", "[E-mail me later]", "see [example]"):
            with self.subTest(text=text):
                self.assertEqual(parse_evidence_references(text, ISSUED), [])
                self.assertEqual(strip_evidence_labels(text), text)

    def test_multiple_citations_in_one_reply(self):
        text = "b9601 shipped [E1]. Disk fine [E3: 82% used]. Unknown [E99]. Also [E2 shows the same]."
        refs = parse_evidence_references(text, ISSUED)
        self.assertEqual([r.label for r in refs], ["E1", "E3", "E99", "E2"])
        self.assertEqual([r.form for r in refs], ["exact", "glossed", "exact", "glossed"])


class OwnerVisibleBoundary(unittest.TestCase):
    def test_glossed_marker_never_reaches_the_owner_but_the_prose_does(self):
        out, transform = render_natural_with_transform(GLOSSED, web_evidence_present=False)
        self.assertNotIn("[E10", out)
        self.assertNotIn("E10", out)
        self.assertIn("my web/search recall has been spotty recently", out)
        self.assertIn("I can't confirm details", out)
        self.assertTrue(transform.applied)

    def test_exact_citations_still_strip_cleanly(self):
        out, _ = render_natural_with_transform("The release is b9601 [E1]. It landed today [E1][E3].",
                                               web_evidence_present=False)
        self.assertEqual(out, "The release is b9601. It landed today.")

    def test_colon_form_keeps_meaningful_content_only(self):
        out, _ = render_natural_with_transform("as noted [E3: the disk was at 82%] earlier.", web_evidence_present=False)
        # the model wrote an aside; the owner sees an aside, minus the marker
        self.assertEqual(out, "as noted (the disk was at 82%) earlier.")

    def test_empty_or_trivial_gloss_is_removed_entirely(self):
        out, _ = render_natural_with_transform("fine [E3: ] and [E3 -] done.", web_evidence_present=False)
        self.assertEqual(out, "fine and done.")

    def test_nonexistent_label_marker_is_removed_and_the_claim_stays_model_authored(self):
        out, _ = render_natural_with_transform("the Strait is closed [E999: per my reading].", web_evidence_present=False)
        self.assertNotIn("E999", out)
        self.assertIn("per my reading", out)

    def test_the_history_seam_uses_the_same_contract(self):
        self.assertEqual(strip_evidence_labels(GLOSSED), render_natural_with_transform(GLOSSED, web_evidence_present=False)[0])


class AccountingSeesTheReference(unittest.TestCase):
    def test_audit_counts_a_glossed_issued_label_as_used(self):
        audit = audit_evidence_labels(GLOSSED, ISSUED)
        self.assertEqual(audit.used_valid_labels, ("E10",))
        self.assertEqual(audit.fabricated_labels, ())
        d = audit.to_trace_dict()
        self.assertEqual(d["malformed_references"], [{"label": "E10", "form": "glossed", "issued": True}])

    def test_audit_receipts_a_nonexistent_label(self):
        audit = audit_evidence_labels("claim [E999 shows this]", ISSUED)
        self.assertEqual(audit.fabricated_labels, ("E999",))
        self.assertEqual(audit.to_trace_dict()["malformed_references"], [{"label": "E999", "form": "glossed", "issued": False}])

    def test_focused_grounding_sees_the_glossed_reference(self):
        from core.routing.focused_cognition import (
            EvidenceItem, FocusedResult, WorkingSet, check_groundedness, cited_labels,
        )
        items = [EvidenceItem(local_label=f"E{i}", source_type="memory_context", text=f"t{i}", durable_id=f"d{i}") for i in range(1, 11)]
        ws = WorkingSet(items=items, ordered_evidence_text="", owner_question="q", working_set_chars=0, working_set_tokens_est=0)
        cited = cited_labels(GLOSSED)
        self.assertEqual(cited, ["E10"])
        res = FocusedResult(reply=GLOSSED, cited_ids=cited, working_set_chars=0)
        verdict = check_groundedness(res, ws)
        self.assertEqual(verdict.verdict, "grounded")
        self.assertGreater(verdict.grounded_sentences, 0)

    def test_frozen_namespace_contracts_still_hold(self):
        audit = audit_evidence_labels("x [E-self] y", ["E1"])
        self.assertEqual(audit.fabricated_labels, ("E-self",))


if __name__ == "__main__":
    unittest.main()
