# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Safety scope follows the claim being governed.

THE DEFECT (F2, live 2026-09-02)

    A false-positive S4 match marked the SHARED M1 pending window
    `s4_ineligible`. The intercepted turn was never IN that window — the
    branch returns before `consider_audited_exchange` — so the mark could
    only ever land on NEIGHBOURS. Two unrelated exchanges (a dinner
    question at 04:26:28Z and a water question at 04:27:14Z) were
    discarded on the strength of a turn that was itself absent from every
    store. `_clear_s4_ineligible_window` drops the sources; neither id
    ever reached `source_index`.

    A policy intervention may classify the event it governed. It may not
    rewrite the epistemic status of neighboring life it did not govern.

Checks C7-C9 of the pre-registered repair.
"""
from __future__ import annotations

import ast
import asyncio
import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from core.memory.m1_lived_episode_promotion import (
    M1Config,
    M1LivedEpisodePromoter,
    M1PromotionStore,
    PendingWindow,
)
from core.memory.episodes import EpisodeStore

_PROBE_ROOT = os.environ.get("TMPDIR", "/tmp")
_CLINICAL_TEXT = "what are the side effects of ibuprofen?"


class S4M1ScopeTests(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        root = Path(self._td.name)
        self.episodes = EpisodeStore(str(root / "lived_episodes.db"))
        self.sidecar = M1PromotionStore(str(root / "m1_sidecar.db"))
        self.now = datetime(2026, 9, 2, 4, 26, tzinfo=timezone.utc)
        self.promoter = M1LivedEpisodePromoter(
            episode_store=self.episodes,
            promotion_store=self.sidecar,
            config=M1Config(enabled=True, max_promotions_per_day=10),
            now_fn=lambda: self.now,
        )

    def tearDown(self):
        self._td.cleanup()

    def _window_json(self) -> str:
        w = self.sidecar.load_pending_window()
        return json.dumps({
            "window_id": w.window_id,
            "source_memory_ids": list(w.source_memory_ids),
            "pair_count": w.pair_count,
            "promotion_state": w.promotion_state,
            "s4_skip_reasons": list(w.s4_skip_reasons),
            "eligibility_reasons": list(w.eligibility_reasons),
        }, sort_keys=True)

    def _run_intercepted_turn(self):
        import daemon.inbound_core as core_mod
        from core.turn_traces import trace_writer as tw_mod
        from tests.test_inbound_core_equivalence import (
            FakeDaemon,
            _make_inline_run_in_executor,
        )

        class _Memory:
            def store_telegram(self, content, **kwargs):
                return "intercepted-raw-id"

        with TemporaryDirectory(dir=_PROBE_ROOT) as tmp:
            fake_daemon = FakeDaemon([], pipe=None, memory=_Memory())
            # The promoter IS reachable from the daemon, so a surviving
            # window mutation would be free to fire.
            fake_daemon.m1_promoter = self.promoter
            loop = asyncio.new_event_loop()
            inline_run, _ = _make_inline_run_in_executor(loop)
            env = {
                "MAEZ_PRIVATE_THOUGHTS_PATH": str(Path(tmp) / "pt.db"),
                "MAEZ_DATA": str(Path(tmp) / "data"),
            }
            try:
                with mock.patch.dict(os.environ, env, clear=False):
                    os.environ.pop("MAEZ_LEDGER_WRITES", None)
                    with mock.patch.object(
                        tw_mod, "_default_writer_singleton",
                        tw_mod.TraceWriter(Path(tmp) / "traces"),
                    ), mock.patch.object(
                        loop, "run_in_executor", inline_run
                    ), mock.patch.object(
                        core_mod, "surface_parity_enabled", lambda: False
                    ), mock.patch.object(
                        core_mod, "get_shared_executor", lambda: None
                    ):
                        return loop.run_until_complete(
                            core_mod.run_inbound_turn(
                                daemon=fake_daemon,
                                text=_CLINICAL_TEXT,
                                chat_id="222",
                                resolved_user_id="111",
                                reply_to_message_id=None,
                                context_note=None,
                                photo_analysis=None,
                                is_photo_turn=False,
                                owner_surface_label="telegram_surface",
                                user_id="rohit",
                                channel="telegram_text",
                                owner_auth_factory=lambda: None,
                                observe_turn_label="telegram_turn",
                                chat_history_turns=3,
                                action_engine="actions",
                                get_pipeline=lambda: None,
                                chat_history_provider=lambda limit: [],
                                try_proposal_intent=None,
                                try_search_commitment_intent=None,
                                search_commitment_controller=lambda: None,
                                audit_surface_reply=lambda text, surface: text,
                                clean_exchange=lambda text: text,
                                send_intermediate=lambda text: None,
                                send_progress_receipt=lambda *a, **k: None,
                            )
                        )
            finally:
                loop.close()

    def test_c7_an_intercept_leaves_the_neighbouring_window_untouched(self):
        self.promoter.consider_audited_exchange(
            owner_text="what should I have for dinner tonight?",
            maez_reply="Something with the leftover rice.",
            raw_memory_id="raw-dinner",
            occurred_at="2026-09-02T04:26:28+00:00",
        )
        before = self._window_json()
        self.assertIn("raw-dinner", before)

        reply = self._run_intercepted_turn()
        self.assertTrue(reply, "the boundary reply must still ship")

        self.assertEqual(
            self._window_json(), before,
            "the intercept must not touch life it did not govern",
        )
        window = self.sidecar.load_pending_window()
        self.assertEqual(window.promotion_state, "pending")
        self.assertEqual(window.s4_skip_reasons, [])

    def test_c8_the_intercepted_turn_never_becomes_an_m1_source(self):
        self._run_intercepted_turn()
        window = self.sidecar.load_pending_window()
        self.assertNotIn(
            "intercepted-raw-id", window.source_memory_ids,
            "the clinical event stays unpromotable by never being admitted",
        )
        self.assertEqual(window.source_memory_ids, [])

    def test_c9_no_code_path_can_mark_a_shared_window_s4_ineligible(self):
        """Structural: the writer is gone, the schema and reader remain."""
        promoter_src = Path(
            "core/memory/m1_lived_episode_promotion.py"
        ).read_text(encoding="utf-8")
        tree = ast.parse(promoter_src)
        names = {
            n.name for n in ast.walk(tree)
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
        }
        self.assertNotIn("mark_current_window_s4_policy", names)
        self.assertNotIn("_s4_skip_reason_for_policy", names)
        # The reader and the schema MUST survive: the window marked by the
        # false positive is preserved as the defect witness, not recomputed.
        self.assertIn("_validate_s4_skip_reason", names)
        self.assertIn("_clear_s4_ineligible_window", names)
        self.assertIn("s4_skip_reasons", PendingWindow.__dataclass_fields__)

        daemon_src = Path("daemon/maez_daemon.py").read_text(encoding="utf-8")
        daemon_names = {
            n.name for n in ast.walk(ast.parse(daemon_src))
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
        }
        self.assertNotIn("_mark_m1_s4_policy", daemon_names)

    def test_a_window_marked_before_the_repair_still_reads_and_still_skips(self):
        """The historical mark keeps its effect. No fabricated clean history."""
        self.sidecar.save_pending_window(PendingWindow(
            window_id="m1-window-1",
            source_memory_ids=["b5e066e0", "2622ba72"],
            first_owner_at="2026-09-02T04:26:28+00:00",
            last_owner_at="2026-09-02T04:27:14+00:00",
            pair_count=2,
            explicit_marker_seen=False,
            promotion_state="s4_ineligible",
            eligibility_reasons=[],
            s4_skip_reasons=["s4_clinical_boundary"],
        ))
        loaded = self.sidecar.load_pending_window()
        self.assertEqual(loaded.promotion_state, "s4_ineligible")
        self.assertEqual(loaded.s4_skip_reasons, ["s4_clinical_boundary"])


if __name__ == "__main__":
    unittest.main()
