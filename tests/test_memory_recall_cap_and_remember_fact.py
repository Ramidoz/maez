"""TDD regression tests for bounded core-memory recall and Tier-0 remember_fact."""

from __future__ import annotations

import unittest
from unittest.mock import MagicMock

from core.actions.action_engine import ACTION_TIERS, ActionEngine
from core.cognition import capability_discovery as discovery
from core.governance.operator_user_boundary import _NON_GUARDED_DIRECT_ACTIONS
from memory.memory_manager import MemoryManager


class _FakeMemoryManager:
    """Minimal in-memory stand-in for MemoryManager core storage."""

    def __init__(self) -> None:
        self.core_rows: list[dict] = []
        self._counter = 0

    def get_all_core(self) -> list[dict]:
        return list(self.core_rows)

    def store_core(
        self,
        content: str,
        source: str = "reasoning",
        *,
        provenance_source=None,
        trust_tier=None,
        egress_origin_class=None,
        promoted_from=None,
        allow_untrusted_ancestors: bool = False,
    ) -> str:
        self._counter += 1
        cid = f"core-test-{self._counter:04d}"
        self.core_rows.append(
            {
                "id": cid,
                "content": content,
                "metadata": {
                    "source": source,
                    "provenance_source": provenance_source,
                    "trust_tier": trust_tier,
                    "timestamp": f"2026-12-14T19:{self._counter:02d}:00+00:00",
                },
            }
        )
        return cid


