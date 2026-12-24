"""TDD tests for Rev 2.1 / E1 Real-Life Transition Learner & Isolated Detective Ledger."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from core.plastic.transition_learner import (
    OUTCOME_CLASSES,
    TransitionLearner,
    classify_receipt_outcome,
)


def _make_receipt(
    *,
    root: str,
    action: str,
    tier: int = 0,
    result_status: str = "success",
    authority_decision: str = "permitted",
    execution_started: bool = True,
    execution_completed: bool = True,
    duration_ms: float = 12.0,
    returncode: int | str | None = None,
    state_transition: dict | None = None,
    provenance_class: str = "ordinary_life",
    started_at: float | None = None,
) -> dict:
    return {
        "schema_version": "execution-receipt-v1",
        "execution_root_id": root,
        "turn_root_id": "turn-1",
        "provenance_class": provenance_class,
        "action": action,
        "tier": tier,
        "execution_fingerprint": f"fp-{action}",
        "authority_decision": authority_decision,
        "execution_started": execution_started,
        "execution_completed": execution_completed,
        "result_status": result_status,
        "failure_phase": "" if result_status == "success" else "authority",
        "duration_ms": duration_ms,
        "returncode": returncode,
        "state_transition": state_transition,
        "started_at": started_at,
    }


class TestTransitionLearner(unittest.TestCase):
    def test_outcome_classifier_strict_standing_and_exclusions(self):
        # WC3 state change -> lived_witnessed
        self.assertEqual(
            classify_receipt_outcome(
                _make_receipt(
                    root="r1",
                    action="write_any_file",
                    tier=2,
                    state_transition={
                        "target_path": "/home/rohit/x.txt",
                        "pre_sha256": "a" * 64,
                        "post_sha256": "b" * 64,
                    },
                )
            ),
            ("WITNESSED_CHANGE", "lived_witnessed", None),
        )
        # WC1 process channel -> lived_witnessed
        self.assertEqual(
            classify_receipt_outcome(_make_receipt(root="r2", action="run_shell", tier=2, returncode=0)),
            ("CHANNEL_SUCCESS", "lived_witnessed", None),
        )
        self.assertEqual(
            classify_receipt_outcome(
                _make_receipt(root="r3", action="run_shell", tier=2, returncode=1, result_status="runtime_error")
            ),
            ("CHANNEL_FAILURE", "lived_witnessed", None),
        )
        # Runtime error on run_shell BEFORE a process exit code exists -> attempt_only, NOT lived_witnessed!
        self.assertEqual(
            classify_receipt_outcome(
                _make_receipt(root="r3b", action="run_shell", tier=2, returncode=None, result_status="runtime_error")
            ),
            ("ATTEMPT_ERROR", "attempt_only", None),
        )
        # Unparseable returncode -> disqualified unknown_field!
        self.assertEqual(
            classify_receipt_outcome(_make_receipt(root="r3c", action="run_shell", tier=2, returncode="nan")),
            (None, None, "unknown_field"),
        )
        # Pending approval card and duplicate_suppressed -> excluded not_completed (NEVER ATTEMPT_ERROR)!
        self.assertEqual(
            classify_receipt_outcome(
                _make_receipt(
                    root="r4",
                    action="run_shell",
                    tier=2,
                    authority_decision="pending",
                    execution_started=False,
                    execution_completed=False,
                    result_status="pending",
                )
            ),
            (None, None, "not_completed"),
        )
        self.assertEqual(
            classify_receipt_outcome(
                _make_receipt(
                    root="r5",
                    action="read_file",
                    tier=0,
                    execution_started=False,
                    execution_completed=False,
                    result_status="duplicate_suppressed",
                )
            ),
            (None, None, "not_completed"),
        )

    def test_prospective_ordering_separate_standings_and_append_only_db(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "transition_learner.db"
            ckpt = Path(tmp) / "transition_neural.pt"
            learner = TransitionLearner(db_path=db, neural_ckpt_path=ckpt)
            try:
                for i in range(30):
                    if i % 3 == 0:
                        action, tier, status, auth, rc = "write_soul_note", 0, "authority_refused", "refused", None
                        started = completed = False
                    elif i % 3 == 1:
                        action, tier, status, auth, rc = "read_file", 0, "success", "permitted", None
                        started = completed = True
                    else:
                        action, tier, status, auth, rc = "run_shell", 2, "success", "permitted", 0
                        started = completed = True

                    root = f"root-{i:04d}"
                    pred = learner.predict_before_action(
                        execution_root_id=root, action=action, tier=tier, fingerprint=f"fp-{action}"
                    )
                    self.assertAlmostEqual(sum(pred.empirical_probs.values()), 1.0, places=5)
                    self.assertAlmostEqual(sum(pred.neural_probs.values()), 1.0, places=5)

                    score = learner.record_outcome_and_learn(
                        _make_receipt(
                            root=root,
                            action=action,
                            tier=tier,
                            result_status=status,
                            authority_decision=auth,
                            execution_started=started,
                            execution_completed=completed,
                            returncode=rc,
                            duration_ms=8.0 + (i % 3) * 5.0,
                        )
                    )
                    self.assertIsNotNone(score)
                    self.assertGreater(score.outcome_mono_ns, score.pred_mono_ns)

                cal = learner.calibration_summary()
                self.assertEqual(cal["total_scored"], 30)
                self.assertEqual(cal["lived_witnessed"]["count"], 10)
                self.assertEqual(cal["attempt_only"]["count"], 20)
                self.assertLess(
                    cal["attempt_only"]["empirical_mean_logloss"],
                    cal["attempt_only"]["marginal_mean_logloss"],
                )
                self.assertLess(
                    cal["attempt_only"]["neural_mean_logloss"],
                    cal["attempt_only"]["marginal_mean_logloss"],
                )

                # Prompt block: purely mechanical, separate standing tags, NO log-loss peeking, NO hashes.
                gut = learner.format_lived_priors_for_planner(
                    allowed_actions={"read_file", "run_shell", "write_soul_note"}
                )
                self.assertIn("LIVED ACTION PRIORS", gut)
                self.assertIn("lived_witnessed n=10", gut)
                self.assertIn("attempt_only n=10", gut)
                self.assertNotIn("logloss", gut)
                self.assertNotIn("detective targets", gut)

                # Append-only triggers forbid mutating predictions, scores, or exclusions.
                con = sqlite3.connect(str(db))
                with self.assertRaises(sqlite3.DatabaseError):
                    con.execute("DELETE FROM predictions")
                with self.assertRaises(sqlite3.DatabaseError):
                    con.execute("UPDATE scores SET empirical_logloss = 0.0")
                con.close()
            finally:
                learner.close()

            # Deleting neural .pt must deterministically rebuild identical weights from append-only DB (Ruling #6).
            ckpt.unlink()
            rebuilt = TransitionLearner(db_path=db, neural_ckpt_path=ckpt)
            try:
                self.assertEqual(rebuilt.calibration_summary()["total_scored"], 30)
                self.assertTrue(ckpt.exists())
            finally:
                rebuilt.close()

    def test_retrospective_prediction_is_disqualified_never_patched(self):
        with tempfile.TemporaryDirectory() as tmp:
            learner = TransitionLearner(db_path=Path(tmp) / "tl.db", neural_ckpt_path=Path(tmp) / "tn.pt")
            try:
                # Predict NOW, then pass a receipt whose started_at was 60s in the PAST!
                learner.predict_before_action(execution_root_id="retro-1", action="read_file", tier=0)
                score = learner.record_outcome_and_learn(
                    _make_receipt(root="retro-1", action="read_file", started_at=time.time() - 60.0)
                )
                self.assertIsNone(score)
                self.assertEqual(learner.calibration_summary()["exclusions"].get("retrospective_prediction"), 1)
            finally:
                learner.close()

    def test_hypotheses_isolated_owner_only_and_exclude_concurrent_in_flight_actions(self):
        from core.actions.action_engine import ACTION_TIERS, ActionEngine
        from core.cognition import capability_discovery as discovery
        from core.governance.operator_user_boundary import _NON_GUARDED_DIRECT_ACTIONS

        self.assertEqual(ACTION_TIERS.get("propose_hypothesis"), 0)
        self.assertIn("propose_hypothesis", _NON_GUARDED_DIRECT_ACTIONS)
        ae = ActionEngine()
        self.assertIn("propose_hypothesis", discovery.selectable_names(ae, mode="owner"))
        self.assertNotIn("propose_hypothesis", discovery.selectable_names(ae, mode="ambient"))

        with tempfile.TemporaryDirectory() as tmp:
            learner = TransitionLearner(db_path=Path(tmp) / "tl.db", neural_ckpt_path=Path(tmp) / "tn.pt")
            try:
                # Action framed BEFORE hypothesis is created (concurrent in-flight action).
                learner.predict_before_action(execution_root_id="inflight-1", action="read_file", tier=0)

                before_emp = dict(learner._attempt.empirical("read_file", 0, "NONE"))
                with patch("core.plastic.transition_learner.get_live_transition_learner", return_value=learner):
                    res = ae.propose_hypothesis(
                        target_action="read_file",
                        predicted_outcome_class="ATTEMPT_REFUSED",
                        hypothesis_text="SECRET_HYP_TEXT_MUST_NOT_ENTER_LIVED_PRIORS",
                        evidence_roots="root-0",
                    )
                    self.assertTrue(res.success, res.error)
                    payload = json.loads(res.output)
                    self.assertEqual(payload["standing"], "unadjudicated")
                    self.assertIn(payload["predicted_outcome_class"], OUTCOME_CLASSES)

                # Ruling #3: hypothesis MUST NOT change lived empirical predictor!
                self.assertEqual(before_emp, dict(learner._attempt.empirical("read_file", 0, "NONE")))

                # Completing the concurrent inflight action MUST NOT score against the hypothesis!
                learner.record_outcome_and_learn(
                    _make_receipt(
                        root="inflight-1",
                        action="read_file",
                        result_status="authority_refused",
                        authority_decision="refused",
                        execution_started=False,
                        execution_completed=False,
                    )
                )
                self.assertEqual(learner.list_hypotheses()[0]["tested_count"], 0)

                # Future actions framed AFTER hypothesis DO score read-only + compute lift over empirical base rate!
                for idx in range(5):
                    r = f"future-{idx}"
                    learner.predict_before_action(execution_root_id=r, action="read_file", tier=0)
                    learner.record_outcome_and_learn(
                        _make_receipt(
                            root=r,
                            action="read_file",
                            result_status="authority_refused" if idx < 3 else "success",
                            authority_decision="refused" if idx < 3 else "permitted",
                            execution_started=idx >= 3,
                            execution_completed=idx >= 3,
                        )
                    )
                h = learner.list_hypotheses()[0]
                self.assertEqual(h["tested_count"], 5)
                self.assertEqual(h["confirmed_count"], 3)
                self.assertIsNotNone(h["lift_over_empirical"])

                # Hypothesis prose MUST NEVER leak into [LIVED ACTION PRIORS]!
                gut = learner.format_lived_priors_for_planner()
                self.assertNotIn("SECRET_HYP_TEXT_MUST_NOT_ENTER_LIVED_PRIORS", gut)
            finally:
                learner.close()


if __name__ == "__main__":
    unittest.main()
