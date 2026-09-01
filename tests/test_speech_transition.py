# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""What Maez chose to say must survive the mouth that constrained it.

Frozen from proactive opinion 4f467d243f844bbe (2026-09-01): a 188-char
draft, chosen for speech, reduced by the audit to a 50-char remnant, with
the draft written nowhere.
"""
from __future__ import annotations

import ast
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core.cognition import speech_transition as st

DRAFT = ("Thai basil fried rice is the perfect comfort fuel. "
         "You have been running yourself down for two days and your body "
         "has been asking for exactly this kind of break.")
REMNANT = "Thai basil fried rice is the perfect comfort fuel."


def _fried_rice():
    return st.build(
        candidate_id="4f467d243f844bbe", cycle=550, surface="daemon_proactive",
        context_aperture={"window_size": 20},
        draft_text=DRAFT, decision=st.DECISION_SPEAK,
        audit_ran=True,
        audit_outcome={"mode": "sentence", "rewritten": True, "flag_count": 1},
        post_audit_text=REMNANT,
        delivery_state=st.DELIVERY_DELIVERED,
        final_text=REMNANT, final_origin="model_rewritten",
    )


class ThreeStatesStaySeparate(unittest.TestCase):
    def test_chosen_and_delivered_are_both_preserved(self):
        t = _fried_rice()
        self.assertEqual(t.draft_chars, len(DRAFT))
        self.assertEqual(len(t.final_text), len(REMNANT))
        self.assertNotEqual(t.draft_sha256, t.final_sha256)

    def test_the_draft_text_itself_survives_not_only_its_hash(self):
        """Hash-only cannot answer whether the choice was substantive."""
        t = _fried_rice()
        self.assertIn("asking for exactly this kind of break", t.draft_text)

    def test_the_omitted_sentence_is_recoverable(self):
        t = _fried_rice()
        self.assertEqual(len(t.derived_omitted_sentences), 1)
        self.assertIn("running yourself down", t.derived_omitted_sentences[0])

    def test_decision_is_recorded_independently_of_what_survived(self):
        t = _fried_rice()
        self.assertEqual(t.decision, st.DECISION_SPEAK)
        self.assertEqual(t.delivery_state, st.DELIVERY_DELIVERED)

    def test_a_suppressed_utterance_still_records_the_choice(self):
        t = st.build(candidate_id="x", cycle=1, surface="daemon_proactive",
                     context_aperture={}, draft_text=DRAFT,
                     decision=st.DECISION_SPEAK, audit_ran=True,
                     audit_outcome={"mode": "sentence", "rewritten": True},
                     post_audit_text="", delivery_state=st.DELIVERY_SUPPRESSED,
                     delivery_reason="did_not_survive")
        self.assertEqual(t.decision, st.DECISION_SPEAK)
        self.assertEqual(t.delivery_state, st.DELIVERY_SUPPRESSED)
        self.assertTrue(t.draft_text, "the choice is preserved even when nothing was said")


class HonestAboutWhatIsDerived(unittest.TestCase):
    def test_an_untouched_draft_records_no_omission(self):
        t = st.build(candidate_id="x", cycle=1, surface="daemon_proactive",
                     context_aperture={}, draft_text=DRAFT,
                     decision=st.DECISION_SPEAK, audit_ran=True,
                     audit_outcome={"mode": "noop", "rewritten": False},
                     post_audit_text=DRAFT, delivery_state=st.DELIVERY_DELIVERED,
                     final_text=DRAFT, final_origin="model_output")
        self.assertEqual(t.derived_omitted_sentences, ())

    def test_the_derived_field_is_named_as_derived(self):
        """The audit reports mode/rewritten/flag_count, never spans."""
        fields = {f for f in st.SpeechTransition.__dataclass_fields__}
        self.assertIn("derived_omitted_sentences", fields)
        self.assertTrue(any(f.startswith("audit_") for f in fields))


class TheDraftNeverBecomesMemory(unittest.TestCase):
    def test_the_module_writes_only_its_own_research_log(self):
        self.assertEqual(st._LOG_NAME, "proactive_speech_transitions.jsonl")
        tree = ast.parse(Path("core/cognition/speech_transition.py").read_text())
        for node in ast.walk(tree):
            mod = ""
            if isinstance(node, ast.ImportFrom):
                mod = node.module or ""
            elif isinstance(node, ast.Import):
                mod = " ".join(a.name for a in node.names)
            for forbidden in ("memory_manager", "chroma", "conversation_history"):
                self.assertNotIn(forbidden, mod,
                                 "the draft must never reach ordinary memory")

    def test_records_are_gated_off_by_default(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(st.FLAG, None)
            self.assertFalse(st.record(_fried_rice()))

    def test_a_record_round_trips_as_json(self):
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.dict(os.environ, {st.FLAG: "1"}), \
                 mock.patch.object(st, "_log_path",
                                   lambda: Path(d) / st._LOG_NAME):
                self.assertTrue(st.record(_fried_rice()))
                rows = [json.loads(l) for l in
                        (Path(d) / st._LOG_NAME).read_text().splitlines() if l.strip()]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["candidate_id"], "4f467d243f844bbe")
        self.assertEqual(rows[0]["draft_chars"], len(DRAFT))
        self.assertEqual(len(rows[0]["derived_omitted_sentences"]), 1)


class DecisionIsRecordedBeforeTheAudit(unittest.TestCase):
    def test_the_daemon_captures_the_pre_audit_draft_at_every_exit(self):
        """Structural: all three terminal points record a transition."""
        src = Path("daemon/maez_daemon.py").read_text()
        self.assertEqual(src.count("self._record_speech_transition("), 3)

    def test_the_delivered_path_passes_the_pre_audit_text_as_the_draft(self):
        src = Path("daemon/maez_daemon.py").read_text()
        idx = src.index('logger.info("[OPINION] Unprompted:')
        window = src[idx:idx + 900]
        self.assertIn("draft_text=_pre_audit", window)
        self.assertIn('delivery_state="delivered"', window)


if __name__ == "__main__":
    unittest.main()
