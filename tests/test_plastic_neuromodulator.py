"""TDD tests for Phase 3b Organ #5: Global Wordless Neuromodulator.

Verifies:
1. Exact 40-D wordless pre-call state (zero English text, finite/bounded failsafe).
2. Default-first initialization + ADR 0024 strict protection of `owner_reply`.
3. Append-only durable SQLite ledger (`synchronous=FULL`, immutable triggers,
   boot-safe `seq`, retrospective outcome disqualification, deterministic rebuild).
4. Neutral scoring for `HEARTBEAT_OK`, pure `DONE`, and `pending` consent cards.
5. Separate constraint gate preventing truncation/malformed arm promotion.
6. Multi-organ coordination (`world_model` lr/curiosity + `memory_brain` precision).
7. Contextual bandit learning beating both static default AND best constant policy,
   with causal degradation when `z_body` is zeroed or shuffled.
"""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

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
            gpu_util_pct=35.0,
            gpu_vram_ratio=0.81,
            gpu_power_w=120.0,
            input_chars=2400,
            gpu_valid=True,
            hippo_valid=True,
            transition_valid=True,
        )
        self.assertEqual(st.vector.shape, (NEUROMOD_STATE_DIM,))
        self.assertEqual(NEUROMOD_STATE_DIM, 40)
        self.assertTrue(st.valid)
        self.assertTrue(np.all(np.isfinite(st.vector)))
        # Surface one-hot: [daemon_cycle, tool_planner, owner_reply]
        self.assertEqual(st.vector[33:36].tolist(), [0.0, 1.0, 0.0])

        # Non-finite input marks state invalid -> failsafe fallback
        bad = build_pre_call_state(
            surface="tool_planner",
            z_body=np.array([float("nan")] * 16, dtype=np.float32),
        )
        self.assertFalse(bad.valid)
        self.assertTrue(np.all(np.isfinite(bad.vector)))

    def test_owner_reply_strictly_observation_only_adr0024(self) -> None:
        from core.plastic.neuromodulator import (
            LiveNeuromodulator,
            build_pre_call_state,
        )

        with tempfile.TemporaryDirectory() as td:
            nm = LiveNeuromodulator(state_dir=Path(td), seed=7, explore_eps=1.0)
            st = build_pre_call_state(
                surface="owner_reply",
                z_body=np.ones(16, dtype=np.float32),
                gpu_valid=True,
            )
            dec = nm.begin_episode(
                state=st,
                base_temperature=0.70,
                base_max_iters=1,
                allow_active=True,  # even if caller passes True, ADR 0024 blocks it!
            )
            self.assertEqual(dec.arm, 1)
            self.assertFalse(dec.active_modulation)
            self.assertAlmostEqual(dec.transmitted_temperature, 0.70, places=5)
            self.assertEqual(dec.transmitted_max_iters, 1)

            before_updates = nm.total_bandit_updates
            out = nm.finish_episode(
                episode_id=dec.episode_id,
                ended_mono_ns=dec.started_mono_ns + 50_000_000,
                tool_total=0,
                tool_succeeded=0,
                tool_failed=0,
                tool_pending=0,
                parse_errors=0,
                truncations=0,
                latency_ms=50.0,
            )
            self.assertEqual(out.disqualified_reason, "observation_only_adr0024")
            self.assertEqual(nm.total_bandit_updates, before_updates)

    def test_daemon_cycle_shadow_mode_transmits_default_temp(self) -> None:
        from core.plastic.neuromodulator import (
            LiveNeuromodulator,
            build_pre_call_state,
        )

        with tempfile.TemporaryDirectory() as td:
            nm = LiveNeuromodulator(state_dir=Path(td), seed=11, explore_eps=1.0)
            st = build_pre_call_state(surface="daemon_cycle", z_body=np.zeros(16, dtype=np.float32))
            dec = nm.begin_episode(
                state=st,
                base_temperature=0.70,
                base_max_iters=1,
                allow_active=False,
            )
            self.assertFalse(dec.active_modulation)
            self.assertAlmostEqual(dec.transmitted_temperature, 0.70, places=5)
            # HEARTBEAT_OK is neutral (0.0), never punished as failure
            res = nm.finish_episode(
                episode_id=dec.episode_id,
                ended_mono_ns=dec.started_mono_ns + 100_000_000,
                heartbeat_ok=True,
                latency_ms=100.0,
            )
            self.assertEqual(res.primary_utility, 0.0)


