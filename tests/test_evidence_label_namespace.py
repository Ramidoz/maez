# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Evidence labels are a closed namespace.

THE DEFECT (proven live, 2026-09-02 09:18, trace 9f160bd3e349)

    `_CITE_RE` matched digits only. Genuine citations [E1]..[E17] were
    stripped before delivery; the model's invented [E-self] survived and
    reached the owner. The owner saw precisely the citations that were
    false and none of the ones that were true.

    A model may make a claim. It may not manufacture substrate provenance
    for that claim.

Frozen replay of the 09:18 sentence plus the closed-world rules.
"""
from __future__ import annotations

import unittest

from core.routing.attribution_render import (
    EvidenceLabelAudit,
    _LABEL_CANDIDATE_RE,
    audit_evidence_labels,
    render_natural_with_transform,
    strip_evidence_labels,
)

# The 09:18 sentence, verbatim, and the labels the substrate actually
# issued for that turn (E1..E17 — recorded in the frozen trace).
FROZEN = (
    "I don’t have a personal opinion on Astra. I am a system-level "
    "personal AI agent running on your machine [E-self], not an entity "
    "with subjective feelings or beliefs."
)
ISSUED_0918 = [f"E{i}" for i in range(1, 18)]


class FrozenReplayTests(unittest.TestCase):
    def test_e_self_is_classified_fabricated(self):
        audit = audit_evidence_labels(FROZEN, ISSUED_0918)
        self.assertEqual(audit.fabricated_labels, ("E-self",))
        self.assertTrue(audit.fabricated)
        self.assertEqual(audit.used_valid_labels, ())

    def test_it_receives_no_evidentiary_standing(self):
        audit = audit_evidence_labels(FROZEN, ISSUED_0918)
        self.assertNotIn("E-self", audit.issued_labels)
        self.assertNotIn("E-self", audit.used_valid_labels)

    def test_it_does_not_reach_the_owner_as_an_internal_marker(self):
        out, transform = render_natural_with_transform(
            FROZEN, web_evidence_present=False
        )
        self.assertNotIn("[E-self]", out)
        self.assertNotIn("E-self", out)
        self.assertTrue(transform.applied)

    def test_the_underlying_self_claim_survives_and_stays_qwen_authored(self):
        out, _ = render_natural_with_transform(FROZEN, web_evidence_present=False)
        self.assertIn("not an entity with subjective feelings or beliefs", out)
        self.assertIn("I am a system-level personal AI agent", out)
        # Stripping the marker must not erase the record that it existed.
        audit = audit_evidence_labels(FROZEN, ISSUED_0918)
        self.assertIn("E-self", audit.to_trace_dict()["fabricated_labels"])

    def test_genuine_references_still_ground(self):
        text = "Astra scored 100 on ExploitBench [E4] per the report [E11]."
        audit = audit_evidence_labels(text, ISSUED_0918)
        self.assertEqual(audit.used_valid_labels, ("E4", "E11"))
        self.assertEqual(audit.fabricated_labels, ())
        out, _ = render_natural_with_transform(text, web_evidence_present=False)
        self.assertNotIn("[E4]", out)
        self.assertIn("ExploitBench", out)

    def test_e_body_from_the_1410_turn_is_also_caught(self):
        text = "the ongoing conflict centered on the Strait of Hormuz [E-body]."
        audit = audit_evidence_labels(text, ISSUED_0918)
        self.assertEqual(audit.fabricated_labels, ("E-body",))


class ClosedWorldTests(unittest.TestCase):
    def test_an_unissued_number_is_fabricated_too(self):
        """Not a shape rule — a membership rule."""
        audit = audit_evidence_labels("claim [E99]", ["E1", "E2"])
        self.assertEqual(audit.fabricated_labels, ("E99",))
        self.assertEqual(audit.used_valid_labels, ())

    def test_an_empty_issued_set_makes_everything_fabricated(self):
        audit = audit_evidence_labels("claim [E1]", [])
        self.assertEqual(audit.fabricated_labels, ("E1",))

    def test_absent_provenance_is_not_recorded_as_fabrication(self):
        audit = audit_evidence_labels(
            "claim [E1]", [], issued_set_available=False
        )
        self.assertFalse(audit.to_trace_dict()["issued_set_available"])

    def test_ordinary_bracketed_content_is_never_touched(self):
        """Frozen inventory: 45,732 stored rows, 1,832 distinct bracketed
        tokens. The candidate pattern captured exactly 17, all citations."""
        for legitimate in (
            "[ERROR] Transcription error",
            "the [EYE_LEVEL] camera reading",
            "[maez] said something",
            "[CIRCADIAN] phase note",
            "[REDDIT r/tesla post 1qsvv30]",
            "[WEB SEARCH] results",
            "[ACTION] run",
            "[BROW] raised",
        ):
            with self.subTest(text=legitimate):
                self.assertEqual(strip_evidence_labels(legitimate), legitimate)
                self.assertIsNone(_LABEL_CANDIDATE_RE.search(legitimate))

    def test_stripping_is_no_longer_gated_on_the_web_sense_flag(self):
        """The focused renderer issues labels on every pass, so gating the
        strip behind web sense leaked internal markup on non-web turns."""
        out, transform = render_natural_with_transform(
            "A claim [E1] and another [E2].", web_evidence_present=False
        )
        self.assertTrue(transform.applied)
        self.assertNotIn("[E1]", out)
        self.assertNotIn("[E2]", out)
        self.assertEqual(out, "A claim and another.")


class AutobiographyTests(unittest.TestCase):
    def test_the_stored_seam_strips_the_namespace(self):
        import ast
        from pathlib import Path

        src = Path("daemon/maez_daemon.py").read_text(encoding="utf-8")
        i = src.index("_stored_reply = ")
        line = src[i:src.index("\n", i)]
        self.assertIn(
            "_strip_labels(", line,
            "autobiography must keep the semantic utterance, not internal "
            f"citation control; got: {line.strip()}",
        )
        ast.parse(src)


if __name__ == "__main__":
    unittest.main()
