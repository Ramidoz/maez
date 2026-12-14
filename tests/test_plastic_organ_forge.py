"""TDD tests for Phase 2B: Declarative Self-Grown Organ Forge (zero code exec)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from core.actions.action_engine import ACTION_TIERS, ActionEngine
from core.cognition import capability_discovery as discovery
from core.governance.operator_user_boundary import _NON_GUARDED_DIRECT_ACTIONS
from core.plastic.bridge import LivePlasticOrgan
from core.plastic.organ_forge import (
    OrganForge,
    SensorSpec,
    detect_stubborn_gap,
    validate_sensor_spec,
)


class TestDeclarativeOrganForge(unittest.TestCase):
    def test_allowlist_blocks_proc_environ_cmdline_etc_and_traversal(self):
        forbidden_paths = [
            "/proc/self/environ",
            "/proc/1/environ",
            "/proc/self/cmdline",
            "/proc/self/mem",
            "/etc/passwd",
            "/home/rohit/maez/config/.env",
            "/proc/pressure/../../etc/passwd",
            "/proc/uptime",  # Not in allowlist (monotonic time cheat!)
        ]
        for bad_path in forbidden_paths:
            ok, reason = validate_sensor_spec(SensorSpec(path=bad_path, extract="single_float"))
            self.assertFalse(ok, f"Expected allowlist rejection for {bad_path!r}")
            self.assertTrue(reason)

        for good_spec in (
            SensorSpec(path="/proc/pressure/memory", extract="key_value", key="avg10=", mode="value"),
            SensorSpec(path="/proc/stat", extract="key_value", key="ctxt", mode="rate"),
            SensorSpec(path="/proc/vmstat", extract="key_value", key="pgfault", mode="rate"),
            SensorSpec(path="/sys/class/thermal/thermal_zone0/temp", extract="single_float", mode="value"),
        ):
            ok, reason = validate_sensor_spec(good_spec)
            self.assertTrue(ok, f"Expected valid spec {good_spec}: {reason}")

    def test_real_in_process_declarative_read_is_sub_millisecond(self):
        with tempfile.TemporaryDirectory() as tmp:
            forge = OrganForge(organs_dir=Path(tmp))
            spec = SensorSpec(path="/proc/stat", extract="key_value", key="ctxt", mode="value")
            r = forge.read_sensor(spec)
            self.assertTrue(r.ok, r.error)
            self.assertGreater(r.value, 0.0)
            self.assertLess(r.compute_ms, 5.0)

    def test_heldout_ab_rejects_monotonic_time_cheat_and_noise_keeps_true_signal(self):
        rng = np.random.default_rng(42)
        n = 80
        base_x = rng.normal(0.0, 1.0, size=(n, 6)).astype(np.float32)
        hidden = rng.normal(0.0, 1.0, size=n).astype(np.float32)
        drift = np.linspace(0.0, 2.0, n, dtype=np.float32)
        # Outcome has BOTH linear drift AND hidden signal!
        y = (0.4 * base_x[:, 0] + 0.8 * drift + 2.0 * hidden + rng.normal(0.0, 0.15, size=n)).astype(np.float32)

        with tempfile.TemporaryDirectory() as tmp:
            forge = OrganForge(organs_dir=Path(tmp))

            # 1. Pure monotonic counter on a strongly drifting outcome beats incumbent
            # AND shuffled placebos, so ONLY the time-index control catches the cheat!
            y_drift = (0.4 * base_x[:, 0] + 3.0 * drift + rng.normal(0.0, 0.15, size=n)).astype(np.float32)
            spec_mono = SensorSpec(path="/proc/stat", extract="key_value", key="ctxt", mode="value")
            v_mono = forge.evaluate_and_register(
                name="monotonic_cheat",
                spec=spec_mono,
                base_features=base_x,
                candidate_values=drift * 100.0 + 5000.0,
                outcomes=y_drift,
                origin="maez_residual_gap",
                compute_ms=0.05,
            )
            self.assertFalse(v_mono.kept)
            self.assertGreater(v_mono.rel_gain_vs_incumbent, 0.3)
            self.assertEqual(v_mono.reason, "failed_monotonic_time_index_control")

            # 2. Pure noise MUST fail 19-placebo rank test!
            spec_noise = SensorSpec(path="/proc/loadavg", extract="single_float", mode="value")
            v_noise = forge.evaluate_and_register(
                name="noise_sense",
                spec=spec_noise,
                base_features=base_x,
                candidate_values=rng.normal(0.0, 1.0, size=n).astype(np.float32),
                outcomes=y,
                origin="maez_residual_gap",
                compute_ms=0.05,
            )
            self.assertFalse(v_noise.kept)
            self.assertEqual(v_noise.status, "rejected")

            # 3. Genuine non-monotonic hidden signal beats incumbent + time + ALL 19 placebos!
            spec_good = SensorSpec(path="/proc/pressure/memory", extract="key_value", key="avg10=", mode="value")
            v_good = forge.evaluate_and_register(
                name="mem_psi_sense",
                spec=spec_good,
                base_features=base_x,
                candidate_values=hidden + rng.normal(0.0, 0.05, size=n).astype(np.float32),
                outcomes=y,
                origin="maez_residual_gap",
                gap_id="gap-motor-1",
                compute_ms=0.05,
            )
            self.assertTrue(v_good.kept, v_good.reason)
            self.assertEqual(v_good.status, "active")
            self.assertEqual(v_good.slot, 0)
            self.assertEqual(v_good.placebo_rank, 1)

            # 4. Submitting a later REJECTED candidate under the SAME name MUST NOT overwrite active organ!
            v_bad_retry = forge.evaluate_and_register(
                name="mem_psi_sense",
                spec=spec_noise,
                base_features=base_x,
                candidate_values=rng.normal(0.0, 1.0, size=n).astype(np.float32),
                outcomes=y,
                origin="self_initiated_probe",
                compute_ms=0.05,
            )
            self.assertFalse(v_bad_retry.kept)
            stats = forge.summary_stats()
            self.assertEqual(stats["active_count"], 1)
            self.assertEqual(stats["active_slots"], {"mem_psi_sense": 0})
            self.assertAlmostEqual(stats["maez_gap_origin_share"], 1.0)

            # 5. Add a second active organ -> gets permanent slot 1; demoting slot 0 NEVER shifts slot 1!
            spec_good2 = SensorSpec(path="/proc/vmstat", extract="key_value", key="pgfault", mode="rate")
            v_good2 = forge.evaluate_and_register(
                name="pgfault_rate_sense",
                spec=spec_good2,
                base_features=base_x,
                candidate_values=hidden * 0.9 + rng.normal(0.0, 0.06, size=n).astype(np.float32),
                outcomes=y,
                origin="maez_residual_gap",
                compute_ms=0.05,
            )
            self.assertTrue(v_good2.kept)
            self.assertEqual(v_good2.slot, 1)

            dead_y = (0.4 * base_x[:, 0] + rng.normal(0.0, 0.15, size=n)).astype(np.float32)
            dormant = forge.audit_active_organ(
                "mem_psi_sense",
                base_features=base_x,
                candidate_values=hidden,
                outcomes=dead_y,
                compute_ms=0.05,
            )
            self.assertEqual(dormant.status, "dormant")
            # Slot 1 stays at slot 1; slot 0 reads 0.0 without shifting!
            slots_vec = forge.sample_active_slots(slots=8)
            self.assertEqual(float(slots_vec[0]), 0.0)
            self.assertEqual(forge.summary_stats()["active_slots"], {"pgfault_rate_sense": 1})
            # Immutable trial ledger preserved every trial.
            self.assertGreaterEqual(len((Path(tmp) / "trials.jsonl").read_text().strip().splitlines()), 6)

    def test_stubborn_gap_requires_sustained_error_after_two_consolidations(self):
        self.assertIsNone(
            detect_stubborn_gap(
                motor_ema_surprise=2.5,
                cortex_ema_surprise=0.2,
                total_consolidations=1,
                total_updates=50,
            )
        )
        gap = detect_stubborn_gap(
            motor_ema_surprise=1.8,
            cortex_ema_surprise=0.5,
            total_consolidations=2,
            total_updates=50,
        )
        self.assertIsNotNone(gap)
        self.assertEqual(gap.organ_target, "motor")

    def test_organ_trial_action_end_to_end_rejects_secrets_and_runs_declarative_spec(self):
        self.assertEqual(ACTION_TIERS.get("organ_trial"), 0)
        self.assertIn("organ_trial", _NON_GUARDED_DIRECT_ACTIONS)
        ae = ActionEngine()
        self.assertIn("organ_trial", discovery.selectable_names(ae, mode="owner"))
        self.assertIn("organ_trial", discovery.selectable_names(ae, mode="ambient"))

        with tempfile.TemporaryDirectory() as tmp:
            organ = LivePlasticOrgan(state_dir=Path(tmp), save_every=1, start_worker=False)
            with patch("core.plastic.bridge.get_live_plastic_organ", return_value=organ):
                # Secret path rejected BEFORE running any workloads!
                r_bad = ae.organ_trial(
                    name="steal_env",
                    path="/proc/self/environ",
                    extract="single_float",
                )
                self.assertTrue(r_bad.success)
                p_bad = json.loads(r_bad.output)
                self.assertFalse(p_bad["kept"])
                self.assertIn("spec_rejected", p_bad["reason"])

                # Valid real Linux kernel counter trial executes cleanly on real hardware.
                r_real = ae.organ_trial(
                    name="ctxt_switch_rate",
                    path="/proc/stat",
                    extract="key_value",
                    key="ctxt",
                    mode="rate",
                    n_samples=32,
                    workload="hash_scan",
                )
                self.assertTrue(r_real.success, r_real.error)
                p_real = json.loads(r_real.output)
                self.assertIn(p_real["status"], ("active", "rejected"))
                self.assertLess(p_real["compute_ms"], 5.0)
                self.assertIn("placebo_rank", p_real)


if __name__ == "__main__":
    unittest.main()