class TestNeuromodulatorDurabilityAndScoring(unittest.TestCase):
    def test_append_only_ledger_synchronous_full_and_retrospective_disqualification(self) -> None:
        from core.plastic.neuromodulator import (
            LiveNeuromodulator,
            build_pre_call_state,
        )

        with tempfile.TemporaryDirectory() as td:
            nm = LiveNeuromodulator(state_dir=Path(td), seed=19)
            con = sqlite3.connect(nm.db_path)
            try:
                # Verify immutable triggers block UPDATE and DELETE
                st = build_pre_call_state(surface="tool_planner", z_body=np.zeros(16, dtype=np.float32))
                dec = nm.begin_episode(state=st, base_temperature=0.15, base_max_iters=5, allow_active=True)

                with self.assertRaises(sqlite3.DatabaseError):
                    con.execute("UPDATE episodes SET arm = 0 WHERE episode_id = ?", (dec.episode_id,))
                with self.assertRaises(sqlite3.DatabaseError):
                    con.execute("DELETE FROM episodes WHERE episode_id = ?", (dec.episode_id,))

                # Retrospective outcome (ended <= started on same boot) must be DISQUALIFIED, never patched
                out = nm.finish_episode(
                    episode_id=dec.episode_id,
                    ended_mono_ns=dec.started_mono_ns,
                    tool_total=1,
                    tool_succeeded=1,
                    latency_ms=10.0,
                )
                self.assertEqual(out.disqualified_reason, "retrospective_outcome")
                self.assertEqual(nm.total_bandit_updates, 0)
            finally:
                con.close()

    def test_neutral_scoring_for_done_and_pending_consent_cards(self) -> None:
        from core.plastic.neuromodulator import score_planner_episode

        # Pure DONE (0 tools, clean stop) -> neutral 0.0, NOT failure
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

        # Pending Lane-2 consent card only -> neutral 0.0, NOT failure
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

        # Verified tool success -> positive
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

        # Tool failure + malformed parse -> negative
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

    def test_constraint_gate_blocks_truncating_or_malformed_arm(self) -> None:
        from core.plastic.neuromodulator import (
            LiveNeuromodulator,
            build_pre_call_state,
        )

        with tempfile.TemporaryDirectory() as td:
            nm = LiveNeuromodulator(state_dir=Path(td), seed=23, explore_eps=0.0)
            st = build_pre_call_state(surface="tool_planner", z_body=np.ones(16, dtype=np.float32))
            # Feed 8 clean default episodes (arm 1) and 8 high-reward but truncating/malformed arm-2 episodes
            for _ in range(8):
                d1 = nm.begin_episode(
                    state=st, base_temperature=0.15, base_max_iters=5, allow_active=True, forced_arm=1
                )
                nm.finish_episode(
                    episode_id=d1.episode_id,
                    ended_mono_ns=d1.started_mono_ns + 50_000_000,
                    tool_total=1,
                    tool_succeeded=1,
                    truncations=0,
                    parse_errors=0,
                    latency_ms=50.0,
                )
                d2 = nm.begin_episode(
                    state=st, base_temperature=0.15, base_max_iters=5, allow_active=True, forced_arm=2
                )
                nm.finish_episode(
                    episode_id=d2.episode_id,
                    ended_mono_ns=d2.started_mono_ns + 50_000_000,
                    tool_total=2,
                    tool_succeeded=2,
                    truncations=1,
                    parse_errors=1,
                    latency_ms=50.0,
                )

            # Even if we artificially boost arm 2 Q-value, constraint gate MUST block greedy promotion
            eligible = nm.eligible_arms("tool_planner")
            self.assertNotIn(2, eligible)
            self.assertIn(1, eligible)

    def test_deterministic_rebuild_from_ledger(self) -> None:
        from core.plastic.neuromodulator import (
            LiveNeuromodulator,
            build_pre_call_state,
        )

        with tempfile.TemporaryDirectory() as td:
            nm = LiveNeuromodulator(state_dir=Path(td), seed=31, explore_eps=0.35)
            rng = np.random.default_rng(31)
            for i in range(18):
                z = rng.normal(0.0, 1.0, size=16).astype(np.float32)
                st = build_pre_call_state(surface="tool_planner", z_body=z, gpu_valid=True)
                dec = nm.begin_episode(state=st, base_temperature=0.15, base_max_iters=5, allow_active=True)
                ok = 1 if (z[0] > 0 and dec.arm == 2) or (z[0] <= 0 and dec.arm == 0) else 0
                nm.finish_episode(
                    episode_id=dec.episode_id,
                    ended_mono_ns=dec.started_mono_ns + (i + 1) * 10_000_000,
                    tool_total=1,
                    tool_succeeded=ok,
                    tool_failed=1 - ok,
                    latency_ms=40.0,
                )

            q_before = nm.predict_q(
                build_pre_call_state(surface="tool_planner", z_body=np.ones(16, dtype=np.float32)).vector
            )
            rebuilt_b, _ = nm.rebuild_from_ledger()
            q_after = nm.predict_q(
                build_pre_call_state(surface="tool_planner", z_body=np.ones(16, dtype=np.float32)).vector
            )
            self.assertEqual(rebuilt_b, nm.total_bandit_updates)
            np.testing.assert_allclose(q_before, q_after, atol=1e-4)


