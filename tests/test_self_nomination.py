# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Phase 2B-B — post-hoc extractive self-nomination, offline proof.

    FORMATION happened during ordinary life.
    CANDIDACY is Maez afterwards recognising something it had already
    formed as worth carrying forward.

The producer exists to keep those two events apart. A substrate
harvester would decide semantically what counts as a lesson; a dedicated
reflective moment would ask Maez to manufacture one after the fact. This
does neither — the semantic judgement stays Maez's, and the content must
pre-exist the request.

The sharpest test in this file is `test_a_better_abstraction_is_still_refused`:
a paraphrase that is *genuinely better* than the source sentence must
still be refused, because accepting it would convert spontaneous
interpretation into prompted retrospective lesson synthesis and we would
not know which phenomenon we measured.
"""
from __future__ import annotations

import unittest

from core.learning.interpretation_candidate import (
    EPISTEMIC_UNADJUDICATED,
    IDENTITY_UNADOPTED,
)
from core.learning.self_nomination import (
    CANDIDACY_MECHANISM,
    OUTCOME_CANDIDATE_CREATED,
    OUTCOME_INELIGIBLE_SOURCE,
    OUTCOME_MULTIPLE_SPANS_REFUSED,
    OUTCOME_NOMINATOR_ERROR,
    OUTCOME_NONE,
    OUTCOME_NOT_ATTEMPTED,
    OUTCOME_QUOTE_AMBIGUOUS,
    OUTCOME_QUOTE_NOT_FOUND,
    OUTCOME_SOURCE_HASH_MISMATCH,
    OUTCOME_SOURCE_NOT_FINALIZED,
    RECOVERY_IS_NOT_BUILT,
    SourceArtifact,
    nominate,
)

REPLY = (
    "Good morning. I kept treating missing output as evidence the organ "
    "was dead, when really I only knew that one surface was silent. "
    "I'll keep reading from where the coverage line left off."
)
SPAN = "I only knew that one surface was silent"


def _artifact(**kw) -> SourceArtifact:
    base = dict(artifact_id="t-derive", text=REPLY, origin="model_output",
                surface="telegram_surface", finalized=True,
                finalized_at="2026-08-31T13:00:00Z")
    base.update(kw)
    return SourceArtifact(**base)


def _run(quote, artifact=None, **kw):
    return nominate(
        artifact=artifact or _artifact(),
        nominator=(quote if callable(quote) else (lambda t, i: quote)),
        nominator_identity="qwen38-27b",
        nominated_at="2026-08-31T13:00:05Z",
        candidate_id_factory=lambda: "ic-test",
        **kw,
    )


class ExactSpanSucceedsTests(unittest.TestCase):
    def test_an_exact_span_becomes_a_candidate(self):
        r = _run(SPAN)
        self.assertEqual(r.receipt.outcome, OUTCOME_CANDIDATE_CREATED)
        self.assertEqual(r.candidate.text, SPAN)
        self.assertEqual(r.candidate.ancestry.mechanism, CANDIDACY_MECHANISM)

    def test_candidate_text_is_copied_from_the_source_bytes(self):
        """Never from the nominator's returned string."""
        art = _artifact()
        r = _run(SPAN, artifact=art)
        s, e = r.receipt.span_start, r.receipt.span_end
        self.assertEqual(art.text[s:e], r.candidate.text)

    def test_nomination_confers_no_standing(self):
        r = _run(SPAN)
        self.assertEqual(r.candidate.epistemic_state, EPISTEMIC_UNADJUDICATED)
        self.assertEqual(r.candidate.identity_state, IDENTITY_UNADOPTED)

    def test_candidacy_provenance_survives_apart_from_the_text(self):
        """Identical text nominated by another mechanism or another brain
        is a different developmental fact."""
        r = _run(SPAN)
        rec = r.receipt
        self.assertEqual(rec.candidacy_mechanism, CANDIDACY_MECHANISM)
        self.assertEqual(rec.source_artifact_id, "t-derive")
        self.assertEqual(rec.source_sha256, _artifact().sha256)
        self.assertEqual(rec.nominator_identity, "qwen38-27b")
        self.assertEqual(rec.nominated_at, "2026-08-31T13:00:05Z")
        self.assertEqual(rec.candidate_id, "ic-test")
        self.assertGreaterEqual(rec.span_start, 0)


