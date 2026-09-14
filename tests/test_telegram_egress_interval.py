"""E1 egress interval contract (owner-authorized 2026-09-13, prospective only).

A real external send carries `started_at` (stamped immediately before the
transport dispatch) and `ended_at` (stamped at the terminal transport result).
Refused, blocked and non-dispatching attempts never acquire an interval.
Historical rows are never touched. Nothing model-visible changes.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from core.egress import telegram_egress as te  # noqa: E402


class _Bot:
    def __init__(self, behaviour="ok", delay=0.0):
        self.behaviour, self.delay, self.calls = behaviour, delay, 0

    async def send_message(self, *, chat_id, text):
        self.calls += 1
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.behaviour == "ok":
            return type("Msg", (), {"message_id": 4242})()
        if self.behaviour == "timeout":
            raise asyncio.TimeoutError("simulated transport timeout")
        raise RuntimeError("simulated transport failure")


def _rows(p: Path):
    return [json.loads(l) for l in p.read_text().splitlines() if l.strip()] if p.is_file() else []


class EgressInterval(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="egress-interval-"))
        self.sent = self.tmp / "sent.jsonl"
        self.diag = self.tmp / "diag.jsonl"
        self._env = mock.patch.dict(os.environ, {"MAEZ_TELEGRAM_EGRESS_SENT_LOG": str(self.sent),
                                                 "MAEZ_TELEGRAM_EGRESS_LOG": str(self.diag)})
        self._env.start()

    def tearDown(self):
        self._env.stop()

    def _envelope(self, kind="text"):
        if kind == "text":
            return te.owner_text_envelope(chat_id="123", text="hello", source_ref="test:interval")
        return te.owner_transport_control_envelope(chat_id="123", source_ref="test:interval")

    def test_a_successful_send_carries_a_bounded_interval(self):
        env = self._envelope()
        res = te.send_telegram(envelope=env, bot=_Bot("ok", delay=0.02))
        self.assertTrue(res.sent)
        row = _rows(self.sent)[-1]
        self.assertEqual(row["result_status"], "sent"); self.assertTrue(row["execution_completed"])
        self.assertIsNotNone(row["started_at"]); self.assertIsNotNone(row["ended_at"])
        self.assertLessEqual(row["started_at"], row["ended_at"])
        self.assertGreaterEqual(row["duration_ms"], 20)
        self.assertEqual(row["interval_basis"], "transport_dispatch_to_terminal_result")
        self.assertIn("timestamp", row, "the historical field is preserved")
        self.assertIn("execution_root_id", row)
        self.assertEqual(row["transport_return"], {"message_id": "4242"})

    def test_a_transport_failure_ends_the_interval_at_the_failure(self):
        env = self._envelope()
        with self.assertRaises(RuntimeError):
            te.send_telegram(envelope=env, bot=_Bot("fail"))
        row = _rows(self.sent)[-1]
        self.assertEqual(row["result_status"], "transport_error"); self.assertFalse(row["execution_completed"])
        self.assertLessEqual(row["started_at"], row["ended_at"])
        self.assertNotIn("transport_return", row)

    def test_a_timeout_is_a_terminal_result_with_an_interval(self):
        env = self._envelope()
        with self.assertRaises(asyncio.TimeoutError):
            te.send_telegram(envelope=env, bot=_Bot("timeout", delay=0.01))
        row = _rows(self.sent)[-1]
        self.assertEqual(row["result_status"], "transport_error")
        self.assertIn("TimeoutError", row["failure_reason"])
        self.assertLessEqual(row["started_at"], row["ended_at"])

    def test_a_refused_attempt_never_acquires_an_interval(self):
        env = self._envelope()
        blocked = mock.Mock(decision="block", reason_codes=("test_block",))
        blocked.sanitized_text = lambda: ""
        bot = _Bot("ok")
        with mock.patch.object(te, "_decide_envelope", return_value=blocked), \
                mock.patch.object(te, "_legacy_shadow_allowed", return_value=False), \
                mock.patch.object(te, "_write_diagnostic", new=mock.AsyncMock()):
            res = te.send_telegram(envelope=env, bot=bot)
        self.assertFalse(res.sent)
        self.assertEqual(bot.calls, 0, "a refused attempt never dispatches")
        self.assertEqual(_rows(self.sent), [], "no receipt, no interval, nothing fake to make it E1-eligible")

    def test_a_non_dispatching_kind_writes_no_interval(self):
        env = self._envelope("control")
        bot = _Bot("ok")
        res = te.send_telegram(envelope=env, bot=bot)
        self.assertTrue(res.sent)
        self.assertEqual(bot.calls, 0, "transport control never dispatches send_message")
        self.assertEqual(_rows(self.sent), [], "no sent receipt, hence no fake interval")

    def test_historical_rows_are_never_mutated_or_backfilled(self):
        historical = {"schema_version": "telegram-egress-sent-v1", "timestamp": 1.0, "request_id": "old",
                      "execution_root_id": "9" * 32, "execution_started": True, "execution_completed": True,
                      "result_status": "sent", "message_id": "1", "transport_return": {"message_id": "1"},
                      "provenance_class": "ordinary_life", "message_kind": "text"}
        line = json.dumps(historical, sort_keys=True) + "\n"
        self.sent.write_text(line)
        te.send_telegram(envelope=self._envelope(), bot=_Bot("ok"))
        text = self.sent.read_text()
        self.assertTrue(text.startswith(line), "the historical row is byte-identical")
        self.assertNotIn('"started_at"', line)
        self.assertEqual(len(_rows(self.sent)), 2)

    def test_the_patch_changes_no_model_visible_or_send_behaviour(self):
        src = (REPO / "core" / "egress" / "telegram_egress.py").read_text()
        # the only new calls are two time.time() stamps around the dispatch and the
        # widened receipt writer; the dispatch line itself is unchanged
        self.assertIn("msg = await bot.send_message(chat_id=int(envelope.chat_id), text=text)", src)
        self.assertEqual(src.count("started_at = time.time()"), 1)
        self.assertEqual(src.count("ended_at = time.time()"), 2)
        for banned in ("prompt", "route(", "authority", "dedup"):
            self.assertNotIn(banned, src[src.index("started_at = time.time()"):src.index("message_id = getattr(msg")])


if __name__ == "__main__":
    unittest.main()