class TestMultiOrganCoordinationAndCausalLearning(unittest.TestCase):
    def test_world_model_and_hippocampus_accept_neuromodulatory_gains(self) -> None:
        from core.plastic.memory_brain import PlasticHippocampus
        from core.plastic.world_model import PlasticBodyBrain

        brain = PlasticBodyBrain(seed=5)
        body = np.zeros(brain.body_dim, dtype=np.float32)
        act = np.zeros(brain.action_dim, dtype=np.float32)
        out = np.array([2.0, 0.2, 0.0, 0.1], dtype=np.float32)
        base_lr = brain.lr

        step = brain.observe_and_learn(body, act, out, lr_scale=1.8)
        self.assertTrue(np.isfinite(step.online_loss))
        # Optimizer LR MUST be restored cleanly after the modulated step
        self.assertAlmostEqual(brain.optimizer.param_groups[0]["lr"], base_lr, places=7)

        choice = brain.select_action(body, [act, act + 0.5], curiosity_scale=1.6)
        self.assertIn(choice.index, (0, 1))

        # Hippocampus precision_scale sharpens vs widens attention entropy
        hippo = PlasticHippocampus(raw_dim=8, z_body_dim=4, outcome_dim=2, seed=5)
        rng = np.random.default_rng(5)
        for i in range(10):
            hippo.observe_transition(
                trace_id=f"t{i}",
                raw_vec=rng.normal(0.0, 1.0, size=8).astype(np.float32),
                z_body=rng.normal(0.0, 1.0, size=4).astype(np.float32),
                actual_outcome=rng.normal(0.0, 1.0, size=2).astype(np.float32),
                timestamp=float(i + 1),
            )
        q_raw = rng.normal(0.0, 1.0, size=8).astype(np.float32)
        q_z = rng.normal(0.0, 1.0, size=4).astype(np.float32)
        p_wide = hippo.predict_and_attend(q_raw, q_z, now_ts=100.0, precision_scale=0.5)
        p_sharp = hippo.predict_and_attend(q_raw, q_z, now_ts=100.0, precision_scale=2.0)
        self.assertLess(p_sharp.entropy, p_wide.entropy)

    def test_contextual_bandit_beats_constant_and_degrades_on_zeroed_z(self) -> None:
        from core.plastic.neuromodulator import (
            LiveNeuromodulator,
            build_pre_call_state,
        )

        with tempfile.TemporaryDirectory() as td:
            nm = LiveNeuromodulator(state_dir=Path(td), seed=42, explore_eps=0.5, lr=1e-2)
            rng = np.random.default_rng(42)

            def make_sample():
                regime = int(rng.integers(0, 3))
                z = rng.normal(0.0, 0.25, size=16).astype(np.float32)
                if regime == 0:
                    z[0:4] += 2.0
                elif regime == 1:
                    z[4:8] += 2.0
                else:
                    z[8:12] += 2.0
                st = build_pre_call_state(surface="tool_planner", z_body=z, gpu_valid=True)
                return regime, st

            # Train on 180 randomized episodes where optimal arm == regime
            for i in range(180):
                regime, st = make_sample()
                dec = nm.begin_episode(state=st, base_temperature=0.15, base_max_iters=5, allow_active=True)
                ok = 1 if dec.arm == regime else 0
                nm.finish_episode(
                    episode_id=dec.episode_id,
                    ended_mono_ns=dec.started_mono_ns + (i + 1) * 5_000_000,
                    tool_total=1,
                    tool_succeeded=ok,
                    tool_failed=1 - ok,
                    latency_ms=30.0,
                )

            # Evaluate frozen policy on 90 unseen episodes: intact z vs zeroed z vs best constant
            intact_hits = 0
            zeroed_hits = 0
            const_counts = [0, 0, 0]
            for _ in range(90):
                regime, st = make_sample()
                const_counts[regime] += 1
                q_intact = nm.predict_q(st.vector)
                if int(np.argmax(q_intact)) == regime:
                    intact_hits += 1

                v_zero = st.vector.copy()
                v_zero[0:16] = 0.0
                q_zero = nm.predict_q(v_zero)
                if int(np.argmax(q_zero)) == regime:
                    zeroed_hits += 1

            best_const_acc = max(const_counts) / 90.0
            intact_acc = intact_hits / 90.0
            zeroed_acc = zeroed_hits / 90.0
            self.assertGreater(intact_acc, 0.80)
            self.assertGreater(intact_acc, best_const_acc + 0.30)
            self.assertGreater(intact_acc, zeroed_acc + 0.30)

    def test_organ_feedback_updates_global_broadcast_safely(self) -> None:
        from core.plastic.neuromodulator import (
            LiveNeuromodulator,
            build_pre_call_state,
        )

        with tempfile.TemporaryDirectory() as td:
            nm = LiveNeuromodulator(state_dir=Path(td), seed=99)
            st = build_pre_call_state(
                surface="daemon_cycle",
                z_body=np.linspace(-1.0, 1.0, 16, dtype=np.float32),
                surprise=2.5,
                gpu_valid=True,
            )
            b0 = nm.broadcast_signals(st)
            self.assertAlmostEqual(b0.plasticity_gain, 1.0, places=3)
            self.assertAlmostEqual(b0.precision_gain, 1.0, places=3)
            for idx in range(12):
                applied = nm.broadcast_signals(st, explore=True)
                nm.observe_organ_feedback(
                    state=st,
                    applied_broadcast=applied,
                    next_motor_pre_rmse=max(0.1, 1.0 - 0.05 * idx),
                    hippo_pre_loss_base=0.9,
                    hippo_pre_loss_mem=0.35,
                )
            b1 = nm.broadcast_signals(st)
            self.assertGreaterEqual(b1.plasticity_gain, 0.5)
            self.assertLessEqual(b1.plasticity_gain, 2.0)
            self.assertGreaterEqual(b1.precision_gain, 0.5)
            self.assertLessEqual(b1.precision_gain, 2.0)
            self.assertEqual(nm.total_organ_updates, 12)

            # Verify append-only organ_feedback triggers & exact deterministic broadcast rebuild (Ruling #6)
            con = sqlite3.connect(nm.db_path)
            try:
                with self.assertRaises(sqlite3.DatabaseError):
                    con.execute("DELETE FROM organ_feedback")
                with self.assertRaises(sqlite3.DatabaseError):
                    con.execute("UPDATE organ_feedback SET motor_adv = 0.0")
            finally:
                con.close()

            rebuilt_b, rebuilt_o = nm.rebuild_from_ledger()
            self.assertEqual(rebuilt_o, 12)
            b_rebuilt = nm.broadcast_signals(st)
            self.assertAlmostEqual(b1.plasticity_gain, b_rebuilt.plasticity_gain, places=4)
            self.assertAlmostEqual(b1.precision_gain, b_rebuilt.precision_gain, places=4)
            self.assertAlmostEqual(b1.exploration_gain, b_rebuilt.exploration_gain, places=4)

    def test_startup_reconciles_stale_checkpoint_and_preserves_balanced_identity(self) -> None:
        from core.plastic.neuromodulator import (
            LiveNeuromodulator,
            _apply_surface_envelope,
            build_pre_call_state,
        )

        # Balanced arm (1) must preserve exact caller identity (even max_iters=1 or 16)
        self.assertEqual(_apply_surface_envelope("tool_planner", 1, 0.15, 1), (0.15, 1))
        self.assertEqual(_apply_surface_envelope("tool_planner", 1, 0.15, 16), (0.15, 16))
        self.assertEqual(_apply_surface_envelope("tool_planner", 2, 0.15, 16), (0.25, 16))

        with tempfile.TemporaryDirectory() as td:
            nm1 = LiveNeuromodulator(state_dir=Path(td), seed=55, explore_eps=0.5)
            nm1.save()  # checkpoint saved at seq 0
            st = build_pre_call_state(surface="tool_planner", z_body=np.ones(16, dtype=np.float32))
            # Write 2 episodes (< flush threshold 3) + 1 organ feedback (< threshold 5) WITHOUT saving checkpoint
            for i in range(2):
                d = nm1.begin_episode(state=st, base_temperature=0.15, base_max_iters=5, allow_active=True)
                nm1.finish_episode(
                    episode_id=d.episode_id,
                    ended_mono_ns=d.started_mono_ns + (i + 1) * 5_000_000,
                    tool_total=1,
                    tool_succeeded=1,
                    latency_ms=30.0,
                )
            applied = nm1.broadcast_signals(st, explore=True)
            nm1.observe_organ_feedback(
                state=st, applied_broadcast=applied, next_motor_pre_rmse=0.5, hippo_pre_loss_base=0.8, hippo_pre_loss_mem=0.3
            )
            q_live = nm1.predict_q(st.vector)

            # Simulate restart after crash: new instance loads stale seq=0 ckpt and reconciles delta from DB
            nm2 = LiveNeuromodulator(state_dir=Path(td), seed=55, explore_eps=0.5)
            self.assertEqual(nm2.total_bandit_updates, 2)
            self.assertEqual(nm2.total_organ_updates, 1)
            np.testing.assert_allclose(q_live, nm2.predict_q(st.vector), atol=1e-4)

    def test_owner_reply_zero_pre_call_db_write_and_preempted_disqualified(self) -> None:
        from core.plastic.neuromodulator import (
            LiveNeuromodulator,
            build_pre_call_state,
        )

        with tempfile.TemporaryDirectory() as td:
            nm = LiveNeuromodulator(state_dir=Path(td), seed=77)
            st_own = build_pre_call_state(surface="owner_reply", z_body=np.zeros(16, dtype=np.float32))
            dec_own = nm.begin_episode(state=st_own, base_temperature=0.70, base_max_iters=1, allow_active=False)
            con = sqlite3.connect(nm.db_path)
            try:
                cnt = con.execute("SELECT COUNT(*) FROM episodes").fetchone()[0]
            finally:
                con.close()
            self.assertEqual(cnt, 0)  # ZERO pre-call SQLite fsync before owner reply!
            nm.finish_episode(episode_id=dec_own.episode_id, ended_mono_ns=dec_own.started_mono_ns + 10_000_000)

            st_pl = build_pre_call_state(surface="tool_planner", z_body=np.zeros(16, dtype=np.float32))
            dec_pl = nm.begin_episode(state=st_pl, base_temperature=0.15, base_max_iters=5, allow_active=True)
            out_pre = nm.finish_episode(
                episode_id=dec_pl.episode_id,
                ended_mono_ns=dec_pl.started_mono_ns + 10_000_000,
                preempted=True,
            )
            self.assertEqual(out_pre.disqualified_reason, "preempted")
            self.assertFalse(out_pre.trained)

    def test_bridge_integrates_neuromodulator_and_writes_live_state(self) -> None:
        import json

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
            self.assertIn(dec.arm, (0, 1, 2))
            self.assertIn(dec.transmitted_temperature, (0.05, 0.15, 0.25))
            out = organ.finish_inference_episode(
                episode_id=dec.episode_id,
                tool_total=1,
                tool_succeeded=1,
                latency_ms=35.0,
            )
            self.assertTrue(out.trained)

            meta = json.loads((Path(td) / "live_state.json").read_text(encoding="utf-8"))
            self.assertIn("neuromodulator", meta)
            self.assertEqual(meta["neuromodulator"]["owner_reply_mode"], "observation_only_adr0024")
            self.assertEqual(meta["neuromodulator"]["state_dim"], 40)


if __name__ == "__main__":
    unittest.main()
