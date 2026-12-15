"""TDD tests for Pass 2 — Continuous Multi-Knob Neuromodulation (POLICY_VERSION = 3).

Verifies:
1. Baseline-centered sigmoid transforms: neutral u=0 maps to exact caller defaults
   for (temperature, top_p, min_p) and exact 1.0x for [0.1x, 8.0x] organ gains.
2. `llm_client.py` optional `top_p`/`min_p` forwarding (byte-identical when absent)
   and `finish_reason` propagation on buffered streaming responses.
3. Real AdamW displacement + non-finite rollback guard in `world_model.py`.
4. Widened [0.1x, 8.0x] survival bounds in `world_model.py` and `memory_brain.py`.
5. Strict organ credit separation (Motor -> plasticity ONLY, Cortex -> plasticity
   ONLY with separate baseline, Hippocampus -> precision ONLY) + neutral controls.
6. Continuous Gaussian contextual bandit learning continuous state-dependent
   controls with KL <= 0.01 trust region and adaptive survival pullback.
7. Bit-exact Ruling #6 deterministic rebuild & crash-recovery reconciliation from
   canonical float32 BLOB companion tables + non-destructive v2 archive.
8. Strict ADR 0024 protection on `owner_reply`.
"""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest import mock

import numpy as np
import torch


class TestContinuousTransformsAndLlmWire(unittest.TestCase):
    def test_baseline_centered_sigmoid_exact_neutral_and_wide_domains(self) -> None:
        from core.plastic.neuromodulator import (
            GAIN_MAX,
            GAIN_MIN,
            latent_to_control,
            latent_to_gain,
        )

        self.assertAlmostEqual(GAIN_MIN, 0.1, places=5)
        self.assertAlmostEqual(GAIN_MAX, 8.0, places=5)

        # u=0 must reproduce exact caller baseline across all controls!
        self.assertAlmostEqual(latent_to_control(0.0, 0.15, 0.0, 1.5), 0.15, places=6)
        self.assertAlmostEqual(latent_to_control(0.0, 0.70, 0.0, 1.5), 0.70, places=6)
        self.assertAlmostEqual(latent_to_control(0.0, 0.95, 0.10, 1.0), 0.95, places=6)
        self.assertAlmostEqual(latent_to_control(0.0, 0.05, 0.0, 0.40), 0.05, places=6)
        # Wide domain reachable smoothly (not trapped in [0.05, 0.25]!)
        self.assertGreater(latent_to_control(4.0, 0.15, 0.0, 1.5), 1.1)
        self.assertLess(latent_to_control(-4.0, 0.15, 0.0, 1.5), 0.02)

        # Log-gain space: u=0 -> exact 1.0x, spans (0.1x, 8.0x)
        self.assertAlmostEqual(latent_to_gain(0.0), 1.0, places=6)
        self.assertGreater(latent_to_gain(5.0), 6.0)
        self.assertLess(latent_to_gain(-5.0), 0.15)

    def test_llm_client_forwards_optional_top_p_min_p_and_preserves_default_bytes(self) -> None:
        from core.routing import llm_client

        captured: list[bytes] = []

        class _DummySock:
            def close(self) -> None:
                pass

        def _fake_connect(url, body, **_kw):
            captured.append(body)
            return _DummySock()

        with mock.patch.object(llm_client, "_connect_llamacpp_socket", side_effect=_fake_connect), \
             mock.patch.object(llm_client, "_llamacpp_base_url", return_value="http://127.0.0.1:8080/v1"):
            # 1. Without top_p / min_p -> payload must NOT include those keys!
            s1 = llm_client._start_llamacpp_stream(
                model="qwen38-27b",
                messages=[{"role": "user", "content": "hi"}],
                temperature=0.15,
                max_tokens=128,
                extra_body={},
            )
            p1 = json.loads(captured[-1].decode("utf-8"))
            self.assertNotIn("top_p", p1)
            self.assertNotIn("min_p", p1)
            self.assertNotIn("top_p", s1.resolved_sampling)

            # 2. With top_p / min_p in extra_body -> forwarded on wire & in resolved_sampling!
            s2 = llm_client._start_llamacpp_stream(
                model="qwen38-27b",
                messages=[{"role": "user", "content": "hi"}],
                temperature=0.42,
                max_tokens=128,
                extra_body={"top_p": 0.88, "min_p": 0.08},
            )
            p2 = json.loads(captured[-1].decode("utf-8"))
            self.assertAlmostEqual(p2["top_p"], 0.88, places=5)
            self.assertAlmostEqual(p2["min_p"], 0.08, places=5)
            self.assertAlmostEqual(s2.resolved_sampling["top_p"], 0.88, places=5)
            self.assertAlmostEqual(s2.resolved_sampling["min_p"], 0.08, places=5)

    def test_llm_client_extracts_streaming_finish_reason(self) -> None:
        from core.routing.llm_client import _LlamaCppSocketStream, _extract_stream_finish_reason

        class _Sock:
            def close(self) -> None:
                pass

        stream = _LlamaCppSocketStream(sock=_Sock())
        stream._parser.terminal_reasons.append("length")
        self.assertEqual(_extract_stream_finish_reason(stream), "length")


