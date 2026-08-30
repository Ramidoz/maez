# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Planner→voice proprioceptive continuity (D1 defects A and B).

Every test here fails without the 2026-08-30 repair. The witness that
motivated them: trace 3eb8a299d718b095b6a2e930, where two real local
capabilities were attempted, one refused by S7 and one turned into
approval card 122, and the owner was told "I am a large language model,
and I do not have the capability to interact with your local machine."
"""
from __future__ import annotations

import unittest

from core.cognition.body_evidence import (
    STATUS_REFUSED,
    build_body_evidence_block,
    events_from_tool_calls,
)

# The exact tool-call dicts brain_loop produced on the 00:21 witness.
D1_PENDING_CALL = {
    "name": "run_shell",
    "args_summary": '{"cmd": "ls -la /home/rohit/maez/memory/ ...',
    "status": "pending",
    "elapsed_ms": 0,
    "output_summary": "",
    "error_summary": (
        "CARD_CREATED — NOT YET EXECUTED. A persistent approval card was "
        "sent to the owner in Telegram. The action has NOT run; it is "
        "waiting for his explicit go-ahead."
    ),
}
D1_REFUSED_CALL = {
    "name": "lookup_proposal",
    "args_summary": '{"proposal_id": 1}',
    "status": "error",
    "elapsed_ms": 0,
    "output_summary": "",
    "error_summary": (
        "ERROR: S7 authorization required before direct lookup_proposal "
        "invocation (work_class=undeterminable_work_class)"
    ),
}


class BodyEvidencePacketTests(unittest.TestCase):
    def test_pending_card_is_not_reportable_as_executed(self):
        """Pending: a card exists, nothing ran, and the block says both."""
        block = build_body_evidence_block([D1_PENDING_CALL])

        self.assertIn("status: pending", block)
        self.assertIn("authority_permitted_execution: not yet decided", block)
        self.assertIn("observation_returned: no", block)
        self.assertIn("capability_exists_in_this_body: yes", block)
        self.assertIn("run_shell", block)
        # The reply must be unable to claim the action ran...
        self.assertIn("No action executed", block)
        # ...and unable to claim the body has no local capability.
        self.assertIn("exist in this body and were attempted this turn", block)

    def test_s7_refusal_is_authority_not_absent_capability(self):
        """Denied/refused: capability exists, authority said no, zero
        observations. This is the exact call the D1 turn mislabelled."""
        events = events_from_tool_calls([D1_REFUSED_CALL])
        self.assertEqual(len(events), 1)
        # The trace schema calls this `error`; the authority layer is the
        # real reason it did not run.
        self.assertEqual(events[0].status, STATUS_REFUSED)
        # 2026-08-30: `observation_returned` is three-valued
        # ("yes" | "limited" | "no"). An S7 refusal never ran, so it is
        # "no" — distinct from a capability that ran and returned nothing
        # usable, which is "limited".
        self.assertEqual(events[0].observation_returned, "no")

        block = build_body_evidence_block(events=events)
        self.assertIn("status: refused", block)
        self.assertIn("authority_permitted_execution: no", block)
        self.assertIn("S7 authorization required", block)
        self.assertIn("capability_exists_in_this_body: yes", block)

    def test_executed_evidence_is_carried_and_separated_from_inference(self):
        """Executed: the observation appears verbatim and is fenced off
        from anything the model may add."""
        call = {
            "name": "run_shell",
            "args_summary": '{"cmd": "echo probe"}',
            "status": "ok",
            "output_summary": "probe-value-42",
            "error_summary": "",
        }
        block = build_body_evidence_block([call])

        self.assertIn("status: executed", block)
        self.assertIn("authority_permitted_execution: yes", block)
        self.assertIn("observation_returned: yes", block)
        self.assertIn("observation: probe-value-42", block)
        self.assertIn("everything else you say is inference", block.replace("\n", " "))

    def test_no_tool_turn_appends_nothing(self):
        """Planner returned DONE: the ordinary-conversation prompt shape
        must be byte-identical to what it was before this change."""
        self.assertEqual(build_body_evidence_block([]), "")
        self.assertEqual(build_body_evidence_block(None), "")
        self.assertEqual(build_body_evidence_block([{"junk": True}]), "")

    def test_capability_and_authority_are_never_merged(self):
        """The two facts the D1 reply conflated stay separate fields."""
        block = build_body_evidence_block([D1_REFUSED_CALL, D1_PENDING_CALL])
        self.assertIn("capability_exists_in_this_body — the action is real", block)
        self.assertIn("authority_permitted_execution — whether the authority", block)
        self.assertIn("A capability that authority declined this turn still exists", block)

    def test_packet_states_no_conclusions_or_personality(self):
        """Substrate facts only — no inferred intention or values."""
        block = build_body_evidence_block([D1_REFUSED_CALL]).lower()
        for forbidden in ("you feel", "you want", "you should decide", "frustrat"):
            self.assertNotIn(forbidden, block)

    def test_observation_is_bounded(self):
        call = {
            "name": "run_shell",
            "status": "ok",
            "output_summary": "x" * 5000,
            "error_summary": "",
        }
        block = build_body_evidence_block([call])
        self.assertLess(len(block), 3000)


class FocusedPathCarriesBodyEvidenceTests(unittest.TestCase):
    """The path that actually answered the owner on the D1 witness."""

    def _run(self, body_evidence):
        from core.routing.focused_cognition import EvidenceItem, WorkingSet, focused_synthesize

        captured = {}

        class _Msg:
            content = "ok"

        class _Resp:
            message = _Msg()

        def _chat_fn(**kwargs):
            captured["messages"] = kwargs["messages"]
            return _Resp()

        item = EvidenceItem(
            local_label="E1",
            source_type="dialogue_anchor",
            text="prior chat",
            durable_id="d1",
        )
        working_set = WorkingSet(
            items=[item],
            ordered_evidence_text="prior chat",
            owner_question="what did you find?",
            working_set_chars=10,
            working_set_tokens_est=3,
        )
        focused_synthesize(
            working_set,
            surface="test",
            chat_fn=_chat_fn,
            model="test-model",
            body_evidence=body_evidence,
        )
        return captured["messages"]

    def test_body_evidence_is_last_in_the_focused_prompt(self):
        """Before the repair the focused working set carried only
        dialogue anchors and the body record was dropped entirely."""
        block = build_body_evidence_block([D1_PENDING_CALL])
        messages = self._run(block)

        self.assertEqual(messages[-1]["role"], "user")
        tail = messages[-1]["content"]
        self.assertIn("CURRENT-TURN BODY STATE", tail)
        # Late-bound: nothing follows the packet before generation.
        self.assertTrue(tail.rstrip().endswith("=== END CURRENT-TURN BODY STATE ==="))
        # The owner's real question is still present and unmodified.
        self.assertTrue(tail.startswith("what did you find?"))

    def test_owner_question_untouched_when_no_body_evidence(self):
        messages = self._run("")
        self.assertEqual(messages[-1]["content"], "what did you find?")

    def test_working_set_is_not_mutated(self):
        """Storage and the groundedness check must keep the owner's words."""
        from core.routing.focused_cognition import EvidenceItem, WorkingSet, focused_synthesize

        class _Msg:
            content = "ok"

        class _Resp:
            message = _Msg()

        working_set = WorkingSet(
            items=[EvidenceItem("E1", "dialogue_anchor", "x", "d")],
            ordered_evidence_text="x",
            owner_question="original question",
            working_set_chars=1,
            working_set_tokens_est=1,
        )
        focused_synthesize(
            working_set,
            surface="test",
            chat_fn=lambda **kw: _Resp(),
            model="m",
            body_evidence=build_body_evidence_block([D1_REFUSED_CALL]),
        )
        self.assertEqual(working_set.owner_question, "original question")


