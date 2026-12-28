# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""R2: an OS-return-code field holds only a code an executed process actually returned.

Producers that put invented numbers where readers expect the channel's answer:

  * core/actions/tool_loop.run_shell       -- 124 on timeout, 1 on runner exception
  * core/actions/action_engine._do_run_shell -- ShellCommandError(returncode=2) when the
    output-based failure detector fires on a process that exited 0
  * core/decision/decision_pipeline._on_approve -- `rc = 0 if ok else 1` into the wondering store
  * daemon/wondering_cycle                 -- record_probe(rc=0) for probes that never ran

After R2: a real exit keeps its real code; every non-process outcome (timeout, runner
exception, refusal, no command, card not yet executed, failure detected in output) leaves
the code absent (None) and says why in existing failure/reason fields. Readers must not read
an absent code as success.

Every store the paths can write is redirected; the live stores are witnessed unchanged.
"""

from __future__ import annotations

import ast
import json
import logging
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import consequence_memory as _cm
from core.actions import action_engine as _ae
from core.actions import tool_loop as _tl
from core.evolution import wonderings as _w

REPO = Path(__file__).resolve().parent.parent
# Use a real source file within default_inspection's readable roots.
READABLE_SOURCE = REPO / "daemon" / "wondering_cycle.py"
LIVE_STORES = [REPO / p for p in (
    "memory/consequence_memory.db", "memory/audit_log.db", "memory/pending_cards.db",
    "memory/action_trust.db", "memory/quality.db", "memory/wonderings.db",
    "logs/execution_receipts.jsonl", "logs/actions.log", "logs/covenant.log",
)]
DETECTED_STDERR = "bash: line 1: frobnicate: command not found\n"


def _stat(paths):
    out = {}
    for p in paths:
        try:
            st = p.stat()
            out[str(p)] = (st.st_size, st.st_mtime_ns)
        except FileNotFoundError:
            out[str(p)] = None
    return out


class _Isolated(unittest.TestCase):
    """Redirect every sink these paths reach; witness live stores unchanged."""

    def setUp(self):
        before = _stat(LIVE_STORES)
        self.addCleanup(lambda: self.assertEqual(_stat(LIVE_STORES), before, "a live store was touched"))
        td = tempfile.TemporaryDirectory(prefix="r2_exit_")
        self.addCleanup(td.cleanup)
        self.td = Path(td.name)
        self.receipts = self.td / "execution_receipts.jsonl"
        for p in (
            mock.patch.dict(os.environ, {"MAEZ_EXECUTION_RECEIPTS_LOG": str(self.receipts),
                                         "MAEZ_PROVENANCE_CLASS": "test"}),
            mock.patch.object(_cm, "DB_PATH", self.td / "consequence_memory.db"),
            mock.patch.object(_ae, "_quality_tracker", mock.MagicMock()),
            mock.patch.object(_ae, "_trust_tracker", mock.MagicMock()),
            mock.patch.object(_ae.action_logger, "handlers", [logging.FileHandler(self.td / "actions.log")]),
            mock.patch.object(_ae._covenant_logger, "handlers", [logging.FileHandler(self.td / "covenant.log")]),
        ):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(lambda: [h.close() for h in _ae.action_logger.handlers + _ae._covenant_logger.handlers])

    def receipts_rows(self):
        if not self.receipts.exists():
            return []
        return [json.loads(x) for x in self.receipts.read_text().splitlines() if x.strip()]


# --------------------------------------------------------------------------- #
#  tool_loop.run_shell                                                         #
# --------------------------------------------------------------------------- #

class ToolLoopRunShell(_Isolated):
    def test_a_real_nonzero_exit_keeps_its_code(self):
        _out, _err, rc = _tl.run_shell("exit 7", timeout=10)
        self.assertEqual(rc, 7)

    def test_a_real_exit_124_is_kept_as_124(self):
        # 124 is a legitimate exit code a process can return; only the invented one goes.
        _out, _err, rc = _tl.run_shell("exit 124", timeout=10)
        self.assertEqual(rc, 124)

    def test_a_timeout_is_not_a_return_code(self):
        with mock.patch.object(_tl.subprocess, "run", side_effect=subprocess.TimeoutExpired("bash", 3)):
            _out, err, rc = _tl.run_shell("sleep 99", timeout=3)
        self.assertIsNone(rc, "a timed-out process returned no exit code")
        self.assertIn("timeout", err)

    def test_a_runner_exception_is_not_a_return_code(self):
        with mock.patch.object(_tl.subprocess, "run", side_effect=OSError("no bash")):
            _out, err, rc = _tl.run_shell("true", timeout=3)
        self.assertIsNone(rc, "a process that never started returned no exit code")
        self.assertIn("runner error", err)


# --------------------------------------------------------------------------- #
#  wondering probe receipt (run_probe_with_identity)                           #
# --------------------------------------------------------------------------- #

class WonderingProbeReceipt(_Isolated):
    def setUp(self):
        super().setUp()
        import daemon.wondering_cycle as wc
        self.wc = wc

    def test_timeout_receipt_records_no_code_and_says_why(self):
        with mock.patch.object(_tl.subprocess, "run", side_effect=subprocess.TimeoutExpired("bash", 3)):
            _o, _e, rc, root = self.wc.run_probe_with_identity("sleep 99", timeout=3)
        self.assertIsNone(rc)
        (row,) = self.receipts_rows()
        self.assertEqual(row["execution_root_id"], root)
        self.assertIsNone(row["returncode"])
        self.assertIs(row["execution_completed"], False, "a timed-out probe did not complete")
        self.assertEqual(row["result_status"], "runtime_error")
        self.assertIn("timeout", row["failure_reason"])
        self.assertNotIn("exit=", row["failure_reason"])

    def test_real_exit_receipt_keeps_the_real_code(self):
        _o, _e, rc, _root = self.wc.run_probe_with_identity("exit 3", timeout=10)
        self.assertEqual(rc, 3)
        (row,) = self.receipts_rows()
        self.assertEqual(row["returncode"], 3)
        self.assertIs(row["execution_completed"], True)
        self.assertEqual(row["failure_reason"], "exit=3")

    def test_synthesis_prompt_never_shows_an_absent_code_as_a_number(self):
        p = self.wc._synthesis_prompt({"question": "q"}, "sleep 99", "", "[timeout after 3s]", None)
        self.assertNotIn("exit code: None", p)
        self.assertNotRegex(p, r"exit code: \d")
        self.assertIn("no exit code", p)


# --------------------------------------------------------------------------- #
#  ActionEngine: the output failure detector                                   #
# --------------------------------------------------------------------------- #

class EngineDetectorKeepsTheRealExit(_Isolated):
    """The detector flags a failure in the OUTPUT of a process that exited 0. The exit
    code stays 0 (what the OS returned); the detection is a reason, not a number."""

    def setUp(self):
        super().setUp()
        self.engine = _ae.ActionEngine()
        # Named seam: the engine's S7 invocation gate refuses undeterminable shell work
        # before execution; it is not under test here.
        p = mock.patch.object(_ae.ActionEngine, "_s7_invocation_gate", lambda self, *a, **k: None)
        p.start()
        self.addCleanup(p.stop)

    def _fake_run(self, rc, stderr="", stdout=""):
        return mock.patch.object(_ae.subprocess, "run", return_value=subprocess.CompletedProcess(
            ["bash", "-c", "x"], rc, stdout=stdout, stderr=stderr))

    def test_detector_raises_with_the_real_exit_code(self):
        with self._fake_run(0, stderr=DETECTED_STDERR):
            with self.assertRaises(_ae.ShellCommandError) as cm:
                self.engine._do_run_shell("frobnicate")
        self.assertEqual(cm.exception.returncode, 0, "the process exited 0; no code may be invented")
        self.assertIn("command not found", cm.exception.detected)

    def test_detected_failure_result_and_receipt(self):
        with self._fake_run(0, stderr=DETECTED_STDERR):
            r = self.engine._execute_action("run_shell", {"cmd": "frobnicate"}, "r2", tier=0)
        self.assertIs(r.success, False)
        self.assertEqual(r.returncode, 0)
        self.assertNotIn("exit=2", r.error)
        self.assertIn("detected_failure", r.error)
        (row,) = self.receipts_rows()
        self.assertEqual(row["returncode"], 0)
        self.assertEqual(row["result_status"], "runtime_error")
        self.assertIn("detected_failure", row["failure_reason"])
        self.assertNotIn("exit=2", row["failure_reason"])

    def test_a_real_nonzero_exit_reaches_the_result(self):
        with self._fake_run(3, stderr="boom\n"):
            r = self.engine._execute_action("run_shell", {"cmd": "falsey"}, "r2", tier=0)
        self.assertIs(r.success, False)
        self.assertEqual(r.returncode, 3)
        self.assertIn("exit=3", r.error)

    def test_a_real_success_reaches_the_result(self):
        with self._fake_run(0, stdout="ok\n"):
            r = self.engine._execute_action("run_shell", {"cmd": "truthy"}, "r2", tier=0)
        self.assertIs(r.success, True)
        self.assertEqual(r.returncode, 0)

    def test_a_non_process_action_has_no_code(self):
        self.assertIsNone(_ae.ActionResult("read_file", 0, True, output="x").returncode)
        # Through the engine: a successful non-shell action carries no code.
        r = self.engine._execute_action("read_file", {"path": str(READABLE_SOURCE)}, "r2", tier=0)
        self.assertIs(r.success, True)
        self.assertIsNone(r.returncode)

    def test_a_shell_code_never_leaks_into_the_next_execution(self):
        with self._fake_run(5, stderr="boom\n"):
            self.assertEqual(self.engine._execute_action("run_shell", {"cmd": "falsey"}, "r2", tier=0).returncode, 5)
        r = self.engine._execute_action("read_file", {"path": str(READABLE_SOURCE)}, "r2", tier=0)
        self.assertIsNone(r.returncode, "the previous execution's code must not carry over")

    def test_an_engine_timeout_has_no_code_and_did_not_complete(self):
        with mock.patch.object(_ae.subprocess, "run", side_effect=subprocess.TimeoutExpired("bash", 1)):
            r = self.engine._execute_action("run_shell", {"cmd": "sleep 99"}, "r2", tier=0)
        self.assertIs(r.success, False)
        self.assertIsNone(r.returncode)
        (row,) = self.receipts_rows()
        self.assertIsNone(row["returncode"])
        self.assertIs(row["execution_completed"], False)

    def test_recap_summary_keeps_a_detected_failure_from_stdout(self):
        """The Telegram recovery recap must not show a bare 'exit=0' for a failed attempt."""
        with self._fake_run(0, stdout="bash: line 1: wmctrl: command not found\n"):
            r = self.engine._execute_action("run_shell", {"cmd": "wmctrl -l"}, "r2", tier=0)
        from skills.telegram_voice import _summarize_shell_error
        summary = _summarize_shell_error(r.error)
        self.assertIn("detected_failure", summary)
        self.assertIn("command not found", summary)
        self.assertNotEqual(summary.strip(), "exit=0")


# --------------------------------------------------------------------------- #
#  DecisionPipeline._on_approve -> wondering store                             #
# --------------------------------------------------------------------------- #

class _FakeEngine:
    def __init__(self, *, result=None, raises=None):
        self.result, self.raises = result, raises

    def _execute_action(self, action, params, reasoning, tier, action_id="", **_kw):
        if self.raises:
            raise self.raises
        return self.result


class CardApprovalPassesOnlyRealCodes(_Isolated):
    def setUp(self):
        super().setUp()
        from core.audit_log import AuditLog
        from core.decision_pipeline import DecisionPipeline
        from core.pending_cards import PendingCardStore
        from core.evolution import will_i as _will_i
        self.DecisionPipeline = DecisionPipeline
        self.cards = PendingCardStore(self.td / "cards.db")
        self.audit = AuditLog(self.td / "audit.db")
        self.unblocked = []
        fake_store = mock.MagicMock()
        fake_store.unblock_from_card.side_effect = lambda wid, **kw: self.unblocked.append(kw)
        for p in (
            # Named seam: the will-I check is not under test. The probe command is S7-routine
            # (not guarded), so no S7 gate is stubbed.
            mock.patch.object(_will_i, "check", lambda *, action, params: _will_i.WillIVerdict(proceed=True)),
            mock.patch.object(_w, "get_store", lambda *a, **k: fake_store),
        ):
            p.start()
            self.addCleanup(p.stop)

    def _approve_with(self, engine):
        pipe = self.DecisionPipeline(action_engine=engine, card_store=self.cards, audit_log=self.audit,
                                     renderer=None)
        # Since R5 a wondering card always carries its probe's lineage root (R5b refuses rootless ones).
        card = self.cards.create_card(action="run_shell", params={"cmd": "systemctl is-active maez", "wondering_id": 7},
                                      reason="r2", execution_root_id="ab" * 16)
        cls = mock.Mock(source="keyword", reasoning="owner approved")  # the reply classifier's result
        pipe._on_approve(card, cls, "rohit")
        self.assertEqual(len(self.unblocked), 1, "the wondering must be unblocked exactly once")
        return self.unblocked[0]["rc"]

    def test_execution_exception_passes_no_code(self):
        self.assertIsNone(self._approve_with(_FakeEngine(raises=RuntimeError("engine down"))))

    def test_a_real_failure_passes_its_real_code(self):
        res = _ae.ActionResult("run_shell", 0, False, error="exit=5", returncode=5)
        self.assertEqual(self._approve_with(_FakeEngine(result=res)), 5)

    def test_a_failure_without_a_process_code_passes_none(self):
        res = _ae.ActionResult("run_shell", 0, False, error="refused")
        self.assertIsNone(self._approve_with(_FakeEngine(result=res)))

    def test_a_success_without_a_process_code_passes_none(self):
        # e.g. a non-shell action that succeeded: success is not an exit code.
        res = _ae.ActionResult("run_shell", 0, True, output="done")
        self.assertIsNone(self._approve_with(_FakeEngine(result=res)))

    def test_a_real_success_passes_zero(self):
        res = _ae.ActionResult("run_shell", 0, True, output="done", returncode=0)
        self.assertEqual(self._approve_with(_FakeEngine(result=res)), 0)


# --------------------------------------------------------------------------- #
#  Wondering store + cycle: no invented code for probes that never ran         #
# --------------------------------------------------------------------------- #

class WonderingNeverRanHasNoCode(unittest.TestCase):
    SRC = REPO / "daemon" / "wondering_cycle.py"

    def test_no_literal_return_code_is_handed_to_the_store(self):
        """Every record_probe / unblock_from_card call passes a runtime value or None for rc,
        never a numeric literal (the 'no probe proposed', safety-refused and card-queued
        branches used rc=0 for probes that never executed)."""
        tree = ast.parse(self.SRC.read_text())
        offenders = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and getattr(node.func, "attr", "") in ("record_probe", "unblock_from_card"):
                for kw in node.keywords:
                    if kw.arg == "rc" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, int) \
                            and not isinstance(kw.value.value, bool):
                        offenders.append(f"line {node.lineno}: rc={kw.value.value!r}")
        self.assertEqual(offenders, [])

    def test_the_probe_log_line_formats_an_absent_code(self):
        """`%d` with None fails inside logging (the line is dropped, a traceback goes to stderr)."""
        src = self.SRC.read_text()
        self.assertIn('probe ran: `%s` (rc=%s, %d bytes stdout)', src)
        self.assertNotIn('(rc=%d,', src)

    def test_prior_probes_shown_to_the_model_never_print_none(self):
        import daemon.wondering_cycle as wc
        w = {"id": 1, "question": "q", "status": "active", "advance_count": 0}
        p = wc._probe_prompt(w, [{"cmd": "(no command proposed)", "learning": "x", "returncode": None}])
        self.assertNotIn("rc=None", p)
        self.assertIn("no exit code", p)

    def test_the_store_records_an_absent_code_as_null(self):
        with tempfile.TemporaryDirectory(prefix="r2_wstore_") as td:
            store = _w.Wonderings(Path(td) / "w.db")
            wid = store.add("is the disk ok?")
            pid = store.record_probe(wid, cmd="(no command proposed)", stdout="", stderr="", rc=None,
                                     learning="no probe proposed this cycle", evidence_tied=False, deferred=True)
            import sqlite3
            con = sqlite3.connect(Path(td) / "w.db")
            (rc,) = con.execute("SELECT returncode FROM wondering_probes WHERE id = ?", (pid,)).fetchone()
            con.close()
        self.assertIsNone(rc)

    def test_an_absent_code_is_never_read_as_success(self):
        # Empty output with rc==0 accepts only the no-output sentinel; with no code it must not.
        self.assertTrue(_w.validate_learning(_w.LEARNING_NO_OUTPUT, "", "", 0))
        self.assertFalse(_w.validate_learning(_w.LEARNING_NO_OUTPUT, "", "", None))


# --------------------------------------------------------------------------- #
#  ground truth probes and ToolRun                                             #
# --------------------------------------------------------------------------- #

class GroundTruthAndToolRun(unittest.TestCase):
    def test_ground_truth_exception_is_not_a_return_code(self):
        from core.turn_traces import ground_truth as gt
        with mock.patch.object(gt.subprocess, "run", side_effect=subprocess.TimeoutExpired("systemctl", 2)):
            rc, _out, err = gt._run(["systemctl", "is-active", "x"], timeout=2.0)
        self.assertIsNone(rc, "999 was invented for a process that returned nothing")
        with mock.patch.object(gt.subprocess, "run", side_effect=FileNotFoundError("no systemctl")):
            fact = gt.service_active("x")
        self.assertIs(fact.value, False)
        self.assertNotIn("999", fact.detail)

    def test_a_toolrun_that_never_ran_has_no_code(self):
        self.assertIsNone(_tl.ToolRun(cmd="x", skipped=True).returncode)

    def test_the_model_never_sees_an_absent_code_as_a_number(self):
        text = _tl.format_tool_results_for_model([_tl.ToolRun(cmd="sleep 9", stderr="[timeout after 3s]",
                                                                returncode=None)])
        self.assertIn("no exit code", text)
        self.assertNotIn("exit code: None", text)
        self.assertIn("exit code: 4", _tl.format_tool_results_for_model([_tl.ToolRun(cmd="x", returncode=4)]))


# --------------------------------------------------------------------------- #
#  The 11 legacy rows with an invented rc=0: annotated, never rewritten        #
# --------------------------------------------------------------------------- #

class LegacySyntheticRcRows(unittest.TestCase):
    ANNOTATION = REPO / "docs" / "provenance" / "wondering_legacy_synthetic_rc_2026-10-01.json"
    ANNOTATION_SHA256 = "75740dd51476de5bfca4409eaa0817215096d60343352d6eb8e2e2687fa5cb43"
    IDS = [3, 5, 7, 8, 10, 11, 12, 24, 25, 26, 27]

    def setUp(self):
        import hashlib
        self.rec = json.loads(self.ANNOTATION.read_text())
        self.sha = hashlib.sha256(self.ANNOTATION.read_bytes()).hexdigest()

    def test_the_annotation_is_the_pinned_one(self):
        self.assertEqual(self.sha, self.ANNOTATION_SHA256)
        self.assertEqual(self.rec["standing"], "LEGACY_SYNTHETIC_EXIT_CODE_NOT_OS_RETURN")
        self.assertEqual([r["probe_id"] for r in self.rec["rows"]], self.IDS)

    def test_the_annotation_binds_the_exact_stored_rows_unchanged(self):
        """Read-only: every bound row still holds its original bytes (stored rc=0 preserved)."""
        import hashlib
        import sqlite3
        db = REPO / "memory" / "wonderings.db"
        if not db.exists():
            self.skipTest("live wonderings store not present in this checkout")
        before = (db.stat().st_size, db.stat().st_mtime_ns)
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        con.row_factory = sqlite3.Row
        try:
            for bound in self.rec["rows"]:
                row = con.execute("SELECT * FROM wondering_probes WHERE id = ?", (bound["probe_id"],)).fetchone()
                self.assertIsNotNone(row, bound["probe_id"])
                canon = json.dumps(dict(row), sort_keys=True, ensure_ascii=False).encode()
                self.assertEqual(hashlib.sha256(canon).hexdigest(), bound["row_canonical_sha256"])
                self.assertEqual(row["returncode"], 0, "the stored legacy bytes must stay as they were")
        finally:
            con.close()
        self.assertEqual((db.stat().st_size, db.stat().st_mtime_ns), before)

    def test_maez_is_never_shown_a_legacy_row_as_genuine_rc0(self):
        import daemon.wondering_cycle as wc
        w = {"id": 8, "question": "q", "status": "active", "advance_count": 3}
        prior = [{"id": 25, "cmd": "(no command proposed)", "learning": "no probe proposed this cycle", "returncode": 0},
                 {"id": 9999, "cmd": "uptime", "learning": "up 3 days", "returncode": 0}]
        prompt = wc._probe_prompt(w, prior)
        legacy_line = next(x for x in prompt.splitlines() if "(no command proposed)" in x)
        real_line = next(x for x in prompt.splitlines() if "`uptime`" in x)
        self.assertIn("no trusted OS exit code", legacy_line)
        self.assertNotIn("rc=0", legacy_line)
        self.assertIn("rc=0", real_line, "a genuine rc=0 must still render as rc=0")
        self.assertEqual(wc._legacy_synthetic_rc_probe_ids(), frozenset(self.IDS))


if __name__ == "__main__":
    unittest.main()
