from __future__ import annotations

import inspect
import unittest


class TelegramDispatcherWebSearchGateTests(unittest.TestCase):
    def test_telegram_defers_search_to_the_action_loop(self):
        from skills.telegram_voice import TelegramVoice

        handler = inspect.getsource(TelegramVoice._handle_message)
        pipeline = inspect.getsource(TelegramVoice._process_message)
        self.assertIn("_process_message(", handler)
        self.assertIn("_run_jarvis", pipeline)
        self.assertNotIn("_try_web_search_intent", handler)
        self.assertNotIn("web_search(", pipeline)
        self.assertNotIn("search_rss(", pipeline)

    def test_telegram_does_not_cache_a_message_or_append_machine_details(self):
        from skills.telegram_voice import TelegramVoice

        src = inspect.getsource(TelegramVoice)
        self.assertNotIn("_last_actionable_user_text", src)
        self.assertNotIn("_derive_search_query", src)