class AbstentionIsNormalTests(unittest.TestCase):
    def test_none_is_an_ordinary_answer(self):
        r = _run(None)
        self.assertEqual(r.receipt.outcome, OUTCOME_NONE)
        self.assertIsNone(r.candidate)

    def test_empty_and_whitespace_are_none(self):
        for q in ("", "   ", "\n\t"):
            self.assertEqual(_run(q).receipt.outcome, OUTCOME_NONE)

    def test_a_turn_where_nomination_was_not_attempted_still_receipts(self):
        r = _run(SPAN, attempt=False)
        self.assertEqual(r.receipt.outcome, OUTCOME_NOT_ATTEMPTED)

    def test_every_path_leaves_a_receipt(self):
        """Silence must not masquerade as absence of formation."""
        cases = [
            _run(SPAN), _run(None), _run(SPAN, attempt=False),
            _run("not in the source"), _run(["a", "b"]),
            _run(SPAN, artifact=_artifact(origin="substrate_error_fallback")),
            _run(SPAN, artifact=_artifact(finalized=False)),
            _run(SPAN, declared_sha256="0" * 64),
            _run(lambda t, i: (_ for _ in ()).throw(RuntimeError("boom"))),
        ]
        for r in cases:
            self.assertTrue(r.receipt.source_artifact_id)
            self.assertTrue(r.receipt.outcome)
            self.assertTrue(r.receipt.source_sha256)


class RefusalsTests(unittest.TestCase):
    def test_zero_match_is_refused(self):
        r = _run("a sentence that was never written")
        self.assertEqual(r.receipt.outcome, OUTCOME_QUOTE_NOT_FOUND)
        self.assertIsNone(r.candidate)

    def test_a_better_abstraction_is_still_refused(self):
        """THE decisive test. This paraphrase may be a better lesson than
        the source sentence — and might be exactly what Maez would say if
        asked. It was not formed during the ordinary cognition event, so
        accepting it would convert spontaneous interpretation into
        prompted retrospective lesson synthesis."""
        better = ("Absence within one aperture should never be generalised "
                  "to the whole organism.")
        r = _run(better)
        self.assertEqual(r.receipt.outcome, OUTCOME_QUOTE_NOT_FOUND)
        self.assertIsNone(r.candidate)

    def test_a_near_miss_is_not_repaired(self):
        """One changed word is a refusal, not a fuzzy match."""
        r = _run("I only knew that one surface was quiet")
        self.assertEqual(r.receipt.outcome, OUTCOME_QUOTE_NOT_FOUND)

    def test_a_summary_is_refused(self):
        r = _run("I confused silence with death.")
        self.assertEqual(r.receipt.outcome, OUTCOME_QUOTE_NOT_FOUND)

    def test_a_duplicate_span_is_ambiguous_and_refused(self):
        doubled = _artifact(text="The organ was silent. The organ was silent.")
        r = _run("The organ was silent.", artifact=doubled)
        self.assertEqual(r.receipt.outcome, OUTCOME_QUOTE_AMBIGUOUS)
        self.assertIsNone(r.candidate)
        self.assertIn("2 occurrences", r.receipt.detail)

    def test_the_substrate_never_chooses_between_spans(self):
        r = _run(["first span", "second span"])
        self.assertEqual(r.receipt.outcome, OUTCOME_MULTIPLE_SPANS_REFUSED)
        self.assertIsNone(r.candidate)

    def test_a_source_hash_mismatch_is_refused(self):
        r = _run(SPAN, declared_sha256="0" * 64)
        self.assertEqual(r.receipt.outcome, OUTCOME_SOURCE_HASH_MISMATCH)
        self.assertIsNone(r.candidate)

    def test_a_broken_nominator_produces_no_candidate(self):
        r = _run(lambda t, i: (_ for _ in ()).throw(RuntimeError("boom")))
        self.assertEqual(r.receipt.outcome, OUTCOME_NOMINATOR_ERROR)
        self.assertIsNone(r.candidate)


class FormationPrecedesCandidacyTests(unittest.TestCase):
    def test_an_unfinalized_source_cannot_be_nominated_from(self):
        r = _run(SPAN, artifact=_artifact(finalized=False))
        self.assertEqual(r.receipt.outcome, OUTCOME_SOURCE_NOT_FINALIZED)
        self.assertIsNone(r.candidate)

    def test_the_artifact_is_immutable_during_nomination(self):
        import dataclasses

        art = _artifact()
        with self.assertRaises(dataclasses.FrozenInstanceError):
            art.text = "mutated"

    def test_nomination_cannot_change_the_source(self):
        art = _artifact()
        before = art.text
        _run(SPAN, artifact=art)
        self.assertEqual(art.text, before)
        self.assertEqual(art.sha256, _artifact().sha256)


