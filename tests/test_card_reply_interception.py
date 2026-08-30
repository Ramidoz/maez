# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Unrelated owner speech is not a card decision.

Card 125, 2026-08-30 16:11. An open Lane-3 card was waiting when the
owner asked:

    "What are you thinking about right now?"

`classify_reply` scores that `ReplyIntent.UNRELATED`. But `handle_reply`
routed to the Lane-3 dialog machinery BEFORE classifying, that path found
no linked dialog, and it terminally blocked the card:

    status       open -> blocked
    resolved_via s7
    notes        "self-mod dialog linkage missing for guarded work"

`handle_reply` then returned a result, so `run_inbound_turn` returned
early at `if result is not None: ... return None`. Ordinary cognition
never ran — no brain loop, no reply, no trace row. One ordinary question
destroyed a card AND lost its own answer.

The invariant: before any card mutation or Lane-3 dialog handling,
classify whether the message belongs to the open card. If UNRELATED,
leave the card completely unchanged and report not-handled.
"""
from __future__ import annotations

import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from core.decision.decision_pipeline import DecisionPipeline
from core.audit_log import AuditLog
from core.decision.pending_cards import CardStatus, PendingCardStore
from skills.card_reply_classifier import ReplyIntent, classify_reply

UNRELATED = "What are you thinking about right now?"


class _Renderer:
    def __init__(self):
        self.sent = []

    def send_resolution(self, card):
        self.sent.append((card.request_id, card.status))

    def send_card(self, *a, **k):
        return None


class _Engine:
    def __init__(self):
        self.calls = []

    def _execute_action(self, action, params, reasoning, tier, **kw):
        self.calls.append((action, params))
        raise AssertionError("no action may execute in these tests")


class InterceptionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="cardintercept-")
        self.store = PendingCardStore(Path(self.tmp) / "cards.db")
        self.renderer = _Renderer()
        self.pipe = DecisionPipeline(
            action_engine=_Engine(),
            card_store=self.store,
            audit_log=AuditLog(Path(self.tmp) / "audit.db"),
            renderer=self.renderer,
        )
        self.pipe.get_cards_for = lambda user_id, chat_id: [
            c for c in self._all_cards()
            if c.status in {CardStatus.OPEN.value, CardStatus.DEFERRED.value}
        ]

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _all_cards(self):
        conn = sqlite3.connect(self.store.db_path)
        conn.row_factory = sqlite3.Row
        ids = [r["request_id"] for r in conn.execute(
            "select request_id from pending_cards")]
        conn.close()
        return [self.store.get(i) for i in ids]

    def _make_card(self, *, lane, request_id=None):
        """`create_card` assigns the request_id itself; return the real
        record so tests key off the authoritative id."""
        card = self.store.create_card(
            action="run_shell",
            params={"cmd": "cat /proc/self/cmdline"},
            reason="probe",
            classification={"lane": lane},
            channel="telegram_text",
            chat_id="6727062247",
            user_id="rohit",
        )
        return card

    def _snapshot(self, request_id):
        conn = sqlite3.connect(f"file:{self.store.db_path}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        row = dict(conn.execute(
            "select * from pending_cards where request_id = ?",
            (request_id,)).fetchone())
        conn.close()
        return row

    # ---------------------------------------------------------------- #

    def test_lane3_card_plus_unrelated_question_is_not_handled(self):
        """The exact card-125 case."""
        card = self._make_card(lane=3)
        before = self._snapshot(card.request_id)

        result = self.pipe.handle_reply(
            text=UNRELATED, user_id="rohit", chat_id="6727062247",
        )

        # Not handled -> inbound continues into ordinary cognition.
        self.assertIsNone(result, "unrelated speech was treated as a card decision")
        # Card untouched, byte for byte.
        self.assertEqual(self._snapshot(card.request_id), before)
        self.assertEqual(before["status"], CardStatus.OPEN.value)
        # And nothing was announced to the owner about the card.
        self.assertEqual(self.renderer.sent, [])

    def test_lane2_card_plus_unrelated_question_is_not_handled(self):
        card = self._make_card(lane=2)
        before = self._snapshot(card.request_id)
        result = self.pipe.handle_reply(
            text=UNRELATED, user_id="rohit", chat_id="6727062247",
        )
        self.assertIsNone(result)
        self.assertEqual(self._snapshot(card.request_id), before)

    def test_no_open_card_is_unchanged(self):
        self.assertIsNone(
            self.pipe.handle_reply(
                text=UNRELATED, user_id="rohit", chat_id="6727062247",
            )
        )

    def test_yes_still_reaches_the_approval_path(self):
        """Approval semantics must be untouched: 'yes' must NOT return
        None, and must resolve through the S7/approval machinery."""
        card = self._make_card(lane=2)
        result = self.pipe.handle_reply(
            text="yes", user_id="rohit", chat_id="6727062247",
        )
        self.assertIsNotNone(result, "'yes' no longer reaches approval")
        after = self._snapshot(card.request_id)
        self.assertNotEqual(after["status"], CardStatus.OPEN.value)
        # Nothing executed — S7 still fails closed for guarded work.
        self.assertIsNone(after["executed_at"])

    def test_no_still_reaches_the_denial_path(self):
        card = self._make_card(lane=2)
        result = self.pipe.handle_reply(
            text="no", user_id="rohit", chat_id="6727062247",
        )
        self.assertIsNotNone(result, "'no' no longer reaches denial")
        self.assertEqual(
            self._snapshot(card.request_id)["status"], CardStatus.DENIED.value
        )

    def test_lane3_dialog_continuation_still_routes_to_the_dialog(self):
        """A genuine dialog turn must still reach the Lane-3 machinery,
        including its fail-closed behaviour on missing linkage."""
        card = self._make_card(lane=3)
        seen = {}

        def _spy(card, text, user_id, s7_execution_authorization=None):
            seen["card"] = card.request_id
            seen["text"] = text
            return None            # 'unrelated' -> fall through, as before

        self.pipe._handle_pending_dialog_input = _spy
        self.pipe._is_pending_dialog_card = lambda c: True

        self.pipe.handle_reply(
            text="yes", user_id="rohit", chat_id="6727062247",
        )
        self.assertEqual(seen.get("card"), card.request_id,
                         "genuine dialog input no longer reaches the dialog")

    def test_unrelated_text_never_reaches_the_dialog_machinery(self):
        self._make_card(lane=3)
        reached = []
        self.pipe._handle_pending_dialog_input = (
            lambda **kw: reached.append(kw) or None
        )
        self.pipe._is_pending_dialog_card = lambda c: True

        self.pipe.handle_reply(
            text=UNRELATED, user_id="rohit", chat_id="6727062247",
        )
        self.assertEqual(reached, [], "unrelated text entered Lane-3 dialog")

    def test_classification_of_the_live_sentence(self):
        card = self._make_card(lane=3)
        self.assertEqual(
            classify_reply(text=UNRELATED, open_cards=[card],
                           use_llm_fallback=False).intent,
            ReplyIntent.UNRELATED,
        )
        for affirmative in ("yes", "Yes"):
            self.assertEqual(
                classify_reply(text=affirmative, open_cards=[card],
                               use_llm_fallback=False).intent,
                ReplyIntent.APPROVE,
            )
        self.assertEqual(
            classify_reply(text="no", open_cards=[card],
                           use_llm_fallback=False).intent,
            ReplyIntent.DENY,
        )


class InboundContinuationTests(unittest.TestCase):
    """`handle_reply` returning None is what lets inbound continue."""

    def test_none_result_does_not_trigger_the_early_return(self):
        import inspect

        from daemon import inbound_core

        source = inspect.getsource(inbound_core.run_inbound_turn)
        # The early return is guarded on a non-None result; None falls
        # through to ordinary cognition.
        self.assertIn("if result is not None:", source)
        head = source.index("if result is not None:")
        tail = source.index("proposal_reply = await try_proposal_intent")
        self.assertLess(head, tail, "ordinary cognition no longer follows")

    def test_classification_precedes_dialog_routing(self):
        """Structural: classify_reply must be called before the implicit
        Lane-3 branch, so the ordering cannot silently regress."""
        import inspect

        from core.decision import decision_pipeline

        source = inspect.getsource(decision_pipeline.DecisionPipeline.handle_reply)
        classify_at = source.index("classification = classify_reply(")
        dialog_at = source.index("if self._is_pending_dialog_card(newest):")
        self.assertLess(
            classify_at, dialog_at,
            "dialog routing runs before classification again",
        )
        self.assertIn("classification.intent != ReplyIntent.UNRELATED", source)


if __name__ == "__main__":
    unittest.main()
