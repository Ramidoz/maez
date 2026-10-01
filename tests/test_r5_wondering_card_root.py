# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""R5: one identity root follows a wondering probe through its card to any execution.

    wondering probe -> queued card -> approval / resolution -> ActionEngine execution -> receipt

The card-queue branch of daemon/wondering_cycle._advance_one_locked passed
`execution_root_id=_probe_root` to record_probe, but `_probe_root` is only assigned
later in the same function (the read-only auto-exec branch), so the branch raised
UnboundLocalError after the card had already been created. The card itself carried no
root, so a root was minted only at approval and never linked back to the probe.

After R5 the root is minted once, where the probe/card lineage begins (the moment the
probe is routed to a card), and carried on the probe row and the card; approval executes
under that exact root. Nothing downstream mints a replacement for it.

Named seams: the wondering's LLM decision (`_call_llm`), the will-I check, the S7 gates
(every non-read-only probe command is S7-guarded, so in production approval also needs an
S7 grant; the root is threaded by the same `_on_approve` code either way), the engine's S7
invocation gate, and the subprocess itself. Every store is redirected; live stores are
witnessed unchanged.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import daemon.wondering_cycle as wc
from core import consequence_memory as _cm
from core.actions import action_engine as _ae
from core.audit_log import AuditLog
from core.decision import pending_cards as _pc
from core.decision_pipeline import DecisionPipeline
from core.evolution import will_i as _will_i
from core.evolution import wonderings as _w
from core.learning import inner_residue as _ir
from core.pending_cards import PendingCardStore

REPO = Path(__file__).resolve().parent.parent
LIVE_STORES = [REPO / p for p in (
    "memory/consequence_memory.db", "memory/audit_log.db", "memory/pending_cards.db",
    "memory/action_trust.db", "memory/quality.db", "memory/wonderings.db",
    "memory/inner_residue.db",
    "logs/execution_receipts.jsonl", "logs/actions.log", "logs/covenant.log", "logs/cognition.log",
)]
CMD = "touch /tmp/r5_wondering_marker"   # not read-only, passes the safety gate -> card branch


def _stat(paths):
    out = {}
    for p in paths:
        try:
            st = p.stat()
            out[str(p)] = (st.st_size, st.st_mtime_ns)
        except FileNotFoundError:
            out[str(p)] = None
    return out


