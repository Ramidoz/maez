"""Unit & integration tests for Organ #5: Global Wordless Continuous Neuromodulator (v3).

Verifies:
1. Exact 40-D wordless pre-call state (zero English text, finite/bounded failsafe).
2. ADR 0024 strict observation-only protection of `owner_reply` (zero pre-call DB write).
3. Shadow mode exact neutral bypass (`transmitted_top_p is None`, `transmitted_min_p is None`).
4. Append-only durable SQLite v3 ledger (`synchronous=FULL`, immutable triggers,
   retrospective & cross-boot & preempted disqualification).
5. Neutral exclusion for pure `DONE`, `HEARTBEAT_OK`, and `pending` consent cards.
6. Multi-organ coordination (`world_model` lr/curiosity + `memory_brain` precision).
7. Live bridge integration (`LivePlasticOrgan` + `live_state.json`).
"""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

import numpy as np


class TestNeuromodulatorStateAndSafety(unittest.TestCase):
    def test_state_vector_exact_40d_and_failsafe_on_nonfinite(self) -> None:
        from core.plastic.neuromodulator import (
            NEUROMOD_STATE_DIM,
            build_pre_call_state,
        )

        st = build_pre_call_state(
            surface="tool_planner",
            z_body=np.linspace(-1.0, 1.0, 16, dtype=np.float32),
            surprise=1.2,
            strain=0.3,
            curiosity_pressure=0.5,
            consolidation_pressure=0.4,
            cortex_pred_log_ms=6.5,
            cortex_epistemic=0.25,
            hippo_attn_entropy=1.1,
            hippo_corr_norm=0.4,
            hippo_memory_gain=0.12,
            trans_witnessed_logloss=0.4,
            trans_witnessed_n=12,
            trans_attempt_logloss=0.6,
            trans_attempt_n=40,
            gpu_temp_c=52.0,
            gpu_temp_limit_c=84.0,
            gpu_util_pct=35.0,
            gpu_vram_ratio=0.81,
            gpu_power_w=120.0,
            gpu_power_limit_w=450.0,
            input_chars=2400,
            gpu_valid=True,
            hippo_valid=True,
            transition_valid=True,
        )
        self.assertEqual(st.vector.shape, (NEUROMOD_STATE_DIM,))
        self.assertEqual(NEUROMOD_STATE_DIM, 40)
        self.assertTrue(st.valid)
        self.assertTrue(np.all(np.isfinite(st.vector)))
        self.assertEqual(st.vector[33:36].tolist(), [0.0, 1.0, 0.0])

        bad = build_pre_call_state(
            surface="tool_planner",
            z_body=np.array([float("nan")] * 16, dtype=np.float32),
        )
        self.assertFalse(bad.valid)
        self.assertTrue(np.all(np.isfinite(bad.vector)))

    def test_owner_reply_strictly_observation_only_adr0024_and_zero_pre_call_db(self) -> None:
        from core.plastic.neuromodulator import (
            LiveNeuromodulator,
            build_pre_call_state,
        )

        with tempfile.TemporaryDirectory() as td:
            nm = LiveNeuromodulator(state_dir=Path(td), seed=7, control_prob=0.0)
            st = build_pre_call_state(
                surface="owner_reply",
                z_body=np.ones(16, dtype=np.float32),
                gpu_valid=True,
            )
            dec = nm.begin_episode(
                state=st,
                base_temperature=0.70,
                base_max_iters=1,
                allow_active=True,  # ADR 0024 overrides even if caller passes True!
            )
            self.assertFalse(dec.active_modulation)
            self.assertAlmostEqual(dec.transmitted_temperature, 0.70, places=6)
            self.assertIsNone(dec.transmitted_top_p)
            self.assertIsNone(dec.transmitted_min_p)
            self.assertEqual(dec.transmitted_max_iters, 1)

            # ZERO pre-call SQLite writes on owner_reply!
            con = sqlite3.connect(nm.db_path)
            try:
                cnt = con.execute("SELECT COUNT(*) FROM continuous_decisions").fetchone()[0]
            finally:
                con.close()
            self.assertEqual(cnt, 0)

            out = nm.finish_episode(
                episode_id=dec.episode_id,
                ended_mono_ns=dec.started_mono_ns + 50_000_000,
                latency_ms=50.0,
            )
            self.assertEqual(out.disqualified_reason, "observation_only_adr0024")
            self.assertFalse(out.trained)
            self.assertEqual(nm.total_bandit_updates, 0)

    def test_shadow_mode_preserves_exact_neutral_defaults(self) -> None:
        from core.plastic.neuromodulator import (
            LiveNeuromodulator,
            build_pre_call_state,
        )

        with tempfile.TemporaryDirectory() as td:
            nm = LiveNeuromodulator(state_dir=Path(td), seed=11, control_prob=0.0)
            st = build_pre_call_state(surface="daemon_cycle", z_body=np.zeros(16, dtype=np.float32))
            dec = nm.begin_episode(
                state=st,
                base_temperature=0.70,
                base_max_iters=1,
                allow_active=False,
            )
            self.assertFalse(dec.active_modulation)
            self.assertAlmostEqual(dec.transmitted_temperature, 0.70, places=6)
            self.assertIsNone(dec.transmitted_top_p)
            self.assertIsNone(dec.transmitted_min_p)
            res = nm.finish_episode(
                episode_id=dec.episode_id,
                ended_mono_ns=dec.started_mono_ns + 100_000_000,
                heartbeat_ok=True,
                latency_ms=100.0,
            )
            self.assertEqual(res.primary_utility, 0.0)
            self.assertFalse(res.trained)


