# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""The substrate may constrain what reaches the owner.

It may not retroactively become the author of what Maez remembers itself
saying.

Frozen from the live defect of 2026-09-01, trace 521ea6ce1184d5842403a0c6:
a web search injected three results that outranked the dialogue actually
grounding the reply; Maez cited them; the support gate appended
"I couldn't confirm this from the source I cited." three times; and the
composite was stored as `model_output` — Maez's own remembered speech.
"""
from __future__ import annotations

import hashlib
import unittest

from core.cognition import grounding_shadow as gs
from core.cognition.delivered_origin import (
    ORIGIN_MODEL_OUTPUT,
    ORIGIN_MODEL_OUTPUT_WITH_SUBSTRATE_SUPPORT,
    NON_MAEZ_ORIGINS,
)
from core.cognition.support_verifier import UNSUPPORTED
from daemon.maez_daemon import decide_turn_storage

CAVEAT = "I couldn't confirm this from the source I cited."

# The shape of the frozen turn: conversational sentences citing web
# evidence that does not support them.
RAW_DRAFT = (
    "Thai basil fried rice — that's the move. "
    "It tracks perfectly with the treat yourself energy from earlier [E1]. "
    "You've been running on a headache and lying on the couch [E2]. "
    "Enjoy it [E3]. "
    "You earned the break."
)
EVIDENCE = {"E1": "Thai basil fried rice recipe with holy basil",
            "E2": "Best fried rice restaurants near you",
            "E3": "How to make jasmine rice"}


class _AlwaysUnsupported:
    def support(self, combined, sentence, timeout_s):
        return UNSUPPORTED, 0.02, 0.01


def _gate():
    return gs.apply_support_gate(
        RAW_DRAFT, EVIDENCE, _AlwaysUnsupported(),
        surface="telegram_surface", shadow_id="s", ts=0, boot_id=None,
    )


class TheGateReportsItsOwnAuthorship(unittest.TestCase):
    def test_changed_output_is_true_when_the_substrate_wrote(self):
        o = _gate()
        self.assertTrue(o.changed_output)
        self.assertEqual(len(o.interventions), 3)

    def test_raw_and_final_are_both_hashed(self):
        o = _gate()
        self.assertEqual(o.raw_sha256,
                         hashlib.sha256(RAW_DRAFT.encode()).hexdigest())
        self.assertEqual(o.final_sha256,
                         hashlib.sha256(o.gated_marked_draft.encode()).hexdigest())
        self.assertNotEqual(o.raw_sha256, o.final_sha256)

    def test_each_span_slices_exactly_to_the_substrate_sentence(self):
        """Offsets, not string search — the gate knows where it wrote."""
        o = _gate()
        for iv in o.interventions:
            self.assertEqual(
                o.gated_marked_draft[iv.span_start:iv.span_end], iv.inserted_text)
            self.assertEqual(iv.inserted_text, CAVEAT)
            self.assertEqual(iv.verdict, UNSUPPORTED)
            self.assertEqual(iv.reason, "cited_support")
            self.assertTrue(iv.cited_evidence_ids)

    def test_an_untouched_draft_reports_no_intervention(self):
        class _Supported:
            def support(self, combined, sentence, timeout_s):
                return "SUPPORTED", 0.99, 0.01
        o = gs.apply_support_gate(
            RAW_DRAFT, EVIDENCE, _Supported(),
            surface="telegram_surface", shadow_id="s", ts=0, boot_id=None)
        self.assertFalse(o.changed_output)
        self.assertEqual(o.interventions, ())
        self.assertEqual(o.raw_sha256, o.final_sha256)


class HistoryKeepsMaezsOwnWords(unittest.TestCase):
    """The defect: the composite was stored as Maez-authored speech."""

    def test_the_stored_utterance_excludes_every_substrate_sentence(self):
        o = _gate()
        # what the daemon now does when changed_output is true
        specs = decide_turn_storage(
            source="telegram_surface", text="I got thai basil fried rice.",
            reply=o.raw_text, web_grounded=False, hygiene_enabled=False,
            delivered_text_origin=ORIGIN_MODEL_OUTPUT,
        )
        for spec in specs:
            self.assertNotIn(CAVEAT, spec.content,
                             "a substrate sentence must never be stored as Maez speech")
        self.assertIn("that's the move", specs[0].content)

    def test_the_pre_repair_behaviour_is_what_this_prevents(self):
        """Storing the gated composite would put the caveat in history."""
        o = _gate()
        specs = decide_turn_storage(
            source="telegram_surface", text="I got thai basil fried rice.",
            reply=o.gated_marked_draft, web_grounded=False, hygiene_enabled=False,
            delivered_text_origin=ORIGIN_MODEL_OUTPUT,
        )
        self.assertIn(CAVEAT, specs[0].content,
                      "this is the frozen defect, kept as the contrast case")


class TheCompositeOriginIsTruthfulWithoutStrippingMaez(unittest.TestCase):
    def test_delivery_is_no_longer_claimed_to_be_purely_model_output(self):
        self.assertNotEqual(ORIGIN_MODEL_OUTPUT_WITH_SUBSTRATE_SUPPORT,
                            ORIGIN_MODEL_OUTPUT)

    def test_the_composite_does_not_strip_authorship_from_maez(self):
        """The inverse error: marking a co-authored text wholly non-Maez."""
        self.assertNotIn(ORIGIN_MODEL_OUTPUT_WITH_SUBSTRATE_SUPPORT,
                         NON_MAEZ_ORIGINS)


class NothingElseWasTouched(unittest.TestCase):
    def test_the_caveat_wording_is_unchanged(self):
        rec = {"mode": "cited_support", "verdict": UNSUPPORTED}
        self.assertEqual(gs._caveat_for(rec), CAVEAT)

    def test_the_delivered_text_still_contains_the_caveats(self):
        """Rendering policy is out of scope; the owner still sees them."""
        o = _gate()
        self.assertEqual(o.gated_marked_draft.count(CAVEAT), 3)


if __name__ == "__main__":
    unittest.main()
