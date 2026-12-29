# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""R1 regression: Lane 0 inline execution carries the pipeline's execution root.

`DecisionPipeline._execute_inline` referenced `execution_root_id` without
receiving it (introduced by 204ad3a, Identity Spine root threading). The
NameError was swallowed inside the inline path, so a Lane 0 action never ran,
yet `handle_action` still returned `PipelineStatus.EXECUTED`, the audit row
said `approved_and_failed`, and a spurious `tool_failure` row was written to
consequence_memory, which the planner reads back as lived failure.

These tests drive the REAL ActionEngine (inside the existing sandbox) through
the real `handle_action` Lane 0 path. Every store the path can write is
redirected to a temp directory, and the live stores are witnessed unchanged.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import consequence_memory as _cm
from core import decision_pipeline as _dp
from core.audit import AuditVerdict, Decision
from core.audit_log import AuditLog
from core.decision_pipeline import DecisionPipeline, PipelineStatus
from core.pending_cards import PendingCardStore
from core.evolution import will_i as _will_i
from core.actions import action_engine as _ae
from tests.safe_action_engine import SandboxedActionEngine

REPO = Path(__file__).resolve().parent.parent
# Live stores this path can reach in production. They must be byte-for-byte
# untouched by these tests (non-perturbing witness: stat only, never opened).
LIVE_STORES = [
    REPO / "memory" / "consequence_memory.db",
    REPO / "memory" / "audit_log.db",
    REPO / "memory" / "pending_cards.db",
    REPO / "memory" / "action_trust.db",
    REPO / "logs" / "execution_receipts.jsonl",
    REPO / "logs" / "actions.log",
    REPO / "logs" / "covenant.log",
]


def _stat(paths):
    out = {}
    for p in paths:
        try:
            st = p.stat()
            out[str(p)] = (st.st_size, st.st_mtime_ns)
        except FileNotFoundError:
            out[str(p)] = None
    return out


def _approve(*, action, params, classification, injection_matches):
    return AuditVerdict(
        decision=Decision.APPROVE, confidence=0.9, reasoning="fake approve",
        concerns=[], mitigations=[], summary=f"fake: {action}",
        answers={"q1_intent": "test"}, nonce="nonce", latency_ms=1,
    )


class _Renderer:
    def __init__(self):
        self.presented = []

    def present(self, card):
        self.presented.append(card.request_id)
        return f"msg_{len(self.presented)}"

    def re_present(self, card):
        return self.present(card)

    def send_resolution(self, card):
        pass


