# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Ancestry, not credit (consolidation phase 2A, 2026-08-31).

The census found that Maez computes which memories a recall pulled and
whether the resulting turn was grounded, and never joins them: the
per-turn outcome record is content-free and carries no memory identity,
so no verdict can ever attach to the evidence that preceded it. Every
learning experiment downstream of that gap is unfalsifiable.

This seam records the join and stops there.

    An outcome can tell Maez what happened after evidence was present.
    It cannot, by itself, tell Maez what the evidence meant.

The load-bearing distinction is SELECTED vs DELIVERED.
`format_for_prompt` drops whole raw blocks from the tail when the recall
block exceeds its budget, so `trace.memory_ids` — captured before that
trim — names items cognition never saw. Linking those would fabricate
ancestry: the slice mistaken for the world, committed against the
substrate's own causal record.
"""
from __future__ import annotations

import unittest

from core.learning.evidence_ancestry import (
    RESOLUTION_AMBIGUOUS,
    RESOLUTION_RECEIPT,
    RESOLUTION_UNIQUE_PREFIX,
    RESOLUTION_UNRESOLVED,
    SURFACE_CHROMA_RECALL,
    SURFACE_LIVED_RECALL,
    EvidenceExposure,
    TurnAncestry,
    build_turn_ancestry,
    resolve_display_id,
)

# The renderer's own account of what survived the budget trim. Full
# identities, not the shortened forms it writes into the prompt.
SELECTED = ["core-aaa", "daily-bbb", "raw-ccc", "raw-ddd", "raw-eee"]
RECEIPT = {
    "schema_version": "recall_delivery_receipt.v1",
    "surface": SURFACE_CHROMA_RECALL,
    "delivered_ids": ["core-aaa", "daily-bbb", "raw-ccc"],
    "trimmed_ids": ["raw-ddd", "raw-eee"],
    "display_id_chars": 16,
    "artifact_sha256": "0" * 64,
}


def _ancestry(outcome: str = "answered_grounded", **kw) -> TurnAncestry:
    return build_turn_ancestry(
        trace_id="t-1", surface="telegram_surface",
        selected={SURFACE_CHROMA_RECALL: SELECTED},
        receipts={SURFACE_CHROMA_RECALL: RECEIPT},
        outcome_class=outcome, **kw,
    )


class DeliveredIsNotSelectedTests(unittest.TestCase):
    """Proof 1 — evidence not delivered to cognition is not linked."""

    def test_trimmed_entries_are_recorded_as_not_delivered(self):
        anc = _ancestry()
        self.assertEqual(anc.delivered_ids,
                         ("core-aaa", "daily-bbb", "raw-ccc"))
        self.assertEqual(anc.selected_not_delivered_ids,
                         ("raw-ddd", "raw-eee"))

    def test_the_undelivered_are_present_but_marked_false(self):
        """Not silently dropped — a reader must see the difference."""
        anc = _ancestry()
        self.assertEqual(len(anc.exposures), 5)
        by_id = {e.evidence_id: e for e in anc.exposures}
        self.assertFalse(by_id["raw-ddd"].delivered)
        self.assertTrue(by_id["core-aaa"].delivered)

    def test_delivery_comes_from_the_renderer_not_the_prose(self):
        anc = _ancestry()
        for e in anc.exposures:
            self.assertEqual(e.resolution, RESOLUTION_RECEIPT)

    def test_no_receipt_means_unknown_not_assumed(self):
        """A surface with no receipt producer must not be guessed either
        way — lived_recall has none yet."""
        anc = build_turn_ancestry(
            trace_id="t", surface="s",
            selected={SURFACE_LIVED_RECALL: ["ep-1", "ep-2"]}, receipts={})
        self.assertEqual(anc.delivered_ids, ())
        for e in anc.exposures:
            self.assertEqual(e.resolution, RESOLUTION_UNRESOLVED)

    def test_no_double_counting_of_the_same_memory(self):
        """The live failure: 179 real items became 336 exposures, each
        counted once as its full id and once as its display prefix."""
        anc = _ancestry()
        self.assertEqual(len(anc.exposures), len(SELECTED))
        self.assertEqual(
            len(anc.delivered_ids) + len(anc.selected_not_delivered_ids),
            len(SELECTED))

    def test_surfaces_stay_separate(self):
        anc = build_turn_ancestry(
            trace_id="t", surface="s",
            selected={SURFACE_CHROMA_RECALL: ["core-aaa"],
                      SURFACE_LIVED_RECALL: ["ep-zzz"]},
            receipts={SURFACE_CHROMA_RECALL: RECEIPT})
        by_id = {e.evidence_id: e for e in anc.exposures}
        self.assertTrue(by_id["core-aaa"].delivered)
        self.assertFalse(by_id["ep-zzz"].delivered)
        self.assertEqual(by_id["ep-zzz"].surface, SURFACE_LIVED_RECALL)

    def test_an_unknown_surface_degrades_rather_than_lying(self):
        self.assertEqual(
            EvidenceExposure("x", "not_a_real_surface", True).surface,
            "unknown_surface")


class NoCreditIsAssignedTests(unittest.TestCase):
    """Proofs 2 and 3 — outcomes describe the turn, never the items."""

    def test_a_grounded_turn_marks_no_memory_good(self):
        rows = _ancestry("answered_grounded").to_rows()
        for row in rows:
            self.assertEqual(row["turn_outcome_class"], "answered_grounded")
            for key in row:
                self.assertNotIn("useful", key)
                self.assertNotIn("credit", key)
                self.assertNotIn("helped", key)
                self.assertNotIn("score", key)
                self.assertNotIn("weight", key)
                self.assertNotIn("good", key)

    def test_an_ungrounded_turn_marks_no_memory_bad(self):
        rows = _ancestry("answered_ungrounded").to_rows()
        for row in rows:
            self.assertEqual(row["turn_outcome_class"], "answered_ungrounded")
            for key in row:
                self.assertNotIn("blame", key)
                self.assertNotIn("bad", key)
                self.assertNotIn("penalt", key)
                self.assertNotIn("demote", key)

    def test_opposite_outcomes_produce_identical_per_item_facts(self):
        """The ONLY difference between a grounded and an ungrounded turn
        is the turn-level context. Nothing about any item changes."""
        grounded = _ancestry("answered_grounded")
        ungrounded = _ancestry("answered_ungrounded")
        self.assertEqual(
            [(e.evidence_id, e.surface, e.delivered) for e in grounded.exposures],
            [(e.evidence_id, e.surface, e.delivered) for e in ungrounded.exposures],
        )
        for a, b in zip(grounded.to_rows(), ungrounded.to_rows(), strict=True):
            differing = {k for k in a if a[k] != b[k]}
            self.assertEqual(differing, {"turn_outcome_class"})

    def test_the_record_carries_no_verdict_field_at_all(self):
        import dataclasses

        names = {f.name for f in dataclasses.fields(TurnAncestry)}
        names |= {f.name for f in dataclasses.fields(EvidenceExposure)}
        for forbidden in ("usefulness", "credit", "reward", "score",
                          "weight", "promotion", "durability", "verdict",
                          "helpful", "rank"):
            self.assertNotIn(forbidden, " ".join(names))

    def test_the_module_is_pure_and_writes_nothing(self):
        """No store, no I/O — ancestry is computed, not actuated."""
        import ast
        import inspect

        from core.learning import evidence_ancestry

        tree = ast.parse(inspect.getsource(evidence_ancestry))
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                mod = getattr(node, "module", "") or ""
                names = " ".join(a.name for a in node.names)
                for banned in ("sqlite3", "memory_manager", "requests",
                               "subprocess", "soul"):
                    self.assertNotIn(banned, mod + " " + names)
            if isinstance(node, ast.Call):
                fn = getattr(node.func, "id", getattr(node.func, "attr", ""))
                self.assertNotIn(fn, {"open", "connect", "execute", "commit"})


class NothingElseChangedTests(unittest.TestCase):
    """Proofs 4-9 — the seam is observational."""

    def test_4_ranking_behaviour_is_unchanged(self):
        """memory_manager.py DOES change (it now emits a delivery
        receipt), so the proof is behavioural: every ranking-critical
        function is byte-identical to its committed version, and
        memory_scoring is untouched entirely."""
        import ast
        import subprocess

        changed = subprocess.run(
            ["git", "diff", "--name-only", "HEAD"],
            capture_output=True, text=True, cwd="/home/rohit/maez",
        ).stdout.split()
        self.assertNotIn("core/memory/memory_scoring.py", changed)

        head = subprocess.run(
            ["git", "show", "HEAD:memory/memory_manager.py"],
            capture_output=True, text=True, cwd="/home/rohit/maez").stdout
        from pathlib import Path

        now = Path("/home/rohit/maez/memory/memory_manager.py").read_text()

        def _fn_src(source: str, name: str) -> str:
            tree = ast.parse(source)
            for node in ast.walk(tree):
                if isinstance(node, ast.FunctionDef) and node.name == name:
                    return ast.dump(node)
            return ""

        for fn in ("_promotion_adjusted_distance", "_promotion_rank_key",
                   "_topic_rerank", "recency_factor", "_query_collection",
                   "recall_for_telegram_living"):
            before, after = _fn_src(head, fn), _fn_src(now, fn)
            if before or after:
                self.assertEqual(before, after, f"{fn} changed")

    def test_4b_rendered_text_is_byte_identical_to_before(self):
        """The model-visible block must not be altered to make
        instrumentation easier."""
        from memory.memory_manager import MemoryManager

        m = MemoryManager.__new__(MemoryManager)
        recalled = {"core": [{"id": "core-" + "a" * 20, "content": "x"}],
                    "daily": [], "raw": [{"id": "raw-" + "b" * 20,
                                          "content": "y" * 3000}]}
        text, receipt = m.format_for_prompt_with_receipt(recalled, max_chars=900)
        self.assertEqual(m.format_for_prompt(recalled, max_chars=900), text)
        # the prompt still shows the SHORTENED id, not the full identity
        self.assertIn(("core-" + "a" * 20)[:16], text)
        self.assertNotIn("core-" + "a" * 20, text)

    def test_5_recall_promotion_stays_off(self):
        from pathlib import Path

        for cfg in ("config/.env", "/home/rohit/.config/maez/model.env"):
            try:
                text = Path(cfg).read_text()
            except OSError:
                continue
            for line in text.splitlines():
                line = line.strip()
                if line.startswith("MAEZ_RECALL_PROMOTION_ENABLED"):
                    self.assertTrue(line.endswith("=0"), line)

    def test_6_no_deletion_or_deweighting_path_is_introduced(self):
        import inspect

        from core.learning import evidence_ancestry

        source = inspect.getsource(evidence_ancestry)
        for banned in ("delete", "prune", "deweight", "forget", "decay"):
            self.assertNotIn(banned, source.lower().replace("deleted", ""))

    def test_7_no_self_description_write(self):
        import inspect

        from core.learning import evidence_ancestry

        source = inspect.getsource(evidence_ancestry).lower()
        for banned in ("soul", "self_card", "write_soul_note",
                       "edit_soul_section", "prompt_snippet"):
            self.assertNotIn(banned, source)

    def test_8_consequence_memory_scope_is_unchanged(self):
        """The one live consequence loop keeps its planner-only shape."""
        import inspect

        from core.brain import brain_loop

        source = inspect.getsource(brain_loop)
        self.assertIn("window_hours=168", source)
        self.assertIn("exclude_classes=_cm.SCAR_CLASSES", source)

    def test_9_ledger_untouched_and_unborn(self):
        import os
        import subprocess

        changed = subprocess.run(
            ["git", "diff", "--name-only", "HEAD"],
            capture_output=True, text=True, cwd="/home/rohit/maez",
        ).stdout
        self.assertNotIn("core/ledger/", changed)
        self.assertEqual(os.path.getsize("/home/rohit/maez/memory/ledger.db"), 0)

    def test_the_recall_outcome_record_stays_content_free(self):
        """The join lives in the trace, so the content-free telemetry
        record is not widened to carry memory identity."""
        import dataclasses

        from core.routing.recall_outcome import RecallOutcome

        names = {f.name for f in dataclasses.fields(RecallOutcome)}
        for banned in ("memory_id", "memory_ids", "evidence_id",
                       "evidence_ids", "exposures"):
            self.assertNotIn(banned, names)


class CollidingPrefixTests(unittest.TestCase):
    """The fixture the first attempt lacked.

    Two DIFFERENT full ids whose first 16 characters are identical. The
    earlier fixtures used ids short enough to survive truncation, which
    is why the live failure got through: the fixture was inside the
    aperture it was meant to test.
    """

    A = "core-abcdefghijk-ALPHA"
    B = "core-abcdefghijk-BETA"

    def setUp(self):
        self.assertEqual(self.A[:16], self.B[:16], "fixture must collide")

    def test_the_renderer_reports_both_full_identities(self):
        from memory.memory_manager import MemoryManager

        m = MemoryManager.__new__(MemoryManager)
        recalled = {"core": [{"id": self.A, "content": "alpha"},
                             {"id": self.B, "content": "beta"}],
                    "daily": [], "raw": [{"id": "raw-" + "z" * 30,
                                          "content": "R" * 4000}]}
        text, receipt = m.format_for_prompt_with_receipt(recalled, max_chars=1200)

        # display may stay shortened
        self.assertIn(self.A[:16], text)
        self.assertNotIn(self.A, text)
        # receipt carries the exact identities anyway
        self.assertIn(self.A, receipt["delivered_ids"])
        self.assertIn(self.B, receipt["delivered_ids"])
        # only what was rendered is delivered; the trimmed tail is not
        self.assertEqual(receipt["trimmed_ids"], ["raw-" + "z" * 30])

    def test_ancestry_never_guesses_from_a_shared_prefix(self):
        anc = build_turn_ancestry(
            trace_id="t", surface="s",
            selected={SURFACE_CHROMA_RECALL: [self.A, self.B, "raw-zzz"]},
            receipts={SURFACE_CHROMA_RECALL: {
                "delivered_ids": [self.A, self.B],
                "trimmed_ids": ["raw-zzz"]}},
            outcome_class="answered_grounded")
        self.assertEqual(set(anc.delivered_ids), {self.A, self.B})
        self.assertEqual(anc.selected_not_delivered_ids, ("raw-zzz",))
        self.assertEqual(len(anc.exposures), 3)

    def test_legacy_ambiguous_prefix_is_refused_not_picked(self):
        resolved, how = resolve_display_id(self.A[:16], [self.A, self.B])
        self.assertEqual(how, RESOLUTION_AMBIGUOUS)
        self.assertNotIn(resolved, (self.A, self.B))

    def test_legacy_unique_prefix_resolves_explicitly(self):
        resolved, how = resolve_display_id("core-abcdefghijk-A",
                                           [self.A, self.B])
        self.assertEqual(how, RESOLUTION_UNIQUE_PREFIX)
        self.assertEqual(resolved, self.A)

    def test_legacy_unknown_prefix_stays_unresolved(self):
        _, how = resolve_display_id("core-nothing", [self.A, self.B])
        self.assertEqual(how, RESOLUTION_UNRESOLVED)

    def test_outcome_still_changes_no_per_item_fact(self):
        def rows(outcome):
            return build_turn_ancestry(
                trace_id="t", surface="s",
                selected={SURFACE_CHROMA_RECALL: [self.A, self.B]},
                receipts={SURFACE_CHROMA_RECALL: {
                    "delivered_ids": [self.A], "trimmed_ids": [self.B]}},
                outcome_class=outcome).to_rows()

        for a, b in zip(rows("answered_grounded"), rows("answered_ungrounded"),
                        strict=True):
            self.assertEqual({k for k in a if a[k] != b[k]},
                             {"turn_outcome_class"})


class TraceCarriesTheJoinTests(unittest.TestCase):
    def test_the_trace_has_an_ancestry_field_defaulting_empty(self):
        from core.turn_traces.trace_schema import Trace

        t = Trace.start(surface="telegram_surface", user_text="u")
        self.assertEqual(t.evidence_ancestry, {})

    def test_a_populated_ancestry_round_trips_through_the_row(self):
        from core.turn_traces.trace_schema import Trace

        t = Trace.start(surface="telegram_surface", user_text="u")
        t.evidence_ancestry = _ancestry().to_dict()
        row = t.to_dict() if hasattr(t, "to_dict") else t.__dict__
        self.assertEqual(len(row["evidence_ancestry"]["exposures"]), 5)
        self.assertEqual(row["evidence_ancestry"]["outcome_class"],
                         "answered_grounded")

    def test_no_new_store_was_created(self):
        import os

        self.assertFalse(
            os.path.exists("/home/rohit/maez/memory/evidence_ancestry.db"),
            "ancestry belongs in the existing trace, not a new store",
        )


if __name__ == "__main__":
    unittest.main()
