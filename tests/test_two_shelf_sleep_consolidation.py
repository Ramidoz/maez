"""TDD tests for Path A two-shelf sleep consolidation & breaking the eternal web-taint ratchet.

Verifies:
1. Shelf 1 (Lived Autobiography) includes Telegram conversations under MAEZ_METABOLIC_MEMORY=1
   while keeping Step 5x.E trusted-only filtering intact.
2. Shelf 2 (Outside Exploration Digest) consolidates untrusted/web-touched rows into a
   dedicated `external_digests` collection stamped trust_tier="untrusted",
   provenance_source="external_web", type="external_exploration_digest", without touching
   `self.daily` or leaking into core/journal/lived episodes.
3. Defense-in-depth guards on `get_recent_daily` and `_write_journal_entry`.
4. `ContinuousStream.begin_clean_epoch()` cleanly starts a fresh untainted epoch after sleep
   using fixed deterministic text (zero LLM prose) without weakening `append_handoff()`.
5. `recall_for_cycle()` widens its candidate pool so untrusted rows do not starve internal
   slots and re-taint clean wakes immediately after sleep.
6. Daemon `_run_consolidation_pass()` + `OrganicRhythm` advance watermarks cleanly when
   Shelf 2 digests an untrusted-only batch, reset `consecutive_failures` to 0, start a clean
   stream epoch, and never pass Shelf 2 untrusted summaries into `_write_journal_entry`.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest
from unittest import mock


class _FakeCollection:
    def __init__(self, rows=()):
        self._rows = [dict(r) for r in rows]
        self.add_calls = []

    def count(self):
        return len(self._rows)

    def add(self, *, ids, documents, metadatas):
        self.add_calls.append({"ids": list(ids), "documents": list(documents), "metadatas": list(metadatas)})
        for i, doc, meta in zip(ids, documents, metadatas, strict=True):
            self._rows.append({"id": i, "document": doc, "metadata": dict(meta)})

    def get(self, *, limit=None, offset=None, ids=None, where=None, include=None):
        rows = list(self._rows)
        if ids is not None:
            wanted = set(ids)
            rows = [r for r in rows if r["id"] in wanted]
        if where:
            rows = [
                r for r in rows
                if all((r.get("metadata") or {}).get(k) == v for k, v in where.items())
            ]
        if offset:
            rows = rows[offset:]
        if limit is not None:
            rows = rows[:limit]
        return {
            "ids": [r["id"] for r in rows],
            "documents": [r["document"] for r in rows],
            "metadatas": [r["metadata"] for r in rows],
        }

    def query(self, *, query_texts, n_results, include=None):
        rows = self._rows[:n_results]
        return {
            "ids": [[r["id"] for r in rows]],
            "documents": [[r["document"] for r in rows]],
            "metadatas": [[r["metadata"] for r in rows]],
            "distances": [[r.get("distance", 0.25) for r in rows]],
        }


def _raw_row(row_id: str, content: str, *, minutes_ago: int = 5, distance: float = 0.2, **metadata):
    ts = (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)).isoformat()
    return {
        "id": row_id,
        "document": content,
        "distance": distance,
        "metadata": {
            "timestamp": ts,
            "cycle": 10,
            "type": "reasoning",
            **metadata,
        },
    }


def _build_mm(raw_rows=(), daily_rows=(), ext_rows=(), *, tmp_dir: Path):
    from memory.memory_manager import MemoryManager

    mm = MemoryManager.__new__(MemoryManager)
    mm.raw = _FakeCollection(raw_rows)
    mm.daily = _FakeCollection(daily_rows)
    mm.core = _FakeCollection()
    mm.external_digests = _FakeCollection(ext_rows)
    mm._LAST_CONSOLIDATION_FILE = tmp_dir / "last_consolidation.txt"
    mm._LAST_EXTERNAL_CONSOLIDATION_FILE = tmp_dir / "last_external_consolidation.txt"
    old_cutoff = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat()
    mm._LAST_CONSOLIDATION_FILE.write_text(old_cutoff)
    mm._assert_embedding_writes_allowed = lambda: None
    return mm


class TestShelfOneTelegramAndDefenseInDepth(unittest.TestCase):
    def test_metabolic_selector_includes_telegram_exchanges_and_store_telegram_tags_reason(self):
        from memory.memory_manager import _select_metabolic_consolidation_rows

        rows = [
            {"id": "tg-1", "metadata": {"type": "telegram_exchange", "trust_tier": "lived"}},
            {"id": "quiet-1", "metadata": {"type": "reasoning", "trust_tier": "self_observed"}},
            {"id": "dur-1", "metadata": {"metabolic_durable_reason": "alert", "trust_tier": "self_observed"}},
        ]
        picked = _select_metabolic_consolidation_rows(rows)
        self.assertEqual([r["id"] for r in picked], ["tg-1", "dur-1"])

        with tempfile.TemporaryDirectory() as td:
            mm = _build_mm(tmp_dir=Path(td))
            mid = mm.store_telegram(
                "Owner: how is sleep?\nMaez: checking now.",
                provenance_source="user_utterance",
                trust_tier="lived",
            )
            self.assertTrue(mid)
            meta = mm.raw.add_calls[-1]["metadatas"][0]
            self.assertEqual(meta.get("type"), "telegram_exchange")
            self.assertEqual(meta.get("metabolic_durable_reason"), "owner_interaction")

    def test_get_recent_daily_excludes_untrusted_by_default(self):
        with tempfile.TemporaryDirectory() as td:
            mm = _build_mm(
                daily_rows=[
                    _raw_row("daily-clean", "Clean autobiography", type="daily_consolidation", trust_tier="lived"),
                    _raw_row("daily-unt", "Untrusted external note", type="daily_consolidation", trust_tier="untrusted"),
                ],
                tmp_dir=Path(td),
            )
            clean_only = mm.get_recent_daily(limit=10)
            self.assertEqual([r["id"] for r in clean_only], ["daily-clean"])
            all_rows = mm.get_recent_daily(limit=10, include_untrusted=True)
            self.assertEqual({r["id"] for r in all_rows}, {"daily-clean", "daily-unt"})


class TestShelfTwoExternalExplorationDigest(unittest.TestCase):
    def test_consolidate_external_exploration_writes_only_to_external_digests_shelf(self):
        import memory.memory_manager as mm_mod

        with tempfile.TemporaryDirectory() as td:
            mm = _build_mm(
                raw_rows=[
                    _raw_row(
                        "web-1",
                        "Explored Reddit notes on continual learning and memory replay.",
                        metabolic_durable_reason="salience_marked",
                        provenance_source="external_web",
                        trust_tier="untrusted",
                        web_tainted=True,
                    ),
                    _raw_row(
                        "web-2",
                        "Fetched paper summary on hippocampal indexing.",
                        source="autonomous_explore",
                        provenance_source="external_web",
                        trust_tier="untrusted",
                        web_tainted=True,
                    ),
                    _raw_row(
                        "lived-1",
                        "Owner asked about sleep rhythm.",
                        type="telegram_exchange",
                        provenance_source="user_utterance",
                        trust_tier="lived",
                    ),
                ],
                tmp_dir=Path(td),
            )
            seen_inputs = []

            def _fake_ext_summary(*, memory_texts, soul, logger_):
                seen_inputs.extend(memory_texts)
                return "Explored continual learning and hippocampal indexing; open question: verify replay stability."

            with (
                mock.patch.dict("os.environ", {"MAEZ_METABOLIC_MEMORY": "1"}),
                mock.patch.object(mm_mod, "_consolidate_external_with_chunking", _fake_ext_summary),
            ):
                digest = mm.consolidate_external_exploration()

            self.assertIsNotNone(digest)
            self.assertIn("continual learning", digest)
            # Only untrusted web rows reached Shelf 2 — never clean lived rows.
            joined = "\n".join(seen_inputs)
            self.assertIn("Reddit notes", joined)
            self.assertIn("hippocampal indexing", joined)
            self.assertNotIn("Owner asked about sleep rhythm", joined)
            # Shelf 1 (`daily`) MUST remain completely untouched.
            self.assertEqual(mm.daily.add_calls, [])
            # Shelf 2 (`external_digests`) received strictly untrusted provenance.
            self.assertEqual(len(mm.external_digests.add_calls), 1)
            ext_meta = mm.external_digests.add_calls[0]["metadatas"][0]
            self.assertEqual(ext_meta["type"], "external_exploration_digest")
            self.assertEqual(ext_meta["provenance_source"], "external_web")
            self.assertEqual(ext_meta["trust_tier"], "untrusted")
            self.assertEqual(ext_meta["raw_count"], 2)
            self.assertEqual(ext_meta["promoted_from_count"], 2)
            self.assertTrue(mm._LAST_EXTERNAL_CONSOLIDATION_FILE.exists())
            self.assertEqual(mm.memory_stats()["external_digests"], 1)

    def test_recall_external_digests_and_telegram_context_surface_strictly_as_untrusted(self):
        with tempfile.TemporaryDirectory() as td:
            mm = _build_mm(
                daily_rows=[
                    _raw_row(
                        "daily-1",
                        "Lived conversation with Rohit about Maez architecture.",
                        type="daily_consolidation",
                        trust_tier="lived",
                        distance=0.20,
                    ),
                ],
                ext_rows=[
                    _raw_row(
                        "ext-1",
                        "Explored paper on hippocampal sleep replay online.",
                        type="external_exploration_digest",
                        provenance_source="external_web",
                        trust_tier="untrusted",
                        distance=0.22,
                    ),
                ],
                tmp_dir=Path(td),
            )
            recalled_ext = mm.recall_external_digests("hippocampal sleep", n=2)
            self.assertEqual(len(recalled_ext), 1)
            self.assertEqual(recalled_ext[0]["id"], "ext-1")
            self.assertEqual(recalled_ext[0]["metadata"]["trust_tier"], "untrusted")
            self.assertEqual(recalled_ext[0]["metadata"]["provenance_source"], "external_web")

            with mock.patch("core.memory_scoring.record_recall", side_effect=lambda *a, **k: None):
                evidence, context = mm.recall_for_telegram_living(
                    "what did you read about hippocampal sleep?",
                    record_recalls=False,
                )
            # Never enters `evidence` and never displaces lived `daily`.
            self.assertFalse(any(r["id"] == "ext-1" for r in evidence["daily"]))
            ext_in_ctx = [r for r in context["daily"] if r["id"] == "ext-1"]
            self.assertEqual(len(ext_in_ctx), 1)
            self.assertEqual(ext_in_ctx[0]["metadata"]["trust_tier"], "untrusted")


class TestContinuousStreamCleanEpoch(unittest.TestCase):
    def test_begin_clean_epoch_clears_taint_with_deterministic_marker_and_survives_reopen(self):
        from core.cognition.continuous_stream import ContinuousStream

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            stream = ContinuousStream(root)
            try:
                # Empty / clean stream is a no-op
                self.assertFalse(stream.begin_clean_epoch(cycle=1))
                stream.append_turn(cycle=1, visible="clean indoor work", tools=[], web_tainted=False)
                self.assertFalse(stream.begin_clean_epoch(cycle=2))

                # Tainted turn taints the current epoch
                stream.append_turn(cycle=3, visible="read external page", tools=[], web_tainted=True)
                win_before = stream.window(
                    messages=[{"role": "system", "content": "sys"}, {"role": "user", "content": "now"}],
                    n_ctx=8192,
                    headroom=1024,
                    count_tokens=lambda msgs: sum(len(m["content"]) // 4 + 1 for m in msgs),
                )
                self.assertTrue(win_before.web_tainted)

                # Anti-laundering invariant still holds for append_handoff(source_window=None)
                stream.append_handoff(cycle=4, visible="summarized note", web_tainted=False)
                win_still_tainted = stream.window(
                    messages=[{"role": "system", "content": "sys"}, {"role": "user", "content": "now"}],
                    n_ctx=8192,
                    headroom=1024,
                    count_tokens=lambda msgs: sum(len(m["content"]) // 4 + 1 for m in msgs),
                )
                self.assertTrue(win_still_tainted.web_tainted)

                # Sleep clean-epoch reset starts a fresh untainted epoch with zero prior prose
                self.assertTrue(stream.begin_clean_epoch(cycle=5))
                win_after = stream.window(
                    messages=[{"role": "system", "content": "sys"}, {"role": "user", "content": "now"}],
                    n_ctx=8192,
                    headroom=1024,
                    count_tokens=lambda msgs: sum(len(m["content"]) // 4 + 1 for m in msgs),
                )
                self.assertFalse(win_after.web_tainted)
                joined = str(win_after.messages)
                self.assertNotIn("read external page", joined)
                self.assertNotIn("summarized note", joined)
                self.assertIn("Rested after memory consolidation", joined)
            finally:
                stream.close()

            # Clean state persists across daemon restart / DB reopen
            reopened = ContinuousStream(root)
            try:
                win_reopened = reopened.window(
                    messages=[{"role": "system", "content": "sys"}, {"role": "user", "content": "now"}],
                    n_ctx=8192,
                    headroom=1024,
                    count_tokens=lambda msgs: sum(len(m["content"]) // 4 + 1 for m in msgs),
                )
                self.assertFalse(win_reopened.web_tainted)
            finally:
                reopened.close()


class TestRecallForCycleCleanSlotProtection(unittest.TestCase):
    def test_recall_for_cycle_avoids_untrusted_bleed_when_internal_rows_exist(self):
        from core.memory.recall_provenance import external_untrusted
        from core.plastic.recall_ranker import ConsequenceRecallRanker

        with tempfile.TemporaryDirectory() as td:
            # 16 untrusted web rows with tighter distances + 6 clean internal rows further out
            rows = [
                _raw_row(
                    f"web-{i}",
                    f"External web snippet {i}",
                    distance=0.05 + i * 0.005,
                    provenance_source="external_web",
                    trust_tier="untrusted",
                    web_tainted=True,
                )
                for i in range(16)
            ] + [
                _raw_row(
                    f"clean-{i}",
                    f"Clean internal body observation {i}",
                    distance=0.35 + i * 0.01,
                    provenance_source="introspection",
                    trust_tier="self_observed",
                )
                for i in range(6)
            ]
            mm = _build_mm(raw_rows=rows, tmp_dir=Path(td))
            mm._select_core_for_prompt = lambda q: []
            mm._recent_reddit_source_rows = lambda *a, **k: []
            ranker = ConsequenceRecallRanker(
                db_path=Path(td) / "rank.db",
                checkpoint_path=Path(td) / "rank.pt",
            )
            with (
                mock.patch("core.plastic.recall_ranker.get_live_recall_ranker", return_value=ranker),
                mock.patch("core.memory_scoring.record_recall", side_effect=lambda *a, **k: None),
            ):
                out = mm.recall_for_cycle("system check")
            self.assertEqual(len(out["raw"]), 5)
            self.assertTrue(
                all(not external_untrusted(r.get("metadata")) for r in out["raw"]),
                f"Unexpected untrusted row in clean cycle recall: {[r['id'] for r in out['raw']]}",
            )

            # Also verify the ranker=None fallback partitions internal before external
            with (
                mock.patch("core.plastic.recall_ranker.get_live_recall_ranker", return_value=None),
                mock.patch("core.memory_scoring.record_recall", side_effect=lambda *a, **k: None),
            ):
                out_fallback = mm.recall_for_cycle("system check")
            self.assertEqual(len(out_fallback["raw"]), 5)
            self.assertTrue(
                all(not external_untrusted(r.get("metadata")) for r in out_fallback["raw"]),
                f"Unexpected untrusted row in ranker=None fallback: {[r['id'] for r in out_fallback['raw']]}",
            )

    def test_recall_for_cycle_mmr_diversity_never_pulls_untrusted_over_fifth_internal_row(self):
        from core.memory.recall_provenance import external_untrusted
        from core.plastic.recall_ranker import ConsequenceRecallRanker

        with tempfile.TemporaryDirectory() as td:
            # Exactly 5 near-identical internal rows + 10 diverse untrusted rows.
            # Previously, pooling internal+untrusted together let MMR's diversity
            # bonus promote an untrusted row above the 5th similar internal row.
            rows = [
                _raw_row(
                    f"web-{i}",
                    f"Distinct external article topic_{i} alpha_{i} beta_{i}",
                    distance=0.05 + i * 0.01,
                    provenance_source="external_web",
                    trust_tier="untrusted",
                    web_tainted=True,
                )
                for i in range(10)
            ] + [
                _raw_row(
                    f"clean-{i}",
                    f"Clean body check cpu ram disk temperature stable {i}",
                    distance=0.30 + i * 0.01,
                    provenance_source="introspection",
                    trust_tier="self_observed",
                )
                for i in range(5)
            ]
            mm = _build_mm(raw_rows=rows, tmp_dir=Path(td))
            mm._select_core_for_prompt = lambda q: []
            mm._recent_reddit_source_rows = lambda *a, **k: []
            ranker = ConsequenceRecallRanker(
                db_path=Path(td) / "rank.db",
                checkpoint_path=Path(td) / "rank.pt",
            )
            with (
                mock.patch("core.plastic.recall_ranker.get_live_recall_ranker", return_value=ranker),
                mock.patch("core.memory_scoring.record_recall", side_effect=lambda *a, **k: None),
            ):
                out = mm.recall_for_cycle("body check")
            self.assertEqual(len(out["raw"]), 5)
            self.assertTrue(
                all(not external_untrusted(r.get("metadata")) for r in out["raw"]),
                f"MMR diversity pulled untrusted row ahead of clean internal row: {[r['id'] for r in out['raw']]}",
            )


class TestDaemonTwoShelfSleepRecovery(unittest.TestCase):
    def test_all_untrusted_backlog_digests_on_shelf2_advances_watermark_and_cleans_stream(self):
        import memory.memory_manager as mm_mod
        from core.cognition.continuous_stream import ContinuousStream
        from core.cognition.organic_rhythm import OrganicRhythm
        from daemon.maez_daemon import MaezDaemon

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            mm = _build_mm(
                raw_rows=[
                    _raw_row(
                        f"tainted-{i}",
                        f"Explored external topic {i}",
                        metabolic_durable_reason="salience_marked",
                        provenance_source="external_web",
                        trust_tier="untrusted",
                        web_tainted=True,
                    )
                    for i in range(12)
                ],
                tmp_dir=root,
            )
            old_ts = mm._LAST_CONSOLIDATION_FILE.read_text()
            stream = ContinuousStream(root / "stream")
            stream.append_turn(cycle=1, visible="old web turn", tools=[], web_tainted=True)

            rhythm = OrganicRhythm(state_path=root / "rhythm.json")
            # Simulate the 6-failure coma state
            rhythm.consecutive_failures = 6
            rhythm.threshold = 0.87
            rhythm.backlog_scale = 49.54

            daemon = MaezDaemon.__new__(MaezDaemon)
            daemon.memory = mm
            daemon.cycle_count = 42
            daemon.actions = mock.MagicMock()
            daemon.actions.check_promotions.return_value = []
            daemon._organic_rhythm = rhythm

            def _fake_ext_summary(*, memory_texts, soul, logger_):
                return (
                    "Outside exploration summary covering 12 web-touched explorations across continual "
                    "learning, memory consolidation, and hippocampal replay with open questions left to verify."
                )

            try:
                with (
                    mock.patch.dict("os.environ", {"MAEZ_METABOLIC_MEMORY": "1"}),
                    mock.patch.object(mm_mod, "_consolidate_external_with_chunking", _fake_ext_summary),
                    mock.patch("core.cognition.continuous_stream.get_live_continuous_stream", return_value=stream),
                    mock.patch("daemon.maez_daemon.send_dev"),
                ):
                    summary = daemon._run_consolidation_pass(
                        allow_expand_48h=False,
                        emit_owner_digests=False,
                    )

                # Shelf 1 stayed clean/empty (no lived daily written), Shelf 2 stored digest.
                self.assertIsNone(summary)
                self.assertEqual(mm.daily.add_calls, [])
                self.assertEqual(len(mm.external_digests.add_calls), 1)
                self.assertTrue(getattr(daemon, "_last_consolidation_external_summary", None))

                # Shelf 1 watermark advanced past the Shelf-2-digested untrusted backlog!
                self.assertNotEqual(mm._LAST_CONSOLIDATION_FILE.read_text(), old_ts)
                # Stream woke into a fresh clean epoch!
                win = stream.window(
                    messages=[{"role": "system", "content": "sys"}, {"role": "user", "content": "now"}],
                    n_ctx=8192,
                    headroom=1024,
                    count_tokens=lambda msgs: sum(len(m["content"]) // 4 + 1 for m in msgs),
                )
                self.assertFalse(win.web_tainted)

                # Feeding result to OrganicRhythm using the exact _consolidation_loop formula
                was_stub = bool(getattr(mm, "_last_consolidation_was_stub", False))
                ext_summary = getattr(daemon, "_last_consolidation_external_summary", None)
                lived_ok = bool(summary) and not was_stub
                ext_ok = bool(ext_summary)
                any_ok = lived_ok or ext_ok
                total_chars = (
                    (len(summary) if lived_ok else 0)
                    + (len(ext_summary) if ext_ok else 0)
                )
                fruitful = rhythm.record_consolidation_result(
                    raw_count=12,
                    produced_summary=bool(any_ok or summary),
                    summary_chars=total_chars if any_ok else len(summary or ""),
                    is_quiet_stub=bool(was_stub and not ext_ok),
                )
                self.assertEqual(rhythm.consecutive_failures, 0)
                self.assertTrue(fruitful)
                self.assertLess(rhythm.threshold, 0.87)
            finally:
                stream.close()

    def test_first_mixed_two_shelf_pass_preserves_untrusted_backlog_after_shelf1_advances_watermark(self):
        import memory.memory_manager as mm_mod
        from daemon.maez_daemon import MaezDaemon

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            mm = _build_mm(
                raw_rows=[
                    _raw_row(
                        "tg-lived-1",
                        "Owner: how are you?\nMaez: steady and checking logs.",
                        minutes_ago=30,
                        type="telegram_exchange",
                        provenance_source="user_utterance",
                        trust_tier="lived",
                    ),
                    _raw_row(
                        "web-backlog-1",
                        "Explored continual learning paper from 2 hours ago.",
                        minutes_ago=120,
                        source="autonomous_explore",
                        provenance_source="external_web",
                        trust_tier="untrusted",
                        web_tainted=True,
                    ),
                ],
                tmp_dir=root,
            )
            # First-ever Shelf 2 run: external watermark file does NOT exist yet.
            self.assertFalse(mm._LAST_EXTERNAL_CONSOLIDATION_FILE.exists())

            daemon = MaezDaemon.__new__(MaezDaemon)
            daemon.memory = mm
            daemon.cycle_count = 50
            daemon.actions = mock.MagicMock()
            daemon.actions.check_promotions.return_value = []

            with (
                mock.patch.dict("os.environ", {"MAEZ_METABOLIC_MEMORY": "1"}),
                mock.patch.object(
                    mm_mod,
                    "_consolidate_with_chunking",
                    lambda **k: "Lived daily summary of conversation with Rohit.",
                ),
                mock.patch.object(
                    mm_mod,
                    "_consolidate_external_with_chunking",
                    lambda **k: "External digest of continual learning paper.",
                ),
                mock.patch("core.cognition.continuous_stream.get_live_continuous_stream", return_value=None),
                mock.patch("daemon.maez_daemon.send_dev"),
            ):
                lived_summary = daemon._run_consolidation_pass(
                    allow_expand_48h=False,
                    emit_owner_digests=False,
                )

            self.assertIn("Lived daily summary", lived_summary or "")
            self.assertEqual(len(mm.daily.add_calls), 1)
            self.assertEqual(mm.daily.add_calls[0]["metadatas"][0]["trust_tier"], "lived")
            # Shelf 2 MUST still have seen web-backlog-1 despite Shelf 1 advancing its watermark!
            self.assertEqual(len(mm.external_digests.add_calls), 1)
            self.assertEqual(mm.external_digests.add_calls[0]["metadatas"][0]["trust_tier"], "untrusted")
            self.assertIn("continual learning", getattr(daemon, "_last_consolidation_external_summary", ""))
            self.assertTrue(mm._LAST_EXTERNAL_CONSOLIDATION_FILE.exists())


class TestReviewHardeningBlockersAndModerates(unittest.TestCase):
    def test_b1_all_untrusted_without_durable_reason_writes_no_stub_and_preserves_taint_on_shelf2_failure(self):
        import memory.memory_manager as mm_mod
        from core.cognition.continuous_stream import ContinuousStream
        from daemon.maez_daemon import MaezDaemon

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            mm = _build_mm(
                raw_rows=[
                    _raw_row(
                        f"exp-{i}",
                        f"Autonomous web explore finding {i}",
                        source="autonomous_explore",
                        provenance_source="external_web",
                        trust_tier="untrusted",
                        web_tainted=True,
                    )
                    for i in range(6)
                ],
                tmp_dir=root,
            )
            old_ts = mm._LAST_CONSOLIDATION_FILE.read_text()
            stream = ContinuousStream(root / "stream")
            stream.append_turn(cycle=1, visible="web turn", tools=[], web_tainted=True)

            daemon = MaezDaemon.__new__(MaezDaemon)
            daemon.memory = mm
            daemon.cycle_count = 60
            daemon.actions = mock.MagicMock()
            daemon.actions.check_promotions.return_value = []

            try:
                with (
                    mock.patch.dict("os.environ", {"MAEZ_METABOLIC_MEMORY": "1"}),
                    mock.patch.object(mm_mod, "_consolidate_external_with_chunking", lambda **k: None),
                    mock.patch("core.cognition.continuous_stream.get_live_continuous_stream", return_value=stream),
                    mock.patch("daemon.maez_daemon.send_dev"),
                ):
                    summary = daemon._run_consolidation_pass(
                        allow_expand_48h=False,
                        emit_owner_digests=False,
                    )

                self.assertIsNone(summary)
                self.assertEqual(mm.daily.add_calls, [])
                self.assertEqual(mm._last_consolidation_skip_reason, "all_untrusted")
                # Watermark MUST NOT advance when Shelf 2 failed
                self.assertEqual(mm._LAST_CONSOLIDATION_FILE.read_text(), old_ts)
                # Stream MUST stay tainted when Shelf 2 failed
                win = stream.window(
                    messages=[{"role": "system", "content": "sys"}, {"role": "user", "content": "now"}],
                    n_ctx=8192,
                    headroom=1024,
                    count_tokens=lambda msgs: sum(len(m["content"]) // 4 + 1 for m in msgs),
                )
                self.assertTrue(win.web_tainted)
            finally:
                stream.close()

    def test_b2a_watermark_uses_pre_scan_timestamp_so_mid_llm_telegram_is_not_dropped(self):
        import memory.memory_manager as mm_mod
        from daemon.maez_daemon import MaezDaemon

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            mm = _build_mm(
                raw_rows=[
                    _raw_row(
                        "web-only-1",
                        "Web exploration before Rohit texted.",
                        minutes_ago=10,
                        metabolic_durable_reason="salience_marked",
                        source="autonomous_explore",
                        provenance_source="external_web",
                        trust_tier="untrusted",
                    ),
                ],
                tmp_dir=root,
            )
            daemon = MaezDaemon.__new__(MaezDaemon)
            daemon.memory = mm
            daemon.cycle_count = 61
            daemon.actions = mock.MagicMock()
            daemon.actions.check_promotions.return_value = []

            def _slow_shelf2(**k):
                import time as _t

                # Simulate Rohit texting while Shelf 2's LLM runs: row lands BEFORE LLM ends!
                _t.sleep(0.02)
                mid_ts = datetime.now(timezone.utc).isoformat()
                mm.raw._rows.append({
                    "id": "tg-during-llm",
                    "document": "Owner: did you see that?\nMaez: yes checking now.",
                    "distance": 0.2,
                    "metadata": {
                        "timestamp": mid_ts,
                        "cycle": -1,
                        "type": "telegram_exchange",
                        "metabolic_durable_reason": "owner_interaction",
                        "provenance_source": "user_utterance",
                        "trust_tier": "lived",
                    },
                })
                _t.sleep(0.02)
                return "Outside digest summary."

            seen_next_pass = []

            with (
                mock.patch.dict("os.environ", {"MAEZ_METABOLIC_MEMORY": "1"}),
                mock.patch.object(mm_mod, "_consolidate_external_with_chunking", _slow_shelf2),
                mock.patch("core.cognition.continuous_stream.get_live_continuous_stream", return_value=None),
                mock.patch("daemon.maez_daemon.send_dev"),
            ):
                daemon._run_consolidation_pass(allow_expand_48h=False, emit_owner_digests=False)

            with (
                mock.patch.dict("os.environ", {"MAEZ_METABOLIC_MEMORY": "1"}),
                mock.patch.object(
                    mm_mod,
                    "_consolidate_with_chunking",
                    lambda *, memory_texts, soul, logger_: (seen_next_pass.extend(memory_texts) or "Next lived summary."),
                ),
            ):
                next_summary = mm.consolidate_daily(allow_expand_48h=False)

            self.assertEqual(next_summary, "Next lived summary.")
            self.assertTrue(any("did you see that" in t for t in seen_next_pass))

    def test_b2b_first_mixed_pass_shelf2_failure_seeds_external_watermark_at_pre_pass_cutoff(self):
        import memory.memory_manager as mm_mod
        from daemon.maez_daemon import MaezDaemon

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            mm = _build_mm(
                raw_rows=[
                    _raw_row(
                        "tg-1",
                        "Owner: hi\nMaez: hello",
                        minutes_ago=20,
                        type="telegram_exchange",
                        provenance_source="user_utterance",
                        trust_tier="lived",
                    ),
                    _raw_row(
                        "web-1",
                        "Explored neural memory consolidation.",
                        minutes_ago=120,
                        source="autonomous_explore",
                        provenance_source="external_web",
                        trust_tier="untrusted",
                    ),
                ],
                tmp_dir=root,
            )
            pre_cutoff = mm._LAST_CONSOLIDATION_FILE.read_text()
            self.assertFalse(mm._LAST_EXTERNAL_CONSOLIDATION_FILE.exists())

            daemon = MaezDaemon.__new__(MaezDaemon)
            daemon.memory = mm
            daemon.cycle_count = 62
            daemon.actions = mock.MagicMock()
            daemon.actions.check_promotions.return_value = []

            # Pass 1: Shelf 1 succeeds, Shelf 2 transiently fails
            with (
                mock.patch.dict("os.environ", {"MAEZ_METABOLIC_MEMORY": "1"}),
                mock.patch.object(mm_mod, "_consolidate_with_chunking", lambda **k: "Lived summary."),
                mock.patch.object(mm_mod, "_consolidate_external_with_chunking", lambda **k: None),
                mock.patch("core.cognition.continuous_stream.get_live_continuous_stream", return_value=None),
                mock.patch("daemon.maez_daemon.send_dev"),
            ):
                daemon._run_consolidation_pass(allow_expand_48h=False, emit_owner_digests=False)

            self.assertTrue(mm._LAST_EXTERNAL_CONSOLIDATION_FILE.exists())
            self.assertEqual(mm._LAST_EXTERNAL_CONSOLIDATION_FILE.read_text().strip(), pre_cutoff.strip())

            # Pass 2: Shelf 2 recovers web-1 from [T0, T1]!
            with (
                mock.patch.dict("os.environ", {"MAEZ_METABOLIC_MEMORY": "1"}),
                mock.patch.object(mm_mod, "_consolidate_external_with_chunking", lambda **k: "Recovered outside digest."),
            ):
                recovered = mm.consolidate_external_exploration(allow_expand_48h=False)
            self.assertEqual(recovered, "Recovered outside digest.")

    def test_b3_clean_epoch_defers_during_active_wake_preserves_handoff_and_opens_on_exit(self):
        from core.cognition.continuous_stream import ContinuousStream

        with tempfile.TemporaryDirectory() as td:
            stream = ContinuousStream(Path(td))
            try:
                stream.append_turn(cycle=1, visible="old web turn", tools=[], web_tainted=True)
                stream.enter_wake(cycle=2)
                frame = stream.window(
                    messages=[{"role": "system", "content": "sys"}, {"role": "user", "content": "handoff"}],
                    n_ctx=8192,
                    headroom=1024,
                    count_tokens=lambda msgs: sum(len(m["content"]) // 4 + 1 for m in msgs),
                )
                # Consolidation thread calls begin_clean_epoch mid-wake -> deferred!
                self.assertFalse(stream.begin_clean_epoch(cycle=2))
                self.assertTrue(stream.has_pending_clean_epoch)
                # Handoff with pinned source_window MUST still succeed (no Stale handoff source)!
                stream.append_handoff(
                    cycle=2,
                    visible="mid-wake handoff",
                    web_tainted=frame.web_tainted,
                    source_window=frame,
                )
                # In-flight turn finishes tainted into old epoch
                stream.append_turn(cycle=2, visible="pre-sleep turn", tools=[], web_tainted=True)
                # Exiting wake immediately opens the clean epoch!
                self.assertTrue(stream.exit_wake(cycle=2))
                self.assertFalse(stream.has_pending_clean_epoch)
                win_after = stream.window(
                    messages=[{"role": "system", "content": "sys"}, {"role": "user", "content": "next"}],
                    n_ctx=8192,
                    headroom=1024,
                    count_tokens=lambda msgs: sum(len(m["content"]) // 4 + 1 for m in msgs),
                )
                self.assertFalse(win_after.web_tainted)
                joined = str(win_after.messages)
                self.assertNotIn("pre-sleep turn", joined)
                self.assertNotIn("mid-wake handoff", joined)
                self.assertIn("Rested after memory consolidation", joined)
            finally:
                stream.close()

    def test_b4_and_m1_record_living_recall_and_formatters_protect_shelf2_digests(self):
        with tempfile.TemporaryDirectory() as td:
            mm = _build_mm(tmp_dir=Path(td))
            lived_daily = {
                **_raw_row(
                    "daily-1",
                    "Lived autobiography with Rohit.",
                    type="daily_consolidation",
                    date="2026-12-23",
                    trust_tier="lived",
                    distance=0.20,
                ),
                "content": "Lived autobiography with Rohit.",
            }
            ext_text = "External paper notes on sleep replay " + ("detail " * 80)
            ext_digest = {
                **_raw_row(
                    "ext-1",
                    ext_text,
                    type="external_exploration_digest",
                    date="2026-12-23",
                    provenance_source="external_web",
                    trust_tier="untrusted",
                    distance=0.22,
                ),
                "content": ext_text,
            }
            trusted_raw = {
                **_raw_row(
                    "raw-1",
                    "Clean internal body observation.",
                    type="reasoning",
                    trust_tier="self_observed",
                    distance=0.25,
                ),
                "content": "Clean internal body observation.",
            }

            recorded_ids = []
            with mock.patch(
                "core.memory_scoring.record_recall",
                side_effect=lambda mid, **k: recorded_ids.append(mid),
            ):
                mm._record_living_recall(
                    "sleep replay",
                    {"daily": [], "raw": []},
                    {"daily": [lived_daily, ext_digest], "raw": [trusted_raw]},
                )
            self.assertIn("daily-1", recorded_ids)
            self.assertIn("raw-1", recorded_ids)
            self.assertNotIn("ext-1", recorded_ids)

            # format_living_context emits untrusted header warning + kind marker
            rendered_full = mm.format_living_context(
                {"core": [], "daily": [lived_daily, ext_digest], "raw": [trusted_raw]}
            )
            self.assertIn('trust_tier="untrusted"', rendered_full)
            self.assertIn('kind="external_exploration_digest"', rendered_full)
            self.assertIn("outside/web", rendered_full.lower())

            # Under tight max_chars, Shelf 2 digest is dropped BEFORE trusted daily/raw!
            tight_living = mm.format_living_context(
                {"core": [], "daily": [lived_daily, ext_digest], "raw": [trusted_raw]},
                max_chars=520,
            )
            self.assertIn("Lived autobiography with Rohit.", tight_living)
            self.assertIn("Clean internal body observation.", tight_living)
            self.assertNotIn("External paper notes", tight_living)

            # format_for_prompt_with_receipt drops Shelf 2 digest BEFORE trusted raw/core!
            full_prompt, _ = mm.format_for_prompt_with_receipt(
                {"core": [], "daily": [lived_daily, ext_digest], "raw": [trusted_raw]},
            )
            self.assertIn('kind="external_exploration_digest"', full_prompt)
            tight_prompt, receipt = mm.format_for_prompt_with_receipt(
                {"core": [], "daily": [lived_daily, ext_digest], "raw": [trusted_raw]},
                max_chars=len(full_prompt) - 100,
            )
            self.assertIn("Lived autobiography with Rohit.", tight_prompt)
            self.assertIn("Clean internal body observation.", tight_prompt)
            self.assertNotIn("External paper notes", tight_prompt)
            self.assertNotIn("ext-1", receipt["delivered_ids"])
            self.assertIn("ext-1", receipt["trimmed_ids"])

    def test_m2_telegram_living_shelf2_honors_casual_floor_anaphoric_and_missing_distance(self):
        with tempfile.TemporaryDirectory() as td:
            # Distance 0.74 passes base floor 0.78 but MUST fail casual floor 0.72!
            mm = _build_mm(
                ext_rows=[
                    _raw_row(
                        "ext-mid",
                        "External article on GPU cooling.",
                        type="external_exploration_digest",
                        provenance_source="external_web",
                        trust_tier="untrusted",
                        distance=0.74,
                    ),
                ],
                tmp_dir=Path(td),
            )
            with mock.patch.dict("os.environ", {"MAEZ_RECALL_CONTEXT_FLOOR_ENABLED": "1"}):
                _, ctx_casual = mm.recall_for_telegram_living("hey you good?", record_recalls=False)
            self.assertFalse(any(r["id"] == "ext-mid" for r in ctx_casual["daily"]))

            # Close hit (0.20) on short anaphoric follow-up "why?" MUST be skipped
            mm_close = _build_mm(
                ext_rows=[
                    _raw_row(
                        "ext-close",
                        "External article on hippocampal replay.",
                        type="external_exploration_digest",
                        provenance_source="external_web",
                        trust_tier="untrusted",
                        distance=0.20,
                    ),
                ],
                tmp_dir=Path(td),
            )
            _, ctx_anaphoric = mm_close.recall_for_telegram_living(
                "why did that happen?", record_recalls=False
            )
            self.assertFalse(any(r["id"] == "ext-close" for r in ctx_anaphoric["daily"]))

            # Missing distance (None) MUST fail closed
            mm_nodist = _build_mm(
                ext_rows=[
                    _raw_row(
                        "ext-nodist",
                        "External article with missing distance.",
                        type="external_exploration_digest",
                        provenance_source="external_web",
                        trust_tier="untrusted",
                        distance=None,
                    ),
                ],
                tmp_dir=Path(td),
            )
            _, ctx_nodist = mm_nodist.recall_for_telegram_living(
                "what did you read online?", record_recalls=False
            )
            self.assertFalse(any(r["id"] == "ext-nodist" for r in ctx_nodist["daily"]))

    def test_m3_and_m6_backward_paging_finds_telegram_behind_550_web_rows_and_skips_owner_account(self):
        import memory.memory_manager as mm_mod

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            raw_rows = [
                _raw_row(
                    "tg-early",
                    "Owner: remember this morning's check.\nMaez: logged.",
                    minutes_ago=600,
                    type="telegram_exchange",
                    provenance_source="user_utterance",
                    trust_tier="lived",
                ),
                _raw_row(
                    "owner-acct-untrusted",
                    "Private email subject from owner account.",
                    minutes_ago=300,
                    provenance_source="external_web",
                    trust_tier="untrusted",
                    egress_origin_class="owner_account_context",
                ),
            ] + [
                _raw_row(
                    f"web-burst-{i}",
                    f"Web burst row {i}",
                    minutes_ago=max(1, 550 - i),
                    source="autonomous_explore",
                    provenance_source="external_web",
                    trust_tier="untrusted",
                )
                for i in range(550)
            ]
            mm = _build_mm(raw_rows=raw_rows, tmp_dir=root)
            seen_lived = []
            seen_ext = []

            with (
                mock.patch.dict("os.environ", {"MAEZ_METABOLIC_MEMORY": "1"}),
                mock.patch.object(
                    mm_mod,
                    "_consolidate_with_chunking",
                    lambda *, memory_texts, soul, logger_: (seen_lived.extend(memory_texts) or "Lived summary."),
                ),
                mock.patch.object(
                    mm_mod,
                    "_consolidate_external_with_chunking",
                    lambda *, memory_texts, soul, logger_: (seen_ext.extend(memory_texts) or "Ext summary."),
                ),
            ):
                lived_out = mm.consolidate_daily(allow_expand_48h=False)
                # Before Shelf 2 runs, simulate Shelf 2 lagging behind Shelf 1!
                mm._LAST_EXTERNAL_CONSOLIDATION_FILE.write_text(
                    (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat()
                )
                self.assertGreaterEqual(mm.count_unconsolidated_raw(), 550)
                ext_out = mm.consolidate_external_exploration(allow_expand_48h=False)

            self.assertEqual(lived_out, "Lived summary.")
            self.assertTrue(any("this morning's check" in t for t in seen_lived))
            self.assertEqual(ext_out, "Ext summary.")
            self.assertFalse(any("Private email subject" in t for t in seen_ext))

    def test_m4_recall_for_cycle_avoids_undelivered_record_recall_and_handles_sparse_internal(self):
        with tempfile.TemporaryDirectory() as td:
            # 2 internal rows + 10 untrusted rows (including top-level web_tainted)
            rows = [
                {
                    "id": f"web-top-{i}",
                    "document": f"Web snippet {i}",
                    "distance": 0.05 + i * 0.01,
                    "web_tainted": True,
                    "metadata": {
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                        "cycle": 10,
                        "type": "reasoning",
                        "provenance_source": "external_web",
                        "trust_tier": "untrusted",
                    },
                }
                for i in range(10)
            ] + [
                _raw_row(
                    f"clean-{i}",
                    f"Internal check {i}",
                    distance=0.30 + i * 0.01,
                    provenance_source="introspection",
                    trust_tier="self_observed",
                )
                for i in range(2)
            ]
            mm = _build_mm(raw_rows=rows, tmp_dir=Path(td))
            mm._select_core_for_prompt = lambda q: []
            mm._recent_reddit_source_rows = lambda *a, **k: []
            recorded_ids = []
            with (
                mock.patch("core.plastic.recall_ranker.get_live_recall_ranker", return_value=None),
                mock.patch(
                    "core.memory_scoring.record_recall",
                    side_effect=lambda mid, **k: recorded_ids.append(mid),
                ),
            ):
                out = mm.recall_for_cycle("system check")
            # 2 clean internal rows first, then 3 untrusted rows filling remaining slots
            self.assertEqual(len(out["raw"]), 5)
            self.assertEqual([r["id"] for r in out["raw"][:2]], ["clean-0", "clean-1"])
            self.assertTrue(
                all((r.get("metadata") or {}).get("trust_tier") == "untrusted" for r in out["raw"][2:])
            )
            # ZERO untrusted / rejected rows written to recall_stats.db!
            self.assertEqual(set(recorded_ids), {"clean-0", "clean-1"})

    def test_m5_m2_m3_journal_guard_all_daily_rows_tag_integrity_and_sandbox(self):
        from scripts.recall_flip_eval import sandbox

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            mm = _build_mm(
                daily_rows=[
                    _raw_row("daily-ok", "Clean daily", type="daily_consolidation", trust_tier="lived"),
                    _raw_row("daily-bad", "Bad untrusted daily", type="external_exploration_digest", trust_tier="untrusted"),
                ],
                ext_rows=[
                    _raw_row("ext-tag-1", "Untrusted digest", type="external_exploration_digest", trust_tier="untrusted"),
                ],
                tmp_dir=root,
            )
            # _all_daily_rows excludes untrusted / external_exploration_digest
            self.assertEqual([r["id"] for r in mm._all_daily_rows()], ["daily-ok"])

            # tag_integrity supports external_digests (Decision 12)
            mm.external_digests.update = mock.MagicMock()
            tagged = mm.tag_integrity(
                ["ext-tag-1"], "quarantined", "bad source", collection_name="external_digests"
            )
            self.assertEqual(tagged, 1)
            mm.external_digests.update.assert_called_once()

            # _write_journal_entry skips untrusted / external_exploration_digest rows in self.daily
            from daemon.maez_daemon import MaezDaemon

            # _write_journal_entry uses local date (datetime.now().strftime("%Y-%m-%d"))
            today = datetime.now().strftime("%Y-%m-%d")
            mm_j = _build_mm(
                daily_rows=[
                    _raw_row(
                        "d-clean",
                        "TRUSTED_LIVED_SUMMARY",
                        date=today,
                        type="daily_consolidation",
                        trust_tier="lived",
                    ),
                    _raw_row(
                        "d-untrusted",
                        "UNTRUSTED_WEB_POISON",
                        date=today,
                        type="external_exploration_digest",
                        trust_tier="untrusted",
                    ),
                ],
                tmp_dir=root,
            )
            daemon = MaezDaemon.__new__(MaezDaemon)
            daemon.memory = mm_j
            daemon.cycle_count = 70
            daemon.boot_time = datetime.now(timezone.utc).isoformat()
            daemon.system_prompt = "You are Maez."
            daemon._build_audit_evidence_envelope = lambda **kw: None
            seen_prompts = []

            class _Resp:
                class _Msg:
                    content = "NOTHING_NOTABLE"
                message = _Msg()

            fake_snap = {
                "cpu": {"percent": 10},
                "ram": {"percent": 20},
                "gpu": {"utilization_pct": 5, "temperature_c": 40},
                "disk": {"/": {"percent": 50}},
            }
            with (
                mock.patch("daemon.maez_daemon.perception_snapshot", return_value=fake_snap),
                mock.patch(
                    "core.llm_client.chat",
                    side_effect=lambda **kw: (seen_prompts.append(str(kw.get("messages", ""))) or _Resp()),
                ),
                mock.patch("core.cognition.envelope_builder.render_envelope_for_prompt", return_value=""),
            ):
                daemon._write_journal_entry()
            self.assertTrue(seen_prompts)
            self.assertIn("TRUSTED_LIVED_SUMMARY", seen_prompts[0])
            self.assertNotIn("UNTRUSTED_WEB_POISON", seen_prompts[0])

            # sandbox patches, asserts, snapshots, and restores _LAST_EXTERNAL_CONSOLIDATION_FILE
            snap = sandbox.memory_patch_snapshot()
            try:
                with sandbox.sandbox_env(root):
                    mm_mod = sandbox.patch_memory_manager_base_db(root)
                    sandbox.assert_sandbox(root)
                    self.assertEqual(
                        mm_mod.MemoryManager._LAST_EXTERNAL_CONSOLIDATION_FILE,
                        root.resolve() / "memory" / "last_external_consolidation.txt",
                    )
                    snap_patched = sandbox.memory_patch_snapshot()
                    self.assertIn("last_external_consolidation_file", snap_patched)
            finally:
                sandbox.restore_memory_patch_snapshot(snap)


if __name__ == "__main__":
    unittest.main()
