"""TDD tests for Pass 3A — Organic Rhythm (removing hardcoded 3 AM / 11 PM human clocks).

Verifies:
1. Adaptive `OrganicRhythm` consolidation trigger:
   - Never consolidates when `raw_since_last == 0` or inside the 30m anti-thrash cooldown.
   - Respects host strain / owner-active contention guard, WITH an explicit
     anti-starvation safety valve when unconsolidated backlog grows past ceiling.
   - Fires on unified `max(raw_pressure, plastic_pressure) >= adaptive_threshold`
     with ZERO wall-clock hour dependence.
   - Adapts `threshold` and `backlog_scale` dynamically from consolidation results
     (fruitful run -> consolidate sooner; thin/empty run -> wait longer), persisted
     atomically across restarts.
2. Open reflection invitation & `NOTHING_NOTABLE` handling:
   - Exact sentinel parsing (`NOTHING_NOTABLE`, whitespace/punctuation tolerant,
     never falsely swallows real reflections containing the words in prose).
   - Tracks offered / written / declined counts diagnostically without scoring.
3. Mutual exclusion via `MAEZ_LEGACY_CLOCK_SCHEDULES` (`strict_env_flag`):
   - Default OFF -> organic mode; legacy 03:00/23:00 clocks disabled.
   - Explicit `1` -> legacy clock mode; capability registry reflects the active mode truthfully.
4. `MemoryManager.count_unconsolidated_raw()` strictly counts rows since
   `_get_last_consolidation()` and excludes `reflection_journal` self-entries.
5. `MaezDaemon._write_journal_entry` in organic mode:
   - Uses open non-prescriptive prompt (no 6-point corporate template).
   - Declines cleanly on `NOTHING_NOTABLE` without appending to `PROGRESS.md` or storing memory.
   - Writes genuine reflections to `PROGRESS.md` + raw memory (NOT auto-promoted into `core`!).
"""

from __future__ import annotations

import inspect
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock


