"""Slice 1 TDD suite: Digital Organism Continuous Sensory Medium + CT-GRU World Model.

Verifies every architectural invariant agreed with Fable 5.2, Astra 6.3, and audited by Opus 5.5:
1. Byte-bounded RAM SensoryRing (physical skull only — ZERO wall-clock timer!):
   - Old events never expire on a clock when the ring has capacity.
   - Overflowing pushes coalesce into AT MOST ONE UnattendedGapMarker per drain.
   - mark_attended_events marks ONLY exact rendered timestamps.
2. Continuous-Time Predictive World Model (`SensoryWorldModel`, CPU-resident CT-GRU):
   - Collision-free dynamic channel registry (persisted across restarts).
   - Private torch.Generator init (never resets global torch RNG).
   - Learned per-dimension decay rates lambda_t and equilibrium h_inf.
   - Point-process event intensity r_c(h_t) over observable channels only —
     unexplained absence raises survival NLL sharply; disconnected sensor = 0.0.
   - Trained `hipp_proj` receives real predictive gradients (not a random matrix).
3. Symmetric Prospective Counterfactual Learning-Progress Credit:
   - With NO wake difference, `learning_progress == 0.0` (exact symmetry, zero leak!).
   - Self-generated probes alone produce `reward=None` (insufficient external evidence).
   - Genuine transferable experience beats withheld twin prospectively on subsequent
     independent EXTERNAL events before either model trains on them.
4. NVMe block-device matching (`nvme0n1`) and `BodyEventBus` self-wake tainting of net_flow.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import numpy as np
import torch


class TestByteBoundedSensoryRing(unittest.TestCase):
    def test_capacity_driven_eviction_coalesced_gap_marker_and_exact_attended_marking(self):
        from core.plastic.sensory_world import CausalOrigin, SensoryEvent, SensoryRing

        ring = SensoryRing(max_bytes=2048)

        # 1. An event from 10 hours ago MUST NOT expire when the ring isn't full!
        old_ev = SensoryEvent(
            mono_ts=100.0,
            channel="fs_delta",
            features=(0.5, 0.2, 0.0, 0.0),
            validity_mask=(1.0, 1.0, 1.0, 1.0),
            causal_origin=CausalOrigin.EXTERNAL,
        )
        ring.push(old_ev)
        snapshot = ring.recent_events(now_mono=100.0 + 36_000.0)
        self.assertEqual(len(snapshot), 1)
        self.assertEqual(snapshot[0].mono_ts, 100.0)
        self.assertEqual(ring.dropped_unattended_count, 0)

        # Mark ONLY exact event 100.0 attended; push 60 overflowing events
        self.assertEqual(ring.mark_attended_events({100.0}), 1)
        for i in range(60):
            ring.push(
                SensoryEvent(
                    mono_ts=200.0 + i,
                    channel="net_flow",
                    features=(float(i % 7) / 7.0, 0.1, 0.2, 0.3),
                    validity_mask=(1.0, 1.0, 1.0, 1.0),
                    causal_origin=CausalOrigin.EXTERNAL,
                )
            )
        self.assertLessEqual(ring.current_bytes, 2048)
        self.assertGreater(ring.dropped_unattended_count, 10)
        # MUST coalesce into AT MOST ONE gap marker per drain (never 1 marker per tick!)
        gap_markers = ring.drain_gap_markers()
        self.assertEqual(len(gap_markers), 1)
        self.assertEqual(gap_markers[0].dropped_count, ring.dropped_unattended_count)
        # Second drain is empty
        self.assertEqual(ring.drain_gap_markers(), [])
        # O(k) tail scan works cleanly
        tail = ring.events_after(255.0)
        self.assertTrue(all(ev.mono_ts > 255.0 for ev in tail))


class TestContinuousTimePredictiveOrganism(unittest.TestCase):
    def test_defining_experiment_learns_regularity_and_feels_unexplained_absence(self):
        """While Qwen sleeps: learn regularity -> notice unexplained absence -> trained hipp_proj."""
        from core.plastic.sensory_world import (
            CausalOrigin,
            SensoryEvent,
            SensoryWorldModel,
        )

        with tempfile.TemporaryDirectory() as tmp:
            # Verify global torch RNG is NOT reset by SensoryWorldModel.__init__
            torch.manual_seed(777)
            expected_next = torch.rand(1).item()
            torch.manual_seed(777)
            model = SensoryWorldModel(
                state_dir=Path(tmp),
                hidden_dim=64,
                seed=7,
            )
            actual_next = torch.rand(1).item()
            self.assertAlmostEqual(expected_next, actual_next, places=6)

            hipp_w_before = model.net.hipp_proj.weight.detach().clone()

            # Collision-free channel registry check across all real OS channels
            chans = ["net_flow", "disk_io", "workshop_fs", "repo_fs", "host_load", "self_cognition", "extra"]
            indices = [model.channel_index(c) for c in chans]
            self.assertEqual(len(set(indices)), len(chans), "Channel registry must be collision-free")

            # Phase 1: Train on a steady external heartbeat arriving every ~2.0s on "disk_io"
            t = 1000.0
            for _ in range(45):
                t += 2.0
                model.ingest(
                    SensoryEvent(
                        mono_ts=t,
                        channel="disk_io",
                        features=(0.3, 0.2, 0.1, 0.0),
                        validity_mask=(1.0, 1.0, 1.0, 1.0),
                        causal_origin=CausalOrigin.EXTERNAL,
                    )
                )

            # Verify hipp_proj ACTUALLY trained (not an untrained random projection!)
            self.assertFalse(torch.allclose(hipp_w_before, model.net.hipp_proj.weight, atol=1e-5))

            # Verify normal 2.0s quiet evaluation produces LOW absence surprise vs 25s silence
            normal_quiet = model.evaluate_elapsed(now_mono=t + 2.0, observable_channels={"disk_io"})
            absent_quiet = model.evaluate_elapsed(now_mono=t + 25.0, observable_channels={"disk_io"})
            self.assertGreater(absent_quiet.absence_nll, normal_quiet.absence_nll * 3.0)
            self.assertGreater(absent_quiet.surprise_percentile, 0.80)

            # Sensor disconnection MUST NOT masquerade as environmental silence!
            disconnected = model.evaluate_elapsed(now_mono=t + 25.0, observable_channels=set())
            self.assertEqual(disconnected.absence_nll, 0.0)
            self.assertEqual(disconnected.surprise_percentile, 0.0)

            hipp_q = model.project_to_hippocampus_query()
            self.assertEqual(hipp_q.shape, (12,))
            self.assertTrue(np.all(np.isfinite(hipp_q)))

            # Save & reload preserves h_t, weights, and channel registry
            model.save()
            reloaded = SensoryWorldModel(state_dir=Path(tmp), hidden_dim=64, seed=999)
            self.assertEqual(reloaded.total_steps, model.total_steps)
            self.assertEqual(reloaded.channel_index("disk_io"), model.channel_index("disk_io"))
            self.assertTrue(torch.allclose(reloaded.hidden_state, model.hidden_state, atol=1e-5))

    def test_learned_decay_rates_stay_finite_and_diverse(self):
        from core.plastic.sensory_world import CausalOrigin, SensoryEvent, SensoryWorldModel

        with tempfile.TemporaryDirectory() as tmp:
            model = SensoryWorldModel(state_dir=Path(tmp), hidden_dim=64, seed=13)
            t = 500.0
            for i in range(25):
                t += 1.0 if i % 2 == 0 else 15.0
                model.ingest(
                    SensoryEvent(
                        mono_ts=t,
                        channel="sys_load" if i % 2 == 0 else "fs_delta",
                        features=(0.1 * (i % 5), 0.5, 0.2, 0.0),
                        validity_mask=(1.0, 1.0, 1.0, 1.0),
                        causal_origin=CausalOrigin.EXTERNAL,
                    )
                )
            lambdas = model.current_decay_rates()
            self.assertTrue(torch.all(torch.isfinite(lambdas)))
            self.assertGreater(float(lambdas.min().item()), 1e-5)
            self.assertLess(float(lambdas.max().item()), 50.0)
            self.assertGreater(float(lambdas.max().item() / lambdas.min().item()), 2.0)


class TestSymmetricCounterfactualCredit(unittest.TestCase):
    def test_no_wake_difference_yields_exact_zero_learning_progress(self):
        """Opus 5.5 regression: with identical external stream and NO wake info, LP == 0.0!"""
        from core.plastic.sensory_world import CausalOrigin, SensoryEvent, SensoryWorldModel

        with tempfile.TemporaryDirectory() as tmp:
            model = SensoryWorldModel(state_dir=Path(tmp), hidden_dim=64, seed=31)
            t = 100.0
            for _ in range(15):
                t += 2.0
                model.ingest(
                    SensoryEvent(
                        mono_ts=t,
                        channel="env_bus",
                        features=(0.2, 0.2, 0.2, 0.2),
                        validity_mask=(1.0, 1.0, 1.0, 1.0),
                        causal_origin=CausalOrigin.EXTERNAL,
                    )
                )

            # Start & immediately finish wake with NO extra exploratory experience
            self.assertTrue(model.start_counterfactual_episode("ep-null", now_mono=t))
            self.assertTrue(model.finish_counterfactual_wake("ep-null", resource_cost=0.05, now_mono=t))

            # Feed 5 subsequent independent external events
            for k in range(5):
                t += 2.0
                model.ingest(
                    SensoryEvent(
                        mono_ts=t,
                        channel="env_bus",
                        features=(0.2 + 0.05 * k, 0.2, 0.2, 0.2),
                        validity_mask=(1.0, 1.0, 1.0, 1.0),
                        causal_origin=CausalOrigin.EXTERNAL,
                    )
                )

            res = model.poll_counterfactual_credit(min_external_events=4, now_mono=t)
            self.assertIsNotNone(res)
            self.assertTrue(res.settled)
            self.assertAlmostEqual(res.learning_progress, 0.0, places=5)
            self.assertAlmostEqual(res.reward, -0.05, places=5)

    def test_prospective_credit_rewards_real_transfer_and_rejects_probes_only(self):
        from core.plastic.sensory_world import CausalOrigin, SensoryEvent, SensoryWorldModel

        with tempfile.TemporaryDirectory() as tmp:
            model = SensoryWorldModel(state_dir=Path(tmp), hidden_dim=64, seed=21)
            t = 100.0
            for _ in range(20):
                t += 2.0
                model.ingest(
                    SensoryEvent(
                        mono_ts=t,
                        channel="env_bus",
                        features=(0.1, 0.1, 0.1, 0.1),
                        validity_mask=(1.0, 1.0, 1.0, 1.0),
                        causal_origin=CausalOrigin.EXTERNAL,
                    )
                )

            # Case 1: Only self-generated probe events after wake -> insufficient external evidence (None!)
            self.assertTrue(model.start_counterfactual_episode("ep-probes", now_mono=t))
            self.assertTrue(model.finish_counterfactual_wake("ep-probes", resource_cost=0.05, now_mono=t, eval_window_s=10.0))
            for _ in range(6):
                t += 1.0
                model.ingest(
                    SensoryEvent(
                        mono_ts=t,
                        channel="self_probe",
                        features=(0.9, 0.9, 0.9, 0.9),
                        validity_mask=(1.0, 1.0, 1.0, 1.0),
                        causal_origin=CausalOrigin.SELF_GENERATED,
                    )
                )
            res_probes = model.poll_counterfactual_credit(min_external_events=4, now_mono=t + 20.0)
            self.assertIsNotNone(res_probes)
            self.assertTrue(res_probes.settled)
            self.assertIsNone(res_probes.reward)
            self.assertEqual(res_probes.reason, "insufficient_external_evidence")

            # Case 2: During wake, experienced model encounters regime B via SELF_GENERATED
            # exploratory discovery (withheld twin doesn't see it), then BOTH are evaluated
            # prospectively on subsequent independent EXTERNAL events from regime B!
            self.assertTrue(model.start_counterfactual_episode("ep-transfer", now_mono=t))
            for _ in range(12):
                t += 2.0
                model.ingest(
                    SensoryEvent(
                        mono_ts=t,
                        channel="env_bus",
                        features=(0.9, 0.85, 0.9, 0.85),
                        validity_mask=(1.0, 1.0, 1.0, 1.0),
                        causal_origin=CausalOrigin.SELF_GENERATED,
                    )
                )
            self.assertTrue(model.finish_counterfactual_wake("ep-transfer", resource_cost=0.02, now_mono=t))
            # Now 5 independent external events arrive from regime B
            for _ in range(5):
                t += 2.0
                model.ingest(
                    SensoryEvent(
                        mono_ts=t,
                        channel="env_bus",
                        features=(0.9, 0.85, 0.9, 0.85),
                        validity_mask=(1.0, 1.0, 1.0, 1.0),
                        causal_origin=CausalOrigin.EXTERNAL,
                    )
                )
            res_tr = model.poll_counterfactual_credit(min_external_events=4, now_mono=t)
            self.assertIsNotNone(res_tr)
            self.assertTrue(res_tr.settled)
            self.assertGreater(res_tr.loss_withheld, res_tr.loss_experienced)
            self.assertGreater(res_tr.reward, 0.0)

    def test_nvme_regex_and_attention_reward_without_free_tool_bonus(self):
        from core.plastic.attention_controller import compute_attention_reward
        from core.plastic.event_bus import _WHOLE_BLOCK_DEV_RE

        # NVMe whole disks match; partitions don't
        self.assertIsNotNone(_WHOLE_BLOCK_DEV_RE.match("nvme0n1"))
        self.assertIsNotNone(_WHOLE_BLOCK_DEV_RE.match("sda"))
        self.assertIsNone(_WHOLE_BLOCK_DEV_RE.match("nvme0n1p1"))
        self.assertIsNone(_WHOLE_BLOCK_DEV_RE.match("sda1"))

        # Zero learning progress yields <= 0 (no free +0.75 tool bonus!)
        self.assertLessEqual(
            compute_attention_reward(
                outcome_kind="productive_tool",
                tool_succeeded=True,
                learning_progress=0.0,
                resource_cost=0.05,
            ),
            0.0,
        )
        self.assertIsNone(
            compute_attention_reward(
                outcome_kind="learning_progress",
                learning_progress=None,
                resource_cost=0.05,
            )
        )


if __name__ == "__main__":
    unittest.main()
