"""TDD tests for Pass 1 De-Hardcoding: hardware-agnostic interoception,
sensor schema versioning (non-destructive recoding without fake body shifts),
prompt de-hardcoding, and disabling live fake-emotion tone puppeteering.
"""

from __future__ import annotations

import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest import mock

import numpy as np
import torch


class TestWakingPromptDeHardcoding(unittest.TestCase):
    def test_static_cycle_instructions_drop_4090_and_ollama_hardcodes(self) -> None:
        from daemon.maez_daemon import _STATIC_CYCLE_INSTRUCTIONS

        low = _STATIC_CYCLE_INSTRUCTIONS.lower()
        for forbidden in (
            "17-22gb",
            "exceeds 23gb",
            "under 23gb",
            "under 85c",
            "under 80%",
            "under 95%",
            "ollama",
            "observed baseline",
            "recent history",
        ):
            self.assertNotIn(
                forbidden,
                low,
                f"Hardcoded or ungrounded literal present in waking prompt: {forbidden!r}",
            )
        # Preserve required grounding & caching anchors
        self.assertIn("HARD GROUNDING RULES", _STATIC_CYCLE_INSTRUCTIONS)
        self.assertIn("HEARTBEAT_OK", _STATIC_CYCLE_INSTRUCTIONS)
        self.assertIn("<final>", _STATIC_CYCLE_INSTRUCTIONS)
        self.assertIn("VRAM", _STATIC_CYCLE_INSTRUCTIONS)
        self.assertGreater(len(_STATIC_CYCLE_INSTRUCTIONS), 1000)


class TestInnerResiduePromptGate(unittest.TestCase):
    def test_capability_registry_and_self_model_suppress_inner_residue_by_default(self) -> None:
        from core.infra import capability_registry, self_model

        fake_residue = "# INNER RESIDUE (unresolved tension)\nINSTRUCTION: let the tone be slightly quieter"
        with mock.patch("core.inner_residue.prompt_snippet", return_value=fake_residue), \
             mock.patch("core.inner_residue.current_level", return_value=0.45), \
             mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("MAEZ_INNER_RESIDUE_PROMPT_INJECTION", None)
            out_default = capability_registry.prompt_snippet()
            sm_default = self_model.prompt_snippet()
            self.assertNotIn("INNER RESIDUE", out_default)
            self.assertNotIn("Residue level", sm_default)

            # Explicit opt-in still works cleanly on BOTH surfaces
            with mock.patch.dict(os.environ, {"MAEZ_INNER_RESIDUE_PROMPT_INJECTION": "1"}):
                out_opt_in = capability_registry.prompt_snippet()
                sm_opt_in = self_model.prompt_snippet()
                self.assertIn("INNER RESIDUE", out_opt_in)
                self.assertIn("Residue level", sm_opt_in)