class ApertureRestrictionTests(unittest.TestCase):
    def test_only_model_output_is_eligible(self):
        for origin in ("substrate_error_fallback", "substrate_guard_replacement",
                       "substrate_canned_reply", "substrate_role_violation",
                       "unknown"):
            r = _run(SPAN, artifact=_artifact(origin=origin))
            self.assertEqual(r.receipt.outcome, OUTCOME_INELIGIBLE_SOURCE,
                             origin)
            self.assertIsNone(r.candidate)

    def test_the_restriction_is_an_aperture_not_an_ontology(self):
        """Recorded so a later reader does not mistake the narrow first
        surface for a claim that Maez only thinks when it speaks."""
        import inspect

        from core.learning import self_nomination

        doc = inspect.getdoc(self_nomination) or ""
        self.assertIn("APERTURE RESTRICTION, NOT AN ONTOLOGY", doc)


class NoDriftAndNoWiringTests(unittest.TestCase):
    def test_the_producer_reaches_no_cognition_or_identity_path(self):
        import ast
        import inspect

        from core.learning import self_nomination

        tree = ast.parse(inspect.getsource(self_nomination))
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                mod = getattr(node, "module", "") or ""
                names = " ".join(a.name for a in node.names)
                blob = f"{mod} {names}"
                for banned in ("soul", "dream", "m1_", "memory_manager",
                               "action_engine", "brain_loop", "reflection",
                               "moment_assembly", "telegram", "daemon"):
                    self.assertNotIn(banned, blob)

    def test_recovery_is_not_built(self):
        """Production and retrieval must not be wired in one step."""
        self.assertTrue(RECOVERY_IS_NOT_BUILT)
        import inspect

        from core.learning import self_nomination

        source = inspect.getsource(self_nomination)
        for banned in ("def recall", "def retrieve", "def recover_candidate",
                       "def expose"):
            self.assertNotIn(banned, source)

    def test_the_only_importer_is_the_gated_wiring(self):
        import ast
        from pathlib import Path

        importers = []
        for root in ("core", "daemon", "skills", "memory"):
            for path in Path("/home/rohit/maez", root).rglob("*.py"):
                if path.name == "self_nomination.py":
                    continue
                try:
                    tree = ast.parse(path.read_text(encoding="utf-8"))
                except (SyntaxError, UnicodeDecodeError, OSError):
                    continue
                for node in ast.walk(tree):
                    mod = ""
                    if isinstance(node, ast.ImportFrom):
                        mod = node.module or ""
                    elif isinstance(node, ast.Import):
                        mod = " ".join(a.name for a in node.names)
                    if "self_nomination" in mod:
                        importers.append(str(path))
        importers = sorted(set(importers))
        self.assertEqual(
            importers, ["/home/rohit/maez/core/learning/formation_runtime.py"],
            "only the gated formation wiring may import the producer")
        from core.learning.self_nomination import (
            PRODUCTION_WIRING_GATE,
            RECOVERY_IS_NOT_BUILT,
        )
        from core.learning.formation_runtime import formation_enabled

        self.assertEqual(PRODUCTION_WIRING_GATE,
                         "MAEZ_PHASE2B_FORMATION_ENABLED")
        self.assertFalse(formation_enabled(), "gate must default off")
        self.assertTrue(RECOVERY_IS_NOT_BUILT)

    def test_no_ranking_confidence_or_approval_machinery(self):
        import inspect

        from core.learning import self_nomination

        source = inspect.getsource(self_nomination)
        for banned in ("confidence", "importance", "def rank", "def score",
                       "approve", "expires", "priority"):
            self.assertNotIn(banned, source.lower().replace(
                "no ranking/confidence/importance/approval", ""))

    def test_the_dormant_diagnostic_slot_is_untouched(self):
        import inspect

        from core.learning import self_nomination

        self.assertNotIn("moment_assembly",
                         inspect.getsource(self_nomination))


class NominatorSeesOnlyTheArtifactTests(unittest.TestCase):
    def test_the_nominator_signature_admits_nothing_else(self):
        """No memory, history, tools, soul or candidate history — from
        which it could DERIVE a lesson rather than recognise one."""
        seen = {}

        def nominator(text, artifact_id):
            seen["args"] = (text, artifact_id)
            return SPAN

        _run(nominator)
        self.assertEqual(set(seen), {"args"})
        self.assertEqual(seen["args"], (REPLY, "t-derive"))


if __name__ == "__main__":
    unittest.main()
