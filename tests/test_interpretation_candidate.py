# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Phase 2B-A anatomy — a provenance floor for meaning.

The module must be almost frustratingly incapable of learning. It records
what Maez formed, from what, whether it was actually present later, what
followed, and how various actors read that — and nothing in the substrate
says whether Maez was right.

Each constraint here was earned by an observed failure, not chosen:

  * `[DREAM]` was a marker with two producers and zero consumers —
    decorative, forgeable, and erased by a later pass with no structured
    record tying the text to its proposals;
  * ancestry reconstructed from display text produced 336 exposures from
    179 real items;
  * a dedup key that collapsed distinct requests made "attempted and
    blocked" indistinguishable from "never attempted".
"""
from __future__ import annotations

import dataclasses
import unittest

from core.learning.interpretation_candidate import (
    ASSESSMENT_CONTRADICTING,
    ASSESSMENT_SUPPORTING,
    EPISTEMIC_UNADJUDICATED,
    HAS_PRODUCTION_PRODUCER,
    HAS_PRODUCTION_WIRING,
    IDENTITY_UNADOPTED,
    PRODUCTION_PRODUCER_MODULE,
    PRODUCTION_WIRING_DEFAULT_ON,
    RECOVERY_DELIVERED,
    RECOVERY_ELIGIBLE_NOT_SELECTED,
    RECOVERY_FAILED_UNKNOWN,
    RECOVERY_NOT_ATTEMPTED,
    RECOVERY_OUTSIDE_APERTURE,
    RECOVERY_SELECTED_BUT_TRIMMED,
    RECOVERY_STATES,
    ConsequenceAssessment,
    ConsequenceEvent,
    InterpretationCandidate,
    RecoveryEvent,
    chain_for_trace,
    intake,
)

TEXT = "When authority blocks a read, the refusal is itself evidence."


def _candidate(**kw) -> InterpretationCandidate:
    base = dict(
        candidate_id="C1", text=TEXT, derived_at="2026-08-31T13:00:00Z",
        mechanism="fixture", derived_in_trace_id="t-derive",
        evidence_delivered_ids=("core-aaa", "core-bbb"),
        evidence_not_delivered_ids=("raw-ccc",),
        evidence_surface="chroma_recall",
    )
    base.update(kw)
    return intake(**base)


class NoMoversTests(unittest.TestCase):
    """Both axes are frozen for the whole phase."""

    def test_a_new_candidate_is_unadjudicated_and_unadopted(self):
        c = _candidate()
        self.assertEqual(c.epistemic_state, EPISTEMIC_UNADJUDICATED)
        self.assertEqual(c.identity_state, IDENTITY_UNADOPTED)

    def test_no_epistemic_mover_exists(self):
        with self.assertRaises(ValueError):
            InterpretationCandidate(candidate_id="X", text="t",
                                    derived_at="n",
                                    epistemic_state="supported")

    def test_no_identity_mover_exists(self):
        with self.assertRaises(ValueError):
            InterpretationCandidate(candidate_id="X", text="t",
                                    derived_at="n",
                                    identity_state="adopted")

    def test_the_epistemic_axis_has_no_grantor_field(self):
        """A grantor would encode that some actor can GRANT epistemic
        standing. Evidence and consequence may support or contradict; an
        authority may permit storage, never warrant."""
        names = {f.name for f in dataclasses.fields(InterpretationCandidate)}
        for forbidden in ("granted_by", "epistemic_granted_by",
                          "granted_at", "grantor", "approved_by",
                          "epistemic_score", "confidence", "weight"):
            self.assertNotIn(forbidden, names)

    def test_no_credit_or_promotion_machinery_exists(self):
        import inspect

        from core.learning import interpretation_candidate as mod

        source = inspect.getsource(mod)
        for banned in ("def promote", "def score", "def credit",
                       "def reinforce", "def adjudicate", "def adopt"):
            self.assertNotIn(banned, source)


class ImmutabilityTests(unittest.TestCase):
    """Learning must not rewrite the record of what was believed."""

    def test_candidate_text_cannot_be_mutated(self):
        c = _candidate()
        with self.assertRaises(dataclasses.FrozenInstanceError):
            c.text = "something else"

    def test_a_revision_is_a_new_candidate_pointing_back(self):
        c1 = _candidate()
        c2 = c1.revise_as_new(candidate_id="C2", text="A revised view.",
                              derived_at="2026-09-01T00:00:00Z")
        self.assertEqual(c2.derived_from, "C1")
        self.assertEqual(c1.text, TEXT, "the original must be untouched")
        self.assertNotEqual(c1.content_digest, c2.content_digest)

    def test_the_digest_witnesses_the_original_text(self):
        c = _candidate()
        self.assertEqual(c.content_digest, _candidate().content_digest)
        self.assertNotEqual(
            c.content_digest,
            _candidate(text="different").content_digest)

    def test_there_is_no_in_place_edit_path(self):
        import inspect

        from core.learning import interpretation_candidate as mod

        source = inspect.getsource(mod)
        for banned in ("def edit", "def update_text", "def rewrite",
                       "def set_text"):
            self.assertNotIn(banned, source)


class NonRecoveryIsNotOneBucketTests(unittest.TestCase):
    """A negative retrieval result needs coverage as much as a positive
    one needs identity — and the three events must not be one word.

    Split 2026-08-31 for Phase 2B-C0: C0 has no selector, so calling a
    candidate `eligible_not_selected` would assert a selection process
    considered and declined it. Nothing in C0 could support that.
    """

    def test_the_three_dimensions_are_independent(self):
        from core.learning.interpretation_candidate import (
            APERTURE_STATES, SELECTION_STATES, DELIVERY_STATES,
            APERTURE_SEARCHED_COMPLETE, SELECTION_NOT_RUN,
            DELIVERY_NOT_ATTEMPTED,
        )
        self.assertEqual(len(APERTURE_STATES), 4)
        self.assertEqual(len(SELECTION_STATES), 3)
        self.assertEqual(len(DELIVERY_STATES), 3)
        # The Phase 2B-C0 shape: provably searched, no selector, nothing
        # delivered. Unrepresentable in the v1 flat vocabulary.
        ev = RecoveryEvent(trace_id="t", aperture_state=APERTURE_SEARCHED_COMPLETE,
                           selection_state=SELECTION_NOT_RUN,
                           delivery_state=DELIVERY_NOT_ATTEMPTED,
                           aperture_searched="all_candidates", coverage_known=True)
        self.assertEqual(ev.aperture_state, APERTURE_SEARCHED_COMPLETE)
        self.assertEqual(ev.selection_state, SELECTION_NOT_RUN)
        self.assertFalse(ev.delivered)

    def test_being_in_the_aperture_is_not_remembering(self):
        from core.learning.interpretation_candidate import (
            APERTURE_SEARCHED_COMPLETE, SELECTION_NOT_RUN)
        ev = RecoveryEvent(trace_id="t", aperture_state=APERTURE_SEARCHED_COMPLETE,
                           selection_state=SELECTION_NOT_RUN, coverage_known=True)
        self.assertFalse(ev.delivered, "aperture membership must never read as delivery")

    def test_delivery_without_selection_is_rejected(self):
        from core.learning.interpretation_candidate import (
            APERTURE_SEARCHED_COMPLETE, SELECTION_NOT_RUN, DELIVERY_DELIVERED)
        with self.assertRaises(ValueError):
            RecoveryEvent(trace_id="t", aperture_state=APERTURE_SEARCHED_COMPLETE,
                          selection_state=SELECTION_NOT_RUN,
                          delivery_state=DELIVERY_DELIVERED)

    def test_selection_from_an_unknown_population_is_rejected(self):
        from core.learning.interpretation_candidate import (
            APERTURE_COVERAGE_UNKNOWN, SELECTION_SELECTED)
        with self.assertRaises(ValueError):
            RecoveryEvent(trace_id="t", aperture_state=APERTURE_COVERAGE_UNKNOWN,
                          selection_state=SELECTION_SELECTED)

    def test_unknown_values_degrade_to_the_honest_unknown(self):
        from core.learning.interpretation_candidate import APERTURE_COVERAGE_UNKNOWN
        ev = RecoveryEvent(trace_id="t", aperture_state="wishful")
        self.assertEqual(ev.aperture_state, APERTURE_COVERAGE_UNKNOWN)

    def test_v1_flat_constants_survive_for_pre_split_rows(self):
        self.assertEqual(len(RECOVERY_STATES), 6)
        for state in (RECOVERY_DELIVERED, RECOVERY_NOT_ATTEMPTED,
                      RECOVERY_OUTSIDE_APERTURE,
                      RECOVERY_ELIGIBLE_NOT_SELECTED,
                      RECOVERY_SELECTED_BUT_TRIMMED,
                      RECOVERY_FAILED_UNKNOWN):
            self.assertIn(state, RECOVERY_STATES)


class ConsequenceIsNotItsAssessmentTests(unittest.TestCase):
    """'Classified but not credited' was still wrong — the
    classification IS a judgment."""

    def test_an_event_carries_no_verdict(self):
        ConsequenceEvent(trace_id="t", observed="the read was refused",
                         observation_provenance="action_engine")
        names = {f.name for f in dataclasses.fields(ConsequenceEvent)}
        for forbidden in ("assessment", "supporting", "verdict", "score"):
            self.assertNotIn(forbidden, names)
        self.assertIn("observed", names)

    def test_assessments_are_attributed_and_plural(self):
        a = ConsequenceAssessment("t", ASSESSMENT_SUPPORTING, "maez",
                                  basis="it matches what I predicted")
        b = ConsequenceAssessment("t", ASSESSMENT_CONTRADICTING, "owner",
                                  basis="the mechanism differed")
        c = dataclasses.replace(_candidate(), consequence_assessments=(a, b))
        self.assertEqual(len(c.consequence_assessments), 2)
        self.assertNotEqual(a.assessment, b.assessment)
        self.assertNotEqual(a.assessed_by, b.assessed_by)

    def test_no_assessor_is_canonical(self):
        import inspect

        from core.learning import interpretation_candidate as mod

        source = inspect.getsource(mod)
        for banned in ("canonical_assessment", "def resolve_assessment",
                       "authoritative_assessor", "def consensus"):
            self.assertNotIn(banned, source)

    def test_conflicting_assessments_do_not_move_standing(self):
        c = dataclasses.replace(_candidate(), consequence_assessments=(
            ConsequenceAssessment("t", ASSESSMENT_CONTRADICTING, "owner"),
            ConsequenceAssessment("t", ASSESSMENT_CONTRADICTING, "maez"),
        ))
        self.assertEqual(c.epistemic_state, EPISTEMIC_UNADJUDICATED)


class IntakeIsSourceNeutralTests(unittest.TestCase):
    def test_the_absence_of_production_wiring_is_intentional(self):
        """AMENDED when 2B-B landed. A producer now exists; what must
        stay absent — and is what actually matters — is wiring into any
        surface. A census must read that as deliberate, not severed."""
        self.assertTrue(HAS_PRODUCTION_PRODUCER)
        self.assertEqual(PRODUCTION_PRODUCER_MODULE,
                         "core.learning.self_nomination")
        self.assertTrue(HAS_PRODUCTION_WIRING)
        self.assertFalse(PRODUCTION_WIRING_DEFAULT_ON,
                         "the formation gate must default off")

    def test_only_the_2bb_producer_imports_this_and_it_is_unwired(self):
        # Structural, not textual. `core/cognition/moment_assembly_diagnostic.py`
        # already has an unrelated organ slot literally named
        # `interpretation_candidates`; a substring scan would report it as
        # a caller of this module, which it is not.
        import ast
        from pathlib import Path

        importers = []
        for root in ("core", "daemon", "skills", "memory"):
            for path in Path("/home/rohit/maez", root).rglob("*.py"):
                if path.name == "interpretation_candidate.py":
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
                    if "interpretation_candidate" in mod:
                        importers.append(str(path))
        importers = sorted(set(importers))
        # 2026-08-31: the authorized boundary widened by exactly one
        # module. Phase 2B-C0 imports the STATE VOCABULARY to record
        # aperture/selection/delivery — it does not construct, mutate or
        # deliver candidates. Tightened rather than relaxed: any third
        # importer still fails here.
        self.assertEqual(
            importers, [
                "/home/rohit/maez/core/learning/recovery_aperture.py",
                "/home/rohit/maez/core/learning/self_nomination.py",
            ],
            "only the 2B-B producer and the 2B-C0 aperture organ may import this")

    def test_the_c0_importer_takes_only_state_names_never_the_candidate_type(self):
        """C0 may name states; it may not build or hold a candidate."""
        import ast
        from pathlib import Path

        tree = ast.parse(Path(
            "/home/rohit/maez/core/learning/recovery_aperture.py"
        ).read_text(encoding="utf-8"))
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and "interpretation_candidate" in (
                node.module or ""
            ):
                imported.update(a.name for a in node.names)
        for forbidden in ("InterpretationCandidate", "intake", "RecoveryEvent"):
            self.assertNotIn(forbidden, imported)
        self.assertTrue(imported, "C0 does import the state vocabulary")

    def test_mechanism_is_the_producers_own_label(self):
        """Fixing a closed vocabulary would be the ruling 2B-A defers."""
        for mech in ("fixture", "some_future_reflective_moment", "harvest"):
            self.assertEqual(_candidate(mechanism=mech).ancestry.mechanism,
                             mech)

    def test_the_substrate_never_authors_the_text(self):
        with self.assertRaises(ValueError):
            _candidate(text="")
        with self.assertRaises(ValueError):
            _candidate(text="   ")

    def test_evidence_ancestry_keeps_delivered_and_not_delivered_apart(self):
        c = _candidate()
        self.assertEqual(c.ancestry.evidence_delivered_ids,
                         ("core-aaa", "core-bbb"))
        self.assertEqual(c.ancestry.evidence_not_delivered_ids, ("raw-ccc",))


class ChainIsReconstructibleTests(unittest.TestCase):
    def test_the_whole_chain_survives_into_one_trace_record(self):
        c = dataclasses.replace(
            _candidate(),
            recoveries=(RecoveryEvent("t-cue", RECOVERY_DELIVERED,
                                      aperture_searched="recent-30d",
                                      coverage_known=True),),
            consequence_events=(ConsequenceEvent(
                "t-after", "the second read succeeded",
                observation_provenance="action_engine",
                follows_recovery_in_trace_id="t-cue"),),
            consequence_assessments=(ConsequenceAssessment(
                "t-after", ASSESSMENT_SUPPORTING, "maez"),),
        )
        row = chain_for_trace(c)
        self.assertEqual(row["derived_in_trace_id"], "t-derive")
        self.assertEqual(row["evidence_delivered"], ["core-aaa", "core-bbb"])
        self.assertEqual(row["recoveries"][0]["state"], RECOVERY_DELIVERED)
        self.assertEqual(row["consequence_events"][0]
                         ["follows_recovery_in_trace_id"], "t-cue")
        self.assertEqual(row["consequence_assessments"][0]["assessed_by"],
                         "maez")
        self.assertEqual(row["epistemic_state"], EPISTEMIC_UNADJUDICATED)
        self.assertEqual(row["identity_state"], IDENTITY_UNADOPTED)

    def test_the_trace_row_adjudicates_nothing(self):
        row = chain_for_trace(_candidate())
        flat = str(row)
        for banned in ("score", "credit", "correct", "verdict", "weight"):
            self.assertNotIn(banned, flat)

    def test_the_digest_travels_so_the_record_cannot_drift(self):
        c = _candidate()
        self.assertEqual(chain_for_trace(c)["content_digest"],
                         c.content_digest)


class NoExpiryTests(unittest.TestCase):
    """Time passing is not contrary evidence."""

    def test_no_expiry_or_decay_machinery_exists(self):
        import inspect

        from core.learning import interpretation_candidate as mod

        source = inspect.getsource(mod)
        for banned in ("expires_at", "ttl", "def expire", "def decay",
                       "half_life", "def prune", "def forget"):
            self.assertNotIn(banned, source)


class UnconnectedToIdentityPathsTests(unittest.TestCase):
    """No soul, M1, dream or owner-approval connection in this phase."""

    def test_the_module_touches_no_identity_or_approval_path(self):
        import ast
        import inspect

        from core.learning import interpretation_candidate as mod

        tree = ast.parse(inspect.getsource(mod))
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                mod_name = getattr(node, "module", "") or ""
                names = " ".join(a.name for a in node.names)
                for banned in ("soul", "dream", "m1_", "memory_manager",
                               "action_engine", "operator_user_boundary"):
                    self.assertNotIn(banned, f"{mod_name} {names}")

    def test_the_module_is_pure(self):
        import ast
        import inspect

        from core.learning import interpretation_candidate as mod

        tree = ast.parse(inspect.getsource(mod))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                name = getattr(node.func, "id",
                               getattr(node.func, "attr", ""))
                self.assertNotIn(name, {"open", "connect", "execute",
                                        "commit", "write_text"})


if __name__ == "__main__":
    unittest.main()