class TestOrganicRhythmCore(unittest.TestCase):
    def test_zero_raw_and_cooldown_never_trigger(self) -> None:
        from core.cognition.organic_rhythm import OrganicRhythm

        with tempfile.TemporaryDirectory() as td:
            r = OrganicRhythm(state_path=Path(td) / "rhythm.json")
            # Even with max plastic pressure, 0 unconsolidated raw memories -> do not run
            d0 = r.evaluate_consolidation(
                raw_since_last=0,
                plastic_pressure=1.0,
                elapsed_since_last_s=7200.0,
                host_strain=0.1,
                owner_idle_s=900.0,
            )
            self.assertFalse(d0.should_run)
            self.assertEqual(d0.reason, "no_unconsolidated_raw")

            # Inside 30m anti-thrash cooldown -> do not run
            d1 = r.evaluate_consolidation(
                raw_since_last=50,
                plastic_pressure=0.9,
                elapsed_since_last_s=600.0,
                host_strain=0.1,
                owner_idle_s=900.0,
            )
            self.assertFalse(d1.should_run)
            self.assertEqual(d1.reason, "cooldown")

    def test_contention_guard_and_anti_starvation_safety_valve(self) -> None:
        from core.cognition.organic_rhythm import STARVATION_RAW_CEILING, OrganicRhythm

        with tempfile.TemporaryDirectory() as td:
            r = OrganicRhythm(state_path=Path(td) / "rhythm.json")
            # High host strain defers normal consolidation
            d_busy = r.evaluate_consolidation(
                raw_since_last=60,
                plastic_pressure=0.8,
                elapsed_since_last_s=3600.0,
                host_strain=0.85,
                owner_idle_s=900.0,
            )
            self.assertFalse(d_busy.should_run)
            self.assertEqual(d_busy.reason, "host_busy_or_owner_active")

            # Active owner conversation defers normal consolidation
            d_owner = r.evaluate_consolidation(
                raw_since_last=60,
                plastic_pressure=0.8,
                elapsed_since_last_s=3600.0,
                host_strain=0.1,
                owner_idle_s=30.0,
            )
            self.assertFalse(d_owner.should_run)
            self.assertEqual(d_owner.reason, "host_busy_or_owner_active")

            # Explicit anti-starvation safety valve overrides busy/active once ceiling hits
            d_valve = r.evaluate_consolidation(
                raw_since_last=STARVATION_RAW_CEILING,
                plastic_pressure=0.2,
                elapsed_since_last_s=3600.0,
                host_strain=0.90,
                owner_idle_s=10.0,
            )
            self.assertTrue(d_valve.should_run)
            self.assertEqual(d_valve.reason, "starvation_safety_valve")

    def test_unified_pressure_and_adaptive_threshold_movement(self) -> None:
        from core.cognition.organic_rhythm import OrganicRhythm

        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "rhythm.json"
            r = OrganicRhythm(state_path=p)
            t0 = r.threshold
            s0 = r.backlog_scale

            # Plastic pressure alone (with >= MIN_RAW_FOR_CONSOLIDATION) can trigger consolidation,
            # while < 10 raw rows NEVER trigger (preventing 48h duplicate re-summarization!).
            d_too_small = r.evaluate_consolidation(
                raw_since_last=3,
                plastic_pressure=0.95,
                elapsed_since_last_s=3600.0,
                host_strain=0.1,
                owner_idle_s=600.0,
            )
            self.assertFalse(d_too_small.should_run)
            self.assertEqual(d_too_small.reason, "below_min_raw_batch")

            d_plastic = r.evaluate_consolidation(
                raw_since_last=10,
                plastic_pressure=0.80,
                elapsed_since_last_s=3600.0,
                host_strain=0.1,
                owner_idle_s=600.0,
            )
            self.assertTrue(d_plastic.should_run)
            self.assertEqual(d_plastic.reason, "organic_pressure")

            # Fruitful consolidation lowers threshold & backlog_scale (consolidate sooner)
            r.record_consolidation_result(raw_count=30, produced_summary=True, summary_chars=400, now_ts=1000.0)
            self.assertLess(r.threshold, t0)
            self.assertLess(r.backlog_scale, s0)

            t_after_good = r.threshold
            s_after_good = r.backlog_scale

            # Quiet-day stub (even 300+ chars with >=10 rows) MUST NOT count as fruitful!
            was_fruitful = r.record_consolidation_result(
                raw_count=15, produced_summary=True, summary_chars=350, is_quiet_stub=True, now_ts=5000.0
            )
            self.assertFalse(was_fruitful)
            self.assertGreater(r.threshold, t_after_good)
            self.assertGreater(r.backlog_scale, s_after_good)

            # Empty / failed pass raises threshold & increments consecutive_failures
            r.record_consolidation_result(raw_count=12, produced_summary=False, summary_chars=0, now_ts=9000.0)
            self.assertEqual(r.consecutive_failures, 2)

            # Persistence across restarts
            r2 = OrganicRhythm(state_path=p)
            self.assertAlmostEqual(r2.threshold, r.threshold, places=5)
            self.assertAlmostEqual(r2.backlog_scale, r.backlog_scale, places=3)
            self.assertEqual(r2.consolidations_run, 3)
            self.assertEqual(r2.consolidations_fruitful, 1)
            self.assertEqual(r2.consecutive_failures, 2)

    def test_failed_pass_exponential_backoff_and_digest_rate_limit(self) -> None:
        from core.cognition.organic_rhythm import (
            DIGEST_NOTICE_MIN_INTERVAL_S,
            MIN_COOLDOWN_S,
            STARVATION_RAW_CEILING,
            OrganicRhythm,
        )

        with tempfile.TemporaryDirectory() as td:
            r = OrganicRhythm(state_path=Path(td) / "rhythm.json")
            # Digest notice allowed initially, then rate-limited for 24h
            self.assertTrue(r.should_emit_digest_notice(now_ts=1000.0))
            r.record_digest_notice(now_ts=1000.0)
            self.assertFalse(r.should_emit_digest_notice(now_ts=1000.0 + 3600.0))
            self.assertTrue(r.should_emit_digest_notice(now_ts=1000.0 + DIGEST_NOTICE_MIN_INTERVAL_S))

            # Failed consolidation backs off exponentially AND disables starvation override during owner chat
            r.record_consolidation_result(raw_count=300, produced_summary=False, summary_chars=0, now_ts=1000.0)
            self.assertEqual(r.consecutive_failures, 1)
            self.assertEqual(r.effective_cooldown_s(), MIN_COOLDOWN_S * 2)

            # Still inside 2x backoff at 45m -> blocked as failure_backoff!
            d_wait = r.evaluate_consolidation(
                raw_since_last=STARVATION_RAW_CEILING + 50,
                plastic_pressure=1.0,
                elapsed_since_last_s=MIN_COOLDOWN_S * 1.5,
                host_strain=0.1,
                owner_idle_s=900.0,
            )
            self.assertFalse(d_wait.should_run)
            self.assertEqual(d_wait.reason, "failure_backoff")

            # Past backoff, owner actively chatting -> failing starvation pass MUST NOT interrupt owner!
            d_owner = r.evaluate_consolidation(
                raw_since_last=STARVATION_RAW_CEILING + 50,
                plastic_pressure=1.0,
                elapsed_since_last_s=MIN_COOLDOWN_S * 3.0,
                host_strain=0.1,
                owner_idle_s=15.0,
            )
            self.assertFalse(d_owner.should_run)
            self.assertEqual(d_owner.reason, "host_busy_or_owner_active")

            # Successful pass resets failure streak cleanly
            r.record_consolidation_result(raw_count=40, produced_summary=True, summary_chars=300, now_ts=8000.0)
            self.assertEqual(r.consecutive_failures, 0)
            self.assertEqual(r.effective_cooldown_s(), MIN_COOLDOWN_S)

    def test_nothing_notable_parser_and_reflection_counters(self) -> None:
        from core.cognition.organic_rhythm import OrganicRhythm, is_nothing_notable

        self.assertTrue(is_nothing_notable("NOTHING_NOTABLE"))
        self.assertTrue(is_nothing_notable("  nothing_notable.\n"))
        self.assertTrue(is_nothing_notable("`NOTHING_NOTABLE`"))
        self.assertTrue(is_nothing_notable("NOTHING_NOTABLE — quiet stretch"))
        self.assertFalse(is_nothing_notable(""))
        self.assertFalse(
            is_nothing_notable("Today had NOTHING_NOTABLE in GPU metrics, except a surprising memory spike.")
        )

        with tempfile.TemporaryDirectory() as td:
            r = OrganicRhythm(state_path=Path(td) / "rhythm.json")
            r.record_reflection_outcome(written=False, now_ts=100.0)
            r.record_reflection_outcome(written=True, now_ts=200.0)
            snap = r.snapshot()
            self.assertEqual(snap["reflections_offered"], 2)
            self.assertEqual(snap["reflections_written"], 1)
            self.assertEqual(snap["reflections_declined"], 1)
            self.assertAlmostEqual(snap["decline_rate"], 0.5, places=4)


