from __future__ import annotations

import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
import torch


class TestConsequenceRecallRanker(unittest.TestCase):
    def test_consequence_learning_prefers_helpful_memory_and_rebuilds_exactly(self):
        from core.plastic.recall_ranker import ConsequenceRecallRanker

        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "recall_utility.db"
            ckpt_path = Path(tmp) / "recall_utility.pt"
            ranker = ConsequenceRecallRanker(db_path=db_path, checkpoint_path=ckpt_path, seed=123)

            now_ts = time.time()
            mem_helpful = {
                "id": "raw-helpful-1",
                "content": "Verified script output: PT is 2 hours behind CST.",
                "distance": 0.30,
                "metadata": {"timestamp": "2026-12-15T01:00:00+00:00", "source": "autonomous_explore", "trust_tier": "lived"},
            }
            mem_noise = {
                "id": "raw-noise-2",
                "content": "Routine idle tick with nothing notable.",
                "distance": 0.30,
                "metadata": {"timestamp": "2026-12-15T01:00:00+00:00", "source": "autonomous_explore", "trust_tier": "lived"},
            }

            # Train on verified consequences with REAL ranking-time features captured
            # by rank_candidates() before each outcome (zero placeholder features!).
            t = now_ts - 1000.0
            for _ in range(20):
                t += 20.0
                ranker.rank_candidates(query="timezone calculation", candidates=[mem_noise, mem_helpful], now_ts=t)
                ranker.record_outcome(
                    delivered_ids=["raw-helpful-1"],
                    outcome_kind="productive_tool",
                    tool_succeeded=True,
                    now_ts=t + 1.0,
                )
                ranker.record_outcome(
                    delivered_ids=["raw-noise-2"],
                    outcome_kind="heartbeat_ok",
                    tool_succeeded=False,
                    now_ts=t + 5.0,
                )
            self.assertGreater(ranker.total_updates, 0)

            # Preempted turns must be disqualified (zero update)
            before_updates = ranker.total_updates
            pre = ranker.record_outcome(
                delivered_ids=["raw-helpful-1"],
                outcome_kind="preempted",
                tool_succeeded=False,
                now_ts=t + 10.0,
            )
            self.assertFalse(pre["recorded"])
            self.assertEqual(ranker.total_updates, before_updates)

            # Helpful memory must now outrank noise memory strictly (neither deleted!)
            ranked = ranker.rank_candidates(
                query="timezone calculation",
                candidates=[mem_noise, mem_helpful],
                now_ts=now_ts,
                apply_order=True,
            )
            self.assertEqual([r["id"] for r in ranked], ["raw-helpful-1", "raw-noise-2"])
            self.assertGreater(ranker.utility_of("raw-helpful-1"), ranker.utility_of("raw-noise-2"))

            # Exact rebuild from ledger must match live weights & utility table
            live_params = [p.detach().clone() for p in ranker.net.parameters()]
            live_updates = ranker.total_updates
            live_u_help = ranker.utility_of("raw-helpful-1")
            live_u_noise = ranker.utility_of("raw-noise-2")

            rebuilt = ConsequenceRecallRanker(
                db_path=db_path,
                checkpoint_path=Path(tmp) / "rebuilt.pt",
                seed=123,
            )
            rebuilt.rebuild_from_ledger()
            self.assertEqual(rebuilt.total_updates, live_updates)
            self.assertAlmostEqual(rebuilt.utility_of("raw-helpful-1"), live_u_help, places=6)
            self.assertAlmostEqual(rebuilt.utility_of("raw-noise-2"), live_u_noise, places=6)
            for p_live, p_reb in zip(live_params, rebuilt.net.parameters(), strict=True):
                self.assertTrue(torch.allclose(p_live, p_reb, atol=1e-6))

    def test_no_cold_start_source_preference_and_external_rows_stay_labeled(self):
        from core.plastic.recall_ranker import ConsequenceRecallRanker

        with tempfile.TemporaryDirectory() as tmp:
            ranker = ConsequenceRecallRanker(
                db_path=Path(tmp) / "r.db",
                checkpoint_path=Path(tmp) / "r.pt",
                seed=7,
            )
            owner_row = {
                "id": "core-owner",
                "content": "Rohit said he is in LA (PT = CST - 2h).",
                "distance": 0.25,
                "metadata": {"source": "owner_chat_fact", "provenance_source": "user_utterance", "trust_tier": "lived"},
            }
            self_note = {
                "id": "core-self",
                "content": "[owner_fact] LA is 3 hours behind CST.",
                "distance": 0.25,
                "metadata": {"source": "maez_remember", "provenance_source": "introspection", "trust_tier": "lived"},
            }
            web_row = {
                "id": "core-web",
                "content": "Random blog claims LA is 5 hours behind.",
                "distance": 0.25,
                "metadata": {"source": "web_fetch", "provenance_source": "external_web", "trust_tier": "untrusted"},
            }
            ranked = ranker.rank_candidates(
                query="LA timezone",
                candidates=[web_row, self_note, owner_row],
            )
            self.assertEqual(ranked, [self_note, owner_row, web_row])
            self.assertEqual(ranked[-1]["metadata"]["trust_tier"], "untrusted")


