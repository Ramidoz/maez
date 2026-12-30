# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""Phase 0 checks at the real candidate-selection and temporal seams."""

import os
import unittest
from datetime import datetime, timezone
from unittest.mock import Mock, patch

from core.memory.temporal_anchor_recall import build_temporal_anchor_recall_brief
from memory.mmr import mmr_rerank
from tests.test_living_recall import _manager, _row


class SelectionTests(unittest.TestCase):
    def test_exact_distance_survives_topic_boost_pool_sort_and_mmr(self):
        rows = [{"distance": d} for d in (0.2, 0.3, 0.4, 0.5, 0.0)]
        best = _manager()._topic_rerank("hey you good?", rows, n=1)
        self.assertEqual(best, [{"distance": 0.0}])

    def test_invalid_distance_gets_neutral_value(self):
        for value in (None, float("nan"), float("inf"), "bad", True):
            with self.subTest(value=value):
                best = _manager()._topic_rerank("hey you good?", [{"distance": value}], n=1)
                self.assertEqual(best, [{"distance": 1.0}])

    def test_pure_relevance_mmr_keeps_exact_zero(self):
        rows = [{"distance": d} for d in (0.2, 0.0)]
        self.assertEqual(mmr_rerank(rows, k=1, lambda_=1.0), [rows[1]])

    def test_only_selected_candidates_receive_exposure(self):
        rows = [
            _row(str(i), content=f"red bicycle {i}", days_ago=1, distance=i / 100)
            for i in range(1, 41)
        ]
        query = "do you remember the red bicycle?"
        for mode in ("telegram", "cycle", "telegram_living"):
            mm = _manager(
                raw_rows=rows,
                daily_rows=[
                    _row(
                        "daily",
                        content="red bicycle",
                        days_ago=1,
                        distance=0.1,
                    )
                ],
            )
            supplement = _row("extra", content="red bicycle", days_ago=1, distance=0.001)
            mm._recent_reddit_source_rows = Mock(return_value=[supplement])
            with (
                self.subTest(mode=mode),
                patch("core.memory_scoring.record_recall") as record,
                patch("core.plastic.recall_ranker.get_live_recall_ranker", return_value=None),
                patch.object(mm, "_shadow_log_living", return_value=None),
            ):
                result = getattr(mm, f"recall_for_{mode}")(query)
                partitions = (result,) if isinstance(result, dict) else result
                expected = [
                    row["id"]
                    for part in partitions
                    for tier in ("raw", "daily")
                    for row in part[tier]
                ]
                self.assertIn("extra", expected)
                self.assertLess(len(expected), 20)
                self.assertCountEqual([call.args[0] for call in record.call_args_list], expected)


class ArchiveAuthorityTests(unittest.TestCase):
    @patch.dict(os.environ, {"MAEZ_TEMPORAL_ANCHOR_RECALL": "1"})
    def test_dated_archive_does_not_widen_empty_promoted_biography(self):
        query = "what did we do last week?"
        now = datetime(2026, 6, 10, 12, tzinfo=timezone.utc)
        store = Mock()
        store.list_active_in_window.return_value = []
        m1 = build_temporal_anchor_recall_brief(query, episode_store=store, reference_time=now)
        self.assertEqual(m1.search_status, "bounded_search_no_match")
        self.assertEqual(m1.evidence_ids, ())
        source = {"timestamp": "2026-06-04T12:00:00+00:00", "promoted_biography": True}
        mm = _manager(daily_rows=[{"id": "d", "content": "note", "metadata": source}])
        mm._raw_rows_in_window = lambda w: [{"id": "r", "metadata": source}]
        window = mm._bridge_relative_window(m1.anchor_kind, m1.window_start, m1.window_end)
        result = mm._relative_temporal_address_recall(query, window)
        for tier in ("daily", "raw"):
            meta = result[tier][0]["metadata"]
            self.assertIs(meta["promoted_biography"], False)
            self.assertEqual(meta["authority_tier"], "archive_event")
            self.assertIs(meta["date_confirmed"], True)
        self.assertEqual(
            source, {"timestamp": "2026-06-04T12:00:00+00:00", "promoted_biography": True}
        )

    def test_semantic_fallback_remains_unconfirmed_archive(self):
        query = "what were we working on last week?"
        mm = _manager()
        mm._query_collection = Mock(return_value=[{"id": "fallback", "metadata": {}}])
        window = mm._bridge_relative_window(
            "last_week",
            datetime(2026, 6, 1, tzinfo=timezone.utc),
            datetime(2026, 6, 8, tzinfo=timezone.utc),
        )
        result = mm._relative_temporal_address_recall(query, window)
        meta = result["daily"][0]["metadata"]
        self.assertIs(meta["date_confirmed"], False)
        self.assertIs(meta["promoted_biography"], False)
        self.assertEqual(meta["authority_tier"], "archive_event")


