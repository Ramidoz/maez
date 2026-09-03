# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""When a memory happened, and why it was retrieved, are different axes.

THE DEFECT (graded D, 2026-09-02, trace 96bea37c0f8f)

    `temporal_provenance` answers WHY a memory matched a temporal query
    and is populated only on a date-cued retrieval. The focused path —
    live on 24 of 24 owner turns — therefore delivered memory content
    with no age, no timestamp and an empty date field on every ordinary
    question. Maez revived a weeks-old gym thread as if current and had
    nothing in its aperture to know otherwise.

    Meanwhile format_for_prompt_with_receipt wraps every chunk in a
    <RECALLED age=... date=.../> envelope precisely so the model cannot
    mistake prior material for present observation — a defence wired to
    a route that no longer runs.

Checks M1-M9. M10 is the live witness.
"""
from __future__ import annotations

import ast
import unittest
from datetime import datetime, timezone
from pathlib import Path

from memory.memory_manager import memory_time_for_row

NOW = datetime(2026, 9, 2, 21, 0, tzinfo=timezone.utc)


class TwoOrthogonalAxes(unittest.TestCase):
    def test_m1_memory_time_is_never_derived_from_match_provenance(self):
        src = Path("core/brain/brain_loop.py").read_text(encoding="utf-8")
        i = src.index("memory_time=_memory_time(")
        call = src[i:i + 120]
        self.assertNotIn("temporal_provenance", call,
                         "WHEN must not be computed from WHY")

    def test_m3_time_metadata_needs_no_date_cue(self):
        """The whole defect: no query cue, no temporal address."""
        row = {"metadata": {"timestamp": "2026-08-31T10:00:00+00:00"}}
        mt = memory_time_for_row(row, tier="raw", now=NOW)
        self.assertEqual(mt["coverage"], "known")
        self.assertEqual(mt["local_date"], "2026-08-31")
        self.assertTrue(mt["age_at_current_turn"])
        self.assertNotIn("method", mt, "no match metadata leaks in")

    def test_m4_a_missing_timestamp_is_explicitly_unknown(self):
        for tier in ("raw", "daily"):
            with self.subTest(tier=tier):
                mt = memory_time_for_row({"metadata": {}}, tier=tier, now=NOW)
                self.assertEqual(mt["coverage"], "unknown")
                self.assertEqual(mt["age_at_current_turn"], "unknown")
                self.assertEqual(mt["local_date"], "")

    def test_core_tier_is_permanent_not_unknown(self):
        """A standing fact is not an undated event."""
        mt = memory_time_for_row({"metadata": {}}, tier="core", now=NOW)
        self.assertEqual(mt["coverage"], "permanent")

    def test_m8_match_provenance_stays_date_cue_only(self):
        src = Path("core/brain/brain_loop.py").read_text(encoding="utf-8")
        i = src.index('method = meta.get("temporal_match_method")')
        window = src[i:i + 260]
        self.assertIn("temporal_provenance = None", window)
        self.assertIn("if method:", window,
                      "match provenance must remain conditional on a match")


class OneAgeCalculator(unittest.TestCase):
    def test_m2_focused_cognition_defines_no_age_calculator(self):
        tree = ast.parse(Path("core/routing/focused_cognition.py").read_text(encoding="utf-8"))
        names = {
            n.name for n in ast.walk(tree)
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
        }
        for banned in ("_humanize_age", "_humanize_daily_age", "_age_hours"):
            self.assertNotIn(banned, names, "one age calculator, not two")
        calls = {
            (getattr(c.func, "id", None) or getattr(c.func, "attr", None))
            for c in ast.walk(tree) if isinstance(c, ast.Call)
        }
        self.assertNotIn("now", calls)
        self.assertNotIn("utcnow", calls)

    def test_m2_the_canonical_producer_reuses_the_envelope_humanizers(self):
        tree = ast.parse(Path("memory/memory_manager.py").read_text(encoding="utf-8"))
        fn = next(n for n in ast.walk(tree)
                  if isinstance(n, ast.FunctionDef) and n.name == "memory_time_for_row")
        calls = {
            (getattr(c.func, "id", None) or getattr(c.func, "attr", None))
            for c in ast.walk(fn) if isinstance(c, ast.Call)
        }
        self.assertIn("_humanize_age", calls)
        self.assertIn("_humanize_daily_age", calls)


class RankingIsUntouched(unittest.TestCase):
    def test_m5_the_rank_function_never_reads_memory_time(self):
        tree = ast.parse(Path("core/routing/focused_cognition.py").read_text(encoding="utf-8"))
        rank = None
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and node.name == "rank":
                rank = node
                break
        self.assertIsNotNone(rank)
        self.assertNotIn("memory_time", ast.dump(rank),
                         "temporal address must not become a ranking signal")

    def test_m5_ordering_is_identical_for_a_fixed_input(self):
        from core.routing.focused_cognition import (
            ContinuityKind, DialogueContinuityState, _ranked_items_for_state,
        )

        base = [
            ("memory_context", "old", "a", None, None, None,
             {"coverage": "known", "local_date": "2026-01-01", "age_at_current_turn": "8 months ago"}),
            ("memory_context", "new", "b", None, None, None,
             {"coverage": "known", "local_date": "2026-09-01", "age_at_current_turn": "1 day ago"}),
            ("dialogue_anchor", "anchor", "c", None, None, None, None),
        ]
        state = DialogueContinuityState(
            kind=ContinuityKind.DIRECT, needs_dialogue=False, fail_safe_legacy=False
        )
        ranked = _ranked_items_for_state(list(base), state, False)
        stripped = [(t[0], t[1], t[2], t[3], t[4], t[5], None) for t in base]
        ranked_without = _ranked_items_for_state(stripped, state, False)
        self.assertEqual(
            [t[1] for t in ranked], [t[1] for t in ranked_without],
            "age must not reorder anything",
        )

    def test_m7_nothing_filters_on_age(self):
        src = Path("core/routing/focused_cognition.py").read_text(encoding="utf-8")
        for banned in ("age_at_current_turn >", "age_at_current_turn <",
                       "if age_seconds", "drop_old", "max_age"):
            self.assertNotIn(banned, src, "old-but-relevant stays eligible")


class RenderedTruthfully(unittest.TestCase):
    def _item(self, memory_time=None, temporal_provenance=None):
        class _I:
            pass
        i = _I()
        i.memory_time = memory_time
        i.temporal_provenance = temporal_provenance
        return i

    def test_date_and_age_come_from_memory_time(self):
        from core.routing.focused_cognition import _memory_age_label, _memory_date_label

        item = self._item({"coverage": "known", "local_date": "2026-07-14",
                           "age_at_current_turn": "7 weeks ago"})
        self.assertEqual(_memory_date_label(item), "2026-07-14")
        self.assertEqual(_memory_age_label(item), "7 weeks ago")

    def test_m4_absence_renders_unknown_not_empty(self):
        from core.routing.focused_cognition import _memory_age_label, _memory_date_label

        item = self._item({"coverage": "unknown", "age_at_current_turn": "unknown"})
        self.assertEqual(_memory_date_label(item), "unknown")
        self.assertEqual(_memory_age_label(item), "unknown")
        item2 = self._item(None)
        self.assertEqual(_memory_date_label(item2), "unknown")

    def test_a_date_cued_retrieval_loses_nothing(self):
        from core.routing.focused_cognition import _memory_date_label

        item = self._item(None, {"date": "2026-08-31", "method": "exact_date",
                                 "confirmed": True})
        self.assertEqual(_memory_date_label(item), "2026-08-31")

    def test_m6_no_prefer_recent_instruction_exists(self):
        """STRING LITERALS ONLY — comments are not instructions.

        The naive version matched the comment that documents the rule it
        was checking. Third time today that a check has matched my own
        prose; the rule is: search the code, never the file.
        """
        tree = ast.parse(
            Path("core/routing/focused_cognition.py").read_text(encoding="utf-8")
        )
        literals = " ".join(
            n.value.lower() for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, str)
        )
        for banned in ("prefer recent", "prefer the most recent",
                       "favor recent", "prioritise recent", "prioritize recent",
                       "ignore old", "disregard older"):
            self.assertNotIn(
                banned, literals,
                "no recency instruction may reach the prompt",
            )

    def test_m9_the_receipt_carries_the_delivered_temporal_metadata(self):
        from core.routing.prompt_delivery_receipt import ItemDelivery

        self.assertIn("memory_time", ItemDelivery.__dataclass_fields__)


class FramesAreDistinct(unittest.TestCase):
    """F1-F4: calendar position and elapsed duration cannot merge."""

    def test_f1_the_rendered_line_labels_both_frames(self):
        src = Path("core/routing/focused_cognition.py").read_text(encoding="utf-8")
        self.assertIn("local_date: {", src)
        self.assertIn("elapsed: {", src)
        self.assertNotIn(
            '· date: {', src,
            "a bare `date` label lets a calendar day read as a coordinate",
        )
        self.assertNotIn('· age: {', src)

    def test_f2_short_spans_render_in_hours_not_floored_days(self):
        from memory.memory_manager import _elapsed_phrase, memory_time_for_row

        # the exact incident row: 2026-09-01T01:33Z seen on 2026-09-03T00:17Z
        mt = memory_time_for_row(
            {"metadata": {"timestamp": "2026-09-01T01:33:40+00:00"}},
            tier="raw", now=datetime(2026, 9, 3, 0, 17, tzinfo=timezone.utc),
        )
        self.assertEqual(mt["local_date"], "2026-08-31")
        self.assertIn("h", mt["age_at_current_turn"])
        self.assertNotEqual(mt["age_at_current_turn"], "1 day ago")
        self.assertEqual(_elapsed_phrase(164640), "45h 44m")

    def test_f3_long_spans_may_be_coarse(self):
        from memory.memory_manager import _elapsed_phrase

        self.assertEqual(_elapsed_phrase(700000), "8 days")
        self.assertEqual(_elapsed_phrase(4000000), "6 weeks")

    def test_f4_elapsed_seconds_is_carried_for_checking(self):
        from memory.memory_manager import memory_time_for_row

        mt = memory_time_for_row(
            {"metadata": {"timestamp": "2026-09-01T01:33:40+00:00"}},
            tier="raw", now=datetime(2026, 9, 3, 0, 17, tzinfo=timezone.utc),
        )
        self.assertIsInstance(mt["elapsed_seconds"], float)
        self.assertGreater(mt["elapsed_seconds"], 160000)

    def test_f5_the_legacy_envelope_humanizer_is_untouched(self):
        from memory.memory_manager import _humanize_age

        now = datetime(2026, 9, 3, 0, 17, tzinfo=timezone.utc)
        self.assertEqual(_humanize_age("2026-09-01T01:33:40+00:00", now), "1 day ago")

    def test_permanent_and_unknown_state_their_frame_explicitly(self):
        from memory.memory_manager import memory_time_for_row

        now = datetime(2026, 9, 3, 0, 17, tzinfo=timezone.utc)
        core = memory_time_for_row({"metadata": {}}, tier="core", now=now)
        self.assertEqual(core["age_at_current_turn"], "not applicable")
        unk = memory_time_for_row({"metadata": {}}, tier="raw", now=now)
        self.assertEqual(unk["age_at_current_turn"], "unknown")


if __name__ == "__main__":
    unittest.main()