class _Harness(unittest.TestCase):
    STUB_S7_GATES = True     # the S7 lineage class below runs the real S7 classification

    def setUp(self):
        before = _stat(LIVE_STORES)
        self.addCleanup(lambda: self.assertEqual(_stat(LIVE_STORES), before, "a live store was touched"))
        td = tempfile.TemporaryDirectory(prefix="r5_")
        self.addCleanup(td.cleanup)
        self.td = Path(td.name)
        self.receipts = self.td / "execution_receipts.jsonl"
        self.wstore = _w.Wonderings(self.td / "wonderings.db")
        self.cards = PendingCardStore(self.td / "cards.db")
        self.audit = AuditLog(self.td / "audit.db")
        self.subprocess_calls = []
        self.minted = []

        def fake_run(argv, *a, **k):
            self.subprocess_calls.append(argv[-1])
            return subprocess.CompletedProcess(argv, 0, stdout="done\n", stderr="")
        for p in (
            mock.patch.dict(os.environ, {"MAEZ_EXECUTION_RECEIPTS_LOG": str(self.receipts),
                                         "MAEZ_PROVENANCE_CLASS": "test"}),
            mock.patch.object(_cm, "DB_PATH", self.td / "consequence_memory.db"),
            mock.patch.object(_ae, "_quality_tracker", mock.MagicMock()),
            mock.patch.object(_ae, "_trust_tracker", mock.MagicMock()),
            mock.patch.object(_ae.action_logger, "handlers", [logging.FileHandler(self.td / "actions.log")]),
            mock.patch.object(_ae._covenant_logger, "handlers", [logging.FileHandler(self.td / "covenant.log")]),
            mock.patch.object(wc._cog_logger, "handlers", [logging.FileHandler(self.td / "cognition.log")]),
            mock.patch.object(wc._cog_logger, "propagate", False),
            mock.patch.object(_ae.subprocess, "run", side_effect=fake_run),
            mock.patch.object(_ae.ActionEngine, "_s7_invocation_gate", lambda self, *a, **k: None),
            *((mock.patch.object(DecisionPipeline, "_card_requires_s7_authorization", lambda self, card: False),
               mock.patch.object(_pc, "_s7_guarded_work_class", lambda action, params: False))
              if self.STUB_S7_GATES else ()),
            mock.patch.object(_will_i, "check", lambda *, action, params: _will_i.WillIVerdict(proceed=True)),
            mock.patch.object(_w, "get_store", lambda *a, **k: self.wstore),
            mock.patch.object(wc, "_call_llm", lambda *a, **k: f"```bash\n{CMD}\n```"),
            # _on_deny records a card_rejected residue event: redirect it off the LIVE store.
            mock.patch.object(_ir, "_DB_PATH", self.td / "inner_residue.db"),
            mock.patch.object(_ir, "_initialized", False),
        ):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(lambda: [h.close() for lg in (_ae.action_logger, _ae._covenant_logger, wc._cog_logger)
                                 for h in lg.handlers])
        self.engine = _ae.ActionEngine()
        self.pipe = DecisionPipeline(action_engine=self.engine, card_store=self.cards,
                                     audit_log=self.audit, renderer=None)
        self.daemon = types.SimpleNamespace(
            system_prompt="", telegram=types.SimpleNamespace(_get_pipeline=lambda: self.pipe))
        self.wid = self.wstore.add("is the marker there?")

    # ------------------------------------------------------------------ #

    def advance(self):
        return wc._advance_one_locked(self.daemon, self.wstore, self.wstore.get(self.wid), 1e18)

    def the_card(self):
        import sqlite3
        con = sqlite3.connect(self.td / "cards.db")
        rid = [r[0] for r in con.execute("SELECT request_id FROM pending_cards")]
        con.close()
        cards = [c for c in (self.cards.get(r) for r in rid) if (c.params or {}).get("wondering_id") == self.wid]
        self.assertEqual(len(cards), 1, "exactly one card for the probe")
        return cards[0]

    def the_probe(self):
        rows = [p for p in self.wstore.recent_probes(self.wid, limit=10) if p["cmd"] == CMD]
        self.assertEqual(len(rows), 1, "exactly one probe row")
        return rows[0]

    def receipts_rows(self):
        if not self.receipts.exists():
            return []
        return [json.loads(x) for x in self.receipts.read_text().splitlines() if x.strip()]

    def approve(self, card):
        return self.pipe._on_approve(card, mock.Mock(source="keyword", reasoning="owner approved"), "rohit")



