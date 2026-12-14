"""TDD suite for Maez's real PyTorch Plastic Body-Brain organ (core/plastic/)."""

from __future__ import annotations

import math
from pathlib import Path
import tempfile
import unittest

import numpy as np
import torch


class PlasticBodyBrainTest(unittest.TestCase):
    def test_senses_capture_real_host_vector_shape_and_bounds(self):
        from core.plastic.senses import BODY_DIM, sense_body

        snap = sense_body()
        vec = snap.to_vector()
        self.assertEqual(vec.shape, (BODY_DIM,))
        self.assertTrue(np.all(np.isfinite(vec)))
        self.assertGreaterEqual(snap.allowed_cpus, 1)
        self.assertGreater(snap.ram_total_gb, 0.0)
        # Blind-body mode hides ALL hardware capacity/affinity bits (including load_norm denominator!)
        blind = snap.to_vector(blind_hardware=True)
        self.assertEqual(blind.shape, (BODY_DIM,))
        self.assertEqual(float(blind[0]), 0.0)
        from dataclasses import replace

        snap_1core = replace(snap, allowed_cpus=1, total_cpus=1, load_1m=4.0)
        snap_28core = replace(snap, allowed_cpus=28, total_cpus=28, load_1m=4.0)
        np.testing.assert_allclose(
            snap_1core.to_vector(blind_hardware=True),
            snap_28core.to_vector(blind_hardware=True),
            atol=1e-7,
        )

    def test_online_learning_reduces_prediction_error_and_updates_weights(self):
        from core.plastic.world_model import PlasticBodyBrain

        brain = PlasticBodyBrain(body_dim=12, action_dim=8, outcome_dim=4, seed=7)
        frozen = PlasticBodyBrain(body_dim=12, action_dim=8, outcome_dim=4, seed=7)
        shuffled = PlasticBodyBrain(body_dim=12, action_dim=8, outcome_dim=4, seed=7)

        before_params = [p.detach().clone() for p in brain.parameters()]

        rng = np.random.default_rng(42)

        def true_physics(body, action):
            # Nonlinear mapping: size * strategy interaction + load effect
            size = action[0]
            parallel = action[1]
            load = body[1]
            log_ms = 1.5 + 2.2 * size - 1.1 * parallel * size + 0.6 * parallel * (1.0 - size) + 0.5 * load
            cpu_cost = 0.2 + 0.7 * parallel
            mem_delta = 0.1 + 0.4 * size
            strain = 0.1 + 0.5 * load + 0.3 * parallel
            return np.array([log_ms, cpu_cost, mem_delta, strain], dtype=np.float32)

        # Train online for 80 steps
        train_bodies = rng.uniform(0.0, 1.0, size=(80, 12)).astype(np.float32)
        train_actions = rng.uniform(0.0, 1.0, size=(80, 8)).astype(np.float32)
        outcomes = np.array(
            [true_physics(b, a) for b, a in zip(train_bodies, train_actions, strict=True)],
            dtype=np.float32,
        )
        perm_outcomes = outcomes[rng.permutation(len(outcomes))]

        for b, a, y, y_shuf in zip(train_bodies, train_actions, outcomes, perm_outcomes, strict=True):
            brain.observe_and_learn(b, a, y)
            shuffled.observe_and_learn(b, a, y_shuf)

        # Verify actual neural parameters moved
        total_delta = sum(
            float(torch.norm(p.detach() - old).item())
            for p, old in zip(brain.parameters(), before_params, strict=True)
        )
        self.assertGreater(total_delta, 0.05)

        # Evaluate on 40 unseen held-out samples
        test_bodies = rng.uniform(0.0, 1.0, size=(40, 12)).astype(np.float32)
        test_actions = rng.uniform(0.0, 1.0, size=(40, 8)).astype(np.float32)

        def mse(model):
            errs = []
            for b, a in zip(test_bodies, test_actions, strict=True):
                pred = model.predict(b, a)
                y = true_physics(b, a)
                errs.append(float(np.mean((pred.mean - y) ** 2)))
            return float(np.mean(errs))

        err_plastic = mse(brain)
        err_frozen = mse(frozen)
        err_shuffled = mse(shuffled)
        self.assertLess(err_plastic, err_frozen * 0.25)
        self.assertLess(err_plastic, err_shuffled * 0.35)

    def test_checkpoint_survives_fresh_reload_with_zero_text(self):
        from core.plastic.world_model import PlasticBodyBrain

        rng = np.random.default_rng(11)
        brain = PlasticBodyBrain(body_dim=12, action_dim=8, outcome_dim=4, seed=11)
        for _ in range(25):
            b = rng.uniform(0.0, 1.0, size=12).astype(np.float32)
            a = rng.uniform(0.0, 1.0, size=8).astype(np.float32)
            y = np.array([float(b[0] + 2.0 * a[0]), 0.3, 0.2, 0.1], dtype=np.float32)
            brain.observe_and_learn(b, a, y)

        probe_b = rng.uniform(0.0, 1.0, size=12).astype(np.float32)
        probe_a = rng.uniform(0.0, 1.0, size=8).astype(np.float32)
        pred_before = brain.predict(probe_b, probe_a)

        with tempfile.TemporaryDirectory() as td:
            ckpt = Path(td) / "body_brain.pt"
            brain.save(ckpt)
            reloaded = PlasticBodyBrain.load(ckpt)

        pred_after = reloaded.predict(probe_b, probe_a)
        np.testing.assert_allclose(pred_before.mean, pred_after.mean, atol=1e-6)
        np.testing.assert_allclose(pred_before.latent, pred_after.latent, atol=1e-6)
        self.assertEqual(pred_after.latent.shape, (16,))
        self.assertEqual(reloaded.total_updates, brain.total_updates)

    def test_consolidation_pressure_builds_with_surprise_and_drains_on_sleep(self):
        from core.plastic.world_model import PlasticBodyBrain

        brain = PlasticBodyBrain(body_dim=12, action_dim=8, outcome_dim=4, seed=3)
        b = np.zeros(12, dtype=np.float32)
        a = np.array([1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0], dtype=np.float32)
        y_normal = np.array([1.0, 0.2, 0.1, 0.1], dtype=np.float32)

        # Master normal body first, then consolidate so pressure is low
        for _ in range(40):
            brain.observe_and_learn(b, a, y_normal)
        brain.consolidate(steps=24)
        baseline_pressure = brain.physiology.consolidation_pressure

        # Inject a sudden body shock (outcomes jump dramatically)
        y_shock = np.array([4.5, 0.9, 0.5, 0.8], dtype=np.float32)
        surprises = []
        for _ in range(8):
            step = brain.observe_and_learn(b, a, y_shock)
            surprises.append(step.surprise)

        self.assertGreater(max(surprises), 1.5)
        shocked_pressure = brain.physiology.consolidation_pressure
        self.assertGreater(shocked_pressure, baseline_pressure + 0.15)
        self.assertTrue(brain.physiology.body_shift_felt)

        # Maez-initiated consolidation (sleep) drains pressure and reduces replay error
        report = brain.consolidate(steps=32)
        self.assertLess(brain.physiology.consolidation_pressure, shocked_pressure)
        self.assertLessEqual(report.loss_after, report.loss_before)

    def test_body_shift_flips_autonomous_strategy_choice_while_frozen_stays_stuck(self):
        from core.plastic.world_model import PlasticBodyBrain

        brain = PlasticBodyBrain(body_dim=12, action_dim=8, outcome_dim=4, seed=19)
        body = np.zeros(12, dtype=np.float32)
        # Two candidate strategies represented as one-hot slots in action vector
        s_fast_in_a = np.array([0.8, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0], dtype=np.float32)
        s_fast_in_b = np.array([0.8, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0], dtype=np.float32)
        candidates = [s_fast_in_a, s_fast_in_b]

        # Body A: strategy 0 is fast (1.0), strategy 1 is slow (3.8)
        for _ in range(30):
            brain.observe_and_learn(body, s_fast_in_a, np.array([1.0, 0.2, 0.1, 0.1], dtype=np.float32))
            brain.observe_and_learn(body, s_fast_in_b, np.array([3.8, 0.6, 0.2, 0.4], dtype=np.float32))

        self.assertEqual(brain.select_action(body, candidates, explore_weight=0.0).index, 0)

        # Freeze a snapshot before body transplant
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "pre.pt"
            brain.save(p)
            frozen_clone = PlasticBodyBrain.load(p)

        # Body B transplant: physics flips! Strategy 0 becomes slow (4.2), strategy 1 becomes fast (1.1)
        for _ in range(25):
            idx = brain.select_action(body, candidates, explore_weight=0.35).index
            y = (
                np.array([4.2, 0.8, 0.2, 0.6], dtype=np.float32)
                if idx == 0
                else np.array([1.1, 0.2, 0.1, 0.1], dtype=np.float32)
            )
            brain.observe_and_learn(body, candidates[idx], y)
        brain.consolidate(steps=24)

        # Plastic brain discovers Body B's winner (1); frozen clone stays stuck on Body A's habit (0)
        self.assertEqual(brain.select_action(body, candidates, explore_weight=0.0).index, 1)
        self.assertEqual(frozen_clone.select_action(body, candidates, explore_weight=0.0).index, 0)

    def test_live_motor_executes_real_workloads_and_learns_without_llm(self):
        from core.plastic.motor import STRATEGIES, execute_workload, run_autonomous_step
        from core.plastic.world_model import PlasticBodyBrain

        brain = PlasticBodyBrain(seed=5)
        result = execute_workload(workload="hash_scan", size_scale=0.15, strategy=STRATEGIES[0])
        self.assertTrue(result.ok)
        self.assertGreater(result.duration_ms, 0.0)
        self.assertTrue(math.isfinite(result.duration_ms))

        step = run_autonomous_step(brain, workload="compress", size_scale=0.15)
        self.assertIn(step.strategy, STRATEGIES)
        self.assertGreater(step.execution.duration_ms, 0.0)
        self.assertEqual(brain.total_updates, 1)

    def test_bridge_persists_and_formats_concise_body_feel(self):
        from core.plastic.bridge import LivePlasticOrgan

        with tempfile.TemporaryDirectory() as td:
            organ = LivePlasticOrgan(state_dir=Path(td))
            step = organ.observe_action(
                action_kind="read_file",
                size_hint=1024,
                duration_ms=14.5,
                ok=True,
                save_now=True,
            )
            self.assertGreaterEqual(step.surprise, 0.0)
            self.assertTrue((Path(td) / "body_brain.pt").exists())
            self.assertTrue((Path(td) / "live_state.json").exists())

            text = organ.format_body_feel()
            self.assertIn("Plastic body-brain", text)
            self.assertIn("consolidation pressure", text)

            # Maez-initiated sleep consolidation works cleanly across cortex & motor brains
            organ.probe_body(workload="hash_scan", size_scale=0.06)
            report = organ.consolidate(steps=8)
            self.assertEqual(report.steps, 8)
            self.assertGreaterEqual(organ.cortex_brain.total_consolidations, 1)
            self.assertGreaterEqual(organ.brain.total_consolidations, 1)

            # Corrupt checkpoint is quarantined, NEVER silently overwritten
            bad_dir = Path(td) / "corrupt_case"
            bad_dir.mkdir()
            (bad_dir / "body_brain.pt").write_bytes(b"not-a-valid-pytorch-file")
            recovered = LivePlasticOrgan(state_dir=bad_dir)
            self.assertEqual(recovered.brain.total_updates, 0)
            quarantined = list(bad_dir.glob("body_brain.pt.corrupt.*"))
            self.assertEqual(len(quarantined), 1)

            # Non-blocking async queue processes live forward-model updates AND quiet probes cleanly
            async_dir = Path(td) / "async_case"
            async_organ = LivePlasticOrgan(state_dir=async_dir, save_every=1, start_worker=True)
            self.assertTrue(
                async_organ.enqueue_action(
                    action_kind="daemon_cycle_reason",
                    duration_ms=1200.0,
                    size_hint=4096,
                    server_prompt_ms=850.0,
                )
            )
            async_organ._queue.join()
            # Phase 3a Latent Bus: cortex_brain took 12-D vitals + 16-D z_body = 28-D input!
            self.assertEqual(async_organ.cortex_brain.body_dim, 28)
            self.assertEqual(async_organ.cortex_brain.total_updates, 1)
            self.assertTrue((async_dir / "cortex_brain.pt").exists())

            self.assertTrue(async_organ.enqueue_quiet_probe(workload="hash_scan", size_scale=0.06))
            async_organ._queue.join()
            self.assertEqual(async_organ.brain.total_updates, 1)
            async_organ._stop.set()

    def test_body_probe_and_consolidate_exposed_as_direct_owner_and_ambient_capabilities(self):
        from core.actions.action_engine import ActionEngine
        from core.cognition import capability_discovery as discovery

        engine = ActionEngine()
        reg = discovery.registry(engine)
        for name in ("body_probe", "body_consolidate"):
            self.assertIn(name, reg)
            self.assertEqual(reg[name]["owner_route"], "direct")
            self.assertEqual(reg[name]["ambient_route"], "direct")
            self.assertEqual(reg[name]["family"], "body-proprioception")


if __name__ == "__main__":
    unittest.main()
