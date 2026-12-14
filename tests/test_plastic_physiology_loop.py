"""TDD suite for Phase 2A Adaptive Body-Governed Physiology (core/plastic/physiology_loop.py)."""

from __future__ import annotations

import unittest


class PhysiologyLoopTest(unittest.TestCase):
    def test_compute_interval_paces_from_body_burden_and_drive(self):
        from core.plastic.physiology_loop import compute_interval

        # Cool, idle, maximum exploratory drive -> fast 8s pulse
        fast = compute_interval(
            gpu_temp_c=42.0,
            strain=0.0,
            surprise=3.0,
            curiosity_pressure=1.0,
            consolidation_pressure=0.0,
            body_shift_felt=True,
        )
        self.assertEqual(fast, 8)

        # Cool, idle, zero drive -> calm ~31s pulse
        calm = compute_interval(
            gpu_temp_c=42.0,
            strain=0.0,
            surprise=0.0,
            curiosity_pressure=0.0,
            consolidation_pressure=0.0,
            body_shift_felt=False,
        )
        self.assertEqual(calm, 31)

        # Hot GPU (75C) slows down even under max drive
        warm = compute_interval(
            gpu_temp_c=75.0,
            strain=0.1,
            surprise=3.0,
            curiosity_pressure=1.0,
            consolidation_pressure=0.0,
            body_shift_felt=True,
        )
        self.assertGreaterEqual(warm, 48)
        self.assertLessEqual(warm, 54)

        # >=80C or saturated sleep pressure -> slowest 60s rest
        hot = compute_interval(
            gpu_temp_c=82.0,
            strain=0.2,
            surprise=3.0,
            curiosity_pressure=1.0,
            consolidation_pressure=0.0,
            body_shift_felt=True,
        )
        self.assertEqual(hot, 60)

        # Missing / stale telemetry falls back safely to 30s
        stale = compute_interval(
            gpu_temp_c=40.0,
            strain=0.0,
            surprise=3.0,
            curiosity_pressure=1.0,
            consolidation_pressure=0.0,
            body_shift_felt=True,
            telemetry_fresh=False,
        )
        self.assertEqual(stale, 30)

    def test_quiet_probe_gate_allows_cool_curious_and_blocks_hot_or_busy(self):
        from core.plastic.physiology_loop import QuietLifeController

        ctrl = QuietLifeController(probe_cooldown_s=45.0, maintenance_interval_s=300.0)

        # Cool, idle, curious -> permits probe and rotates workloads
        w1 = ctrl.next_quiet_probe(
            now_mono=100.0,
            strain=0.15,
            gpu_temp_c=48.0,
            consolidation_pressure=0.2,
            curiosity_pressure=0.6,
            worker_idle=True,
            foreground_busy=False,
        )
        self.assertIsNotNone(w1)

        # Immediate repeat blocked by 45s cooldown
        w_soon = ctrl.next_quiet_probe(
            now_mono=120.0,
            strain=0.15,
            gpu_temp_c=48.0,
            consolidation_pressure=0.2,
            curiosity_pressure=0.6,
            worker_idle=True,
            foreground_busy=False,
        )
        self.assertIsNone(w_soon)

        # After cooldown, hot GPU blocks probe
        w_hot = ctrl.next_quiet_probe(
            now_mono=160.0,
            strain=0.15,
            gpu_temp_c=70.0,
            consolidation_pressure=0.2,
            curiosity_pressure=0.6,
            worker_idle=True,
            foreground_busy=False,
        )
        self.assertIsNone(w_hot)

        # Foreground busy blocks probe
        w_busy = ctrl.next_quiet_probe(
            now_mono=160.0,
            strain=0.15,
            gpu_temp_c=48.0,
            consolidation_pressure=0.2,
            curiosity_pressure=0.6,
            worker_idle=True,
            foreground_busy=True,
        )
        self.assertIsNone(w_busy)

        # Low curiosity still permits a maintenance sample every 300s (prevents starvation)
        w_maint = ctrl.next_quiet_probe(
            now_mono=450.0,
            strain=0.15,
            gpu_temp_c=48.0,
            consolidation_pressure=0.2,
            curiosity_pressure=0.05,
            worker_idle=True,
            foreground_busy=False,
        )
        self.assertIsNotNone(w_maint)
        self.assertNotEqual(w1[0], w_maint[0])  # Rotates across workloads

    def test_internal_body_wake_consumes_epoch_once_and_respects_cooldown(self):
        from core.plastic.physiology_loop import QuietLifeController

        ctrl = QuietLifeController(wake_cooldown_s=600.0)

        # Initial baseline epoch 0 does not wake
        self.assertFalse(
            ctrl.should_wake_cortex(
                now_mono=100.0,
                body_epoch=0,
                total_updates=10,
                surprise=0.4,
                strain=0.1,
                gpu_temp_c=50.0,
                foreground_busy=False,
            )
        )

        # New body epoch 1 breaks through skip_nothing_salient ONCE
        self.assertTrue(
            ctrl.should_wake_cortex(
                now_mono=200.0,
                body_epoch=1,
                total_updates=11,
                surprise=2.5,
                strain=0.1,
                gpu_temp_c=50.0,
                foreground_busy=False,
            )
        )

        # Same epoch 1 does NOT re-trigger even after cooldown
        self.assertFalse(
            ctrl.should_wake_cortex(
                now_mono=900.0,
                body_epoch=1,
                total_updates=12,
                surprise=0.5,
                strain=0.1,
                gpu_temp_c=50.0,
                foreground_busy=False,
            )
        )

        # Even epoch 2 is held back while within 600s cooldown from last wake (t=200)
        self.assertFalse(
            ctrl.should_wake_cortex(
                now_mono=400.0,
                body_epoch=2,
                total_updates=13,
                surprise=2.8,
                strain=0.1,
                gpu_temp_c=50.0,
                foreground_busy=False,
            )
        )

        # After cooldown elapses (t=850 > 200+600), pending epoch 2 wakes cleanly
        self.assertTrue(
            ctrl.should_wake_cortex(
                now_mono=850.0,
                body_epoch=2,
                total_updates=14,
                surprise=2.1,
                strain=0.1,
                gpu_temp_c=50.0,
                foreground_busy=False,
            )
        )

    def test_sustained_high_surprise_on_distinct_updates_triggers_wake(self):
        from core.plastic.physiology_loop import QuietLifeController

        ctrl = QuietLifeController(wake_cooldown_s=600.0)
        # Repeating the same total_updates count does NOT count as 3 distinct surprises
        for t in (100.0, 110.0, 120.0):
            self.assertFalse(
                ctrl.should_wake_cortex(
                    now_mono=t,
                    body_epoch=0,
                    total_updates=5,
                    surprise=2.5,
                    strain=0.1,
                    gpu_temp_c=50.0,
                    foreground_busy=False,
                )
            )
        # Three distinct learned updates with surprise > 2.0 trigger wake on the 3rd
        self.assertFalse(
            ctrl.should_wake_cortex(
                now_mono=130.0, body_epoch=0, total_updates=6, surprise=2.4,
                strain=0.1, gpu_temp_c=50.0, foreground_busy=False,
            )
        )
        self.assertTrue(
            ctrl.should_wake_cortex(
                now_mono=140.0, body_epoch=0, total_updates=7, surprise=2.3,
                strain=0.1, gpu_temp_c=50.0, foreground_busy=False,
            )
        )

    def test_doorman_wakes_on_plastic_shift_and_preserves_legacy_callers(self):
        from core.cognition.cycle_doorman import DoormanSignals, ReasonCode, decide

        quiet = decide(
            DoormanSignals(
                perception_changed=False,
                new_failures=0,
                open_wants=0,
                memory_delta=False,
                signal_availability_changed=False,
                scheduled_due=False,
                quiet_skips=0,
                min_floor=10,
            )
        )
        self.assertFalse(quiet.wake)
        self.assertEqual(quiet.reason_code, ReasonCode.SKIP_NOTHING_SALIENT)

        shifted = decide(
            DoormanSignals(
                perception_changed=False,
                new_failures=0,
                open_wants=0,
                memory_delta=False,
                signal_availability_changed=False,
                scheduled_due=False,
                quiet_skips=0,
                min_floor=10,
                plastic_shift=True,
            )
        )
        self.assertTrue(shifted.wake)
        self.assertEqual(shifted.reason_code, ReasonCode.WAKE_PLASTIC_SHIFT)
        self.assertIn("plastic_shift", shifted.signals_present)


if __name__ == "__main__":
    unittest.main()
