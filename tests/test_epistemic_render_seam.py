# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""A memory record states what kind of record it is.

THE DEFECT (confirmed 2026-09-03, dreams #137-141)

    Across 12h44m of owner silence, Maez's own inferences became durable
    rows, returned as dream input, and were elaborated into a story about
    the owner's body. Nothing marked them: trust_tier reads `lived` for
    BOTH an owner utterance and Maez's own speculation, and the dream
    prompt rendered bare content under the framing "observations you've
    had about his work". Nine apparent supports, one lived root.

Checks P1-P7.
"""
from __future__ import annotations

import ast
import unittest
from pathlib import Path

from memory.memory_manager import epistemic_label, render_memory_records


class TheLabelStatesStoredFactsOnly(unittest.TestCase):
    def test_p2_stored_values_are_rendered_verbatim(self):
        label = epistemic_label({
            "type": "proactive_opinion",
            "provenance_source": "introspection",
            "trust_tier": "lived",
        })
        # Authorship Continuity Pass (2026-09-05): the label gained a
        # fourth stored field. `provenance_source` says what KIND of
        # material a record is and never said who wrote it, so a
        # substrate-composed row and a Maez-composed row both rendered
        # `provenance=introspection` and arrived here identical.
        self.assertEqual(
            label,
            "type=proactive_opinion provenance=introspection trust=lived "
            "authorship=unknown",
        )

    def test_p2_no_interpretation_is_added(self):
        """A renderer that interprets is a renderer that can be wrong."""
        label = epistemic_label({
            "type": "proactive_opinion",
            "provenance_source": "introspection",
            "trust_tier": "lived",
        })
        # Whole words, not substrings: the stored value `unknown` contains
        # "own" and is a recorded fact, not a gloss. Substring matching
        # would fail the label for saying exactly what the row says.
        import re as _re

        words = set(_re.findall(r"[a-z_]+", label.lower()))
        for gloss in ("maez", "own", "inference", "unverified", "speculation"):
            self.assertNotIn(gloss, words)

    def test_p3_absent_metadata_renders_unknown_and_is_never_guessed(self):
        """73.5% of the archive has no provenance — this is the common case."""
        for meta in (None, {}, {"type": ""}, {"trust_tier": "   "}):
            with self.subTest(meta=meta):
                label = epistemic_label(meta)
                self.assertIn("provenance=unknown", label)
                self.assertIn("trust=unknown", label)

    def test_the_two_origins_are_now_distinguishable(self):
        owner = epistemic_label({"type": "telegram_exchange",
                                 "provenance_source": "user_utterance",
                                 "trust_tier": "lived"})
        mine = epistemic_label({"type": "proactive_opinion",
                                "provenance_source": "introspection",
                                "trust_tier": "lived"})
        self.assertNotEqual(owner, mine, "trust_tier alone cannot separate them")
        self.assertIn("user_utterance", owner)
        self.assertIn("introspection", mine)


class TheRendererIsCanonical(unittest.TestCase):
    def test_p1_consumers_call_the_shared_renderer(self):
        for path in ("core/evolution/dream_state.py", "skills/telegram_public.py"):
            src = Path(path).read_text(encoding="utf-8")
            self.assertIn("render_memory_records", src, f"{path} must call it")

    def test_p5_neither_seam_renders_bare_content_any_more(self):
        for path, banned in (
            ("core/evolution/dream_state.py", 'f"- {d[:300]}"'),
            ("skills/telegram_public.py", 'f"- {m}"'),
        ):
            src = Path(path).read_text(encoding="utf-8")
            self.assertNotIn(banned, src, f"{path} still renders bare content")

    def test_p6_order_and_membership_are_untouched(self):
        docs = ["a", "b", "c"]
        out = render_memory_records(docs, [None, None, None]).splitlines()
        self.assertEqual(len(out), 3, "nothing is filtered")
        self.assertTrue(out[0].endswith("a"))
        self.assertTrue(out[2].endswith("c"), "nothing is reordered")

    def test_p6_the_renderer_cannot_filter_or_rank(self):
        tree = ast.parse(Path("memory/memory_manager.py").read_text(encoding="utf-8"))
        fn = next(n for n in ast.walk(tree)
                  if isinstance(n, ast.FunctionDef) and n.name == "render_memory_records")
        calls = {(getattr(c.func, "id", None) or getattr(c.func, "attr", None))
                 for c in ast.walk(fn) if isinstance(c, ast.Call)}
        for banned in ("sorted", "sort", "filter", "rank"):
            self.assertNotIn(banned, calls, "rendering must not reorder or drop")

    def test_a_missing_metadata_list_still_renders_every_record(self):
        out = render_memory_records(["x", "y"], None).splitlines()
        self.assertEqual(len(out), 2)
        self.assertTrue(all("unknown" in line for line in out))


class TheFramingNoLongerCallsInferenceObservation(unittest.TestCase):
    def test_p4_the_dream_prompt_drops_observations_youve_had(self):
        tree = ast.parse(Path("core/evolution/dream_state.py").read_text(encoding="utf-8"))
        literals = " ".join(
            n.value for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, str)
        ).lower()
        self.assertNotIn("observations you've had", literals)
        self.assertIn("recent memory records", literals)

    def test_the_framing_says_records_may_be_maez_s_own(self):
        tree = ast.parse(Path("core/evolution/dream_state.py").read_text(encoding="utf-8"))
        literals = " ".join(
            n.value for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, str)
        ).lower()
        self.assertIn("your own earlier", literals)
        self.assertIn("no recorded provenance", literals)


class NothingElseChanged(unittest.TestCase):
    def test_no_proactive_exclusion_was_added(self):
        src = Path("core/evolution/dream_state.py").read_text(encoding="utf-8")
        for banned in ("proactive_opinion'", 'proactive_opinion"'):
            self.assertNotIn(
                banned, src,
                "dreams must not start filtering their own inputs",
            )


if __name__ == "__main__":
    unittest.main()