class TestLegacyFlagAndCapabilityRegistryTruth(unittest.TestCase):
    def test_legacy_clock_flag_is_off_by_default_and_truthful_in_capability_registry(self) -> None:
        from core.cognition.organic_rhythm import legacy_clock_schedules_enabled
        from core.infra import capability_registry

        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("MAEZ_LEGACY_CLOCK_SCHEDULES", None)
            self.assertFalse(legacy_clock_schedules_enabled())
            desc = capability_registry.describe()
            sched = desc["schedules"]
            self.assertEqual(sched["mode"], "organic_rhythm")
            self.assertNotIn("daily_consolidation_hour_local", sched)
            self.assertNotIn("nightly_journal_hour_local", sched)
            snip = capability_registry.prompt_snippet()
            self.assertNotIn("03:00 local", snip)
            self.assertNotIn("23:00 local", snip)
            self.assertIn("30-second", snip)

        with mock.patch.dict(os.environ, {"MAEZ_LEGACY_CLOCK_SCHEDULES": "1"}, clear=False):
            self.assertTrue(legacy_clock_schedules_enabled())
            desc_leg = capability_registry.describe()
            self.assertEqual(desc_leg["schedules"]["daily_consolidation_hour_local"], 3)
            self.assertEqual(desc_leg["schedules"]["nightly_journal_hour_local"], 23)
            snip_leg = capability_registry.prompt_snippet()
            self.assertIn("03:00 local", snip_leg)
            self.assertIn("23:00 local", snip_leg)


