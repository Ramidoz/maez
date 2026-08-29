# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""STRUCTURAL parser regression suite for the action-opportunity faculty.

Deliberately SEPARATE from the semantic benchmark
(`tests/fixtures/action_opportunity_corpus.py`). Production keeps finding
parser bugs; if those fixes were pinned in the semantic corpus, the
benchmark would drift every time and we could no longer tell a meaning
change from a punctuation change.

Nothing here tunes the classifier. Threshold, archetypes and encoder are
untouched; these pin PARSING only.

Both defects fixed here were found by live traffic, not by the corpus:
  1. U+2019 (the apostrophe every phone types) was treated as a quotation
     delimiter, so "What's new?" and "What's new?" reached opposite
     verdicts on the same sentence. The identical bug also lived in the
     negation pattern, where "don't" registered and "don't" did not.
  2. A cancellation marker escaped its span and suppressed a later real
     request: "Nah, can you check the disk?" scored +0.224 and was thrown
     away.
"""

from __future__ import annotations

import unittest

from core.dispatcher.action_opportunity import (
    SEMANTIC_MARGIN,
    VetoReason,
    classify,
    has_quoted_span,
    split_clauses,
)

CURLY = "’"   # ’  right single quotation mark
LQUOT = "“"   # “
RQUOT = "”"   # ”


class ApostrophesAreNotQuotes(unittest.TestCase):
    """An apostrophe inside a word is punctuation within a token."""

    PAIRS = [
        ("What's new?", f"What{CURLY}s new?"),
        ("I don't think so", f"I don{CURLY}t think so"),
        ("I'm curious", f"I{CURLY}m curious"),
        ("Maez's code", f"Maez{CURLY}s code"),
        ("What's new with AI? What was the latest news?",
         f"What{CURLY}s new with AI? What was the latest news?"),
        ("Don't restart anything, I'm just thinking out loud.",
         f"Don{CURLY}t restart anything, I{CURLY}m just thinking out loud."),
        ("Don't restart it - just check whether it's running.",
         f"Don{CURLY}t restart it - just check whether it{CURLY}s running."),
    ]

    def test_straight_and_curly_reach_identical_results(self):
        for straight, curly in self.PAIRS:
            a, b = classify(straight), classify(curly)
            self.assertEqual(
                (a.verdict, a.veto_reason), (b.verdict, b.veto_reason),
                f"apostrophe glyph changed the verdict: {straight!r} vs {curly!r}",
            )

    def test_a_contraction_is_not_a_quoted_span(self):
        for text in ("What's new?", f"What{CURLY}s new?", f"Maez{CURLY}s code"):
            self.assertFalse(has_quoted_span(text), text)

    def test_negation_survives_a_curly_apostrophe(self):
        """The same U+2019 defect lived in the negation pattern."""
        self.assertIs(
            classify(f"Don{CURLY}t restart anything, I{CURLY}m just thinking "
                     "out loud.").veto_reason,
            VetoReason.ACTION_NEGATED,
        )


class RealQuotationStillVetoes(unittest.TestCase):
    def test_paired_quotes_are_recognized_in_every_form(self):
        for text in (
            'You once said "check the disk" - what did you mean?',
            f"You once said {LQUOT}check the disk{RQUOT} - what did you mean?",
            "You once said 'check the disk' - what did you mean?",
        ):
            self.assertIs(
                classify(text).veto_reason, VetoReason.ACTION_QUOTED, text
            )

    def test_an_unpaired_delimiter_is_not_a_span(self):
        self.assertFalse(has_quoted_span("she said check the disk"))


class CancellationHasASpan(unittest.TestCase):
    """Cancellation silences what is cancelled — not the rest of the turn."""

    def _verdict(self, text):
        return classify(text).is_opportunity

    def test_a_marker_does_not_erase_a_later_request(self):
        self.assertTrue(
            self._verdict("Nah, can you check the disk?"),
            "the cancellation escaped its span and suppressed a real request",
        )
        self.assertTrue(
            self._verdict("Forget about the log thing, check the disk instead."),
            "cancelling an OLD task erased a NEW one",
        )
        self.assertTrue(self._verdict("No, restart it instead."))

    def test_genuine_cancellation_still_suppresses(self):
        self.assertFalse(self._verdict("Nah, I'm good."))
        self.assertFalse(self._verdict("Forget about the log thing."))

    def test_negation_still_scopes_to_its_clause(self):
        self.assertTrue(
            self._verdict("No, don't restart it - check whether it's running.")
        )
        self.assertFalse(
            self._verdict("Don't restart anything, I'm just thinking out loud.")
        )

    def test_the_cancelled_head_keeps_its_reason(self):
        clauses = split_clauses("Nah, can you check the disk?")
        self.assertGreater(len(clauses), 1, "the span was never split")


class NothingWasTuned(unittest.TestCase):
    def test_the_threshold_is_untouched(self):
        self.assertEqual(
            SEMANTIC_MARGIN, 0.05,
            "a parser repair moved the semantic threshold",
        )

    def test_no_positive_keyword_rules_were_added(self):
        """The structural layer may only VETO."""
        import inspect

        from core.dispatcher import action_opportunity as ao

        src = inspect.getsource(ao)
        self.assertNotIn("ACTION_OPPORTUNITY if", src)
        for pat in ("_NEGATION_RE", "_CANCELLED_RE", "_HYPOTHETICAL_RE",
                    "_PAIRED_QUOTE_RE"):
            self.assertIn(pat, src)


if __name__ == "__main__":
    unittest.main()