class TestNonBlockingHippocampusBridge(unittest.TestCase):
    def test_rank_memory_candidates_nonblocking_returns_immediately_when_lock_held(self):
        from core.plastic.bridge import LivePlasticOrgan

        with tempfile.TemporaryDirectory() as tmp:
            organ = LivePlasticOrgan(state_dir=Path(tmp), start_worker=False)
            # When lock is held by a simulated training thread, nonblocking call must NOT stall
            lock_acquired = threading.Event()
            release_lock = threading.Event()

            def _hold_lock():
                with organ._lock:
                    lock_acquired.set()
                    release_lock.wait(timeout=2.0)

            t = threading.Thread(target=_hold_lock)
            t.start()
            lock_acquired.wait(timeout=1.0)
            try:
                t0 = time.monotonic()
                res = organ.rank_memory_candidates_nonblocking(
                    np.zeros(12, dtype=np.float32),
                    [("m1", np.zeros(12, dtype=np.float32), time.time() - 10.0)],
                )
                elapsed_ms = (time.monotonic() - t0) * 1000.0
                self.assertIsNone(res)
                self.assertLess(elapsed_ms, 50.0, f"nonblocking rank stalled for {elapsed_ms:.1f}ms")
            finally:
                release_lock.set()
                t.join(timeout=2.0)

            # When unlocked, returns real Hippocampus attention scores
            res_ok = organ.rank_memory_candidates_nonblocking(
                np.ones(12, dtype=np.float32) * 0.2,
                [
                    ("m1", np.ones(12, dtype=np.float32) * 0.2, time.time() - 60.0),
                    ("m2", np.ones(12, dtype=np.float32) * 0.8, time.time() - 120.0),
                ],
            )
            self.assertIsNotNone(res_ok)
            self.assertEqual(len(res_ok), 2)