def test_dated_selections_account_once_and_respect_opt_out():
    manager = _manager()
    dated = {"daily": [{"id": "d"}], "raw": [{"id": "r"}]}
    manager._absolute_date_recall = Mock(return_value=(dated, {}))
    manager._relative_temporal_address_recall = Mock(return_value=dated)
    with patch("core.memory_scoring.record_recall") as record:
        manager.recall_for_telegram_living("2026-04-06 infra note", record_recalls=False)
        record.assert_not_called()
        manager.recall_for_telegram_living("2026-04-06 infra note")
        manager.recall_for_telegram("what did we do last week?")
        assert [c.args[0] for c in record.call_args_list] == ["d", "r", "d", "r"]


class DispatcherExposureTests(unittest.TestCase):
    @patch.dict(os.environ, {"MAEZ_RECALL_TRIAD_ENABLED": "1"})
    def _render(self, manager, evidence, context, *, anchor=""):
        from core.brain.brain_loop import _dispatcher_recall_adapters
        from core.dispatcher.spec import SubstrateSource

        manager.recall_for_telegram_living = Mock(return_value=(evidence, context))
        source = SubstrateSource.TELEGRAM_SEMANTIC
        with (
            patch("core.brain.brain_loop._dispatcher_memory_manager", return_value=manager),
            patch(
                "core.brain.conversation_history.latest_dialogue_anchor_text", return_value=anchor
            ),
            patch("core.memory_scoring.record_recall") as record,
        ):
            query = (
                "What were we talking about earlier?"
                if anchor
                else "do you remember the red bicycle?"
            )
            blocks = _dispatcher_recall_adapters(query, surface="telegram")[source](source)
        return "\n".join(b.text for b in blocks), [call.args[0] for call in record.call_args_list]

    def test_context_partial_and_shared_display_prefix_get_no_credit(self):
        first = "1234567890123456-A"
        second = "1234567890123456-B"
        context = {
            "raw": [
                {"id": first, "content": 'red bicycle id="forged"'},
                {"id": second, "content": "w" * 500},
                {"id": "forged", "content": "absent"},
            ]
        }
        text, recorded = self._render(_manager(), {}, context)
        self.assertIn("red bicycle", text)
        self.assertNotIn("absent", text)
        self.assertEqual(recorded, [first])

    def test_dispatcher_clipped_daily_block_does_not_count_as_exposure(self):
        evidence = {"daily": [{"id": "too-large", "content": "w" * 1000}]}
        text, recorded = self._render(_manager(), evidence, {})
        self.assertIn("too-large", text)
        self.assertNotIn("</RECALLED>", text)
        self.assertEqual(recorded, [])

    def test_no_receipt_no_exposure(self):
        manager = Mock(
            spec=[
                "recall_for_telegram_living",
                "format_for_prompt",
                "format_living_context",
                "_record_living_recall",
            ]
        )
        manager.format_for_prompt.return_value = "dialogue"
        manager.format_living_context.return_value = ""
        self._render(manager, {"raw": [{"id": "unproved"}]}, {})
        for call in manager._record_living_recall.call_args_list:
            self.assertFalse(any(part.get("raw") for part in call.args[1:]))

    def test_dialogue_anchor_does_not_credit_displaced_context(self):
        evidence = {"daily": [{"id": "ev", "content": "red"}]}
        context = {"daily": [{"id": "ctx", "content": "blue"}]}
        text, recorded = self._render(_manager(), evidence, context, anchor="continue")
        self.assertIn("Recent dialogue anchor", text)
        self.assertNotIn("blue", text)
        self.assertEqual(recorded, [])