class TestHardwareAgnosticSenses(unittest.TestCase):
    def test_body_snapshot_uses_dynamic_gpu_limits_not_4090_constants(self) -> None:
        from core.plastic.senses import BodySnapshot

        # Same 50% power & 50% boost clock on a 100W laptop GPU vs a 600W workstation GPU
        # must map to the EXACT same normalized ratios!
        laptop = BodySnapshot(
            timestamp=1.0,
            allowed_cpus=8,
            total_cpus=8,
            cpu_pct=20.0,
            load_1m=1.0,
            ram_pct=40.0,
            ram_total_gb=16.0,
            gpu_util_pct=50.0,
            gpu_vram_used_mb=4096.0,
            gpu_vram_total_mb=8192.0,
            gpu_temp_c=60.0,
            gpu_power_w=50.0,
            gpu_sm_mhz=1000.0,
            gpu_power_limit_w=100.0,
            gpu_sm_max_mhz=2000.0,
            gpu_temp_limit_c=84.0,
        )
        workstation = BodySnapshot(
            timestamp=1.0,
            allowed_cpus=8,
            total_cpus=8,
            cpu_pct=20.0,
            load_1m=1.0,
            ram_pct=40.0,
            ram_total_gb=16.0,
            gpu_util_pct=50.0,
            gpu_vram_used_mb=49152.0,
            gpu_vram_total_mb=98304.0,
            gpu_temp_c=60.0,
            gpu_power_w=300.0,
            gpu_sm_mhz=1500.0,
            gpu_power_limit_w=600.0,
            gpu_sm_max_mhz=3000.0,
            gpu_temp_limit_c=84.0,
        )
        vl = laptop.to_vector()
        vw = workstation.to_vector()
        self.assertAlmostEqual(float(vl[9]), 0.5, places=4)
        self.assertAlmostEqual(float(vw[9]), 0.5, places=4)
        self.assertAlmostEqual(float(vl[10]), 0.5, places=4)
        self.assertAlmostEqual(float(vw[10]), 0.5, places=4)

    def test_gpu_thermal_channel_stays_active_at_low_power_and_separates_hot_range(self) -> None:
        from core.plastic.senses import BodySnapshot

        cool_idle = BodySnapshot(
            timestamp=1.0,
            allowed_cpus=8,
            total_cpus=8,
            cpu_pct=5.0,
            load_1m=0.5,
            ram_pct=30.0,
            ram_total_gb=64.0,
            gpu_util_pct=0.0,
            gpu_vram_used_mb=1000.0,
            gpu_vram_total_mb=24000.0,
            gpu_temp_c=36.0,
            gpu_power_w=15.0,
            gpu_sm_mhz=210.0,
            gpu_power_limit_w=450.0,
            gpu_sm_max_mhz=3105.0,
            gpu_temp_limit_c=84.0,
        )
        hot_idle = BodySnapshot(
            timestamp=1.0,
            allowed_cpus=8,
            total_cpus=8,
            cpu_pct=5.0,
            load_1m=0.5,
            ram_pct=30.0,
            ram_total_gb=64.0,
            gpu_util_pct=0.0,
            gpu_vram_used_mb=1000.0,
            gpu_vram_total_mb=24000.0,
            gpu_temp_c=84.0,
            gpu_power_w=15.0,
            gpu_sm_mhz=210.0,
            gpu_power_limit_w=450.0,
            gpu_sm_max_mhz=3105.0,
            gpu_temp_limit_c=84.0,
        )
        warm_80 = BodySnapshot(**{**hot_idle.__dict__, "gpu_temp_c": 80.0})
        # Even at identical 15W power draw, 84C must produce higher strain than 36C!
        self.assertGreater(hot_idle.strain, cool_idle.strain + 0.10)
        # Idle baseline stays gentle (doesn't suppress quiet probes)
        self.assertLess(cool_idle.strain, 0.20)
        # High resolution in the dangerous thermal range: 80C vs 84C clearly separated
        self.assertGreater(hot_idle.gpu_thermal_ratio - warm_80.gpu_thermal_ratio, 0.05)

    def test_capacity_features_do_not_clip_at_desktop_ceilings(self) -> None:
        from core.plastic.senses import BodySnapshot

        box_a = BodySnapshot(
            timestamp=1.0,
            allowed_cpus=64,
            total_cpus=64,
            cpu_pct=10.0,
            load_1m=1.0,
            ram_pct=10.0,
            ram_total_gb=256.0,
            gpu_util_pct=0.0,
            gpu_vram_used_mb=0.0,
            gpu_vram_total_mb=98304.0,
            gpu_temp_c=40.0,
            gpu_power_w=20.0,
            gpu_sm_mhz=300.0,
        )
        box_b = BodySnapshot(
            timestamp=1.0,
            allowed_cpus=256,
            total_cpus=256,
            cpu_pct=10.0,
            load_1m=1.0,
            ram_pct=10.0,
            ram_total_gb=1024.0,
            gpu_util_pct=0.0,
            gpu_vram_used_mb=0.0,
            gpu_vram_total_mb=262144.0,
            gpu_temp_c=40.0,
            gpu_power_w=20.0,
            gpu_sm_mhz=300.0,
        )
        va = box_a.to_vector()
        vb = box_b.to_vector()
        self.assertGreater(float(vb[0]), float(va[0]))
        self.assertGreater(float(vb[4]), float(va[4]))
        self.assertGreater(float(vb[7]), float(va[7]))
        self.assertGreater(float(vb[11]), float(va[11]))

    def test_cpu_only_host_strain_is_not_diluted_by_absent_gpu(self) -> None:
        from core.plastic.senses import BodySnapshot

        cpu_only = BodySnapshot(
            timestamp=1.0,
            allowed_cpus=4,
            total_cpus=4,
            cpu_pct=100.0,
            load_1m=4.0,
            ram_pct=100.0,
            ram_total_gb=8.0,
            gpu_util_pct=0.0,
            gpu_vram_used_mb=0.0,
            gpu_vram_total_mb=0.0,
            gpu_temp_c=0.0,
            gpu_power_w=0.0,
            gpu_sm_mhz=0.0,
        )
        self.assertAlmostEqual(cpu_only.strain, 1.0, places=4)

    def test_neuromodulator_uses_dynamic_power_and_thermal_limits(self) -> None:
        from core.plastic.neuromodulator import build_pre_call_state

        s_small = build_pre_call_state(
            surface="tool_planner",
            z_body=np.zeros(16, dtype=np.float32),
            gpu_temp_c=52.0,
            gpu_temp_limit_c=84.0,
            gpu_power_w=50.0,
            gpu_power_limit_w=100.0,
            gpu_valid=True,
        )
        s_big = build_pre_call_state(
            surface="tool_planner",
            z_body=np.zeros(16, dtype=np.float32),
            gpu_temp_c=52.0,
            gpu_temp_limit_c=84.0,
            gpu_power_w=300.0,
            gpu_power_limit_w=600.0,
            gpu_valid=True,
        )
        self.assertAlmostEqual(float(s_small.vector[32]), 0.5, places=4)
        self.assertAlmostEqual(float(s_big.vector[32]), 0.5, places=4)
        self.assertAlmostEqual(float(s_small.vector[29]), 0.5, places=4)