class TestDaemonOrganicReflectionAndMemoryCount(unittest.TestCase):
    def test_count_unconsolidated_raw_excludes_prior_and_self_reflections(self) -> None:
        from datetime import datetime, timezone
        from memory.memory_manager import MemoryManager

        mm = object.__new__(MemoryManager)

        class _FakeRaw:
            def count(self):
                return 4

            def get(self, limit=500, offset=0, include=None):
                return {
                    "metadatas": [
                        {"timestamp": "2026-12-14T10:00:00+00:00", "type": "reasoning"},
                        {"timestamp": "2026-12-14T13:00:00+00:00", "type": "reasoning"},
                        {"timestamp": "2026-12-14T14:00:00+00:00", "type": "reflection_journal", "source": "reflection_journal"},
                        {"timestamp": "2026-12-14T15:00:00+00:00", "type": "telegram"},
                    ]
                }

        mm.raw = _FakeRaw()
        mm._get_last_consolidation = lambda: datetime(2026, 12, 14, 12, 0, 0, tzinfo=timezone.utc)
        self.assertEqual(mm.count_unconsolidated_raw(), 2)

        # reflection_journal must also be classified as self_digest (0.25 recall weight), NOT unknown (1.0)!
        from memory.memory_manager import _recall_candidate_kind

        self.assertEqual(
            _recall_candidate_kind({"metadata": {"type": "reflection_journal", "source": "reflection_journal"}}),
            "self_digest",
        )

    def test_consolidate_daily_allow_expand_48h_false_and_excludes_reflection_journal(self) -> None:
        from datetime import datetime, timezone
        from memory.memory_manager import MemoryManager

        mm = object.__new__(MemoryManager)

        class _FakeRaw:
            def count(self):
                return 2

            def get(self, limit=500, offset=0, include=None):
                return {
                    "ids": ["old-1", "refl-1"],
                    "documents": ["already consolidated yesterday", "my reflection"],
                    "metadatas": [
                        {"timestamp": "2026-12-14T08:00:00+00:00", "type": "reasoning"},
                        {"timestamp": "2026-12-14T15:00:00+00:00", "type": "reflection_journal", "source": "reflection_journal"},
                    ],
                }

        mm.raw = _FakeRaw()
        mm._get_last_consolidation = lambda: datetime(2026, 12, 14, 12, 0, 0, tzinfo=timezone.utc)
        # With allow_expand_48h=False, old-1 is before cutoff and refl-1 is excluded -> None (no 48h re-summary!)
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("MAEZ_METABOLIC_MEMORY", None)
            self.assertIsNone(mm.consolidate_daily(allow_expand_48h=False))

    def test_write_journal_entry_uses_open_prompt_honors_nothing_notable_and_avoids_core_spam(self) -> None:
        from daemon.maez_daemon import MaezDaemon

        src = inspect.getsource(MaezDaemon._write_journal_entry)
        # Hardcoded 6-point corporate worksheet must be gone in organic mode!
        self.assertNotIn("6. One sentence about what you're watching for tomorrow", src)
        self.assertIn("NOTHING_NOTABLE", src)
        self.assertIn("legacy_clock_schedules_enabled", src)

        # Verify runtime behavior with a lightweight stub daemon:
        # 1) NOTHING_NOTABLE writes nothing to PROGRESS.md and nothing to memory
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            (td_p / "logs").mkdir()
            (td_p / "logs" / "maez.log").write_text("")
            (td_p / "logs" / "actions.log").write_text("")

            class _FakeDaily:
                def get(self, include=None):
                    return {"metadatas": [], "documents": []}

            class _FakeMem:
                daily = _FakeDaily()

                def __init__(self):
                    self.raw_writes = []
                    self.core_writes = []

                def memory_stats(self):
                    return {"raw": 10, "daily": 1, "core": 2}

                def store(self, content, cycle, **kw):
                    self.raw_writes.append((content, kw))
                    return "raw-1"

                def store_core(self, content, **kw):
                    self.core_writes.append((content, kw))
                    return "core-1"

            d = object.__new__(MaezDaemon)
            d.memory = _FakeMem()
            d.system_prompt = "You are Maez."
            d.boot_time = "2026-12-14T19:00:00+00:00"
            d.cycle_count = 42
            d._build_audit_evidence_envelope = lambda **kw: None
            d._write_developmental_heartbeat = mock.MagicMock()

            class _Resp:
                def __init__(self, text):
                    self.message = type("M", (), {"content": text})()

            with mock.patch.dict(os.environ, {}, clear=False), \
                 mock.patch("daemon.maez_daemon.BASE_DIR", td_p), \
                 mock.patch("daemon.maez_daemon.perception_snapshot", return_value={
                     "cpu": {"percent": 5.0}, "ram": {"percent": 30.0},
                     "gpu": {"utilization_pct": 0.0, "temperature_c": 35.0},
                     "disk": {"/": {"percent": 36.0}},
                 }), \
                 mock.patch("core.llm_client.chat", return_value=_Resp("NOTHING_NOTABLE")):
                os.environ.pop("MAEZ_LEGACY_CLOCK_SCHEDULES", None)
                res = d._write_journal_entry()

            self.assertFalse(res)
            self.assertFalse((td_p / "PROGRESS.md").exists())
            self.assertEqual(len(d.memory.raw_writes), 0)
            self.assertEqual(len(d.memory.core_writes), 0)
            d._write_developmental_heartbeat.assert_not_called()

            # 2) Genuine reflection appends PROGRESS.md + stores in RAW (NOT core!)
            with mock.patch.dict(os.environ, {}, clear=False), \
                 mock.patch("daemon.maez_daemon.BASE_DIR", td_p), \
                 mock.patch("daemon.maez_daemon.perception_snapshot", return_value={
                     "cpu": {"percent": 5.0}, "ram": {"percent": 30.0},
                     "gpu": {"utilization_pct": 0.0, "temperature_c": 35.0},
                     "disk": {"/": {"percent": 36.0}},
                 }), \
                 mock.patch("core.llm_client.chat", return_value=_Resp(
                     "I noticed body_consolidate rejected my extra reason key earlier, then worked cleanly with empty arguments."
                 )), \
                 mock.patch("core.safety.audited_output.audit_assistant_text", side_effect=lambda txt, **kw: txt):
                os.environ.pop("MAEZ_LEGACY_CLOCK_SCHEDULES", None)
                res2 = d._write_journal_entry()

            self.assertTrue(res2)
            self.assertTrue((td_p / "PROGRESS.md").exists())
            self.assertIn("body_consolidate", (td_p / "PROGRESS.md").read_text())
            self.assertEqual(len(d.memory.raw_writes), 1)
            self.assertEqual(len(d.memory.core_writes), 0)  # NO auto-core-memory clog!
            d._write_developmental_heartbeat.assert_called_once()


if __name__ == "__main__":
    unittest.main()