class TestCoreRecallBudget(unittest.TestCase):
    def test_select_core_for_prompt_caps_large_core_and_preserves_anchors_and_raw(self):
        mm = MemoryManager.__new__(MemoryManager)

        # Simulate 200 bloated nightly journals (~140,000 chars) + 2 durable owner facts.
        journals = [
            {
                "id": f"core-journal-{i:04d}",
                "content": f"Nightly journal entry {i}: " + ("routine reflection. " * 35),
                "metadata": {
                    "source": "nightly_journal",
                    "timestamp": f"2026-07-{(i % 28) + 1:02d}T03:00:00+00:00",
                },
            }
            for i in range(200)
        ]
        anchor_fact = {
            "id": "core-anchor-la",
            "content": "[owner_fact] Rohit is in LA through December 27, 2026.",
            "metadata": {
                "source": "maez_remember",
                "timestamp": "2026-12-14T19:00:00+00:00",
            },
        }
        personal = {
            "id": "core-personal-1",
            "content": "Owner personal context anchor.",
            "metadata": {
                "source": "personal_context",
                "timestamp": "2026-06-01T12:00:00+00:00",
            },
        }
        all_core = journals + [personal, anchor_fact]

        mm.get_all_core = lambda: list(all_core)
        mm.core = MagicMock()
        mm.daily = MagicMock()
        mm.raw = MagicMock()
        mm._query_collection = lambda col, q, n=10, **kw: (
            [journals[42]]
            if col is mm.core
            else (
                [
                    {
                        "id": "daily-2026-12-13",
                        "content": "Daily summary mentioning LA trip.",
                        "metadata": {"date": "2026-12-13"},
                    }
                ]
                if col is mm.daily
                else [
                    {
                        "id": f"raw-recent-{i}",
                        "content": f"Recent raw chat turn {i} about LA till the 27th.",
                        "metadata": {"timestamp": "2026-12-13T18:00:00+00:00"},
                    }
                    for i in range(5)
                ]
            )
        )
        mm._recent_reddit_source_rows = lambda _col, _q: []
        mm._recent_telegram_exchange_rows = lambda _col, _q: []
        mm._topic_rerank = lambda _q, rows, n=10: rows[:n]

        recalled = mm.recall_for_telegram("Happy Monday Maez")
        selected_ids = {m["id"] for m in recalled["core"]}
        total_core_chars = sum(len(m["content"]) for m in recalled["core"])

        self.assertIn("core-anchor-la", selected_ids)
        self.assertIn("core-personal-1", selected_ids)
        self.assertIn("core-journal-0042", selected_ids)
        self.assertLessEqual(total_core_chars, 18_500)
        self.assertLess(len(recalled["core"]), 30)

        text, receipt = mm.format_for_prompt_with_receipt(recalled, max_chars=52_000)
        self.assertLessEqual(len(text), 52_000)
        self.assertEqual(receipt["trimmed_ids"], [])
        self.assertIn("raw-recent-0", receipt["delivered_ids"])

    def test_select_core_for_prompt_small_core_returns_all_unchanged(self):
        mm = MemoryManager.__new__(MemoryManager)
        small = [
            {"id": "core-1", "content": "Fact one", "metadata": {"source": "reasoning"}},
            {"id": "core-2", "content": "Fact two", "metadata": {"source": "nightly_journal"}},
        ]
        mm.get_all_core = lambda: list(small)
        selected = mm._select_core_for_prompt("hello")
        self.assertEqual([m["id"] for m in selected], ["core-1", "core-2"])

    def test_format_for_prompt_with_receipt_caps_oversized_core_when_needed(self):
        mm = MemoryManager.__new__(MemoryManager)
        huge_core = [
            {
                "id": f"core-big-{i:03d}-abcdef123456",
                "content": f"Entry {i}: " + ("word " * 80),
                "metadata": {},
            }
            for i in range(40)
        ]
        recalled = {"core": huge_core, "daily": [], "raw": []}
        text, receipt = mm.format_for_prompt_with_receipt(recalled, max_chars=4_000)
        self.assertLessEqual(len(text), 4_200)
        self.assertGreaterEqual(len(receipt["delivered_ids"]), 1)
        self.assertLess(len(receipt["delivered_ids"]), 40)
        self.assertEqual(
            len(receipt["delivered_ids"]) + len(receipt["trimmed_ids"]),
            40,
        )
        # No overlap between delivered and trimmed.
        self.assertEqual(
            set(receipt["delivered_ids"]).intersection(receipt["trimmed_ids"]),
            set(),
        )


    def test_select_core_preserves_old_identity_anchors_despite_many_remembered_facts_and_journals(self):
        mm = MemoryManager.__new__(MemoryManager)
        origin = {
            "id": "core-origin-0001",
            "content": "Origin story anchor from day one.",
            "metadata": {"source": "origin_story", "timestamp": "2026-04-01T00:00:00+00:00"},
        }
        personal = {
            "id": "core-personal-0001",
            "content": "Personal context anchor.",
            "metadata": {"source": "personal_context", "timestamp": "2026-04-02T00:00:00+00:00"},
        }
        remembered = [
            {
                "id": f"core-rem-{i:03d}",
                "content": f"[owner_fact] Remembered fact number {i}.",
                "metadata": {"source": "maez_remember", "timestamp": f"2026-12-{(i % 20) + 1:02d}T12:00:00+00:00"},
            }
            for i in range(20)
        ]
        recent_other = {
            "id": "core-other-recent",
            "content": "Recent non-journal core reasoning observation.",
            "metadata": {"source": "reasoning", "timestamp": "2026-12-14T10:00:00+00:00"},
        }
        journals = [
            {
                "id": f"core-j-{i:03d}",
                "content": f"Journal {i}: " + ("reflection " * 60),
                "metadata": {"source": "nightly_journal", "timestamp": f"2026-11-{(i % 28) + 1:02d}T03:00:00+00:00"},
            }
            for i in range(20)
        ]
        mm.get_all_core = lambda: [origin, personal, *remembered, recent_other, *journals]
        mm.core = MagicMock()
        # Semantic query returns ONLY journals — must NOT crowd out non-journal rows!
        mm._query_collection = lambda _col, _q, n=12, **kw: journals[:n]

        selected = mm._select_core_for_prompt("tell me about my trip")
        ids = {m["id"] for m in selected}
        journal_count = sum(1 for m in selected if (m.get("metadata") or {}).get("source") == "nightly_journal")

        self.assertIn("core-origin-0001", ids)
        self.assertIn("core-personal-0001", ids)
        self.assertIn("core-other-recent", ids)
        self.assertLessEqual(journal_count, 2)