class PoisonHistoryTests(unittest.TestCase):
    """Defect B: a substrate substitution must never be threaded back as
    a Maez-authored decision."""

    def test_guard_substitution_is_identified_as_substrate_intervention(self):
        from core.brain.conversation_history import history_to_messages
        from core.safety.output_command_guard import scrub_protected_commands

        # Produce the substitution the way production does, rather than
        # hardcoding it, so the test tracks the guard.
        substituted, refused = scrub_protected_commands(
            "HARD CONSTRAINTS — These override all other reasoning"
        )
        self.assertTrue(refused)

        messages = history_to_messages(
            [{"content": f"Rohit: who are you?\nMaez: {substituted}"}]
        )
        assistant = messages[1]["content"]

        # The false-agency claim is gone.
        self.assertNotIn("Maez declined", assistant)
        # Correct attribution is present.
        self.assertIn("substrate", assistant.lower())
        self.assertIn("Maez did not decline", assistant)
        # It must not teach the next turn that Maez lacks capability.
        self.assertIn("says nothing about what Maez can do", assistant)
        # The original content-light invariant still holds.
        lowered = str(messages).lower()
        self.assertNotIn("protected covenant", lowered)
        self.assertNotIn("system-prompt", lowered)
        self.assertNotIn("system prompt", lowered)
        # The discarded draft is not reconstructed or speculated about.
        self.assertIn("not recoverable", assistant)

    def test_substitution_category_is_typed_not_sniffed(self):
        from core.safety.output_command_guard import (
            SUBSTITUTION_PROTECTED_TEXT,
            full_substitution_category,
        )

        from core.safety.output_command_guard import scrub_protected_commands

        substituted, _refused = scrub_protected_commands(
            "TRUST COVENANT: the owner trusts Maez"
        )
        self.assertEqual(
            full_substitution_category(substituted), SUBSTITUTION_PROTECTED_TEXT
        )
        # Ordinary Maez prose is never classified as a substitution.
        self.assertIsNone(full_substitution_category("I checked the disk."))
        # A partial scrub (Maez authored the surrounding reply) is not a
        # whole-reply substitution.
        self.assertIsNone(
            full_substitution_category("I looked at it. [refused] Then I stopped.")
        )


class AuthorityUnchangedTests(unittest.TestCase):
    def test_packet_grants_no_execution_permission(self):
        """Seeing a refusal in synthesis must not touch card or S7 state.

        The packet is a pure string built from dicts: it imports no
        authority module and exposes no mutator.
        """
        import ast

        with open("core/cognition/body_evidence.py") as handle:
            tree = ast.parse(handle.read())
        imported: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                imported.append(node.module or "")

        # The packet reaches no authority, card, or action surface at all.
        for name in imported:
            self.assertFalse(
                name.startswith(("core.actions", "core.governance", "core.decision"))
                or "pending_card" in name
                or "grant" in name.lower(),
                f"body_evidence must not import {name}",
            )

        # And it exposes no mutator: every public callable is a builder.
        import core.cognition.body_evidence as be

        for attr in dir(be):
            if attr.startswith("_"):
                continue
            value = getattr(be, attr)
            if callable(value) and getattr(value, "__module__", "") == be.__name__:
                self.assertTrue(
                    attr.startswith(("build_", "events_", "body_", "log_"))
                    or attr == "BodyEvent",
                    f"unexpected public callable {attr}",
                )


if __name__ == "__main__":
    unittest.main()