class TestMemoryManagerSliceBIntegration(unittest.TestCase):
    def test_self_note_tag_rendered_only_for_maez_remember_preserving_5xc_contract(self):
        from memory.memory_manager import MemoryManager

        mm = MemoryManager.__new__(MemoryManager)
        recalled = {
            "core": [
                {
                    "id": "core-self-1234",
                    "content": "[owner_fact] Computed offset note.",
                    "metadata": {"source": "maez_remember", "provenance_source": "introspection", "trust_tier": "lived"},
                },
                {
                    "id": "core-legacy-5678",
                    "content": "Legacy lived entry.",
                    "metadata": {"source": "origin_story", "trust_tier": "lived"},
                },
            ],
            "daily": [],
            "raw": [],
        }
        text, _receipt = mm.format_for_prompt_with_receipt(recalled)
        self.assertIn('id="core-self-1234" author="maez_self_note"', text)
        # Legacy lived rows remain byte-equivalent (no author attr injected!)
        self.assertIn('id="core-legacy-5678">', text)

    def test_recall_for_cycle_uses_consequence_ranker_before_truncation(self):
        from core.plastic.recall_ranker import ConsequenceRecallRanker
        from memory.memory_manager import MemoryManager

        with tempfile.TemporaryDirectory() as tmp:
            ranker = ConsequenceRecallRanker(
                db_path=Path(tmp) / "u.db",
                checkpoint_path=Path(tmp) / "u.pt",
                seed=11,
            )
            for i in range(20):
                ranker.record_outcome(
                    delivered_ids=["raw-proven-useful"],
                    outcome_kind="productive_tool",
                    tool_succeeded=True,
                    now_ts=1000.0 + i * 10.0,
                )

            mm = MemoryManager.__new__(MemoryManager)
            mm.core = None
            mm.daily = None
            mm.raw = None
            mm._select_core_for_prompt = lambda q: []
            mm._recent_reddit_source_rows = lambda col, q: []
            mm._merge_recall_candidates = lambda a, b: list(a)

            candidates = [
                {
                    "id": f"raw-generic-{i}",
                    "content": f"Generic system status snapshot number {i}.",
                    "distance": 0.25,
                    "metadata": {"timestamp": "2026-12-15T01:00:00+00:00", "source": "cycle", "trust_tier": "lived"},
                }
                for i in range(8)
            ] + [
                {
                    "id": "raw-proven-useful",
                    "content": "Python script in workshop verified timezone math cleanly.",
                    "distance": 0.28,
                    "metadata": {"timestamp": "2026-12-15T01:00:00+00:00", "source": "autonomous_explore", "trust_tier": "lived"},
                }
            ]
            mm._query_collection = lambda col, q, n=10, **kw: list(candidates[:n]) if col is None else []

            with (
                mock.patch("core.plastic.recall_ranker.get_live_recall_ranker", return_value=ranker),
                mock.patch.dict("os.environ", {"MAEZ_RECALL_RANKER_LIVE": "1"}),
            ):
                out = mm.recall_for_cycle("timezone check")

            raw_ids = [r["id"] for r in out["raw"]]
            self.assertIn("raw-proven-useful", raw_ids)
            self.assertEqual(raw_ids[0], "raw-proven-useful")
            # Real Chroma distance MUST NOT be overwritten with fake 0.0 rank index!
            self.assertAlmostEqual(out["raw"][0]["distance"], 0.28, places=4)

    def test_untrusted_freeze_honest_learning_and_nonblocking_rank(self):
        from core.plastic.recall_ranker import ConsequenceRecallRanker

        with tempfile.TemporaryDirectory() as tmp:
            ranker = ConsequenceRecallRanker(
                db_path=Path(tmp) / "adv.db",
                checkpoint_path=Path(tmp) / "adv.pt",
                seed=77,
            )
            owner_row = {
                "id": "core-owner",
                "content": "Rohit said PT is 2 hours behind CST.",
                "distance": 0.25,
                "metadata": {"source": "owner_chat_fact", "provenance_source": "user_utterance", "trust_tier": "lived"},
            }
            lived_row = {
                "id": "raw-lived",
                "content": "Observed local clock in Python.",
                "distance": 0.25,
                "metadata": {"source": "autonomous_explore", "trust_tier": "lived"},
            }
            self_note = {
                "id": "core-self",
                "content": "[owner_fact] Computed 3 hours offset.",
                "distance": 0.25,
                "metadata": {"source": "maez_remember", "provenance_source": "introspection", "trust_tier": "lived"},
            }
            web_row = {
                "id": "raw-web",
                "content": "External page claim.",
                "distance": 0.25,
                "metadata": {"source": "web_fetch", "provenance_source": "external_web", "trust_tier": "untrusted"},
            }

            # Adversarially pump 50 positive +0.60 outcomes onto web_row and self_note
            for i in range(50):
                ranker.rank_candidates(
                    query="clock",
                    candidates=[owner_row, lived_row, self_note, web_row],
                    now_ts=1000.0 + i * 10.0,
                )
                ranker.record_outcome(
                    delivered_ids=["raw-web", "core-self"],
                    outcome_kind="productive_tool",
                    tool_succeeded=True,
                    now_ts=1001.0 + i * 10.0,
                )

            # Untrusted web utility must remain <= 0.0 (frozen from positive credit)
            self.assertLessEqual(ranker.utility_of("raw-web"), 0.0)
            # The same verified result trains self-notes, never raw outside text.
            ranked = ranker.rank_candidates(
                query="clock",
                candidates=[web_row, lived_row, owner_row, self_note],
                apply_order=True,
            )
            self.assertEqual(ranked[0]["id"], "core-self")
            self.assertGreater(ranker.utility_of("core-self"), 0)
            self.assertEqual(ranker.utility_of("raw-web"), 0)

            # Lock-free hot path: holding ranker._lock must NOT stall rank_candidates
            held = threading.Event()
            release = threading.Event()

            def _hold():
                with ranker._lock:
                    held.set()
                    release.wait(timeout=2.0)

            th = threading.Thread(target=_hold)
            th.start()
            held.wait(timeout=1.0)
            try:
                t0 = time.monotonic()
                res = ranker.rank_candidates(query="clock", candidates=[web_row, owner_row])
                elapsed_ms = (time.monotonic() - t0) * 1000.0
                self.assertEqual(res, [owner_row, web_row])
                self.assertLess(elapsed_ms, 50.0, f"rank_candidates stalled for {elapsed_ms:.1f}ms")
            finally:
                release.set()
                th.join(timeout=2.0)

    def test_rank_candidates_defaults_to_shadow_mode_and_disables_hippocampus_text_hash(self):
        from core.plastic.recall_ranker import (
            ConsequenceRecallRanker,
            hippocampus_text_recall_enabled,
            recall_ranker_live_enabled,
        )

        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(
            "os.environ", {}, clear=False
        ) as env:
            env.pop("MAEZ_RECALL_RANKER_LIVE", None)
            env.pop("MAEZ_HIPPOCAMPUS_TEXT_RECALL", None)
            self.assertFalse(recall_ranker_live_enabled())
            self.assertFalse(hippocampus_text_recall_enabled())

            ranker = ConsequenceRecallRanker(
                db_path=Path(tmp) / "shadow.db",
                checkpoint_path=Path(tmp) / "shadow.pt",
                seed=19,
            )
            near = {
                "id": "near-internal",
                "content": "Close semantic match.",
                "distance": 0.15,
                "metadata": {"source": "cycle", "trust_tier": "lived"},
            }
            far_helpful = {
                "id": "far-helpful",
                "content": "Farther memory with high utility EMA.",
                "distance": 0.65,
                "metadata": {"source": "cycle", "trust_tier": "lived"},
            }
            web_row = {
                "id": "web-outside",
                "content": "External text claiming near match.",
                "distance": 0.01,
                "metadata": {"source": "web_fetch", "provenance_source": "external_web"},
            }
            anchor = {
                "id": "anchor-origin",
                "content": "Identity anchor.",
                "distance": 0.99,
                "metadata": {"source": "origin_story", "trust_tier": "lived"},
            }

            for i in range(20):
                ranker.record_outcome(
                    delivered_ids=["far-helpful"],
                    outcome_kind="productive_tool",
                    tool_succeeded=True,
                    now_ts=1000.0 + i * 10.0,
                )

            with mock.patch.object(
                ranker,
                "_hippocampus_weights",
                side_effect=AssertionError("body-trained hippocampus text hash must stay off by default"),
            ):
                # Default call: shadow mode! Must keep safety partition (anchor first,
                # untrusted last & labeled), MUST NOT reorder internal rows by u_ema,
                # and MUST NOT invoke body-trained hippocampus text-hash scoring.
                shadow_ranked = ranker.rank_candidates(
                    query="semantic check",
                    candidates=[web_row, near, far_helpful, anchor],
                    now_ts=2000.0,
                )

            self.assertEqual(
                [r["id"] for r in shadow_ranked],
                ["anchor-origin", "near-internal", "far-helpful", "web-outside"],
            )
            self.assertEqual(shadow_ranked[-1]["metadata"]["trust_tier"], "untrusted")
            summary = ranker.status_summary()
            self.assertEqual(summary["mode"], "shadow")
            self.assertGreaterEqual(summary["shadow_calls"], 1)
            self.assertGreaterEqual(summary["shadow_order_disagreements"], 1)

    def test_recall_for_cycle_defaults_to_shadow_mode_preserving_semantic_order(self):
        from core.plastic.recall_ranker import ConsequenceRecallRanker
        from memory.memory_manager import MemoryManager

        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(
            "os.environ", {}, clear=False
        ) as env:
            env.pop("MAEZ_RECALL_RANKER_LIVE", None)
            env.pop("MAEZ_HIPPOCAMPUS_TEXT_RECALL", None)

            ranker = ConsequenceRecallRanker(
                db_path=Path(tmp) / "cycle_shadow.db",
                checkpoint_path=Path(tmp) / "cycle_shadow.pt",
                seed=23,
            )
            for i in range(20):
                ranker.record_outcome(
                    delivered_ids=["raw-far-pumped"],
                    outcome_kind="productive_tool",
                    tool_succeeded=True,
                    now_ts=1000.0 + i * 10.0,
                )

            mm = MemoryManager.__new__(MemoryManager)
            mm.core = None
            mm.daily = None
            mm.raw = None
            mm._select_core_for_prompt = lambda q: []
            mm._recent_reddit_source_rows = lambda col, q: []
            mm._merge_recall_candidates = lambda a, b: list(a)

            candidates = [
                {
                    "id": "raw-sem-best",
                    "content": "Direct match about thermostat calibration on Monday.",
                    "distance": 0.12,
                    "metadata": {"source": "cycle", "trust_tier": "lived"},
                },
                {
                    "id": "raw-far-pumped",
                    "content": "Unrelated workshop note pumped by noisy tool credit.",
                    "distance": 0.55,
                    "metadata": {"source": "autonomous_explore", "trust_tier": "lived"},
                },
                {
                    "id": "raw-web-untrusted",
                    "content": "External web blog about thermostats.",
                    "distance": 0.05,
                    "metadata": {"source": "web_fetch", "provenance_source": "external_web"},
                },
            ]
            mm._query_collection = lambda col, q, n=10, **kw: list(candidates[:n]) if col is None else []

            with mock.patch("core.plastic.recall_ranker.get_live_recall_ranker", return_value=ranker):
                out = mm.recall_for_cycle("thermostat calibration")

            # Shadow mode preserves pure semantic order for internal rows and keeps untrusted last.
            self.assertEqual(out["raw"][0]["id"], "raw-sem-best")
            self.assertEqual(out["raw"][-1]["id"], "raw-web-untrusted")
            self.assertEqual(out["raw"][-1]["metadata"]["trust_tier"], "untrusted")

    def test_shadow_counters_are_thread_safe_and_live_flag_toggles_cleanly(self):
        from core.plastic.recall_ranker import (
            ConsequenceRecallRanker,
            recall_ranker_live_enabled,
        )

        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(
            "os.environ", {}, clear=False
        ) as env:
            env.pop("MAEZ_RECALL_RANKER_LIVE", None)
            env.pop("MAEZ_HIPPOCAMPUS_TEXT_RECALL", None)

            ranker = ConsequenceRecallRanker(
                db_path=Path(tmp) / "conc_shadow.db",
                checkpoint_path=Path(tmp) / "conc_shadow.pt",
                seed=29,
            )
            self.assertTrue(hasattr(ranker, "_shadow_lock"))
            rows = [
                {"id": "r1", "content": "alpha", "distance": 0.1, "metadata": {"source": "cycle"}},
                {"id": "r2", "content": "beta", "distance": 0.5, "metadata": {"source": "cycle"}},
            ]
            for i in range(12):
                ranker.record_outcome(
                    delivered_ids=["r2"],
                    outcome_kind="productive_tool",
                    tool_succeeded=True,
                    now_ts=1000.0 + i * 10.0,
                )

            errors = []
            per_thread = 40

            def _worker():
                try:
                    for _ in range(per_thread):
                        ranker.rank_candidates(query="alpha", candidates=rows, now_ts=2000.0)
                        snap = ranker.status_summary()
                        assert snap["shadow_order_disagreements"] <= snap["shadow_calls"]
                        assert snap["shadow_top1_disagreements"] <= snap["shadow_calls"]
                except Exception as exc:
                    errors.append(exc)

            threads = [threading.Thread(target=_worker) for _ in range(4)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=10.0)
            self.assertEqual(errors, [])
            summary = ranker.status_summary()
            self.assertEqual(summary["shadow_calls"], 4 * per_thread)
            self.assertEqual(summary["mode"], "shadow")

            env["MAEZ_RECALL_RANKER_LIVE"] = "1"
            self.assertTrue(recall_ranker_live_enabled())
            self.assertEqual(ranker.status_summary()["mode"], "live")


if __name__ == "__main__":
    unittest.main()