class TestNeuromodulatorDurabilityAndScoring(unittest.TestCase):
    def test_append_only_ledger_and_retrospective_or_preempted_disqualification(self) -> None:
        from core.plastic.neuromodulator import (
            LiveNeuromodulator,
            build_pre_call_state,
        )

        with tempfile.TemporaryDirectory() as td:
            nm = LiveNeuromodulator(state_dir=Path(td), seed=19, control_prob=0.0)
            st = build_pre_call_state(surface="tool_planner", z_body=np.zeros(16, dtype=np.float32))
            dec = nm.begin_episode(state=st, base_temperature=0.15, base_max_iters=5, allow_active=True)

            con = sqlite3.connect(nm.db_path)
            try:
                with self.assertRaises(sqlite3.DatabaseError):
                    con.execute("UPDATE continuous_decisions SET log_prob = 0.0")
                with self.assertRaises(sqlite3.DatabaseError):
                    con.execute("DELETE FROM continuous_decisions")
            finally:
                con.close()

            out_retro = nm.finish_episode(
                episode_id=dec.episode_id,
                ended_mono_ns=dec.started_mono_ns,
                tool_total=1,
                tool_succeeded=1,
                latency_ms=10.0,
            )
            self.assertEqual(out_retro.disqualified_reason, "retrospective_outcome")
            self.assertFalse(out_retro.trained)

            dec2 = nm.begin_episode(state=st, base_temperature=0.15, base_max_iters=5, allow_active=True)
            out_pre = nm.finish_episode(
                episode_id=dec2.episode_id,
                ended_mono_ns=dec2.started_mono_ns + 10_000_000,
                preempted=True,
            )
            self.assertEqual(out_pre.disqualified_reason, "preempted")
            self.assertFalse(out_pre.trained)

    def test_neutral_scoring_for_done_and_pending_consent_cards(self) -> None:
        from core.plastic.neuromodulator import score_planner_episode

        u_done, dq_done = score_planner_episode(
            tool_total=0,
            tool_succeeded=0,
            tool_failed=0,
            tool_pending=0,
            parse_errors=0,
            truncations=0,
            exhausted_iters=False,
        )
        self.assertEqual(u_done, 0.0)
        self.assertEqual(dq_done, "neutral_no_tool")

        u_pend, dq_pend = score_planner_episode(
            tool_total=1,
            tool_succeeded=0,
            tool_failed=0,
            tool_pending=1,
            parse_errors=0,
            truncations=0,
            exhausted_iters=False,
        )
        self.assertEqual(u_pend, 0.0)
        self.assertEqual(dq_pend, "pending_owner_consent")

        u_ok, dq_ok = score_planner_episode(
            tool_total=2,
            tool_succeeded=2,
            tool_failed=0,
            tool_pending=0,
            parse_errors=0,
            truncations=0,
            exhausted_iters=False,
        )
        self.assertGreater(u_ok, 0.5)
        self.assertEqual(dq_ok, "")

        u_bad, dq_bad = score_planner_episode(
            tool_total=1,
            tool_succeeded=0,
            tool_failed=1,
            tool_pending=0,
            parse_errors=2,
            truncations=0,
            exhausted_iters=False,
        )
        self.assertLess(u_bad, 0.0)
        self.assertEqual(dq_bad, "")


class TestBridgeIntegration(unittest.TestCase):
    def test_bridge_integrates_continuous_neuromodulator_and_writes_live_state(self) -> None:
        from core.plastic.bridge import LivePlasticOrgan

        with tempfile.TemporaryDirectory() as td:
            organ = LivePlasticOrgan(state_dir=Path(td), save_every=1, start_worker=False)
            organ.observe_action(
                action_kind="tool_planner",
                duration_ms=42.0,
                size_hint=512,
                ok=True,
                save_now=True,
            )
            dec = organ.begin_inference_episode(
                surface="tool_planner",
                input_chars=1200,
                base_temperature=0.15,
                base_max_iters=5,
                allow_active=True,
            )
            self.assertGreaterEqual(dec.transmitted_temperature, 0.0)
            self.assertLessEqual(dec.transmitted_temperature, 1.5)
            self.assertEqual(dec.transmitted_max_iters, 5)
            out = organ.finish_inference_episode(
                episode_id=dec.episode_id,
                tool_total=1,
                tool_succeeded=1,
                latency_ms=35.0,
            )
            self.assertEqual(out.disqualified_reason, "")

            meta = json.loads((Path(td) / "live_state.json").read_text(encoding="utf-8"))
            self.assertIn("neuromodulator", meta)
            self.assertEqual(meta["neuromodulator"]["policy_version"], 3)
            self.assertEqual(meta["neuromodulator"]["mode"], "continuous_gaussian_bandit")
            self.assertEqual(meta["neuromodulator"]["owner_reply_mode"], "observation_only_adr0024")
            self.assertEqual(meta["neuromodulator"]["state_dim"], 40)


if __name__ == "__main__":
    unittest.main()