class WonderingCardRoot(_Harness):
    def test_the_card_branch_does_not_crash(self):
        out = self.advance()
        self.assertEqual(out["action"], "card_queued")

    def test_probe_and_card_share_one_root_and_nothing_executed(self):
        self.advance()
        probe, card = self.the_probe(), self.the_card()
        root = probe["execution_root_id"]
        self.assertRegex(root or "", r"^[0-9a-f]{32}$", "the probe row must carry the lineage root")
        self.assertEqual(card.execution_root_id, root, "the card must carry the probe's root")
        # queued, never approved: identity only, no action pretended
        self.assertEqual(self.subprocess_calls, [])
        self.assertEqual(self.receipts_rows(), [], "no execution receipt before approval")
        self.assertIsNone(probe["returncode"])
        self.assertEqual(probe["deferred"], 1)

    def test_approval_executes_under_the_same_root(self):
        """The approval's ActionEngine attempt and its receipt carry the probe's root.

        Asserted independently of whether the command itself succeeds: approving a wondering
        card currently fails at dispatch (the card's `wondering_id` link reaches
        `_do_run_shell(**params)` as an unexpected keyword; a separate, reported defect).
        Either way the attempt is recorded under the lineage root, and its code is the OS's
        own (0 here) or None when no process ran (R2)."""
        self.advance()
        root = self.the_probe()["execution_root_id"]
        self.approve(self.the_card())
        recs = self.receipts_rows()
        self.assertEqual(len(recs), 1, "exactly one execution attempt for the approval")
        rec = recs[0]
        self.assertEqual(rec["execution_root_id"], root, "the receipt must carry the lineage root")
        self.assertEqual(rec["action"], "run_shell")
        expected_rc = 0 if self.subprocess_calls == [CMD] else None
        self.assertEqual(rec["returncode"], expected_rc)
        probe = self.the_probe()
        self.assertEqual(probe["execution_root_id"], root)
        self.assertEqual(probe["returncode"], expected_rc, "the unblocked probe holds the real code or None")
        self.assertEqual(self.cards.get(self.the_card().request_id).execution_root_id, root)

    def test_duplicate_approval_does_not_mint_or_execute_again(self):
        self.advance()
        root = self.the_probe()["execution_root_id"]
        card = self.the_card()
        self.approve(card)
        calls_after_first = list(self.subprocess_calls)
        self.approve(self.cards.get(card.request_id))   # the owner's reply delivered twice
        self.assertEqual(self.subprocess_calls, calls_after_first, "a duplicate delivery must not execute again")
        self.assertEqual([r["execution_root_id"] for r in self.receipts_rows()], [root],
                         "a duplicate delivery must not mint a second root or a second attempt")

    def test_a_denied_card_keeps_its_lineage_and_fabricates_no_execution(self):
        self.advance()
        root = self.the_probe()["execution_root_id"]
        card = self.the_card()
        self.pipe._on_deny(card, mock.Mock(source="keyword", reasoning="no"), "rohit")
        self.assertEqual(self.cards.get(card.request_id).execution_root_id, root)
        self.assertEqual(self.the_probe()["execution_root_id"], root)
        self.assertIsNone(self.the_probe()["returncode"], "no process ran: no exit code")
        self.assertEqual(self.subprocess_calls, [])
        self.assertEqual(self.receipts_rows(), [], "a denial must not fabricate an execution receipt")

    def test_the_card_result_lands_on_its_own_probe_row(self):
        """A wondering usually holds two deferred card probes before it blocks, plus rootless
        'no command' rows. Approving the FIRST card must fill the first card's probe row (its
        root), never the newest deferred row."""
        self.advance()                                   # card 1, probe P1 (root R1)
        self.advance()                                   # card 2, probe P2 (root R2)
        with mock.patch.object(wc, "_call_llm", lambda *a, **k: "nothing to run"):
            self.advance()                               # a rootless deferred 'no command' row
        import sqlite3
        con = sqlite3.connect(self.td / "cards.db")
        first_rid = con.execute("SELECT request_id FROM pending_cards ORDER BY created_at, rowid LIMIT 1").fetchone()[0]
        con.close()
        card1 = self.cards.get(first_rid)
        probes = {p["execution_root_id"]: p for p in self.wstore.recent_probes(self.wid, limit=10) if p["cmd"] == CMD}
        self.assertEqual(len(probes), 2)
        r1 = card1.execution_root_id
        r2 = next(r for r in probes if r != r1)
        self.approve(card1)
        after = {p["execution_root_id"]: p for p in self.wstore.recent_probes(self.wid, limit=10)}
        self.assertEqual(after[r1]["deferred"], 0, "card 1's result must fill card 1's probe row")
        self.assertIsNotNone(after[r1]["resolved_from_card_at"])
        self.assertEqual(after[r2]["deferred"], 1, "card 2's probe must stay deferred")
        self.assertIsNone(after[r2]["resolved_from_card_at"])
        none_row = next(p for p in self.wstore.recent_probes(self.wid, limit=10) if p["cmd"] == "(no command proposed)")
        self.assertEqual(none_row["deferred"], 1, "a rootless row is never filled with a card's result")
        (rec,) = self.receipts_rows()
        self.assertEqual(rec["execution_root_id"], r1)

    def test_an_expired_card_keeps_its_lineage(self):
        self.advance()
        root = self.the_probe()["execution_root_id"]
        card = self.the_card()
        self.cards.expire(card.request_id, "state changed")
        self.assertEqual(self.cards.get(card.request_id).execution_root_id, root)
        self.assertEqual(self.receipts_rows(), [])

    def test_each_probe_attempt_gets_its_own_root(self):
        """Two separate probe attempts are two lineages: distinct roots, never shared."""
        self.advance()
        first = self.the_probe()["execution_root_id"]
        wid2 = self.wstore.add("a second wondering")
        wc._advance_one_locked(self.daemon, self.wstore, self.wstore.get(wid2), 1e18)
        second = [p for p in self.wstore.recent_probes(wid2, limit=5) if p["cmd"] == CMD][0]["execution_root_id"]
        self.assertNotEqual(first, second)

    def test_the_safety_refused_branch_keeps_its_own_root_without_a_code(self):
        with mock.patch.object(wc, "_call_llm", lambda *a, **k: "```bash\nrm -rf /\n```"):
            out = self.advance()
        self.assertEqual(out["action"], "safety_refused")
        probe = [p for p in self.wstore.recent_probes(self.wid, limit=5) if p["cmd"] == "rm -rf /"][0]
        (rec,) = self.receipts_rows()
        self.assertEqual(probe["execution_root_id"], rec["execution_root_id"])
        self.assertIsNone(probe["returncode"])
        self.assertIsNone(rec["returncode"])
        self.assertIs(rec["execution_started"], False)