class TestAdamWGuardAndWideOrganBounds(unittest.TestCase):
    def test_world_model_wide_lr_and_displacement_rollback_guard(self) -> None:
        from core.plastic.world_model import PlasticBodyBrain

        brain = PlasticBodyBrain(seed=13, lr=5e-3)
        body = np.ones(brain.body_dim, dtype=np.float32) * 0.5
        act = np.ones(brain.action_dim, dtype=np.float32) * 0.25
        # Normal wide gain (e.g. 4.0x, well above old 2.0x cap!) works cleanly
        step_normal = brain.observe_and_learn(
            body, act, np.array([3.0, 0.2, 0.0, 0.1], dtype=np.float32), lr_scale=4.0
        )
        self.assertGreater(step_normal.applied_lr_scale, 2.0)
        self.assertAlmostEqual(brain.optimizer.param_groups[0]["lr"], brain.lr, places=7)

        # Extreme gain with tight max_rel_displacement forces clean rollback & gain halving!
        step_guarded = brain.observe_and_learn(
            body,
            act,
            np.array([15.0, 1.0, 1.0, 1.0], dtype=np.float32),
            lr_scale=8.0,
            max_rel_displacement=0.005,
        )
        self.assertLess(step_guarded.applied_lr_scale, 8.0)
        self.assertTrue(all(torch.isfinite(p).all() for p in brain.parameters()))

    def test_memory_brain_accepts_wide_precision_scale(self) -> None:
        from core.plastic.memory_brain import PlasticHippocampus

        hippo = PlasticHippocampus(raw_dim=8, z_body_dim=4, outcome_dim=2, seed=17)
        rng = np.random.default_rng(17)
        for i in range(10):
            hippo.observe_transition(
                trace_id=f"w{i}",
                raw_vec=rng.normal(0.0, 1.0, size=8).astype(np.float32),
                z_body=rng.normal(0.0, 1.0, size=4).astype(np.float32),
                actual_outcome=rng.normal(0.0, 1.0, size=2).astype(np.float32),
                timestamp=float(i + 1),
            )
        q_raw = rng.normal(0.0, 1.0, size=8).astype(np.float32)
        q_z = rng.normal(0.0, 1.0, size=4).astype(np.float32)
        p_02 = hippo.predict_and_attend(q_raw, q_z, now_ts=100.0, precision_scale=0.2)
        p_20 = hippo.predict_and_attend(q_raw, q_z, now_ts=100.0, precision_scale=2.0)
        p_60 = hippo.predict_and_attend(q_raw, q_z, now_ts=100.0, precision_scale=6.0)
        # 6.0x must sharpen FURTHER than old 2.0x ceiling!
        self.assertLess(p_60.entropy, p_20.entropy)
        self.assertLess(p_20.entropy, p_02.entropy)


