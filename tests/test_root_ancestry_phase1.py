# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Nine descendants of one lived root are still one root.

THE DEFECT (confirmed 2026-09-03, dreams #137-141)

    One thing the owner said became nine durable rows that each read like a
    separate observation. Maez's inference returned as input, was
    elaborated, returned again, and reached a dream as corroboration.

WHAT AN EDGE MEANS

    Availability to the derivation. NOT influence, NOT support, NOT
    correctness. Ancestry says where an interpretation could have come
    from; replay says what actually mattered.

Checks A1-A8. A9 is live.
"""
from __future__ import annotations

import ast
import tempfile
import unittest
from pathlib import Path

from core.memory import root_ancestry as ra

OWNER = {"type": "telegram_exchange", "provenance_source": "user_utterance",
         "trust_tier": "lived"}
MINE = {"type": "proactive_opinion", "provenance_source": "introspection",
        "trust_tier": "lived"}


def _chain(n: int):
    """R1 -> D1 -> ... -> Dn, the overnight shape."""
    prior, prev = {}, "R1"
    store = {"R1": (OWNER, None)}
    for i in range(1, n + 1):
        did = f"D{i}"

        def lookup(pid, _store=store, _prior=prior):
            if pid in _store:
                return _store[pid]
            if pid in _prior:
                return MINE, _prior[pid]
            return None

        a = ra.build(artifact_id=did, derivation_kind="proactive_opinion",
                     parent_ids=[prev], lookup=lookup, meta=MINE)
        prior[did] = a.to_dict()
        prev = did
    return prior


class EdgesMeanAvailability(unittest.TestCase):
    def test_a2_a_lived_root_roots_to_itself(self):
        a = ra.build(artifact_id="D1", derivation_kind="proactive_opinion",
                     parent_ids=["R1"], lookup=lambda p: (OWNER, None), meta=MINE)
        self.assertEqual(a.authoritative_root_ids, ("R1",))
        self.assertEqual(a.root_coverage, ra.COVERAGE_KNOWN)

    def test_a3_a_maez_inference_never_becomes_a_root(self):
        prior = _chain(2)
        self.assertEqual(tuple(prior["D2"]["authoritative_root_ids"]), ("R1",))
        self.assertNotIn("D1", prior["D2"]["authoritative_root_ids"],
                         "that Maez inferred is a fact; its CONTENT is not evidence")

    def test_a4_roots_are_the_transitive_union_of_parents(self):
        store = {"R1": (OWNER, None), "R2": (OWNER, None)}
        a = ra.build(artifact_id="D", derivation_kind="dream_proposal",
                     parent_ids=["R1", "R2", "R1"],
                     lookup=lambda p: store.get(p), meta=MINE)
        self.assertEqual(a.authoritative_root_ids, ("R1", "R2"), "deduplicated")

    def test_a5_coverage_degrades_honestly(self):
        store = {"R1": (OWNER, None)}
        partial = ra.build(artifact_id="D", derivation_kind="dream_proposal",
                           parent_ids=["R1", "missing"],
                           lookup=lambda p: store.get(p), meta=MINE)
        self.assertEqual(partial.root_coverage, ra.COVERAGE_PARTIAL)
        none = ra.build(artifact_id="D", derivation_kind="dream_proposal",
                        parent_ids=["missing"], lookup=lambda p: None, meta=MINE)
        self.assertEqual(none.root_coverage, ra.COVERAGE_UNKNOWN)
        empty = ra.build(artifact_id="D", derivation_kind="dream_proposal",
                         parent_ids=[], lookup=lambda p: None, meta=MINE)
        self.assertEqual(empty.root_coverage, ra.COVERAGE_UNKNOWN)

    def test_a6_nothing_is_reconstructed_by_resemblance(self):
        src = Path("core/memory/root_ancestry.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        calls = {(getattr(c.func, "id", None) or getattr(c.func, "attr", None))
                 for c in ast.walk(tree) if isinstance(c, ast.Call)}
        for banned in ("similarity", "distance", "embed", "query", "search",
                       "SequenceMatcher", "ratio"):
            self.assertNotIn(banned, calls,
                             "an edge may never be inferred from resemblance")

    def test_epistemic_type_is_stored_never_guessed(self):
        a = ra.build(artifact_id="D", derivation_kind="dream_proposal",
                     parent_ids=[], lookup=lambda p: None, meta=None)
        self.assertEqual(a.epistemic_type["provenance_source"], "unknown")


class MultiplicityIsNotEvidence(unittest.TestCase):
    def test_a7_four_descendants_of_one_root_are_one_root(self):
        prior = _chain(4)
        eie = ra.effective_independent_evidence(
            [prior[f"D{i}"] for i in range(1, 5)]
        )
        self.assertEqual(eie["derived_artifacts"], 4)
        self.assertEqual(eie["independent_authoritative_roots"], 1)
        self.assertEqual(eie["derivative_inflation_ratio"], 4.0)

    def test_a_ratio_never_travels_without_its_coverage(self):
        """On a mixed-era window "1 root" means "1 root we can PROVE"."""
        prior = _chain(4)
        mixed = [prior[f"D{i}"] for i in range(1, 5)]
        mixed.append({"artifact_id": "old", "root_coverage": ra.COVERAGE_UNKNOWN,
                      "authoritative_root_ids": []})
        m = ra.effective_independent_evidence(mixed)
        self.assertIn("root_coverage_counts", m)
        self.assertAlmostEqual(m["root_coverage_fraction"], 4 / 5)
        line = ra.summary(mixed)
        self.assertIn("root_coverage", line)
        self.assertIn("provable", line.lower())
        self.assertIn("DIR", line)

    def test_the_measure_is_not_reachable_from_cognition(self):
        """A8: no ranking, selection or prompt path may read ancestry."""
        for path in ("core/routing/focused_cognition.py",
                     "core/evolution/dream_state.py",
                     "memory/memory_manager.py"):
            src = Path(path).read_text(encoding="utf-8")
            self.assertNotIn(
                "effective_independent_evidence", src,
                f"{path} must not consult the measure",
            )
            self.assertNotIn("authoritative_root_ids", src.split("root_ancestry")[0],
                             f"{path} must not branch on roots")


class ProducersEmitIt(unittest.TestCase):
    def test_a1_both_witnessed_producers_record(self):
        dream = Path("core/evolution/dream_state.py").read_text(encoding="utf-8")
        daemon = Path("daemon/maez_daemon.py").read_text(encoding="utf-8")
        self.assertIn('derivation_kind="dream_proposal"', dream)
        self.assertIn('derivation_kind="proactive_opinion"', daemon)

    def test_the_sink_is_append_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            sink = Path(tmp) / "root_ancestry.jsonl"
            for i in range(3):
                ra.record(ra.RootAncestry(artifact_id=f"a{i}",
                                          derivation_kind="dream_proposal"),
                          sink_path=sink)
            self.assertEqual(len(ra.read_all(sink_path=sink)), 3)

    def test_from_members_uses_the_witnessed_identities(self):
        members = [
            {"source_id": "x1", "source_type": "telegram_exchange",
             "provenance_source": "user_utterance", "trust_tier": "lived"},
            {"source_id": "x2", "source_type": "proactive_opinion",
             "provenance_source": "introspection", "trust_tier": "lived"},
        ]
        a = ra.from_members(artifact_id="d", derivation_kind="dream_proposal",
                            members=members, meta=MINE)
        self.assertEqual(a.parent_ids, ("x1", "x2"))
        self.assertEqual(a.authoritative_root_ids, ("x1",))
        self.assertEqual(a.root_coverage, ra.COVERAGE_PARTIAL)


if __name__ == "__main__":
    unittest.main()
