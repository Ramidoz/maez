# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Born-dead approval cards, and receipts that invented consent.

Cards 126, 127 and 128 (2026-08-30) were created, rendered to the owner
with "Want me to go ahead?", and blocked roughly ONE SECOND later. A
guarded S7 envelope requires `derived_aggregation_group`; the group is
derived only from `affected_refs`; and an arbitrary shell command yields
none. The question was dead before it was asked.

S7 is right to refuse a scope it cannot derive — the group drives D23
drift detection and binds WebAuthn grant consumption, so a text parser
must never mint one. The defect is ORDERING.

Two truths failed with it:

  * the card body showed `chat: <the owner's own message>` instead of the
    command, because `reason` won a race against the operation renderer;
  * the block receipt said "Your approval was received" when no approval
    had ever arrived.

INVARIANTS
  Never ask the owner to approve an operation the substrate already
  knows cannot reach execution authorization.
  Consent must bind to a visible operation.
  Receipts must describe the event that actually occurred.
"""
from __future__ import annotations

import unittest
from types import SimpleNamespace

from core.decision.decision_pipeline import DecisionPipeline

PROTECTED = "/home/rohit/maez/core/cognition/some_module.py"


def _pipeline() -> DecisionPipeline:
    return DecisionPipeline.__new__(DecisionPipeline)


class ScopeViabilityTests(unittest.TestCase):
    """The substrate must know, before asking, whether yes could work."""

    def test_guarded_shell_scope_is_not_constructible(self):
        for cmd in (
            f"sed -n '1,200p' {PROTECTED}",
            f"wc -l {PROTECTED} && grep -n 'def ' {PROTECTED}",
            "rm -rf /home/rohit/maez/memory",
        ):
            ok, err = _pipeline()._s7_scope_is_constructible(
                "run_shell", {"cmd": cmd}, state_fields={})
            self.assertFalse(ok, cmd)
            self.assertIn("aggregation_group", err)

    def test_capability_acquire_is_the_non_shell_member(self):
        ok, _ = _pipeline()._s7_scope_is_constructible(
            "capability.acquire", {"name": "somepkg"}, state_fields={})
        self.assertFalse(ok)

    def test_typed_actions_carrying_a_path_stay_offerable(self):
        for action, params in (
            ("write_any_file", {"path": "/home/rohit/maez/core/x.py",
                                "content": "y"}),
            ("edit_soul_section", {"section": "Voice"}),
        ):
            ok, err = _pipeline()._s7_scope_is_constructible(
                action, params, state_fields={})
            self.assertTrue(ok, f"{action} {err}")

    def test_unguarded_work_is_never_gated_here(self):
        ok, _ = _pipeline()._s7_scope_is_constructible(
            "run_shell", {"cmd": "systemctl restart maez.service"},
            state_fields={})
        self.assertTrue(ok)

    def test_scope_probe_never_derives_authority_from_a_parser(self):
        """The repair must not invent refs to make a card viable."""
        from core.governance import operator_user_boundary as s7

        cmd = f"sed -n '1,200p' {PROTECTED}"
        self.assertEqual(
            s7.derive_affected_refs(action="run_shell", params={"cmd": cmd}),
            (),
            "shell strings must not be parsed into authorization scope",
        )

    def test_gate_is_scoped_to_the_escalate_path(self):
        """APPROVE_WITH_CARD cards are decided by a later gate, and
        guarded ones (package installs) have historically executed.
        Widening this check would refuse work that demonstrably
        completes."""
        import inspect

        source = inspect.getsource(DecisionPipeline.handle_action)
        self.assertIn("verdict.decision == Decision.ESCALATE", source)


class CardShowsTheOperationTests(unittest.TestCase):
    """Consent must bind to a visible operation."""

    def _card(self, **over):
        base = dict(
            plain_english=None,
            reason=("chat: Proceed with that safe read-only observation. "
                    "Keep the same distinction between what you see"),
            params={"cmd": f"sed -n '1,200p' {PROTECTED}"},
            action="run_shell",
            audit_decision="ESCALATE",
            audit_concerns=["Access to covenant-protected path"],
        )
        base.update(over)
        return SimpleNamespace(**base)

    def test_the_command_is_shown_not_the_owners_own_message(self):
        from skills.approval_card import format_card_text

        text = format_card_text(self._card())
        self.assertIn("sed -n '1,200p'", text)
        self.assertNotIn("Proceed with that safe read-only observation", text)

    def test_short_conversational_reason_never_replaces_the_operation(self):
        from skills.approval_card import _infer_what

        what = _infer_what(self._card(reason="chat: do it"))
        self.assertIn("sed -n", what)

    def test_package_installs_still_read_plainly_and_show_the_command(self):
        from skills.approval_card import _infer_what

        what = _infer_what(self._card(
            params={"cmd": "flatpak install flathub org.x.App -y"},
            reason="install the app"))
        self.assertIn("Flathub", what)
        self.assertIn("flatpak install", what)

    def test_explicit_plain_english_still_wins(self):
        from skills.approval_card import _infer_what

        self.assertEqual(
            _infer_what(self._card(plain_english="Install OpenRGB")),
            "Install OpenRGB",
        )


class ReceiptTruthTests(unittest.TestCase):
    """A receipt may not invent owner consent."""

    def _blocked(self, resolved_by_user_id):
        from core.decision.pending_cards import CardStatus

        return SimpleNamespace(
            status=CardStatus.BLOCKED.value,
            resolution_notes="self-mod dialog linkage failed for guarded work",
            resolved_by_user_id=resolved_by_user_id,
        )

    def test_no_approval_arrived_so_none_is_claimed(self):
        from skills.approval_card import format_resolution_text

        text = format_resolution_text(self._blocked(""))
        self.assertNotIn("Your approval was received", text)
        self.assertIn("No approval was requested or received", text)
        self.assertIn("nothing ran", text)

    def test_a_real_approval_is_still_acknowledged(self):
        from skills.approval_card import format_resolution_text

        text = format_resolution_text(self._blocked("owner-123"))
        self.assertIn("Your approval was received", text)

    def test_the_store_records_that_an_approval_arrived(self):
        """The S7 check runs before approve(), so the store used to lose
        the approval entirely and both cases rendered identically."""
        import inspect

        from core.decision.pending_cards import PendingCardStore

        self.assertIn("approving_user_id",
                      inspect.signature(PendingCardStore.block).parameters)

    def test_block_defaults_to_claiming_nothing(self):
        import inspect

        from core.decision.pending_cards import PendingCardStore

        self.assertIsNone(
            inspect.signature(PendingCardStore.block)
            .parameters["approving_user_id"].default,
        )


class AuthorityUnchangedTests(unittest.TestCase):
    def test_shell_work_classes_are_untouched(self):
        from core.governance import operator_user_boundary as s7

        self.assertEqual(
            s7.derive_work_class(action="run_shell",
                                 params={"cmd": f"sed -n '1,200p' {PROTECTED}"}),
            "self_modification",
        )
        self.assertNotIn("run_shell", s7._NON_GUARDED_DIRECT_ACTIONS)

    def test_s7_invocation_gate_still_refuses(self):
        from core.actions.action_engine import ActionEngine, ForbiddenActionError

        engine = ActionEngine.__new__(ActionEngine)
        with self.assertRaises(ForbiddenActionError):
            engine._s7_invocation_gate(
                "run_shell", {"cmd": f"sed -n '1,200p' {PROTECTED}"})


if __name__ == "__main__":
    unittest.main()