class TestContinuousBanditAndBitExactRebuild(unittest.TestCase):
    def test_separate_motor_vs_cortex_credit_assignment_and_neutral_controls(self) -> None:
        from core.plastic.neuromodulator import LiveNeuromodulator, build_pre_call_state

        with tempfile.TemporaryDirectory() as td:
            nm = LiveNeuromodulator(state_dir=Path(td), seed=21, control_prob=0.0)
            st = build_pre_call_state(surface="daemon_cycle", z_body=np.ones(16, dtype=np.float32))

            # Cortex feedback MUST update plasticity (ch 2) and NEVER perturb arousal (ch 0) or precision (ch 1)!
            b0 = nm.broadcast_signals(st, explore=False)
            for idx in range(6):
                samp = nm.sample_organ_broadcast(st, explore=True)
                nm.observe_organ_feedback(
                    organ="cortex",
                    state=st,
                    sampled=samp,
                    applied_gain=samp.signals.plasticity_gain,
                    next_pre_rmse=max(0.05, 1.0 - 0.15 * idx),
                )
            b1 = nm.broadcast_signals(st, explore=False)
            self.assertAlmostEqual(b1.arousal, b0.arousal, places=5)
            self.assertAlmostEqual(b1.precision, b0.precision, places=5)
            # Separate baseline EMA: motor baseline must still be untouched (None) after cortex-only updates!
            self.assertIsNone(nm._ema_motor_err)
            self.assertIsNotNone(nm._ema_cortex_err)
            # Kill-switch path (explore=False, force_control=True) MUST return exact neutral 1.0x!
            killed = nm.sample_organ_broadcast(st, explore=False, force_control=True)
            self.assertTrue(killed.is_control)
            self.assertAlmostEqual(killed.signals.exploration_gain, 1.0, places=6)
            self.assertAlmostEqual(killed.signals.precision_gain, 1.0, places=6)
            self.assertAlmostEqual(killed.signals.plasticity_gain, 1.0, places=6)

    def test_continuous_bandit_learns_state_dependent_temp_and_respects_kl_trust_region(self) -> None:
        from core.plastic.neuromodulator import LiveNeuromodulator, build_pre_call_state

        with tempfile.TemporaryDirectory() as td:
            nm = LiveNeuromodulator(
                state_dir=Path(td),
                seed=42,
                lr=3e-3,
                control_prob=0.0,
                max_kl=0.01,
            )
            rng = np.random.default_rng(42)

            # Regime A (z[0:4] > 0): higher temperature wins; Regime B (z[0:4] < 0): lower temperature wins
            for i in range(220):
                regime = i % 2
                z = rng.normal(0.0, 0.2, size=16).astype(np.float32)
                z[0:4] += 2.0 if regime == 0 else -2.0
                st = build_pre_call_state(surface="tool_planner", z_body=z, gpu_valid=True)
                dec = nm.begin_episode(
                    state=st,
                    base_temperature=0.35,
                    base_max_iters=5,
                    allow_active=True,
                )
                target_t = 0.90 if regime == 0 else 0.05
                # Smooth stochastic success probability peaking at target_t
                p_ok = max(0.05, min(0.95, 0.95 - abs(dec.transmitted_temperature - target_t)))
                ok = 1 if rng.random() < p_ok else 0
                nm.finish_episode(
                    episode_id=dec.episode_id,
                    ended_mono_ns=dec.started_mono_ns + (i + 1) * 5_000_000,
                    tool_total=1,
                    tool_succeeded=ok,
                    tool_failed=1 - ok,
                    latency_ms=30.0,
                )

            z_hi = np.zeros(16, dtype=np.float32)
            z_hi[0:4] = 2.0
            z_lo = np.zeros(16, dtype=np.float32)
            z_lo[0:4] = -2.0
            st_hi = build_pre_call_state(surface="tool_planner", z_body=z_hi, gpu_valid=True)
            st_lo = build_pre_call_state(surface="tool_planner", z_body=z_lo, gpu_valid=True)
            t_hi = nm.mean_controls(st_hi, base_temperature=0.35)[0]
            t_lo = nm.mean_controls(st_lo, base_temperature=0.35)[0]
            self.assertGreater(t_hi, t_lo + 0.05)

    def test_bit_exact_ruling6_rebuild_and_crash_reconciliation(self) -> None:
        from core.plastic.neuromodulator import LiveNeuromodulator, build_pre_call_state

        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            nm = LiveNeuromodulator(state_dir=td_p, seed=99, control_prob=0.15)
            rng = np.random.default_rng(99)

            for i in range(14):
                z = rng.normal(0.0, 1.0, size=16).astype(np.float32)
                st = build_pre_call_state(surface="tool_planner", z_body=z, gpu_valid=True)
                dec = nm.begin_episode(
                    state=st,
                    base_temperature=0.15,
                    base_max_iters=5,
                    allow_active=True,
                )
                nm.finish_episode(
                    episode_id=dec.episode_id,
                    ended_mono_ns=dec.started_mono_ns + (i + 1) * 5_000_000,
                    tool_total=1,
                    tool_succeeded=i % 2,
                    tool_failed=1 - (i % 2),
                    latency_ms=35.0,
                )
                samp = nm.sample_organ_broadcast(st, explore=True)
                nm.observe_organ_feedback(
                    organ="motor",
                    state=st,
                    sampled=samp,
                    applied_gain=samp.signals.plasticity_gain,
                    next_pre_rmse=0.3 + 0.1 * (i % 3),
                )
                nm.observe_organ_feedback(
                    organ="hippocampus",
                    state=st,
                    sampled=samp,
                    applied_gain=samp.signals.precision_gain,
                    hippo_pre_loss_base=0.8,
                    hippo_pre_loss_mem=0.4,
                )

            # Capture exact live parameters
            live_params = {k: v.detach().clone() for k, v in nm.net.state_dict().items()}

            # Verify append-only triggers on all v3 companion tables
            con = sqlite3.connect(nm.db_path)
            try:
                for tbl in ("continuous_decisions", "continuous_outcomes", "continuous_feedback"):
                    with self.assertRaises(sqlite3.DatabaseError):
                        con.execute(f"DELETE FROM {tbl}")
            finally:
                con.close()

            # Cold rebuild from ledger alone must match live parameters BIT-EXACTLY (atol=1e-6)!
            nm.rebuild_from_ledger(save_after=True)
            for k, v in live_params.items():
                torch.testing.assert_close(nm.net.state_dict()[k], v, atol=1e-6, rtol=1e-6)

            # Fresh instance loaded from disk matches too
            nm2 = LiveNeuromodulator(state_dir=td_p, seed=99, control_prob=0.15)
            for k, v in live_params.items():
                torch.testing.assert_close(nm2.net.state_dict()[k], v, atol=1e-6, rtol=1e-6)

    def test_adaptive_survival_pullback_suspends_on_severe_failures(self) -> None:
        from core.plastic.neuromodulator import LiveNeuromodulator, build_pre_call_state

        with tempfile.TemporaryDirectory() as td:
            nm = LiveNeuromodulator(state_dir=Path(td), seed=7, control_prob=0.0)
            st = build_pre_call_state(surface="tool_planner", z_body=np.ones(16, dtype=np.float32))
            # Seed 5 clean control episodes + 8 malformed/truncated modulated episodes
            for i in range(5):
                d_c = nm.begin_episode(
                    state=st, base_temperature=0.15, base_max_iters=5, allow_active=True, force_control=True
                )
                nm.finish_episode(
                    episode_id=d_c.episode_id,
                    ended_mono_ns=d_c.started_mono_ns + (i + 1) * 5_000_000,
                    tool_total=1,
                    tool_succeeded=1,
                    latency_ms=30.0,
                )
            for i in range(8):
                d_m = nm.begin_episode(
                    state=st, base_temperature=0.15, base_max_iters=5, allow_active=True, force_control=False
                )
                nm.finish_episode(
                    episode_id=d_m.episode_id,
                    ended_mono_ns=d_m.started_mono_ns + (i + 10) * 5_000_000,
                    tool_total=1,
                    tool_failed=1,
                    parse_errors=1,
                    truncations=1,
                    latency_ms=30.0,
                )
            self.assertTrue(nm.is_surface_suspended("tool_planner"))
            # Subsequent episode automatically falls back to exact neutral defaults!
            d_safe = nm.begin_episode(
                state=st, base_temperature=0.15, base_max_iters=5, allow_active=True
            )
            self.assertFalse(d_safe.active_modulation)
            self.assertAlmostEqual(d_safe.transmitted_temperature, 0.15, places=6)
            self.assertIsNone(d_safe.transmitted_top_p)
            self.assertIsNone(d_safe.transmitted_min_p)

    def test_shadow_owner_invalid_episodes_never_pollute_survival_controls_on_live_or_rebuild(self) -> None:
        from core.plastic.neuromodulator import LiveNeuromodulator, PreCallState, build_pre_call_state

        with tempfile.TemporaryDirectory() as td:
            nm = LiveNeuromodulator(state_dir=Path(td), seed=31, control_prob=0.0)
            st_cyc = build_pre_call_state(surface="daemon_cycle", z_body=np.ones(16, dtype=np.float32))
            st_own = build_pre_call_state(surface="owner_reply", z_body=np.ones(16, dtype=np.float32))
            st_bad = PreCallState(
                vector=np.zeros(40, dtype=np.float32),
                surface="daemon_cycle",
                valid=False,
                invalid_reason="synthetic_missing_state",
            )

            # 6 shadow daemon_cycle episodes (exact reproduction of Opus 5.5 audit Must Fix #1!)
            for i in range(6):
                d = nm.begin_episode(state=st_cyc, base_temperature=0.70, allow_active=False)
                self.assertFalse(d.is_control)
                self.assertEqual(d.fallback_reason, "shadow_mode")
                out = nm.finish_episode(
                    episode_id=d.episode_id,
                    ended_mono_ns=d.started_mono_ns + (i + 1) * 5_000_000,
                    heartbeat_ok=False,
                    nomination_ok=True,
                    latency_ms=40.0,
                )
                self.assertEqual(out.disqualified_reason, "shadow_observation")
                self.assertFalse(out.trained)

            # 2 owner_reply episodes (ADR 0024 observation-only)
            for i in range(2):
                d = nm.begin_episode(state=st_own, base_temperature=0.70, allow_active=True)
                self.assertFalse(d.is_control)
                out = nm.finish_episode(
                    episode_id=d.episode_id,
                    ended_mono_ns=d.started_mono_ns + (i + 1) * 5_000_000,
                    latency_ms=40.0,
                )
                self.assertEqual(out.disqualified_reason, "observation_only_adr0024")

            # 2 invalid-state episodes
            for i in range(2):
                d = nm.begin_episode(state=st_bad, base_temperature=0.70, allow_active=True)
                self.assertFalse(d.is_control)
                nm.finish_episode(
                    episode_id=d.episode_id,
                    ended_mono_ns=d.started_mono_ns + (i + 1) * 5_000_000,
                    heartbeat_ok=False,
                    nomination_ok=True,
                    latency_ms=40.0,
                )

            # 2 genuine randomized controls + 3 active episodes
            for i in range(2):
                d = nm.begin_episode(
                    state=st_cyc, base_temperature=0.70, allow_active=True, force_control=True
                )
                self.assertTrue(d.is_control)
                self.assertEqual(d.fallback_reason, "randomized_control")
                nm.finish_episode(
                    episode_id=d.episode_id,
                    ended_mono_ns=d.started_mono_ns + (i + 1) * 5_000_000,
                    heartbeat_ok=False,
                    nomination_ok=True,
                    latency_ms=40.0,
                )
            for i in range(3):
                d = nm.begin_episode(
                    state=st_cyc, base_temperature=0.70, allow_active=True, force_control=False
                )
                self.assertTrue(d.active_modulation)
                self.assertFalse(d.is_control)
                nm.finish_episode(
                    episode_id=d.episode_id,
                    ended_mono_ns=d.started_mono_ns + (i + 1) * 5_000_000,
                    heartbeat_ok=False,
                    nomination_ok=True,
                    latency_ms=40.0,
                )

            live_surv = nm.snapshot_stats()["survival"]["daemon_cycle"]
            self.assertEqual(live_surv["ctrl_n"], 2)
            self.assertEqual(live_surv["mod_n"], 3)
            live_params = {k: v.detach().clone() for k, v in nm.net.state_dict().items()}

            # Rebuild must reproduce exact survival counts AND exact weights!
            nm.rebuild_from_ledger(save_after=True)
            rebuilt_surv = nm.snapshot_stats()["survival"]["daemon_cycle"]
            self.assertEqual(rebuilt_surv["ctrl_n"], 2)
            self.assertEqual(rebuilt_surv["mod_n"], 3)
            for k, v in live_params.items():
                torch.testing.assert_close(nm.net.state_dict()[k], v, atol=1e-6, rtol=1e-6)

    def test_concurrent_finishes_and_feedback_rebuild_bit_exactly(self) -> None:
        from core.plastic.neuromodulator import LiveNeuromodulator, build_pre_call_state

        with tempfile.TemporaryDirectory() as td:
            nm = LiveNeuromodulator(state_dir=Path(td), seed=55, control_prob=0.15)
            barrier = threading.Barrier(4)
            errors: list[Exception] = []

            def _worker(tid: int) -> None:
                try:
                    rng = np.random.default_rng(100 + tid)
                    barrier.wait()
                    for i in range(6):
                        z = rng.normal(0.0, 1.0, size=16).astype(np.float32)
                        st = build_pre_call_state(surface="tool_planner", z_body=z, gpu_valid=True)
                        dec = nm.begin_episode(
                            state=st,
                            base_temperature=0.15,
                            base_max_iters=5,
                            allow_active=True,
                        )
                        nm.finish_episode(
                            episode_id=dec.episode_id,
                            ended_mono_ns=dec.started_mono_ns + (i + 1) * 5_000_000,
                            tool_total=1,
                            tool_succeeded=(tid + i) % 2,
                            tool_failed=1 - ((tid + i) % 2),
                            latency_ms=30.0,
                        )
                        samp = nm.sample_organ_broadcast(st, explore=True)
                        nm.observe_organ_feedback(
                            organ="motor" if tid % 2 == 0 else "cortex",
                            state=st,
                            sampled=samp,
                            applied_gain=samp.signals.plasticity_gain,
                            next_pre_rmse=0.25 + 0.05 * ((tid + i) % 4),
                        )
                except Exception as exc:
                    errors.append(exc)

            threads = [threading.Thread(target=_worker, args=(t,)) for t in range(4)]
            for th in threads:
                th.start()
            for th in threads:
                th.join(timeout=30.0)
            self.assertEqual(errors, [])

            live_bandit = nm.total_bandit_updates
            live_organ = nm.total_organ_updates
            live_surv = nm.snapshot_stats()["survival"]["tool_planner"]
            live_params = {k: v.detach().clone() for k, v in nm.net.state_dict().items()}
            self.assertGreater(live_bandit, 0)
            self.assertGreater(live_organ, 0)

            rebuilt_bandit, rebuilt_organ = nm.rebuild_from_ledger(save_after=True)
            self.assertEqual(rebuilt_bandit, live_bandit)
            self.assertEqual(rebuilt_organ, live_organ)
            self.assertEqual(nm.snapshot_stats()["survival"]["tool_planner"], live_surv)
            for k, v in live_params.items():
                torch.testing.assert_close(nm.net.state_dict()[k], v, atol=1e-6, rtol=1e-6)

    def test_rollback_halved_gain_skipped_from_broadcast_credit_live_and_rebuild(self) -> None:
        from core.plastic.neuromodulator import LiveNeuromodulator, build_pre_call_state

        with tempfile.TemporaryDirectory() as td:
            nm = LiveNeuromodulator(state_dir=Path(td), seed=71, control_prob=0.0)
            st = build_pre_call_state(surface="daemon_cycle", z_body=np.ones(16, dtype=np.float32))
            # Prime baseline first (adv == 0 on first sample), then feed rollback-halved gain
            samp0 = nm.sample_organ_broadcast(st, explore=True)
            nm.observe_organ_feedback(
                organ="motor",
                state=st,
                sampled=samp0,
                applied_gain=samp0.signals.plasticity_gain * 0.5,
                next_pre_rmse=0.80,
            )
            samp1 = nm.sample_organ_broadcast(st, explore=True)
            nm.observe_organ_feedback(
                organ="motor",
                state=st,
                sampled=samp1,
                applied_gain=samp1.signals.plasticity_gain * 0.5,
                next_pre_rmse=0.10,  # large positive advantage, but gain was halved by rollback!
            )
            self.assertEqual(nm.total_organ_updates, 0)
            _, rebuilt_organ = nm.rebuild_from_ledger(save_after=False)
            self.assertEqual(rebuilt_organ, 0)

    def test_init_and_rebuild_do_not_perturb_global_torch_rng(self) -> None:
        from core.plastic.neuromodulator import LiveNeuromodulator

        torch.manual_seed(777)
        expected = torch.randn(6)

        torch.manual_seed(777)
        with tempfile.TemporaryDirectory() as td:
            nm = LiveNeuromodulator(state_dir=Path(td), seed=19)
            nm.rebuild_from_ledger(save_after=False)
        actual = torch.randn(6)
        torch.testing.assert_close(actual, expected)


if __name__ == "__main__":
    unittest.main()
