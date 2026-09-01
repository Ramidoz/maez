# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Prompt occupancy must not increase linearly with unresolved life.

At 92 pending proposals the inner-continuity block enumerated every one —
1,610 characters, 47% of Turn 28's entire prompt — and Maez began
reasoning about its own memory and continuity FROM the backlog. The queue
had stopped being storage and become ambient mental environment.

Keep the dreams. Remove the backlog pressure. Preserve their ancestry.
"""
from __future__ import annotations

import ast
import json
import os
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from core.routing.inner_continuity_facts import _dream_line
from core.evolution import dream_input_ancestry as dia

NOW = datetime(2026, 9, 1, tzinfo=timezone.utc)


def _db(tmp: Path, n: int) -> Path:
    p = tmp / "dream_proposals.db"
    con = sqlite3.connect(p)
    con.execute("CREATE TABLE dream_proposals (id INTEGER PRIMARY KEY, "
                "created_at REAL, status TEXT)")
    base = NOW.timestamp()
    for i in range(n):
        con.execute("INSERT INTO dream_proposals VALUES (?,?,?)",
                    (i + 1, base - (n - i) * 3600, "pending"))
    con.commit(); con.close()
    return p


class PromptSizeDoesNotGrowWithTheQueue(unittest.TestCase):
    def test_one_and_five_thousand_pending_render_the_same_size(self):
        with tempfile.TemporaryDirectory() as d:
            small = _dream_line(_db(Path(d), 1), NOW)
        with tempfile.TemporaryDirectory() as d:
            huge = _dream_line(_db(Path(d), 5000), NOW)
        self.assertLess(len(huge), 120)
        # the only growth permitted is the digits of the count itself
        self.assertLess(abs(len(huge) - len(small)), 30)

    def test_the_line_never_enumerates_proposals(self):
        with tempfile.TemporaryDirectory() as d:
            line = _dream_line(_db(Path(d), 97), NOW)
        self.assertNotIn("#1 ", line)
        self.assertNotIn("#17", line)
        self.assertEqual(line.count("age"), 0, "no per-proposal ages")
        self.assertIn("97 pending", line)

    def test_it_still_states_that_unresolved_interpretations_exist(self):
        with tempfile.TemporaryDirectory() as d:
            line = _dream_line(_db(Path(d), 97), NOW)
        self.assertIn("pending", line)
        self.assertIn("oldest", line)
        self.assertIn("newest", line)

    def test_an_empty_queue_says_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(_dream_line(_db(Path(d), 0), NOW), "")

    def test_no_proposal_text_column_is_even_read(self):
        """Content-blind by construction, not by discipline."""
        src = Path("core/routing/inner_continuity_facts.py").read_text()
        i = src.index("def _dream_line")
        body = src[i:src.index("\ndef ", i + 10)]
        self.assertIn("SELECT id, created_at", body)
        for column in ("content", "proposal", "body", "diff"):
            self.assertNotIn(f"SELECT {column}", body)


class ExistingDreamsAreUntouched(unittest.TestCase):
    def test_nothing_in_this_change_writes_to_the_dream_database(self):
        src = Path("core/routing/inner_continuity_facts.py").read_text()
        for verb in ("UPDATE ", "DELETE ", "INSERT ", "ALTER "):
            self.assertNotIn(verb, src)
        self.assertIn("mode=ro", src, "the queue is opened read-only")

    def test_the_ancestry_module_touches_no_dream_or_soul_store(self):
        tree = ast.parse(Path("core/evolution/dream_input_ancestry.py").read_text())
        for node in ast.walk(tree):
            mod = ""
            if isinstance(node, ast.ImportFrom):
                mod = node.module or ""
            elif isinstance(node, ast.Import):
                mod = " ".join(a.name for a in node.names)
            for forbidden in ("dream_state", "soul", "memory_manager", "chroma"):
                self.assertNotIn(forbidden, mod)


class FutureDreamsKeepTheirAncestry(unittest.TestCase):
    def _ancestry(self):
        return dia.build(
            proposal_id=132, generation_time="2026-09-01T00:00:00+00:00",
            brain_identity="qwen36-35b-sft",
            documents=["a" * 500, "b" * 100],
            ids=["raw-1", "raw-2"],
            metadatas=[{"type": "telegram_exchange", "provenance_source": "user_utterance",
                        "trust_tier": "lived"},
                       {"type": "proactive_opinion", "provenance_source": "introspection",
                        "trust_tier": "lived"}],
            rendered_input="- " + "a" * 300 + "\n- " + "b" * 100,
            output_proposal="An interpretation.", window_requested=40,
        )

    def test_every_window_member_is_identified_and_classified(self):
        a = self._ancestry()
        self.assertEqual(a.input_member_count, 2)
        m = a.members[0]
        self.assertEqual(m.source_id, "raw-1")
        self.assertEqual(m.source_type, "telegram_exchange")
        self.assertEqual(m.provenance_source, "user_utterance")
        self.assertEqual(m.trust_tier, "lived")
        self.assertEqual(len(m.content_sha256), 64)

    def test_truncation_is_visible_without_duplicating_the_memory(self):
        """500 chars existed; 300 were shown. Both facts survive."""
        m = self._ancestry().members[0]
        self.assertEqual(m.content_chars, 500)
        self.assertEqual(m.rendered_chars, 300)
        self.assertNotEqual(m.content_chars, m.rendered_chars)

    def test_the_exact_bytes_the_dream_saw_are_hashed(self):
        a = self._ancestry()
        self.assertEqual(a.rendered_input_sha256,
                         dia.sha256_hex("- " + "a" * 300 + "\n- " + "b" * 100))
        self.assertEqual(a.output_proposal_sha256, dia.sha256_hex("An interpretation."))

    def test_coverage_is_declared_so_a_short_window_is_visible(self):
        a = self._ancestry()
        self.assertEqual(a.window_requested, 40)
        self.assertEqual(a.input_member_count, 2)
        self.assertNotEqual(a.window_requested, a.input_member_count)

    def test_records_are_gated_off_by_default(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(dia.FLAG, None)
            self.assertFalse(dia.record(self._ancestry()))

    def test_a_record_round_trips(self):
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.dict(os.environ, {dia.FLAG: "1"}), \
                 mock.patch.object(dia, "_log_path", lambda: Path(d) / dia._LOG_NAME):
                self.assertTrue(dia.record(self._ancestry()))
                rows = [json.loads(l) for l in
                        (Path(d) / dia._LOG_NAME).read_text().splitlines() if l.strip()]
        self.assertEqual(rows[0]["proposal_id"], "132")
        self.assertEqual(len(rows[0]["members"]), 2)

    def test_the_dream_cycle_records_after_storing_and_never_blocks(self):
        src = Path("core/evolution/dream_state.py").read_text()
        store = src.index("prop_id = self._store_proposal(insight)")
        anc = src.index("_record_ancestry(")
        self.assertLess(store, anc, "ancestry is recorded after the proposal exists")
        window = src[anc - 900:anc + 700]
        self.assertIn("except Exception", window)
        # inputs are passed through unchanged — no filtering at the seam
        self.assertIn("documents=docs", window)
        self.assertIn("rendered_input=joined", window)


if __name__ == "__main__":
    unittest.main()
