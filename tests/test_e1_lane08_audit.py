"""Lane 08. Disposable receipt and Stage-1 archives only."""

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from core.actions.execution_identity import build_execution_receipt, provenance_class
from core.transitions import hooks, store
from scripts.experiments import e1_real_transition_replay as replay


def receipt(i, *, as_written=False, **changes):
    row = build_execution_receipt(
        execution_root_id=f"{i:032x}",
        action="run_shell",
        params={},
        tier=0,
        authority_decision="permitted",
        execution_started=True,
        execution_completed=True,
        result_status="success",
        returncode=0,
        started_at=1000 + i,
        ended_at=1000.1 + i,
    )
    # Simulate the receipt field in a private fixture, never change process provenance.
    row["provenance_class"] = "ordinary_life"
    if not as_written:
        # A real receipt says neither where it came from nor how it was joined. E1's made-up rows do.
        row.update(origin="sensor", join_class="witnessed")
    return dict(row, **changes)


class HistoricalReplay(unittest.TestCase):
    def test_200_witnessed_replay_rows_cannot_declare_readiness(self):
        # Exercise the archived DB reader and report, without importing a neural head.
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "stage1.db"
            native_envelope = hooks._envelope
            origin = provenance_class()

            def nominal_envelope(root, turn_root):
                # Match the fictional receipt only in this archive's atoms.
                # The process and its other observers keep their own provenance.
                self.assertEqual(provenance_class(), origin)
                return native_envelope(root, turn_root) | {"provenance_class": "ordinary_life"}

            with (
                patch.object(hooks, "_sink", return_value=db),
                patch.object(hooks, "_clock_domain", return_value="mono:test"),
                patch.object(hooks, "_envelope", nominal_envelope),
            ):
                for i in range(200):
                    row = receipt(i, as_written=True)
                    hooks.frame_before_action(
                        execution_root_id=row["execution_root_id"],
                        action=row["action"],
                        tier=0,
                        params={},
                    )
                    hooks.outcome_from_receipt(row, persisted=True)
                store._drop_writer(db)
            before = db.read_bytes()
            predicted = {"CHANNEL_SUCCESS": 1.0}
            stub = SimpleNamespace(
                predict_before_action=lambda **kw: SimpleNamespace(
                    marginal_probs=predicted,
                    empirical_probs=predicted,
                    neural_probs=predicted,
                ),
                record_outcome_and_learn=lambda row, **kw: SimpleNamespace(
                    actual_class="CHANNEL_SUCCESS",
                    standing="lived_witnessed",
                ),
                calibration_summary=lambda: {
                    "total_scored": 200,
                    "lived_witnessed": {"count": 200},
                },
                format_lived_priors_for_planner=lambda: "",
                close=lambda: None,
            )
            module = SimpleNamespace(
                WITNESSED_CLASSES=tuple(predicted),
                ATTEMPT_CLASSES=(),
                TransitionLearner=lambda **kw: stub,
            )
            report = Path(tmp) / "report.json"

            with (
                patch.dict(sys.modules, {"core.plastic.transition_learner": module}),
                patch.dict("os.environ", {"MAEZ_TRANSITION_LEARNER_ENABLED": "0"}),
                patch.object(
                    sys, "argv", ["replay", "--archive-db", str(db), "--report", str(report)]
                ),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                replay.main()
            data = json.loads(report.read_text())
            self.assertEqual(db.read_bytes(), before)
            self.assertEqual(provenance_class(), origin)
            self.assertEqual(data["archive"]["roots"], 200)
            self.assertEqual(data["archive"]["excluded_by_reason"], {})
            self.assertEqual(data["standing_counts"], {"lived_witnessed": 200})
            self.assertEqual(data["top1_accuracy"]["repeat_last_same_action"], 199 / 200)
            self.assertEqual(data["e1_witnessed_readiness"], "NOT_READY")
            self.assertNotIn("196", data["note"])
            alias = Path(tmp) / "alias.json"
            alias.hardlink_to(db)
            with (
                patch.dict(sys.modules, {"core.plastic.transition_learner": module}),
                patch.object(
                    sys, "argv", ["replay", "--archive-db", str(db), "--report", str(alias)]
                ),
                patch.object(Path, "write_text") as write,
                contextlib.redirect_stdout(io.StringIO()),
                contextlib.redirect_stderr(io.StringIO()),
                self.assertRaises(SystemExit),
            ):
                replay.main()
            write.assert_not_called()
            self.assertEqual(db.read_bytes(), before)


def state(suffix=".md", *, changed=True):
    return {
        "target_path": f"fixture{suffix}",
        "pre_sha256": "a" * 64,
        "post_sha256": ("b" if changed else "a") * 64,
    }


def history(n=240):
    return [
        receipt(
            i + 1,
            action=("write_any_file", "workshop_write", "fixture_write")[i % 3],
            started_at=100_000 + 7200 * i,
            ended_at=100_001 + 7200 * i,
            state_transition=state(f".{i // 3 % 8}", changed=i // 3 % 2 == 0),
            returncode=None,
        )
        for i in range(n)
    ]


class HistoricalCensus(unittest.TestCase):
    def census(self, rows):
        from scripts.experiments.e1_readiness import audit

        result = audit(rows)
        self.assertEqual(result["real_qualification"], "UNEXECUTED")
        self.assertEqual(result["prospective"]["eligible_scored"], 0)
        return result["historical_training"]

    def test_frozen_thresholds_and_cold_start(self):
        rows = history(200)
        c = self.census(rows[::-1])
        self.assertEqual(c["readiness"], "READY")
        self.assertEqual(c["eligible"], 200)
        self.assertEqual(c["s1_observations"], 197)
        self.assertEqual(c["repeated_cells"], 24)
        self.assertEqual(c["root_sha256"], self.census(rows)["root_sha256"])
        self.assertEqual(self.census(rows[:-1])["failed"], ["min_200_eligible"])
        flat = self.census([receipt(i) for i in range(200)])
        self.assertEqual(
            set(flat["failed"]),
            {
                "min_3_families_ge30",
                "majority_le_85pct",
                "ge2_families_minority_ge10pct",
                "ge20_cells_seen_ge5",
                "ge14_distinct_days",
            },
        )
        self.assertEqual(self.census([])["readiness"], "NOT_READY")

    def test_predictions_bad_roots_and_cancelled_channels_are_never_historical_training(self):
        rows = [
            receipt(1, prediction_opportunity={"schema_version": "e1.prediction@1"}),
            receipt(2, execution_root_id="x"),
            receipt(3, execution_root_id=" " + "a" * 32),
            receipt(4, result_status="skipped"),
            receipt(5, result_status="cancelled"),
            receipt(6, returncode=None, output_sha256="a" * 64, result_status="nonsense"),
        ]
        c = self.census(rows)
        self.assertEqual(c["eligible"], 0)
        self.assertEqual(c["exclusions"]["prediction_in_history"], 1)
        self.assertEqual(c["exclusions"]["not_completed"], 2)

    def test_family_variability_and_calendar_inclusive_boundaries(self):
        rows = []
        for action, size, minority in [("a", 140, 27), ("b", 30, 3), ("c", 30, 0)]:
            for i in range(size):
                j = len(rows)
                start = 100_000 + (j % 14) * 86400 + j
                rows.append(
                    receipt(
                        j,
                        action=action,
                        started_at=start,
                        ended_at=start + 1,
                        state_transition=state(changed=i >= minority),
                    )
                )
        self.assertEqual(self.census(rows)["failed"], ["ge20_cells_seen_ge5"])
        rows[140]["state_transition"] = state()
        self.assertEqual(
            set(self.census(rows)["failed"]),
            {
                "ge20_cells_seen_ge5",
                "ge2_families_minority_ge10pct",
                "majority_le_85pct",
            },
        )
        rows[-1]["action"] = "b"
        self.assertIn("min_3_families_ge30", self.census(rows)["failed"])
        self.assertIn(
            "ge14_distinct_days",
            self.census([r for i, r in enumerate(rows) if i % 14 != 13])["failed"],
        )

    def test_missingness_union_uses_all_ordinary_completed_before_reader(self):
        rows = history(200)
        missing = [receipt(500 + i, returncode=None, tier=None) for i in range(51)]
        other = [receipt(900, provenance_class="test"), receipt(901, execution_completed=False)]
        c = self.census(rows + missing[:-1] + other)
        self.assertEqual(c["readiness"], "READY")
        self.assertEqual(c["ordinary_completed"], 250)
        self.assertEqual(c["missing"], 50)
        self.assertEqual(c["excluded"], 52)
        self.assertEqual(c["exclusions"]["no_witness_class"], 50)
        self.assertEqual(c["exclusions"]["unknown_field"], 50)
        self.assertEqual(self.census(rows + missing)["failed"], ["exclusion_rate_le_20pct"])

    def test_authority_sources_duplicates_and_incomplete_state_never_fall_back(self):
        rows = [
            receipt(1),
            receipt(1, action="other"),
            receipt(2, authority_decision="refused"),
            receipt(3, state_transition={**state(), "pre_sha256": None}),
            receipt(4, state_transition={**state(), "post_sha256": "bad"}),
            receipt(5, origin="brain_inference"),
            receipt(6, origin="user_utterance"),
            receipt(7, origin="formation_hypothesis"),
            receipt(8, channel_coverage="gap"),
            receipt(9, channel_coverage={"standing": "covering", "losses": [{}]}),
            receipt(10, required_channels=["unavailable"]),
            receipt(11, provenance_class="unknown"),
            receipt(12, provenance_class="TEST_ONLY"),
            receipt(13, started_at=True),
            receipt(14, started_at=float("inf")),
            receipt(15, ended_at=0),
            receipt(16, returncode=False),
            receipt(17, execution_completed="true"),
            receipt(18, started_at=None, timestamp=3),
            receipt(19, origin="external_web"),
            receipt(20, execution_root_id="unknown"),
            receipt(21, authority_decision="unknown"),
        ]
        c = self.census(rows)
        self.assertEqual(c["eligible"], 0)
        self.assertEqual(c["excluded"], len(rows))
        for reason, n in {
            "duplicate_root": 2,
            "testimony_target": 2,
            "inferred_target": 1,
            "formation_hypothesis": 1,
            "channel_gap": 2,
            "not_ordinary_life": 2,
        }.items():
            self.assertEqual(c["exclusions"][reason], n)

    def test_a_missing_origin_or_join_class_stays_unknown(self):
        """A missing origin or join class disqualifies the row, it never gets the favourable value.

        Ordered by the owner on 26 December 2026. Section 2.1 has the rule for required fields,
        but section 2 doesn't list these two.
        """
        for field, other in (("origin", "testimony"), ("join_class", "attempt_outcome")):
            absent = receipt(1)
            del absent[field]
            for row in (absent, *(receipt(1, **{field: v}) for v in (None, "", " ", "unknown", 1, []))):
                with self.subTest(field=field, value=row.get(field, "absent")):
                    c = self.census([row])
                    self.assertEqual((c["eligible"], c["exclusions"]), (0, {"unknown_field": 1}))
            reason = {"origin": "testimony_target", "join_class": "no_witness_class"}[field]
            self.assertEqual(self.census([receipt(1, **{field: other})])["exclusions"], {reason: 1})

    def test_receipts_as_they_are_really_written_do_not_make_e1_ready(self):
        """The builder states neither field, so real history stays unknown until receipts say more."""
        from core.transitions.schema import RECEIPT_KEYS

        stated = history(200)
        self.assertEqual(self.census(stated)["readiness"], "READY")
        real = [{k: v for k, v in r.items() if k not in ("origin", "join_class")} for r in stated]
        self.assertEqual(set(real[0]), RECEIPT_KEYS)
        c = self.census(real)
        self.assertEqual((c["readiness"], c["eligible"]), ("NOT_READY", 0))
        self.assertEqual((c["exclusions"], c["missing"]), ({"unknown_field": 200}, 200))

    def test_wc3_priority_wc1_channel_variants_and_missing_telegram_interval(self):
        rows = [
            receipt(1, state_transition=state()),
            receipt(2, state_transition=state(changed=False)),
            receipt(3, returncode=1, result_status="runtime_error"),
            receipt(4, returncode=None, output_sha256="a" * 64),
            receipt(5, returncode=1, result_status="ok"),
            receipt(6, returncode=0, result_status="runtime_error"),
            {
                "schema_version": "telegram-egress-sent-v1",
                "message_kind": "text",
                "timestamp": 2,
                "execution_root_id": "e" * 32,
                "execution_completed": True,
                "execution_started": True,
                "provenance_class": "ordinary_life",
                "result_status": "sent",
                "transport_return": {"message_id": "42"},
            },
        ]
        c = self.census(rows)
        self.assertEqual(c["ordinary_completed"], 7)
        self.assertEqual(c["missing"], 1)
        self.assertEqual(
            c["outcomes"],
            {
                "CHANNEL_SUCCESS": 3,
                "CHANNEL_FAILURE": 1,
                "WITNESSED_CHANGE": 1,
                "WITNESSED_NO_CHANGE": 1,
            },
        )


class FrozenBaselines(unittest.TestCase):
    def test_pre_action_arms_distinct_and_class_probabilities_exact(self):
        from scripts.experiments.e1_baselines import CountTable, losses
        from scripts.experiments.e1_evidence import census

        rows = [
            receipt(1),
            receipt(2, returncode=1, result_status="runtime_error"),
            receipt(3),
            receipt(4, action="other"),
        ]
        _, training = census(rows)
        model = CountTable(training)
        pred = model.predict("run_shell", "none")
        self.assertEqual(pred["S0"], [1 / 7, 1 / 7, 3 / 7, 2 / 7])
        self.assertEqual(pred["S1"], [1 / 5, 1 / 5, 1 / 5, 2 / 5])
        self.assertEqual(pred["action_only"], pred["S0"])
        self.assertEqual(pred["marginal"], [0, 0, 0.75, 0.25])
        self.assertEqual(pred["repeat_last"], [0.05, 0.05, 0.85, 0.05])
        self.assertEqual(model.predict("run_shell", ".json")["S1"], [0.25] * 4)
        self.assertIsNone(model.predict("unseen", "none"))
        scored = losses(pred, "WITNESSED_CHANGE")
        self.assertAlmostEqual(scored["marginal"][0], 13.815510557964274)
        self.assertAlmostEqual(scored["marginal"][1], 1 + 0.75**2 + 0.25**2)

    def test_control_scores_overlapping_rows_with_the_same_pre_action_counts(self):
        from scripts.experiments.e1_baselines import CountTable, _control, losses
        from scripts.experiments.e1_evidence import census

        _, training = census([receipt(1), receipt(2)])
        _, overlap = census(
            [
                receipt(
                    3, started_at=2000, ended_at=2010, returncode=1, result_status="runtime_error"
                ),
                receipt(4, started_at=2001, ended_at=2020),
            ]
        )
        pred = CountTable(training).predict("run_shell", "none")
        expected = [losses(pred, t.outcome) for t in overlap]
        result = _control(training, overlap)
        for i, metric in enumerate(("log_loss", "brier")):
            self.assertAlmostEqual(
                result["S1_minus_baseline"]["action_only"][metric],
                sum(s["S1"][i] - s["action_only"][i] for s in expected) / 2,
            )

    def shuffle_control(self, chance):
        """The learner's own gain and what the control says, in a made-up world of 240 rows and 100 later ones.

        `chance` gives the probability of a family's first outcome from the family, the row and the last outcome.
        """
        import random
        from scripts.experiments.e1_baselines import _control, controls
        from scripts.experiments.e1_evidence import CLASSES, Transition

        rng, last, rows = random.Random(1225), {}, []
        for i in range(340):
            action = "abc"[i % 3]
            outcome = CLASSES[2 if rng.random() < chance(action, i, last.get(action)) else 3]
            rows.append(Transition(f"{i:032x}", action, "none", outcome, i * 10.0, i * 10.0 + 1))
            last[action] = outcome == CLASSES[2]
        training, later = rows[:240], rows[240:]
        gain = _control(training, later)["S1_minus_baseline"]["action_only"]
        self.assertTrue(all(v < 0 for v in gain.values()), gain)  # the learner itself beats action-only
        said = controls(training, later)["shuffle_within_family"]
        self.assertEqual(said["draws"], 1000)
        return said

    def test_a_shuffled_learner_is_not_taught_by_the_true_labels_that_follow(self):
        """Section 11: trained on shuffled labels, it does not beat the action-only baseline.

        Here each outcome mostly undoes the last one and no frequency changes. The learner may
        use that, the shuffled learner must not find it again.
        """
        said = self.shuffle_control(lambda action, i, last: 0.1 if last else 0.9)
        self.assertLess(said["beats_action_only_both"], 500)

    def test_the_shuffle_still_tells_when_frequencies_alone_explain_the_gain(self):
        """Section 11 asks exactly that. Here one family's frequency turns around and nothing else happens."""
        said = self.shuffle_control(lambda action, i, last: (0.9 if i < 240 else 0.1) if action == "a" else 0.6)
        self.assertGreater(said["beats_action_only_both"], 900)

    def test_overlapping_outcomes_cannot_leak_into_s1_cells(self):
        from scripts.experiments.e1_evidence import census, situations

        _, training = census(
            [
                receipt(1, started_at=10, ended_at=18),
                receipt(2, started_at=11, ended_at=19, returncode=1, result_status="runtime_error"),
                receipt(3, started_at=19, ended_at=20),
            ]
        )
        self.assertEqual(
            [prior for _, prior in situations(training)], [None, None, "CHANNEL_SUCCESS"]
        )


class Prospective(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from scripts.experiments.e1_test_only import make_fixture
        from scripts.experiments.e1_readiness import read_jsonl

        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        h, j, cls.now = make_fixture(Path(tmp.name), future=101)
        cls.history = read_jsonl(h)
        cls.journal = read_jsonl(j)

    def prospective(self, journal, *, now=None, rows=None):
        from scripts.experiments.e1_readiness import audit

        result = audit(self.history if rows is None else rows, journal, as_of=now or self.now)
        self.assertEqual(result["real_qualification"], "UNEXECUTED")
        return result["prospective"]

    def test_cold_refold_stops_once_with_all_prespecified_metrics_and_controls(self):
        from core.transitions.schema import RECEIPT_KEYS

        # What a real receipt has, plus the two fields a real receipt leaves unknown.
        self.assertEqual(set(self.journal[2]), RECEIPT_KEYS | {"origin", "join_class"})
        # A later copy must not retroactively choose a different stopping point.
        p = self.prospective(self.journal[:401] + [self.journal[2]])
        self.assertEqual(p["status"], "STOPPED")
        self.assertEqual(p["eligible_scored"], 100)
        self.assertEqual(p["after_stop"], 1)
        self.assertEqual(sorted(p["families"].values()), [33, 33, 34])
        m = p["metrics"]
        self.assertFalse(m["beats_all_three_on_both_means"]["S0"])
        self.assertTrue(m["beats_all_three_on_both_means"]["S1"])
        shuffled = m["controls"]["shuffle_within_family"]
        self.assertEqual(shuffled["draws"], 1000)
        self.assertTrue(all(v > 0 for v in shuffled["mean_S1_minus_action_only"].values()), shuffled)
        self.assertEqual(m["controls"]["time_reversal"]["n"], 240)
        self.assertEqual(m["controls"]["time_reversal"]["interpretation"], "STATIONARITY")
        for group in [m["overall"], *m["per_family"].values()]:
            self.assertEqual(
                set(group["predictors"]), {"marginal", "action_only", "repeat_last", "S0", "S1"}
            )
            self.assertEqual(group["predictors"]["action_only"], group["predictors"]["S0"])
            for model in group["predictors"].values():
                self.assertTrue(0 <= model["ece10"] <= 1)
            for base in ("marginal", "action_only", "repeat_last"):
                for metric in ("log_loss", "brier"):
                    self.assertEqual(
                        len(group["arm_minus_baseline"]["S1"][base][metric]["ci95"]), 2
                    )
                    self.assertEqual(
                        group["arm_minus_baseline"]["S0"]["action_only"][metric]["mean"], 0
                    )

    def test_no_peeking_or_scoring_after_60_calendar_days(self):
        short = self.journal[: 1 + 99 * 4]
        p = self.prospective(short)
        self.assertEqual((p["status"], p["eligible_scored"]), ("COLLECTING", 99))
        self.assertNotIn("metrics", p)
        p = self.prospective(short, now=self.now + 61 * 86400)
        self.assertEqual(p["status"], "NOT_CONCLUDED")
        self.assertNotIn("metrics", p)

    def test_prediction_must_exist_before_action_and_match_prestate(self):
        freeze, pred, row, score, update = self.journal[:5]
        for reason, group in [
            ("missing_prediction", [row]),
            ("retrospective_prediction", [dict(pred, recorded_at=row["started_at"]), row]),
            ("retrospective_prediction", [dict(pred, recorded_at=row["started_at"] + 0.001), row]),
            ("prediction_mismatch", [dict(pred, situation=["other"]), row]),
            ("prediction_mismatch", [dict(pred, probabilities={}), row]),
            ("prediction_mismatch", [dict(pred, predictor_version="other"), row]),
            ("prediction_mismatch", [dict(pred, execution_root_id="x"), row]),
            ("invalid_score", [pred, row, dict(score, recorded_at=row["ended_at"]), update]),
            ("invalid_score", [pred, row, dict(score, losses={}), update]),
            ("invalid_delta", [pred, row, score, dict(update, recorded_at=score["recorded_at"])]),
            ("invalid_delta", [pred, row, score]),
            ("invalid_delta", [pred, row, score, dict(update, outcome="unknown")]),
            ("duplicate_root", [pred, row, score, update, row]),
        ]:
            with self.subTest(reason=reason):
                p = self.prospective([freeze, *group])
                self.assertEqual(p["eligible_scored"], 0)
                self.assertIn(reason, p["exclusions"])
                self.assertNotIn("metrics", p)

    def test_history_and_versions_are_bound_no_bad_freeze_or_cross_split_credit(self):
        j = self.journal[:5]
        for journal, rows in [
            ([dict(j[0], required_future=1), *j[1:]], self.history),
            (j, [dict(self.history[0], result_status="changed"), *self.history[1:]]),
            (j, self.history[:199]),
            (
                [
                    j[0],
                    j[1],
                    dict(j[2], execution_root_id=self.history[0]["execution_root_id"]),
                    *j[3:],
                ],
                self.history,
            ),
        ]:
            p = self.prospective(journal, rows=rows)
            self.assertEqual(p["eligible_scored"], 0)
            self.assertNotIn("metrics", p)
            self.assertTrue(p["exclusions"])

    def test_minimum_per_family_and_calendar_deadline(self):
        # 100 predictions, but the third family is under the required minimum.
        from scripts.experiments import e1_test_only as fixture
        from scripts.experiments.e1_baselines import CountTable
        from scripts.experiments.e1_evidence import census
        from scripts.experiments.e1_readiness import read_jsonl

        freeze = self.journal[0]
        at = freeze["recorded_at"]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "journal.jsonl"
            table = CountTable(census(self.history)[1])
            for i in range(100):
                fixture._act(Path(tmp), path, 240 + 3 * i, at + 60 * (i + 1), table)
            journal = [freeze, *read_jsonl(path)]
        p = self.prospective(journal)
        self.assertEqual((p["eligible_scored"], p["status"]), (100, "COLLECTING"))
        self.assertEqual(p["failed"], ["min_3_families_ge20"])
        self.assertNotIn("metrics", p)
        # America/Chicago crossed spring DST.
        self.assertEqual(p["deadline"] - at, 60 * 86400 - 3600)
        self.assertEqual(self.prospective(journal, now=p["deadline"])["status"], "NOT_CONCLUDED")

    def test_ordinary_attempts_unknown_and_test_only_do_not_train(self):
        freeze, pred, row, scored, delta = self.journal[:5]
        extra = [
            receipt(1000, provenance_class="test"),
            receipt(1001, provenance_class="unknown"),
            receipt(1002, execution_completed=False),
            receipt(1003, returncode=None),
        ]
        p = self.prospective([freeze, *extra, pred, row, scored, delta])
        self.assertEqual((p["eligible_scored"], p["receipts"], p["ordinary_completed"]), (1, 5, 2))
        self.assertEqual(p["missing"], 1)
        self.assertEqual(
            p["exclusions"], {"not_ordinary_life": 2, "no_witness_class": 1, "not_completed": 1}
        )

    def test_late_rows_and_corrupt_physical_order_cannot_satisfy_stop(self):
        pred, row, scored, delta = self.journal[1:5]
        for events in (
            [row, pred, scored, delta],
            [pred, row, delta, scored],
            [pred, pred, row, scored, delta],
        ):
            p = self.prospective([self.journal[0], *events])
            self.assertEqual(p["status"], "INVALID")
            self.assertNotIn("metrics", p)
        p = self.prospective(self.journal[:5], now=row["started_at"] - 1)
        self.assertEqual(p["eligible_scored"], 0)
        self.assertNotIn("metrics", p)

    def test_duplicate_keys_are_not_last_writer_wins(self):
        from scripts.experiments.e1_readiness import read_jsonl

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "rows"
            path.write_text('{"provenance_class":"test","provenance_class":"ordinary_life"}')
            with self.assertRaises(ValueError):
                read_jsonl(path)

    def test_fixture_stays_test_only_even_with_just_the_history(self):
        from scripts.experiments.e1_readiness import audit

        self.assertEqual(audit(self.history)["evidence_class"], "TEST_ONLY")

    def test_intervening_unscored_consequence_or_reused_training_root_blocks_metrics(self):
        at = self.journal[0]["recorded_at"]
        gap = receipt(
            987, started_at=at + 10, ended_at=at + 11, returncode=1, result_status="runtime_error"
        )
        for row, reason in [(gap, "missing_prediction"), (self.history[0], "duplicate_root")]:
            with self.subTest(reason=reason):
                p = self.prospective([self.journal[0], row, *self.journal[1:]])
                self.assertIn(reason, p["exclusions"])
                self.assertEqual(p["status"], "INVALID")
                self.assertNotIn("metrics", p)

    def test_expired_score_closes_window_before_backdated_append(self):
        from scripts.experiments import e1_readiness as audit

        short = self.journal[:397]
        deadline = self.prospective(short)["deadline"]
        pred, row, scored, _ = self.journal[397:401]
        expired = dict(scored, recorded_at=deadline + 1)
        events = [pred, row, expired, audit.delta(pred, expired, deadline + 2)]
        p = self.prospective([*short, *events, *self.journal[401:]], now=deadline + 10)
        self.assertEqual((p["status"], p["eligible_scored"]), ("NOT_CONCLUDED", 99))
        self.assertEqual(p["exclusions"], {"past_deadline": 1})
        self.assertNotIn("metrics", p)

    def test_even_an_unfinished_attempt_can_close_the_calendar_window(self):
        short = self.journal[:397]
        deadline = self.prospective(short)["deadline"]
        expired = receipt(
            987, execution_completed=False, started_at=deadline + 1, ended_at=deadline + 2
        )
        p = self.prospective([*short, expired, *self.journal[397:]], now=deadline + 10)
        self.assertEqual((p["status"], p["eligible_scored"]), ("NOT_CONCLUDED", 99))
        self.assertEqual(p["after_stop"], 2)
        self.assertIn("past_deadline", p["exclusions"])
        self.assertNotIn("metrics", p)

    def test_invalid_later_event_cannot_precede_an_earlier_scored_decision(self):
        at = self.journal[0]["recorded_at"]
        later = receipt(987, execution_completed=False, started_at=at + 299, ended_at=at + 300)
        p = self.prospective([self.journal[0], later, *self.journal[1:5]])
        self.assertEqual((p["status"], p["eligible_scored"]), ("INVALID", 0))
        self.assertIn("invalid_order", p["exclusions"])
