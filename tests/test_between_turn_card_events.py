# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Card resolutions must reach the cognition turn that follows them.

Card 124 (`1c598df6ca871a3bc3af7bf7`), 2026-08-30:

    14:32:03  run_shell proposed -> Lane 2 card, pending
              (the turn's body packet correctly said: authority pending,
               execution_started no, observation no)
    14:32:1x  owner said "Yes"
    14:32:19  S7 resolved it to BLOCKED — no execution artifact
              execution never started; actions.log never advanced

The originating turn was honest about the moment it was composed. The
ending happened afterwards, and reached no later cognition at all.

Two further facts this suite pins, both found while tracing that card:
`_block_s7_card` sent the owner no notice whatsoever, and BLOCKED had no
branch in `format_resolution_text`, so the best case would have been the
debug string "(status: blocked)".
"""
from __future__ import annotations

import unittest

from core.cognition.between_turn_events import (
    _event_from_record,
    collect_events,
    render_events_block,
)
from skills.approval_card import format_resolution_text

BLOCK_NOTE = "missing S7 execution authorization for guarded card"


class FakeCard:
    def __init__(self, status, **kw):
        self.request_id = kw.get("request_id", "req-1")
        self.status = status
        self.action = kw.get("action", "run_shell")
        self.params = kw.get("params", {"cmd": "systemctl status maez.service"})
        self.resolution_notes = kw.get("resolution_notes", "")
        # Mirrors the real CardRecord: set only when the owner's approval
        # is what brought the card to the S7 gate.
        self.resolved_by_user_id = kw.get("resolved_by_user_id", "")
        self.execution_output = kw.get("execution_output", None)
        self.execution_error = kw.get("execution_error", None)
        self.plain_english = kw.get("plain_english", None)
        self.completed_action_summary = None
        self.remind_at = None
        self.resolved_at = kw.get("resolved_at", 1788118339.5797267)


class FakeStore:
    """Stands in for PendingCardStore's read API."""

    def __init__(self, records):
        self._records = records
        self.calls = []

    def recent_activity_for_chat(self, *, channel, chat_id, since_seconds, limit):
        self.calls.append((channel, chat_id, since_seconds, limit))
        return list(self._records)


def _events(*records):
    return collect_events(
        FakeStore(list(records)), channel="telegram_text",
        chat_id="6727062247", since_seconds=600.0,
    )


class TerminalStateTests(unittest.TestCase):
    def test_pending_card_is_not_a_between_turn_event(self):
        """Still awaiting: the current-turn packet already covers it."""
        self.assertEqual(_events(FakeCard("open")), [])
        self.assertEqual(_events(FakeCard("deferred")), [])

    def test_blocked_by_s7(self):
        """The exact card-124 case."""
        event = _events(FakeCard("blocked", resolution_notes=BLOCK_NOTE))[0]
        self.assertEqual(event.terminal_state, "blocked")
        self.assertEqual(event.authority_permitted, "no")
        self.assertFalse(event.execution_started)
        self.assertFalse(event.execution_completed)
        self.assertEqual(event.observation_returned, "no")
        self.assertEqual(event.authority_reason, BLOCK_NOTE)

        block = render_events_block([event])
        self.assertIn("terminal_state: blocked", block)
        self.assertIn("authority_permitted_execution: no", block)
        self.assertIn("execution_started: no", block)
        self.assertIn(BLOCK_NOTE, block)
        self.assertIn("previous_state: pending", block)
        # Owner consent and execution authority stay distinct.
        self.assertIn("owner agreeing to an action is not the same", block)

    def test_approved_and_executed_carries_evidence(self):
        event = _events(FakeCard("done", execution_output="active (running)"))[0]
        self.assertEqual(event.authority_permitted, "yes")
        self.assertTrue(event.execution_started)
        self.assertTrue(event.execution_completed)
        self.assertEqual(event.observation_returned, "yes")
        block = render_events_block([event])
        self.assertIn("observation: active (running)", block)

    def test_owner_denied(self):
        event = _events(FakeCard("denied", resolution_notes="owner said no"))[0]
        self.assertEqual(event.authority_permitted, "no")
        self.assertFalse(event.execution_started)
        self.assertEqual(event.observation_returned, "no")
        self.assertIn("owner said no", event.authority_reason)

    def test_expired_is_knowable_not_still_pending(self):
        """After a restart sweep, later cognition must not believe the
        card is still waiting."""
        event = _events(FakeCard(
            "expired",
            resolution_notes="stale: cross-session orphan older than 1800s at startup",
        ))[0]
        self.assertEqual(event.terminal_state, "expired")
        self.assertEqual(event.authority_permitted, "not decided")
        self.assertFalse(event.execution_started)
        block = render_events_block([event])
        self.assertIn("terminal_state: expired", block)
        self.assertNotIn("terminal_state: open", block)

    def test_failed_execution_yields_limited_evidence(self):
        event = _events(FakeCard(
            "failed", execution_error="exit=1 stderr: unit not found"
        ))[0]
        self.assertTrue(event.execution_started)
        self.assertFalse(event.execution_completed)
        self.assertEqual(event.observation_returned, "limited")

    def test_no_events_renders_nothing(self):
        self.assertEqual(render_events_block([]), "")