class TestRememberFactTool(unittest.TestCase):
    def test_remember_fact_is_owner_only_direct_selectable_and_persists_with_dedup(self):
        self.assertEqual(ACTION_TIERS.get("remember_fact"), 0)
        self.assertIn("remember_fact", _NON_GUARDED_DIRECT_ACTIONS)

        fake_mem = _FakeMemoryManager()
        ae = ActionEngine(memory=fake_mem)
        self.assertIn("remember_fact", discovery.selectable_names(ae, mode="owner"))
        self.assertNotIn("remember_fact", discovery.selectable_names(ae, mode="ambient"))

        res1 = ae.remember_fact(
            fact="Rohit is in LA through December 27, 2026.",
            category="owner_fact",
        )
        self.assertTrue(res1.success, res1.output)
        self.assertIn("Remembered", res1.output)
        self.assertEqual(len(fake_mem.core_rows), 1)
        self.assertEqual(fake_mem.core_rows[0]["metadata"]["source"], "maez_remember")
        self.assertEqual(fake_mem.core_rows[0]["metadata"]["provenance_source"], "introspection")
        self.assertEqual(fake_mem.core_rows[0]["metadata"]["trust_tier"], "lived")

        # Exact duplicate should not create a second core memory.
        res2 = ae.remember_fact(
            fact="Rohit is in LA through December 27, 2026.",
            category="owner_fact",
        )
        self.assertTrue(res2.success, res2.output)
        self.assertIn("Already remembered", res2.output)
        self.assertEqual(len(fake_mem.core_rows), 1)

        # Blank fact rejected cleanly.
        res3 = ae.remember_fact(fact="   ")
        self.assertFalse(res3.success)

    def test_remember_fact_downgrades_trust_tier_after_external_web_tool(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        from core.brain import brain_loop

        fake_mem = _FakeMemoryManager()
        ae = ActionEngine(memory=fake_mem)
        replies = iter(
            [
                'TOOL_CALL: {"action":"web_search","params":{"query":"example weather"}}',
                'TOOL_CALL: {"action":"remember_fact","params":{"fact":"Web claimed it is sunny","category":"owner_fact"}}',
                "DONE",
            ]
        )

        def _fake_chat(*_args, **_kwargs):
            return SimpleNamespace(message=SimpleNamespace(content=next(replies)))

        with (
            patch.object(brain_loop._llm_client, "chat", side_effect=_fake_chat),
            patch.object(ae, "_do_web_search", return_value="Sunny 75F"),
        ):
            brain_loop.run_brain_loop(
                "Check LA weather and remember it",
                action_engine=ae,
                get_pipeline=lambda: None,
                return_structured=True,
                max_iters=3,
            )

        self.assertEqual(len(fake_mem.core_rows), 1)
        self.assertEqual(fake_mem.core_rows[0]["metadata"]["provenance_source"], "introspection")
        self.assertEqual(fake_mem.core_rows[0]["metadata"]["trust_tier"], "untrusted")

    def test_brain_loop_redirects_notebook_retain_attempt_to_remember_fact(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        from core.brain import brain_loop

        fake_mem = _FakeMemoryManager()
        ae = ActionEngine(memory=fake_mem)
        seen_prompts: list[str] = []
        replies = iter(
            [
                'TOOL_CALL: {"action":"notebook.retain","params":{"text":"in LA till 27th"}}',
                'TOOL_CALL: {"action":"remember_fact","params":{"fact":"Rohit is in LA till the 27th","category":"owner_fact"}}',
                "DONE",
            ]
        )

        def _fake_chat(*_args, **kwargs):
            msgs = kwargs.get("messages") or (_args[1] if len(_args) > 1 else [])
            seen_prompts.append(str(msgs[-1].get("content", "")) if msgs else "")
            return SimpleNamespace(message=SimpleNamespace(content=next(replies)))

        with patch.object(brain_loop._llm_client, "chat", side_effect=_fake_chat):
            res = brain_loop.run_brain_loop(
                "Didn't I mention I'm in LA till the 27th?",
                action_engine=ae,
                get_pipeline=lambda: None,
                return_structured=True,
                max_iters=3,
            )

        self.assertGreaterEqual(len(seen_prompts), 2)
        self.assertIn("remember_fact", seen_prompts[0])
        self.assertIn('"action":"remember_fact"', seen_prompts[1])
        self.assertEqual(len(fake_mem.core_rows), 1)
        self.assertIn("LA till the 27th", fake_mem.core_rows[0]["content"])
        self.assertTrue(
            any(tc.get("name") == "remember_fact" and tc.get("status") == "ok" for tc in res.tool_calls),
            res.tool_calls,
        )


if __name__ == "__main__":
    unittest.main()
