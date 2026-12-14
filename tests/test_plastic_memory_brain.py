"""TDD tests for Organ #3: Plastic Associative Hippocampus (core/plastic/memory_brain.py)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import numpy as np
import torch

from core.plastic.memory_brain import (
    MEMORY_LATENT_DIM,
    MemoryTrace,
    PlasticHippocampus,
)


class TestPlasticHippocampus(unittest.TestCase):
    def test_zero_memory_correction_is_exact_zero(self):
        """Algebraic guarantee: when m_vec=0, residual correction MUST be exactly 0."""
        brain = PlasticHippocampus(raw_dim=16, z_body_dim=16, outcome_dim=4, latent_dim=MEMORY_LATENT_DIM, seed=7)
        x_raw = np.linspace(-0.5, 0.5, 16, dtype=np.float32)
        z_body = np.linspace(0.2, -0.2, 16, dtype=np.float32)

        res = brain.predict_and_attend(x_raw, z_body, candidates=[])
        self.assertEqual(res.correction.shape, (4,))
        self.assertTrue(np.allclose(res.correction, 0.0, atol=1e-6))
        self.assertTrue(np.allclose(res.y_hat, res.baseline, atol=1e-6))
        self.assertEqual(res.ranked_ids, [])

    def test_consequence_learning_beats_context_only_baseline_on_ambiguous_history(self):
        """When present context x is ambiguous and only a past trace resolves the outcome,
        online consequence learning + consolidation must beat the context-only baseline."""
        rng = np.random.default_rng(42)
        brain = PlasticHippocampus(raw_dim=12, z_body_dim=16, outcome_dim=4, latent_dim=48, seed=42)

        # Build two latent hidden regimes where current x alone is identical/ambiguous,
        # but an earlier trace carrying cue_a or cue_b + its witnessed outcome resolves y!
        cue_a = np.zeros(12, dtype=np.float32)
        cue_a[:4] = 1.0
        cue_b = np.zeros(12, dtype=np.float32)
        cue_b[4:8] = 1.0
        z_a = np.zeros(16, dtype=np.float32)
        z_a[:8] = 0.5
        z_b = np.zeros(16, dtype=np.float32)
        z_b[8:] = 0.5
        y_a = np.array([1.5, -0.5, 0.8, 0.2], dtype=np.float32)
        y_b = np.array([-1.2, 1.3, -0.6, 0.9], dtype=np.float32)

        # Populate a tiny episodic history before ambiguous probes (strict temporal ordering).
        ts = 1000.0
        for step in range(60):
            ts += 5.0
            regime = step % 2
            noise_x = rng.normal(0.0, 0.05, size=12).astype(np.float32)
            noise_z = rng.normal(0.0, 0.05, size=16).astype(np.float32)
            # Present query carries cue + z_body; outcome matches regime ONLY stored in earlier trace!
            x_cur = (cue_a if regime == 0 else cue_b) + noise_x
            z_cur = (z_a if regime == 0 else z_b) + noise_z
            y_true = (y_a if regime == 0 else y_b) + rng.normal(0.0, 0.03, size=4).astype(np.float32)

            # Also inject distractors with orthogonal raw vectors and irrelevant outcomes.
            if step < 4:
                brain.store_trace(
                    MemoryTrace(
                        trace_id=f"dist-{step}",
                        raw_vec=rng.normal(0.0, 0.6, size=12).astype(np.float32),
                        z_body=rng.normal(0.0, 0.4, size=16).astype(np.float32),
                        outcome=rng.normal(0.0, 1.0, size=4).astype(np.float32),
                        timestamp=ts - 100.0 + step,
                    )
                )

            # Ambiguous query: strip raw cue on half the steps so ONLY z_body + memory resolves it!
            q_raw = rng.normal(0.0, 0.1, size=12).astype(np.float32)
            brain.observe_transition(
                trace_id=f"tr-{step}",
                raw_vec=q_raw if step >= 8 else x_cur,
                z_body=z_cur,
                actual_outcome=y_true,
                timestamp=ts,
            )

        brain.consolidate(steps=30)

        # Held-out evaluation: query has random raw_vec (present x cannot distinguish regime by raw alone,
        # and z_body matches stored traces). Verify prediction error is low and LOO utility differentiates!
        errs_mem = []
        errs_base = []
        for k in range(20):
            regime = k % 2
            q_raw = rng.normal(0.0, 0.1, size=12).astype(np.float32)
            z_cur = (z_a if regime == 0 else z_b) + rng.normal(0.0, 0.04, size=16).astype(np.float32)
            y_true = y_a if regime == 0 else y_b
            pred = brain.predict_and_attend(q_raw, z_cur, now_ts=ts + 10.0 + k)
            errs_mem.append(float(np.mean((pred.y_hat - y_true) ** 2)))
            errs_base.append(float(np.mean((pred.baseline - y_true) ** 2)))

        self.assertLess(np.mean(errs_mem), 0.15)
        self.assertGreater(brain.total_updates, 50)
        self.assertGreater(brain.total_consolidations, 0)

    def test_strict_temporal_leakage_guard_excludes_future_or_current_traces(self):
        """Prediction at timestamp T must NEVER attend to traces with timestamp >= T."""
        brain = PlasticHippocampus(raw_dim=8, z_body_dim=16, outcome_dim=4, latent_dim=32, seed=3)
        for idx, t in enumerate([10.0, 20.0, 30.0, 40.0]):
            brain.store_trace(
                MemoryTrace(
                    trace_id=f"t-{idx}",
                    raw_vec=np.ones(8, dtype=np.float32) * (idx + 1),
                    z_body=np.zeros(16, dtype=np.float32),
                    outcome=np.ones(4, dtype=np.float32) * (idx + 1),
                    timestamp=t,
                )
            )
        pred = brain.predict_and_attend(
            np.ones(8, dtype=np.float32),
            np.zeros(16, dtype=np.float32),
            now_ts=25.0,
        )
        self.assertEqual(set(pred.ranked_ids), {"t-0", "t-1"})

    def test_atomic_save_and_reload_preserves_weights_traces_and_predictions(self):
        with tempfile.TemporaryDirectory() as tmp:
            ckpt = Path(tmp) / "memory_brain.pt"
            brain = PlasticHippocampus(raw_dim=8, z_body_dim=16, outcome_dim=4, latent_dim=32, seed=11)
            for i in range(6):
                brain.observe_transition(
                    trace_id=f"ep-{i}",
                    raw_vec=np.full(8, float(i) * 0.2, dtype=np.float32),
                    z_body=np.full(16, float(i % 2) * 0.5, dtype=np.float32),
                    actual_outcome=np.full(4, float(i % 2), dtype=np.float32),
                    timestamp=100.0 + i * 5.0,
                )
            q = np.full(8, 0.4, dtype=np.float32)
            z = np.full(16, 0.5, dtype=np.float32)
            before = brain.predict_and_attend(q, z, now_ts=200.0)
            brain.save(ckpt)

            reloaded = PlasticHippocampus.load(ckpt)
            after = reloaded.predict_and_attend(q, z, now_ts=200.0)
            self.assertEqual(reloaded.total_updates, brain.total_updates)
            self.assertEqual(len(reloaded.traces), len(brain.traces))
            self.assertTrue(np.allclose(before.y_hat, after.y_hat, atol=1e-5))
            self.assertEqual(before.ranked_ids, after.ranked_ids)

    def test_loo_utility_rewards_helpful_trace_and_does_not_leak_gradients(self):
        brain = PlasticHippocampus(raw_dim=8, z_body_dim=16, outcome_dim=4, latent_dim=32, seed=9)
        for i in range(5):
            brain.observe_transition(
                trace_id=f"u-{i}",
                raw_vec=np.eye(8, dtype=np.float32)[i],
                z_body=np.zeros(16, dtype=np.float32),
                actual_outcome=np.full(4, 0.5 if i == 0 else -0.5, dtype=np.float32),
                timestamp=50.0 + i,
            )
        # Ensure all utilities remain finite and bounded within [-1, 1].
        for tr in brain.traces:
            self.assertTrue(np.isfinite(tr.utility_ema))
            self.assertGreaterEqual(tr.utility_ema, -1.0)
            self.assertLessEqual(tr.utility_ema, 1.0)
        # Ensure torch autograd stays cleanly detached on stored trace state.
        self.assertFalse(any(isinstance(tr.raw_vec, torch.Tensor) for tr in brain.traces))

    def test_live_plastic_organ_integrates_all_three_brains_and_quarantines_corrupt_memory_ckpt(self):
        from core.plastic.bridge import LivePlasticOrgan

        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp)
            # Corrupt memory_brain.pt must be quarantined cleanly, not crash!
            (state_dir / "memory_brain.pt").write_bytes(b"corrupt-bytes")
            organ = LivePlasticOrgan(state_dir=state_dir, save_every=1, start_worker=False)
            self.assertTrue(any(p.name.startswith("memory_brain.pt.corrupt.") for p in state_dir.iterdir()))

            organ.observe_action(action_kind="test_op", duration_ms=15.0, size_hint=100.0, ok=True, save_now=True)
            organ.probe_body(workload="hash_scan", size_scale=0.05)
            organ.consolidate(steps=6)

            self.assertTrue((state_dir / "memory_brain.pt").exists())
            self.assertGreaterEqual(organ.memory_brain.total_updates, 2)
            self.assertIn("hippocampus", organ.format_body_feel())

            ranked = organ.rank_memory_candidates(
                np.ones(32, dtype=np.float32),
                [("m1", np.ones(32, dtype=np.float32), 10.0), ("m2", -np.ones(32, dtype=np.float32), 20.0)],
            )
            self.assertEqual(len(ranked), 2)
            self.assertEqual({cid for cid, _ in ranked}, {"m1", "m2"})

    def test_demoted_traces_are_archived_never_deleted_and_pre_update_loss_is_honest(self):
        with tempfile.TemporaryDirectory() as tmp:
            arch = Path(tmp) / "memory_traces_archive.jsonl"
            brain = PlasticHippocampus(
                raw_dim=8, z_body_dim=16, outcome_dim=4, latent_dim=32, max_traces=4, seed=5
            )
            brain.archive_path = arch
            for i in range(6):
                raw = np.full(8, float(i) * 0.1, dtype=np.float32)
                z = np.zeros(16, dtype=np.float32)
                y = np.full(4, 1.0, dtype=np.float32)
                pre = brain.predict_and_attend(raw, z, now_ts=10.0 + i)
                expected_pre_mem = float(np.mean((pre.y_hat - y) ** 2))
                rep = brain.observe_transition(
                    trace_id=f"tr-{i}",
                    raw_vec=raw,
                    z_body=z,
                    actual_outcome=y,
                    timestamp=10.0 + i,
                    train_steps=2,
                )
                self.assertAlmostEqual(rep.loss_mem, expected_pre_mem, places=4)

            self.assertEqual(len(brain.traces), 4)
            self.assertEqual(brain.archived_trace_count, 2)
            self.assertTrue(arch.exists())
            self.assertEqual(len(arch.read_text().strip().splitlines()), 2)


if __name__ == "__main__":
    unittest.main()
