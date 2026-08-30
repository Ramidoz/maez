# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""The between-turn organ must reach the AUTHORITATIVE card store.

2026-08-30: `4e5ad15` shipped the organ with its semantics tested and its
wiring wrong. It read `daemon.pipeline.card_store` / `daemon.card_store`;
`MaezDaemon` has neither, the pipeline being reached through
`telegram._get_pipeline()`. The resolution returned None, the caller
skipped on a quiet `if`, and NOT ONE live turn ever received a card
resolution. Three owner turns went by after activation with zero
`between_turn_events` lines.

The module's own suite passed throughout, because it injected a fake
store and never exercised the daemon handle. So this file does the
opposite: it goes through the real resolver and the real assembly
method, against a byte-copy of the authoritative pending-card database.
"""
from __future__ import annotations

import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from core.decision.pending_cards import PendingCardStore
from daemon.maez_daemon import MaezDaemon, between_turn_card_store

# The real card the live S7 block produced.
CARD_124 = "1c598df6ca871a3bc3af7bf7"
BLOCK_NOTE = "missing S7 execution authorization for guarded card"
LIVE_DB = Path("/home/rohit/maez/memory/pending_cards.db")


class _FakePipeline:
    def __init__(self, store):
        self.card_store = store


class _FakeTelegram:
    """Stands in for TelegramVoice, exposing the same private accessor the
    production resolver uses."""

    def __init__(self, pipeline):
        self._pipeline = pipeline

    def _get_pipeline(self):
        return self._pipeline


def _daemon_with_store(store):
    daemon = MaezDaemon.__new__(MaezDaemon)
    daemon.telegram = _FakeTelegram(_FakePipeline(store))
    return daemon


class ResolutionPathTests(unittest.TestCase):
    def test_resolver_goes_through_get_pipeline(self):
        store = object()
        daemon = _daemon_with_store(store)
        self.assertIs(between_turn_card_store(daemon), store)

    def test_missing_telegram_resolves_to_none_not_an_exception(self):
        daemon = MaezDaemon.__new__(MaezDaemon)
        daemon.telegram = None
        self.assertIsNone(between_turn_card_store(daemon))

    def test_the_old_broken_attributes_are_not_consulted(self):
        """`self.pipeline` / `self.card_store` must not resurrect."""
        daemon = MaezDaemon.__new__(MaezDaemon)
        daemon.telegram = None
        daemon.pipeline = _FakePipeline("WRONG")     # must be ignored
        daemon.card_store = "ALSO WRONG"             # must be ignored
        self.assertIsNone(between_turn_card_store(daemon))

    def test_exactly_one_production_resolution_path(self):
        """Structural guard: nobody may add a second, silently
        disconnected way to reach the store."""
        import ast

        with open("daemon/maez_daemon.py") as handle:
            source = handle.read()
        # One definition, one call site.
        self.assertEqual(source.count("def between_turn_card_store("), 1)
        self.assertEqual(source.count("between_turn_card_store(self)"), 1)
        # And the assembly must not construct its own store.
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and node.name == "build_between_turn_block":
                called = {
                    n.func.id
                    for n in ast.walk(node)
                    if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                }
                self.assertNotIn("PendingCardStore", called)
                self.assertIn("between_turn_card_store", called)
                break
        else:
            self.fail("build_between_turn_block not found")

    def test_unresolved_store_is_logged_not_silent(self):
        daemon = MaezDaemon.__new__(MaezDaemon)
        daemon.telegram = None
        with self.assertLogs("maez", level="WARNING") as captured:
            block, events = daemon.build_between_turn_block(
                chat_id="c1", surface="test"
            )
        self.assertEqual((block, events), ("", []))
        joined = "\n".join(captured.output)
        self.assertIn("between_turn_events unavailable", joined)
        self.assertIn("card_store_unresolved", joined)


class RealDatabaseThroughRealHandleTests(unittest.TestCase):
    """End to end: authoritative DB -> real resolver -> real assembly."""

    @classmethod
    def setUpClass(cls):
        if not LIVE_DB.exists():
            raise unittest.SkipTest("authoritative pending-card DB absent")
        cls.tmp = tempfile.mkdtemp(prefix="btstore-")
        # BYTE COPY. The live store is never opened by this suite.
        cls.copy = Path(cls.tmp) / "pending_cards.db"
        shutil.copy2(LIVE_DB, cls.copy)
        cls.before = cls.copy.read_bytes()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def _card_124_row(self):
        conn = sqlite3.connect(f"file:{self.copy}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "select * from pending_cards where request_id = ?", (CARD_124,)
        ).fetchone()
        conn.close()
        return row

    def test_the_handle_points_at_the_pending_card_database(self):
        store = PendingCardStore(self.copy)
        chat_id = str(self._card_124_row()["chat_id"])
        records = store.recent_activity_for_chat(
            channel="telegram_text", chat_id=chat_id,
            since_seconds=86400.0 * 30, limit=64,
        )
        self.assertTrue(
            any(r.request_id == CARD_124 for r in records),
            "card 124 not reachable through the store handle",
        )

    def test_card_124_flows_through_the_real_daemon_assembly(self):
        row = self._card_124_row()
        self.assertEqual(row["status"], "blocked")
        self.assertEqual(row["resolution_notes"], BLOCK_NOTE)

        daemon = _daemon_with_store(PendingCardStore(self.copy))
        daemon._last_between_turn_ts = 0.0        # fresh process
        block, events = daemon.build_between_turn_block(
            chat_id=str(row["chat_id"]), surface="telegram_surface",
        )

        self.assertTrue(block, "real assembly produced no block")
        self.assertIn(f"card_id: {CARD_124}", block)
        self.assertIn("terminal_state: blocked", block)
        self.assertIn("authority_permitted_execution: no", block)
        self.assertIn("execution_started: no", block)
        self.assertIn("observation_returned: no", block)
        self.assertIn(BLOCK_NOTE, block)
        self.assertIn("resolved_at: 2026-08-30T", block)
        self.assertTrue(any(e.request_id == CARD_124 for e in events))

    def test_no_card_is_mutated_by_being_read(self):
        row = self._card_124_row()
        daemon = _daemon_with_store(PendingCardStore(self.copy))
        daemon._last_between_turn_ts = 0.0
        for _ in range(3):
            daemon.build_between_turn_block(
                chat_id=str(row["chat_id"]), surface="telegram_surface",
            )
        after = self._card_124_row()
        self.assertEqual(after["status"], "blocked")
        self.assertEqual(after["resolved_at"], row["resolved_at"])
        self.assertIsNone(after["executed_at"])

    def test_reverting_the_wiring_breaks_this_test(self):
        """Prove the falsifier bites: the pre-repair resolution — reading
        `self.pipeline` / `self.card_store` — yields nothing on a daemon
        wired the way production wires one."""
        row = self._card_124_row()
        daemon = _daemon_with_store(PendingCardStore(self.copy))
        broken = (
            getattr(getattr(daemon, "pipeline", None), "card_store", None)
            or getattr(daemon, "card_store", None)
        )
        self.assertIsNone(broken, "the old wiring would have worked")
        # The repaired path finds the same store the assembly uses.
        self.assertIsNotNone(between_turn_card_store(daemon))
        _block, events = daemon.build_between_turn_block(
            chat_id=str(row["chat_id"]), surface="telegram_surface",
        )
        self.assertTrue(events)


if __name__ == "__main__":
    unittest.main()