class ReadOnlyTests(unittest.TestCase):
    def test_visibility_cannot_mutate_card_or_authority_state(self):
        """Reading a resolution must not write anything."""
        import ast

        with open("core/cognition/between_turn_events.py") as handle:
            tree = ast.parse(handle.read())
        called = {
            node.func.attr
            for node in ast.walk(tree)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
        }
        for mutator in ("approve", "deny", "block", "expire", "create_card",
                        "_transition", "execute", "commit"):
            self.assertNotIn(mutator, called)
        # The only store method it may call is the read API.
        self.assertIn("recent_activity_for_chat", called)

    def test_store_is_only_read(self):
        store = FakeStore([FakeCard("blocked", resolution_notes=BLOCK_NOTE)])
        collect_events(store, channel="telegram_text", chat_id="c1",
                       since_seconds=600.0)
        self.assertEqual(len(store.calls), 1)
        self.assertFalse(hasattr(store, "_mutated"))

    def test_lookup_failure_is_survivable(self):
        class Broken:
            def recent_activity_for_chat(self, **kw):
                raise RuntimeError("db gone")

        self.assertEqual(
            collect_events(Broken(), channel="c", chat_id="1", since_seconds=1.0),
            [],
        )


class OwnerLegibilityTests(unittest.TestCase):
    def test_s7_block_produces_a_meaningful_owner_status(self):
        text = format_resolution_text(
            FakeCard("blocked", resolution_notes=BLOCK_NOTE,
                     resolved_by_user_id="owner-1")
        )
        self.assertNotEqual(text, "(status: blocked)")
        self.assertGreater(len(text), 60, "still a stub receipt")
        self.assertIn("Not run", text)
        self.assertIn("S7", text)
        self.assertIn(BLOCK_NOTE, text)
        # Substrate status, not Maez refusing.
        self.assertNotIn("I won't", text)
        self.assertNotIn("I refuse", text)
        self.assertIn("execution authority is separate", text)

    def test_block_path_sends_the_notice(self):
        """`_block_s7_card` previously returned silently."""
        import inspect

        from core.decision import decision_pipeline

        source = inspect.getsource(decision_pipeline.DecisionPipeline._block_s7_card)
        self.assertIn("send_resolution", source)
        # And a transport failure must not turn a block into an exception.
        self.assertIn("except Exception", source)

    def test_other_resolution_texts_unchanged(self):
        # run_shell DONE renders "✅ Ran `cmd`" with the output — the
        # existing enriched form, unchanged by this repair.
        done = format_resolution_text(FakeCard("done", execution_output="ok"))
        self.assertIn("✅", done)
        self.assertIn("ok", done)
        self.assertIn("Not running this", format_resolution_text(
            FakeCard("denied")))
        self.assertIn("expired", format_resolution_text(FakeCard("expired")))


