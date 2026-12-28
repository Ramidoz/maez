# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Stage 2 needs the window, not `{"window_size": 20}`.

What causes Maez to decide something is worth saying unsolicited cannot be
answered from a count. It needs which rows, of what kind, from what
provenance, at what trust, how old, and the hash of the exact block the
decision was made against.

And capturing it must not change the decision.
"""
from __future__ import annotations

import ast
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from core.cognition.proactive_context_aperture import build, sha256_hex
from core.cognition.recent_observations import (
    Observation, ObservationWindow, render_observation_window,
)

NOW = datetime(2026, 9, 1, 12, 0, tzinfo=timezone.utc)


def _obs(i, minutes_ago, **kw):
    return Observation(
        row_id=f"raw-{i}", text=f"observation {i} text",
        timestamp=NOW - timedelta(minutes=minutes_ago),
        integrity=kw.get("integrity", ""),
        source_type=kw.get("source_type", "telegram_exchange"),
        provenance_source=kw.get("provenance_source", "user_utterance"),
        trust_tier=kw.get("trust_tier", "lived"),
    )


def _window(n=20, unparseable=0):
    items = tuple(_obs(i, (n - i) * 5) for i in range(1, n + 1))
    return ObservationWindow(items=items, total_rows=44000, pool_size=200,
                             unparseable_count=unparseable)


class TheWindowIsFullyDescribed(unittest.TestCase):
    def test_members_are_ordered_and_completely_classified(self):
        w = _window()
        a = build(window=w, rendered_block=render_observation_window(w, now=NOW),
                  window_size_requested=20, now=NOW)
        self.assertEqual(a.member_count, 20)
        self.assertEqual([m.position for m in a.members], list(range(1, 21)))
        for m in a.members:
            self.assertTrue(m.row_id)
            self.assertTrue(m.source_type)
            self.assertTrue(m.provenance_source)
            self.assertTrue(m.trust_tier)
            self.assertEqual(len(m.content_sha256), 64)
            self.assertTrue(m.timestamp)
            self.assertGreaterEqual(m.age_seconds, 0)

    def test_mixed_trust_and_provenance_are_visible(self):
        items = (_obs(1, 10), _obs(2, 5, trust_tier="untrusted",
                                   provenance_source="self_web_claim",
                                   source_type="proactive_opinion"))
        w = ObservationWindow(items=items, total_rows=10, pool_size=200,
                              unparseable_count=0)
        a = build(window=w, rendered_block="x", window_size_requested=2, now=NOW)
        self.assertEqual({m.trust_tier for m in a.members}, {"lived", "untrusted"})
        self.assertIn("self_web_claim", {m.provenance_source for m in a.members})

    def test_the_decision_block_is_hashed_with_its_length(self):
        w = _window()
        block = render_observation_window(w, now=NOW)
        a = build(window=w, rendered_block=block, window_size_requested=20, now=NOW)
        self.assertEqual(a.context_block_sha256, sha256_hex(block))
        self.assertEqual(a.context_block_chars, len(block))

    def test_newest_and_oldest_carry_timestamps_and_ages(self):
        w = _window()
        a = build(window=w, rendered_block="x", window_size_requested=20, now=NOW)
        self.assertEqual(a.newest_timestamp, w.newest.timestamp.isoformat())
        self.assertEqual(a.oldest_timestamp, w.oldest.timestamp.isoformat())
        self.assertLess(a.newest_age_seconds, a.oldest_age_seconds)
        self.assertAlmostEqual(a.span_seconds, w.span_seconds())

    def test_context_observed_at_is_recorded(self):
        a = build(window=_window(), rendered_block="x",
                  window_size_requested=20, now=NOW)
        self.assertEqual(a.context_observed_at, NOW.isoformat())


class CoverageIsDeclaredNotAssumed(unittest.TestCase):
    def test_a_full_window_is_complete(self):
        a = build(window=_window(20), rendered_block="x",
                  window_size_requested=20, now=NOW)
        self.assertTrue(a.coverage_complete)

    def test_a_short_window_is_not_complete(self):
        a = build(window=_window(12), rendered_block="x",
                  window_size_requested=20, now=NOW)
        self.assertFalse(a.coverage_complete)
        self.assertEqual(a.member_count, 12)

    def test_unparseable_rows_break_completeness_even_at_full_count(self):
        a = build(window=_window(20, unparseable=3), rendered_block="x",
                  window_size_requested=20, now=NOW)
        self.assertFalse(a.coverage_complete)
        self.assertEqual(a.unparseable_count, 3)


class CapturingItChangesNothing(unittest.TestCase):
    def test_the_new_fields_do_not_alter_rendered_prompt_bytes(self):
        """The default renderer ignores type/provenance/trust."""
        bare = ObservationWindow(
            items=(Observation(row_id="r1", text="t", timestamp=NOW),),
            total_rows=1, pool_size=1, unparseable_count=0)
        for source_type in ("telegram_exchange", "proactive_opinion"):
            classified = ObservationWindow(
                items=(Observation(row_id="r1", text="t", timestamp=NOW,
                                   source_type=source_type,
                                   provenance_source="user_utterance",
                                   trust_tier="lived"),),
                total_rows=1, pool_size=1, unparseable_count=0)
            self.assertEqual(render_observation_window(bare, now=NOW),
                             render_observation_window(classified, now=NOW))

    def test_the_aperture_is_deterministic_under_replay(self):
        w = _window()
        block = render_observation_window(w, now=NOW)
        a = build(window=w, rendered_block=block, window_size_requested=20, now=NOW)
        b = build(window=w, rendered_block=block, window_size_requested=20, now=NOW)
        self.assertEqual(a.to_dict(), b.to_dict())

    def test_no_topic_or_novelty_classifier_exists(self):
        """Whether a thought echoes the last five minutes is the batch's
        question. Answering it at runtime would prejudge it and put a new
        signal inside the organism."""
        src = Path("core/cognition/proactive_context_aperture.py").read_text()
        tree = ast.parse(src)
        names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
        names |= {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
        for banned in ("similarity", "novelty", "embed", "cosine", "classify",
                       "topic", "resembles"):
            self.assertFalse(any(banned in n.lower() for n in names),
                             f"runtime {banned} scoring must not exist here")

    def test_it_imports_no_model_or_memory_path(self):
        tree = ast.parse(Path("core/cognition/proactive_context_aperture.py").read_text())
        for node in ast.walk(tree):
            mod = ""
            if isinstance(node, ast.ImportFrom):
                mod = node.module or ""
            elif isinstance(node, ast.Import):
                mod = " ".join(a.name for a in node.names)
            for forbidden in ("llm_client", "memory_manager", "chroma"):
                self.assertNotIn(forbidden, mod)

    def test_all_three_proactive_terminals_carry_the_aperture(self):
        src = Path("daemon/maez_daemon.py").read_text()
        self.assertEqual(src.count("context_aperture=_context_aperture,"), 3)
        # and it is built from the already-rendered block, not re-rendered
        i = src.index("_build_context_aperture(")
        self.assertIn("rendered_block=thoughts_text", src[i:i + 300])
        render = "thoughts_text = _render_window(_window, annotate_proactive_sent=True)"
        self.assertLess(src.index(render), i)


if __name__ == "__main__":
    unittest.main()
