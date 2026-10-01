# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""R5b: an approved wondering card reaches run_shell, under its lineage root.

Defects (found during R5):
  * The card's params are {"cmd": ..., "wondering_id": ...}. `wondering_id` is the card's
    link to its wondering (read back by the probe write-back) and part of what S7 binds, but
    it reached `ActionEngine._do_run_shell(**params)`, which rejected it: every approved
    wondering card failed with TypeError before any command ran.
  * That binding error was recorded with execution_started=True, as if the command had run.
  * A rootless wondering card would get a root minted at approval.

After R5b: wondering_id is removed only from the primitive's argument set (the S7 parameters
and the card keep it); an argument set that does not bind to the primitive is a DISPATCH
failure (execution_started=False, no exit code, explicit reason); a process that started
keeps execution_started=True and its real channel (R2/R2b); a wondering card with no
lineage root is refused rather than given a new one.

Same isolated harness as R5 (every store redirected; live stores witnessed unchanged).
"""

from __future__ import annotations

import unittest
from unittest import mock

from core.actions import action_engine as _ae
from tests.test_r5_wondering_card_root import CMD, _Harness


class ApprovedWonderingCardRuns(_Harness):
    def test_an_approved_card_runs_its_command_under_the_probe_root(self):
        self.advance()
        root = self.the_probe()["execution_root_id"]
        self.approve(self.the_card())
        self.assertEqual(self.subprocess_calls, [CMD], "the approved probe command must actually run, once")
        (rec,) = self.receipts_rows()
        self.assertEqual(rec["execution_root_id"], root)
        self.assertEqual((rec["execution_started"], rec["result_status"], rec["returncode"]), (True, "success", 0))
        probe = self.the_probe()
        self.assertEqual((probe["execution_root_id"], probe["deferred"], probe["returncode"]), (root, 0, 0))
        self.assertIn("done", probe["stdout"])

    def test_a_dispatch_mismatch_is_not_an_execution(self):
        """Arguments that do not bind to the primitive: nothing started, no code, explicit reason."""
        r = self.engine._execute_action("run_shell", {"cmd": "true", "not_a_parameter": 1}, "r5b", tier=0)
        self.assertEqual(self.subprocess_calls, [])
        self.assertIs(r.success, False)
        self.assertIs(r.execution_started, False)
        self.assertIsNone(r.returncode)
        (rec,) = self.receipts_rows()
        self.assertIs(rec["execution_started"], False, "a binding error must not claim the command started")
        self.assertIsNone(rec["returncode"])
        self.assertEqual(rec["failure_phase"], "dispatch")
        self.assertTrue(rec["failure_reason"].startswith("dispatch:"), rec["failure_reason"])

    def test_a_started_process_keeps_its_channel_when_later_processing_fails(self):
        """Consistent with R2b: the process ran and returned 0, then the detector raised."""
        from core.actions import shell_failure_detector as sfd
        with mock.patch.object(sfd, "detect_failures_in_output", side_effect=RuntimeError("detector broke")):
            r = self.engine._execute_action("run_shell", {"cmd": "fine"}, "r5b", tier=0)
        (rec,) = self.receipts_rows()
        self.assertEqual((r.execution_started, r.returncode), (True, 0))
        self.assertEqual((rec["execution_started"], rec["returncode"]), (True, 0))
        self.assertEqual(rec["failure_phase"], "runtime")

    def test_a_failure_inside_the_primitive_is_a_started_execution(self):
        """Bind succeeds, the primitive runs and its subprocess layer raises: started, no OS code."""
        with mock.patch.object(_ae.subprocess, "run", side_effect=OSError("bash missing")):
            r = self.engine._execute_action("run_shell", {"cmd": "fine"}, "r5b", tier=0)
        (rec,) = self.receipts_rows()
        self.assertEqual((rec["execution_started"], rec["returncode"], rec["failure_phase"]), (True, None, "runtime"))
        self.assertIs(r.execution_started, True)

    def test_a_rootless_wondering_card_is_refused_not_given_a_root(self):
        card = self.cards.create_card(action="run_shell", params={"cmd": CMD, "wondering_id": self.wid},
                                      reason="legacy-shaped wondering card")
        self.assertIsNone(card.execution_root_id)
        r = self.approve(card)
        self.assertEqual(self.subprocess_calls, [])
        self.assertEqual(self.receipts_rows(), [], "no execution and no minted root")
        self.assertIsNone(self.cards.get(card.request_id).execution_root_id)
        blocked = self.cards.get(card.request_id)
        self.assertIn("lineage root", r.message or "")
        self.assertEqual(blocked.status, "blocked")
        self.assertEqual(blocked.resolved_via, "lineage", "a lineage refusal is not an S7 decision")
        self.assertEqual(blocked.resolved_by_user_id, "rohit", "the owner's approval arrived and is recorded")
        from skills.approval_card import format_resolution_text
        text = format_resolution_text(blocked)
        self.assertNotIn("S7", text)
        self.assertIn("Your approval was received", text)
        self.assertIn("no lineage identity", text)

    def test_a_terminal_want_card_carrying_wondering_id_is_not_refused(self):
        """Regression (review F1): a want_terminal_proposal card carries wondering_id and no root;
        it is not a probe execution and must reach its own handler, not the lineage refusal."""
        from core.evolution.want_pursuit_bridge import TERMINAL_PROPOSAL_ACTION
        card = self.cards.create_card(action=TERMINAL_PROPOSAL_ACTION,
                                      params={"want_id": "w1", "proposed": "satisfied", "conclusion": "done",
                                              "wondering_id": self.wid}, reason="want proposal")
        seen = []
        with mock.patch.object(type(self.pipe), "_handle_terminal_want_approval",
                               lambda pipe, c: seen.append(c.request_id) or "HANDLED"):
            r = self.approve(card)
        self.assertEqual(seen, [card.request_id], "the terminal-want handler must receive the card")
        self.assertEqual(r, "HANDLED")
        self.assertNotEqual(self.cards.get(card.request_id).resolved_via, "lineage")


class ApprovedWonderingCardRunsThroughS7(_Harness):
    """The production S7 branch (grant authority stubbed, as in R5): the command runs, the
    S7 grant still binds the card's FULL params (wondering_id included), and only the
    primitive's argument set omits it."""

    STUB_S7_GATES = False

    def setUp(self):
        super().setUp()
        from core.governance import operator_user_boundary as s7
        self.grant = object()
        self.authority_params = []

        def authorizes(grant, **kw):
            self.authority_params.append(dict(kw.get("params") or {}))
            return grant is self.grant
        p = mock.patch.object(s7, "execution_grant_authorizes_card_transition", authorizes)
        p.start()
        self.addCleanup(p.stop)
        self.engine_calls = []
        real = _ae.ActionEngine._execute_action

        def spy(eng, action, params, reasoning, tier, **kw):
            self.engine_calls.append((dict(params), dict(kw.get("s7_authorization_params") or {})))
            return real(eng, action, params, reasoning, tier, **kw)
        p2 = mock.patch.object(_ae.ActionEngine, "_execute_action", spy)
        p2.start()
        self.addCleanup(p2.stop)

    def test_s7_approval_runs_the_command_and_binds_the_full_params(self):
        self.advance()
        root = self.the_probe()["execution_root_id"]
        card = self.the_card()
        self.pipe._on_approve(card, mock.Mock(source="self_mod_dialog", reasoning="ratified"), "rohit",
                              pre_execute_hook=lambda transition: (self.grant, transition(self.grant)),
                              s7_artifact_id="artifact-r5b")
        self.assertEqual(self.subprocess_calls, [CMD])
        (rec,) = self.receipts_rows()
        self.assertEqual((rec["execution_root_id"], rec["returncode"]), (root, 0))
        (engine_params, s7_params) = self.engine_calls[0]
        self.assertNotIn("wondering_id", engine_params, "the primitive's argument set omits the card link")
        self.assertEqual(s7_params.get("wondering_id"), self.wid, "S7 still binds the card's full params")
        self.assertTrue(self.authority_params and all(p.get("wondering_id") == self.wid for p in self.authority_params))
        self.assertEqual(self.cards.get(card.request_id).params.get("wondering_id"), self.wid, "the card keeps its link")


if __name__ == "__main__":
    unittest.main()
