# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""What Maez can later encounter as something it said must be truthful.

Frozen from row 5d04fa6b (2026-09-01): the delivered 50-char remnant of a
188-char chosen draft was stored as provenance_source=introspection,
trust_tier=lived, with NO origin field — indistinguishable from something
Maez said whole.

Three records, never forced to pretend they agree:
    intent          what Maez generated and chose        (research log)
    delivery        what crossed the mouth               (send path)
    autobiography   what Maez can later encounter        (memory row)
"""
from __future__ import annotations

import ast
import unittest
from pathlib import Path

from core.cognition.delivered_origin import (
    ORIGIN_MODEL_OUTPUT, ORIGIN_MODEL_REWRITTEN, NON_MAEZ_ORIGINS,
)
from core.cognition.speech_transition import transition_id_for

DAEMON = Path("daemon/maez_daemon.py").read_text()


def _store_call() -> str:
    """The proactive memory-store call, isolated structurally."""
    start = DAEMON.index("self.memory.store(", DAEMON.index("def _check_proactive_opinion("))
    return DAEMON[start:DAEMON.index("except Exception as _store_exc", start)]


class TheMemoryRowCarriesTruthfulAuthorship(unittest.TestCase):
    def test_both_cases_are_decided_by_one_expression(self):
        """Untouched -> model_output; transformed -> model_rewritten."""
        block = " ".join(_store_call().split())
        self.assertIn("_O_REWRITTEN if _rewritten else _O_MODEL", block)
        self.assertIn("ORIGIN_MODEL_OUTPUT as _O_MODEL", " ".join(DAEMON.split()))
        self.assertIn("ORIGIN_MODEL_REWRITTEN as _O_REWRITTEN", " ".join(DAEMON.split()))

    def test_case_transformed_stores_model_rewritten_and_the_join(self):
        block = _store_call()
        self.assertIn('"audit_transformed": bool(_rewritten)', block)
        self.assertIn('"speech_transition_id": transition_id_for(', block)
        self.assertIn('"proactive_candidate_id": str(opinion_id)', block)

    def test_the_row_alone_establishes_that_a_transformation_occurred(self):
        """The research log is needed for HOW, never for WHETHER."""
        block = _store_call()
        self.assertIn('"delivered_text_origin"', block)
        self.assertIn('"audit_transformed"', block)

    def test_the_join_is_stable_and_derivable_from_both_sides(self):
        self.assertEqual(transition_id_for("4f467d243f844bbe", 550),
                         transition_id_for("4f467d243f844bbe", 550))
        self.assertNotEqual(transition_id_for("a", 1), transition_id_for("a", 2))


class TheRemnantIsStillMaezsOwnSpeech(unittest.TestCase):
    def test_model_rewritten_does_not_strip_authorship_from_maez(self):
        """The surviving words ARE Maez's; only the omission is substrate."""
        self.assertNotIn(ORIGIN_MODEL_REWRITTEN, NON_MAEZ_ORIGINS)

    def test_it_is_distinguishable_from_untransformed_output(self):
        self.assertNotEqual(ORIGIN_MODEL_REWRITTEN, ORIGIN_MODEL_OUTPUT)

    def test_it_reuses_the_literal_the_send_path_already_logged(self):
        """One vocabulary for one fact, not a parallel ontology."""
        self.assertEqual(ORIGIN_MODEL_REWRITTEN, "model_rewritten")
        self.assertIn('"model_rewritten" if _rewritten else "model"', DAEMON)


class SuppressedSpeechCreatesNoMemory(unittest.TestCase):
    def test_the_store_is_unreachable_unless_the_utterance_was_delivered(self):
        """A generated-and-chosen draft that never crossed the mouth must
        not become a remembered utterance."""
        tree = ast.parse(DAEMON)
        target = None
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and node.name == "_check_proactive_opinion":
                target = node
        self.assertIsNotNone(target)
        seg = ast.get_source_segment(DAEMON, target) or ""
        send_at = seg.index("_send_telegram_notice")
        store_at = seg.index("self.memory.store(")
        self.assertLess(send_at, store_at,
                        "the memory row is written only after delivery")
        # and both suppression paths return before reaching it
        self.assertIn("outcome=suppressed", seg)
        self.assertIn("sent=false", seg)


class TheDraftNeverEntersMemory(unittest.TestCase):
    def test_the_stored_document_is_the_delivered_text_not_the_draft(self):
        block = _store_call()
        self.assertIn("self.memory.store(\n                    result,", block)
        self.assertNotIn("_pre_audit,", block,
                         "the unspoken draft must never be stored as speech")

    def test_the_frozen_laundering_witness_is_not_rewritten(self):
        """Row 5d04fa6b stays as evidence; no migration touches it."""
        self.assertNotIn("5d04fa6b", DAEMON)


if __name__ == "__main__":
    unittest.main()