class Lane0InlineCarriesTheRoot(unittest.TestCase):
    def setUp(self):
        self._live_before = _stat(LIVE_STORES)
        self._td = tempfile.TemporaryDirectory(prefix="r1_lane0_")
        td = Path(self._td.name)
        self.receipts = td / "execution_receipts.jsonl"
        self.cm_db = td / "consequence_memory.db"
        self.audit = AuditLog(td / "audit.db")
        self.cards = PendingCardStore(td / "cards.db")
        self._patches = [
            mock.patch.dict(os.environ, {"MAEZ_EXECUTION_RECEIPTS_LOG": str(self.receipts),
                                         "MAEZ_PROVENANCE_CLASS": "test"}),
            mock.patch.object(_cm, "DB_PATH", self.cm_db),
            mock.patch.object(_dp, "audit_action", _approve),
            mock.patch.object(_will_i, "check", lambda *, action, params: _will_i.WillIVerdict(proceed=True)),
            mock.patch.object(_ae, "_quality_tracker", mock.MagicMock()),
            mock.patch.object(_ae, "_trust_tracker", mock.MagicMock()),
            # action_engine binds FileHandlers to the LIVE logs/actions.log and logs/covenant.log at import;
            # the sandbox's ACTIONS_LOG/COVENANT_LOG patches do not reach those handlers.
            mock.patch.object(_ae.action_logger, "handlers", [logging.FileHandler(td / "actions.log")]),
            mock.patch.object(_ae._covenant_logger, "handlers", [logging.FileHandler(td / "covenant.log")]),
        ]
        # Exception-safe: every patch and the sandbox are undone even if a later setUp step raises.
        self.addCleanup(self._td.cleanup)
        for p in self._patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(lambda: [h.close() for h in _ae.action_logger.handlers + _ae._covenant_logger.handlers])
        self.sae = SandboxedActionEngine().__enter__()
        self.addCleanup(self.sae.__exit__, None, None, None)
        self.renderer = _Renderer()
        self.pipe = DecisionPipeline(action_engine=self.sae.engine, card_store=self.cards,
                                     audit_log=self.audit, renderer=self.renderer)
        from core.actions.inspection_scope import InspectionScope
        from core.actions.workspace_lease import request_scope

        # Bind a real readable scope to just the disposable document.
        docs = td / "docs"
        docs.mkdir()
        self.readable = docs / "example.txt"
        self.readable.write_text("R1 regression")
        self.enterContext(request_scope(inspection=InspectionScope([docs])))

    def tearDown(self):
        # Cleanups (patches, sandbox, tmp) run after tearDown; the live witness is taken here and
        # re-checked after cleanups by doCleanups ordering below.
        self.addCleanup(lambda: self.assertEqual(_stat(LIVE_STORES), self._live_before, "a live store was touched"))

    # ---- helpers ------------------------------------------------------ #

    def _receipts(self):
        if not self.receipts.exists():
            return []
        return [json.loads(line) for line in self.receipts.read_text().splitlines() if line.strip()]

    def _tool_failure_rows(self):
        if not self.cm_db.exists():
            return []
        con = sqlite3.connect(self.cm_db)
        try:
            return con.execute("SELECT class, outcome FROM events WHERE class = ?",
                               (_cm.CLASS_TOOL_FAILURE,)).fetchall()
        finally:
            con.close()

    def _read(self, path, **kw):
        return self.pipe.handle_action(action="read_file", params={"path": str(path)},
                                       reason="introspect", user_id="rohit", chat_id="chat_1", **kw)

    # ---- the regression ------------------------------------------------ #

    def test_lane0_action_actually_runs_and_reports_success(self):
        r = self._read(self.readable)
        self.assertEqual(r.status, PipelineStatus.EXECUTED)
        self.assertEqual(self.renderer.presented, [], "Lane 0 must not create a card")
        self.assertIs(r.execution_success, True, f"inline action did not run: {r.execution_error!r}")
        self.assertIsNone(r.execution_error)
        self.assertIn("R1 regression", r.execution_output or "")

    def test_engine_receipt_carries_the_pipeline_root(self):
        r = self._read(self.readable)
        rows = self._receipts()
        self.assertEqual(len(rows), 1, f"expected exactly one engine receipt, got {len(rows)}")
        self.assertEqual(rows[0]["execution_root_id"], r.execution_root_id)
        self.assertEqual(rows[0]["action"], "read_file")
        self.assertIs(rows[0]["execution_completed"], True)

    def test_a_root_handed_in_by_the_planner_is_the_one_executed(self):
        root = "ab" * 16
        r = self._read(self.readable, execution_root_id=root)
        self.assertEqual(r.execution_root_id, root)
        self.assertEqual([row["execution_root_id"] for row in self._receipts()], [root])

    def test_audit_outcome_is_the_real_outcome(self):
        r = self._read(self.readable)
        row = self.audit.get(r.audit_request_id)
        self.assertIsNotNone(row)
        self.assertEqual(row["outcome"], "approved_and_ran")
        self.assertEqual(row.get("action_root_id"), r.execution_root_id)
        self.assertNotIn("NameError", row.get("outcome_notes") or "")

    def test_success_writes_no_tool_failure_row(self):
        self._read(self.readable)
        self.assertEqual(self._tool_failure_rows(), [])

    def test_a_real_failure_reports_the_real_error_not_a_nameerror(self):
        # A real refusal outside the explicit document scope under the pipeline root.
        outside = self.sae.root / "maez" / "config" / "soul.md"
        r = self._read(outside)
        self.assertEqual(r.status, PipelineStatus.EXECUTED)
        self.assertIs(r.execution_success, False)
        self.assertIn("outside explicit readable roots", r.execution_error or "")
        self.assertNotIn("NameError", r.execution_error or "")
        rows = self._receipts()
        self.assertEqual([row["execution_root_id"] for row in rows], [r.execution_root_id],
                         "the failed action must have run under the pipeline root")
        rows = self._tool_failure_rows()
        self.assertEqual(len(rows), 1, f"expected one real tool_failure row, got {rows!r}")
        self.assertIn("outside explicit readable roots", rows[0][1])
        self.assertNotIn("NameError", rows[0][1])

    def test_owner_trust_lane_flip_reaches_the_engine_under_the_pipeline_root(self):
        """Plan item 4. `touch` classifies Lane 2 (a card). With the owner-trust policy flipping it
        inline, the inline path must hand the pipeline root to the engine and report the engine's
        real outcome. Two seams are stubbed and named: the owner-trust policy decision and the
        pipeline's S7 pre-check. The engine's own S7 invocation gate is NOT stubbed: it refuses
        this command (undeterminable work class) as it would in production, and that real refusal,
        under the pipeline root, is the outcome Lane 0 must now report instead of a NameError."""
        cmd = "touch /tmp/r1_flip_marker"
        from core.safety import owner_trust as _ot
        with mock.patch.object(_ot, "should_run_inline", lambda *a, **k: (True, "r1 test flip")), \
             mock.patch.object(DecisionPipeline, "_action_requires_s7_authorization", lambda self, a, p: False):
            r = self.pipe.handle_action(action="run_shell", params={"cmd": cmd}, reason="r1 flip",
                                        user_id="rohit", chat_id="chat_1")
        self.assertEqual(self.renderer.presented, [], "the flip must go inline, not create a card")
        self.assertIs(r.execution_success, False)
        self.assertIn("S7 authorization required", r.execution_error or "")
        self.assertNotIn("NameError", r.execution_error or "")
        rows = self._receipts()
        self.assertEqual([row["execution_root_id"] for row in rows], [r.execution_root_id])
        self.assertEqual(rows[0]["result_status"], "authority_refused")
        self.assertEqual(self.sae.subprocess_calls, [], "the engine gate refused before any shell call")

    def test_without_the_flip_touch_is_a_card_not_inline(self):
        """Control for the flip test: same command, no policy flip -> Lane 2 card, nothing executed."""
        from core.safety import owner_trust as _ot
        with mock.patch.object(_ot, "should_run_inline", lambda *a, **k: (False, "r1 control")):
            self.pipe.handle_action(action="run_shell", params={"cmd": "touch /tmp/r1_flip_marker"},
                                    reason="r1 control", user_id="rohit", chat_id="chat_1")
        self.assertEqual(self._receipts(), [])


if __name__ == "__main__":
    unittest.main()