class TestSensorSchemaRecodingGuard(unittest.TestCase):
    def test_legacy_v1_checkpoints_archived_without_mixing_or_fake_body_shift(self) -> None:
        from core.plastic.bridge import LivePlasticOrgan
        from core.plastic.neuromodulator import LiveNeuromodulator, build_pre_call_state
        from core.plastic.senses import SENSOR_SCHEMA_VERSION
        from core.plastic.world_model import PlasticBodyBrain

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            # Create a legacy v1 Motor Brain checkpoint (no sensor_schema_version key!)
            old_brain = PlasticBodyBrain(seed=3)
            old_brain.total_updates = 42
            old_brain.save(td_path / "body_brain.pt")
            raw = torch.load(td_path / "body_brain.pt", map_location="cpu", weights_only=False)
            raw.pop("sensor_schema_version", None)
            torch.save(raw, td_path / "body_brain.pt")

            # Also seed a legacy v1 neuromodulator ledger row
            nm0 = LiveNeuromodulator(state_dir=td_path, seed=9)
            st = build_pre_call_state(surface="tool_planner", z_body=np.ones(16, dtype=np.float32))
            dec = nm0.begin_episode(state=st, base_temperature=0.15, base_max_iters=5, allow_active=True)
            nm0.finish_episode(
                episode_id=dec.episode_id,
                ended_mono_ns=dec.started_mono_ns + 5_000_000,
                tool_total=1,
                tool_succeeded=1,
                latency_ms=20.0,
            )
            nm0.save()
            # Rewrite checkpoint & DB row schema to v1 to simulate pre-upgrade state
            nm_ckpt = torch.load(td_path / "neuromodulator.pt", map_location="cpu", weights_only=False)
            nm_ckpt["sensor_schema_version"] = 1
            torch.save(nm_ckpt, td_path / "neuromodulator.pt")
            con = sqlite3.connect(td_path / "neuromodulator_episodes.db")
            try:
                con.execute("DROP TRIGGER episodes_no_update")
                con.execute("UPDATE episodes SET sensor_schema_version = 1")
                con.commit()
            finally:
                con.close()

            # Loading LivePlasticOrgan must archive legacy v1 checkpoints non-destructively
            # and start clean in schema v2 with 0 mixed updates and body_shift_felt == False!
            organ = LivePlasticOrgan(state_dir=td_path, start_worker=False)
            self.assertEqual(organ.brain.total_updates, 0)
            self.assertEqual(organ.brain.sensor_schema_version, SENSOR_SCHEMA_VERSION)
            self.assertFalse(organ.brain.physiology.body_shift_felt)
            self.assertEqual(organ.neuromodulator.total_bandit_updates, 0)

            archived_motor = list(td_path.glob("body_brain.pt.schema_v1.archive.*"))
            archived_nm = list(td_path.glob("neuromodulator.pt.schema_v1.archive.*"))
            self.assertEqual(len(archived_motor), 1)
            self.assertEqual(len(archived_nm), 1)


if __name__ == "__main__":
    unittest.main()