class WonderingCardRootThroughS7(_Harness):
    """Production S7 branch of DecisionPipeline._on_approve.

    Real: the card's S7 requirement (the probe command is S7-guarded), the S7 branch itself
    (preflight, pre_execute_hook, the store's approve_and_mark_running transition, the
    post-transition grant check), the execution call and the receipt. Stubbed and named:
    the grant's AUTHORITY, i.e. `operator_user_boundary.execution_grant_authorizes_card_transition`
    (accepts only this test's own grant object) and the engine's S7 invocation gate. A real
    WebAuthn-ceremony grant cannot be minted in a unit test, and the production dialog route
    to this branch (`_handle_dialog_reply_for_card`) is deliberately parked today."""

    STUB_S7_GATES = False

    def setUp(self):
        super().setUp()
        from core.governance import operator_user_boundary as s7
        self.grant = object()
        p = mock.patch.object(s7, "execution_grant_authorizes_card_transition",
                              lambda grant, **kw: grant is self.grant)
        p.start()
        self.addCleanup(p.stop)

    def s7_approve(self, card, *, refuse=False):
        def hook(transition):
            if refuse:
                from core.decision_pipeline import S7CardTransitionRefused
                raise S7CardTransitionRefused("test refusal")
            return self.grant, transition(self.grant)
        return self.pipe._on_approve(card, mock.Mock(source="self_mod_dialog", reasoning="ratified"), "rohit",
                                     pre_execute_hook=hook, s7_artifact_id="artifact-r5")

    def test_the_card_is_genuinely_s7_guarded(self):
        self.advance()
        self.assertTrue(self.pipe._card_requires_s7_authorization(self.the_card()))

    def test_s7_approval_executes_under_the_probe_root(self):
        self.advance()
        root = self.the_probe()["execution_root_id"]
        card = self.the_card()
        self.s7_approve(card)
        recs = self.receipts_rows()
        self.assertEqual(len(recs), 1, "exactly one execution attempt through the S7 branch")
        self.assertEqual(recs[0]["execution_root_id"], root)
        self.assertEqual(self.cards.get(card.request_id).execution_root_id, root)
        self.assertEqual(self.the_probe()["execution_root_id"], root)
        self.assertEqual(self.the_probe()["deferred"], 0, "the S7-approved result fills the root's probe row")

    def test_s7_refusal_fabricates_no_execution_and_no_root(self):
        self.advance()
        root = self.the_probe()["execution_root_id"]
        card = self.the_card()
        r = self.s7_approve(card, refuse=True)
        self.assertNotEqual(getattr(r.status, "value", r.status), "executed")
        self.assertEqual(self.subprocess_calls, [])
        self.assertEqual(self.receipts_rows(), [], "a refused S7 transition must not fabricate an execution")
        self.assertEqual(self.cards.get(card.request_id).execution_root_id, root, "no new root is minted")
        self.assertEqual(self.the_probe()["deferred"], 1)
        self.assertIsNone(self.the_probe()["returncode"])

    def test_a_grant_the_authority_rejects_executes_nothing(self):
        self.advance()
        card = self.the_card()
        def hook(transition):
            return object(), None          # a grant the authority does not recognise; no transition
        self.pipe._on_approve(card, mock.Mock(source="self_mod_dialog", reasoning="ratified"), "rohit",
                              pre_execute_hook=hook, s7_artifact_id="artifact-r5")
        self.assertEqual(self.subprocess_calls, [])
        self.assertEqual(self.receipts_rows(), [])


if __name__ == "__main__":
    unittest.main()