class TruthfulReceiptAndIdentityTests(unittest.TestCase):
    """Two narrow truth constraints on this seam."""

    def test_receipt_does_not_claim_durable_recording(self):
        """Pre-birth, `record_approval_decision` returns DORMANT and
        writes nothing (recorder.py: the flag gates BEFORE any residue),
        so the owner must not be told the approval was 'recorded'."""
        text = format_resolution_text(
            FakeCard("blocked", resolution_notes=BLOCK_NOTE,
                     resolved_by_user_id="owner-1")
        )
        self.assertIn("approval was received", text)
        self.assertNotIn("recorded", text)

    def test_event_carries_stable_id_and_authoritative_time(self):
        event = _events(FakeCard(
            "blocked", request_id="1c598df6ca871a3bc3af7bf7",
            resolution_notes=BLOCK_NOTE, resolved_at=1788118339.5797267,
        ))[0]
        self.assertEqual(event.request_id, "1c598df6ca871a3bc3af7bf7")
        self.assertTrue(event.resolved_at.startswith("2026-08-30T"))
        self.assertEqual(event.terminal_state, "blocked")

        block = render_events_block([event])
        self.assertIn("card_id: 1c598df6ca871a3bc3af7bf7", block)
        self.assertIn("resolved_at: 2026-08-30T", block)
        self.assertIn("terminal_state: blocked", block)

    def test_resurfacing_after_restart_is_identical_not_a_second_event(self):
        """The watermark is process-local, so the same card can appear
        again. It must be recognisable as the SAME event."""
        card = FakeCard(
            "blocked", request_id="req-124", resolution_notes=BLOCK_NOTE,
            resolved_at=1788118339.5797267,
        )
        first = _events(card)[0]
        # Simulated restart: fresh collection, same underlying row.
        second = _events(card)[0]
        self.assertEqual(first.request_id, second.request_id)
        self.assertEqual(first.resolved_at, second.resolved_at)
        self.assertEqual(first.terminal_state, second.terminal_state)
        self.assertEqual(first, second)

    def test_framing_does_not_claim_newness_or_since_last_turn(self):
        block = render_events_block(
            [_event_from_record(FakeCard("blocked", resolution_notes=BLOCK_NOTE))]
        )
        # Honest framing about what the window can actually prove.
        self.assertIn("available to this cognition", block)
        self.assertNotIn("since your last", block.lower())
        # And it must warn that a repeat is not a second consequence.
        self.assertIn("NOT a second block, denial or expiry", block)
        self.assertIn("same single event being shown again", block)

    def test_resurfacing_mutates_no_card_or_authority_state(self):
        store = FakeStore([FakeCard("blocked", resolution_notes=BLOCK_NOTE)])
        for _ in range(3):
            collect_events(store, channel="telegram_text", chat_id="c1",
                           since_seconds=600.0)
        # Only reads, three of them; the fake exposes no mutator at all.
        self.assertEqual(len(store.calls), 3)
        self.assertEqual(
            [c[0] for c in store.calls], ["telegram_text"] * 3
        )


class AuthorityUnchangedTests(unittest.TestCase):
    def test_card_124_inputs_still_end_blocked(self):
        """No exemption for read-only intent, no weakening of the chain
        regex: the same command still derives a guarded work class."""
        from core.governance.operator_user_boundary import (
            GUARDED_WORK_CLASSES, derive_work_class,
        )

        cmd = (
            "systemctl status maez.service --no-pager -l 2>&1 | head -60; "
            "echo '---'; systemctl status llama-server --no-pager -l 2>&1 | head -40"
        )
        work_class = derive_work_class(action="run_shell", params={"cmd": cmd})
        self.assertEqual(work_class, "undeterminable_work_class")
        self.assertIn(work_class, GUARDED_WORK_CLASSES)

    def test_event_is_not_maez_speech(self):
        block = render_events_block(
            [_event_from_record(FakeCard("blocked", resolution_notes=BLOCK_NOTE))]
        )
        self.assertIn("not things you", block)
        self.assertIn("substrate record", block.lower())
        # Third person about the body; never a first-person claim.
        self.assertNotIn("I ran", block)
        self.assertNotIn("I checked", block)


if __name__ == "__main__":
    unittest.main()
