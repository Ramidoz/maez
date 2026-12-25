import os
import inspect
import asyncio
import unittest
from unittest import mock

from core.brain.conversation_controller import ConversationController
from core.search.search_commitment import is_search_offer_worthy
from core.search.searxng_client import FakeSearchBackend
from skills.telegram_voice import TelegramVoice


def _make_controller() -> ConversationController:
    return ConversationController(memory=None, pipeline=None, daemon=None)


class SearchCommitmentWiringTests(unittest.TestCase):
    def setUp(self):
        os.environ.pop("MAEZ_SEARCH_COMMITMENT_ENABLED", None)
        self.addCleanup(lambda: os.environ.pop("MAEZ_SEARCH_COMMITMENT_ENABLED", None))
        self.ctrl = _make_controller()

    def test_default_off_no_offer_no_search(self):
        backend = FakeSearchBackend()

        self.assertFalse(
            self.ctrl.store_search_offer(
                "telegram_text",
                "owner",
                "llama.cpp",
                health="healthy",
            )
        )
        self.assertIsNone(
            self.ctrl.resolve_search_affirmation(
                "telegram_text",
                "owner",
                "yeah sure",
                backend,
                now_ts=1.0,
                turns_since=1,
            )
        )
        self.assertEqual(backend.searched, [])

    def test_offer_then_yes_executes_exact_query(self):
        os.environ["MAEZ_SEARCH_COMMITMENT_ENABLED"] = "1"
        backend = FakeSearchBackend(results=[{"title": "T", "url": "U", "content": "C"}])

        self.assertTrue(
            self.ctrl.store_search_offer(
                "telegram_text",
                "owner",
                "llama.cpp news",
                health="healthy",
                now_ts=1.0,
            )
        )
        out = self.ctrl.resolve_search_affirmation(
            "telegram_text",
            "owner",
            "yeah sure",
            backend,
            now_ts=2.0,
            turns_since=1,
        )

        self.assertEqual(out[0]["title"], "T")
        self.assertEqual(backend.searched, ["llama.cpp news"])
        self.assertIsNone(self.ctrl.get_search_offer("telegram_text", "owner"))

    def test_degraded_creates_no_offer(self):
        os.environ["MAEZ_SEARCH_COMMITMENT_ENABLED"] = "1"

        self.assertFalse(
            self.ctrl.store_search_offer(
                "telegram_text",
                "owner",
                "q",
                health="degraded",
            )
        )
        self.assertIsNone(self.ctrl.get_search_offer("telegram_text", "owner"))

    def test_no_pending_receipt_does_not_health_check_backend(self):
        os.environ["MAEZ_SEARCH_COMMITMENT_ENABLED"] = "1"

        class ExplodingHealthBackend(FakeSearchBackend):
            def health(self):
                raise AssertionError("health should not be checked without a receipt")

        self.assertIsNone(
            self.ctrl.resolve_search_affirmation(
                "telegram_text",
                "owner",
                "yeah sure",
                ExplodingHealthBackend(),
                now_ts=2.0,
                turns_since=1,
            )
        )

    def test_awaiting_card_blocks_resolution(self):
        os.environ["MAEZ_SEARCH_COMMITMENT_ENABLED"] = "1"
        backend = FakeSearchBackend()
        self.ctrl.store_search_offer(
            "telegram_text",
            "owner",
            "q",
            health="healthy",
            now_ts=1.0,
        )

        with mock.patch.object(self.ctrl, "has_awaiting_card", return_value=True):
            out = self.ctrl.resolve_search_affirmation(
                "telegram_text",
                "owner",
                "yeah sure",
                backend,
                now_ts=2.0,
                turns_since=1,
            )

        self.assertIsNone(out)
        self.assertEqual(backend.searched, [])


class SearchCommitmentOfferTriggerTests(unittest.TestCase):
    def test_offer_trigger_ignores_ordinary_conversation_with_today(self):
        self.assertFalse(is_search_offer_worthy("how are you today?"))
        self.assertFalse(is_search_offer_worthy("I feel scattered today."))
        self.assertFalse(is_search_offer_worthy("tell me about yourself"))

    def test_offer_trigger_accepts_explicit_and_live_search_requests(self):
        self.assertTrue(is_search_offer_worthy("search the web for llama.cpp release notes"))
        self.assertTrue(is_search_offer_worthy("look up the current Rust stable version"))
        self.assertTrue(is_search_offer_worthy("what's the latest llama.cpp release?"))
        self.assertTrue(is_search_offer_worthy("weather in Austin today"))


class TelegramSearchCommitmentSeamTests(unittest.TestCase):
    def test_only_typed_commitments_are_consumed(self):
        src = inspect.getsource(TelegramVoice._try_offer_binding_intent)
        self.assertIn("resolve_search_affirmation", src)
        self.assertNotIn("consume_offer_approval", src)

    @mock.patch.dict(os.environ, {"MAEZ_SEARCH_COMMITMENT_ENABLED": "1",
                                  "MAEZ_SEARCH_AS_SENSE_ENABLED": "0"})
    def test_health_loss_after_offer_sends_honest_unavailable(self):
        async def run():
            tv = TelegramVoice.__new__(TelegramVoice)
            tv.authorized_user = 123
            tv._controller = _make_controller()
            tv._controller.store_search_offer(
                "telegram_text",
                "123",
                "llama.cpp news",
                health="healthy",
            )
            tv._search_commitment_backend = lambda: FakeSearchBackend(health="down")

            with mock.patch("skills.telegram_voice._reply_text", new_callable=mock.AsyncMock) as reply:
                handled = await tv._try_offer_binding_intent(object(), "yeah sure")

            self.assertTrue(handled)
            sent_text = reply.await_args.args[1]
            self.assertIn("unavailable", sent_text.lower())

        asyncio.run(run())

    def test_no_offer_from_prose_even_if_the_legacy_slot_is_populated(self):
        tv = TelegramVoice.__new__(TelegramVoice)
        tv.authorized_user = 123
        tv._controller = _make_controller()
        tv._controller.set_offer("telegram_text", "123", {"kind": "web_search", "query": "private text"})
        tv._search_commitment_backend = mock.Mock()
        for flag in ("0", "1"):
            with mock.patch.dict(os.environ, {"MAEZ_SEARCH_COMMITMENT_ENABLED": flag}):
                for text in ("how are you today?", "what's the latest release?", "yes"):
                    self.assertFalse(asyncio.run(tv._try_offer_binding_intent(object(), text)))
                self.assertIsNone(tv._controller.get_search_offer("telegram_text", "123"))
        tv._search_commitment_backend.assert_not_called()


if __name__ == "__main__":
    unittest.main()
