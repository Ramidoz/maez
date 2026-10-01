# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""R2b: one execution's channel answer can never be attached to another execution.

Before R2b, ActionEngine kept the executed process's answer in INSTANCE attributes
(`_last_shell_result` = {returncode, stdout, stderr}; `_last_state_transition` = WC3 pre/post)
that `_execute_action` reset, the primitives filled, and `_receipt` / ActionResult read. The
daemon shares one engine across threads with no lock, so two overlapping executions could read
each other's answer.

The overlap is forced deterministically: a hook on `_log_action` (which runs after the primitive
returns and before the receipt is written) holds execution A until execution B has completed.
A randomized stress run then checks many concurrent executions.

Every sink is redirected; the live stores are witnessed unchanged.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import random
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import consequence_memory as _cm
from core.actions import action_engine as _ae

REPO = Path(__file__).resolve().parent.parent
LIVE_STORES = [REPO / p for p in (
    "memory/consequence_memory.db", "memory/audit_log.db", "memory/pending_cards.db",
    "memory/action_trust.db", "memory/quality.db", "memory/wonderings.db",
    "logs/execution_receipts.jsonl", "logs/actions.log", "logs/covenant.log",
)]
WAIT = 10.0  # seconds; a deadlock fails the test instead of hanging it


def _stat(paths):
    out = {}
    for p in paths:
        try:
            st = p.stat()
            out[str(p)] = (st.st_size, st.st_mtime_ns)
        except FileNotFoundError:
            out[str(p)] = None
    return out


def _sha(text):
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


class _Isolated(unittest.TestCase):
    def setUp(self):
        before = _stat(LIVE_STORES)
        self.addCleanup(lambda: self.assertEqual(_stat(LIVE_STORES), before, "a live store was touched"))
        td = tempfile.TemporaryDirectory(prefix="r2b_")
        self.addCleanup(td.cleanup)
        self.td = Path(td.name)
        self.receipts = self.td / "execution_receipts.jsonl"
        self.scripts = {}          # cmd -> (returncode | Exception, stdout, stderr, gate)
        self.entered = {}          # cmd -> Event set when that command's process has started
        for p in (
            mock.patch.dict(os.environ, {"MAEZ_EXECUTION_RECEIPTS_LOG": str(self.receipts),
                                         "MAEZ_PROVENANCE_CLASS": "test"}),
            mock.patch.object(_cm, "DB_PATH", self.td / "consequence_memory.db"),
            mock.patch.object(_ae, "_quality_tracker", mock.MagicMock()),
            mock.patch.object(_ae, "_trust_tracker", mock.MagicMock()),
            mock.patch.object(_ae.action_logger, "handlers", [logging.FileHandler(self.td / "actions.log")]),
            mock.patch.object(_ae._covenant_logger, "handlers", [logging.FileHandler(self.td / "covenant.log")]),
            # Named seam: the engine's S7 invocation gate refuses undeterminable work before execution.
            mock.patch.object(_ae.ActionEngine, "_s7_invocation_gate", lambda self, *a, **k: None),
            mock.patch.object(_ae.subprocess, "run", side_effect=self._fake_run),
        ):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(lambda: [h.close() for h in _ae.action_logger.handlers + _ae._covenant_logger.handlers])
        self.engine = _ae.ActionEngine()   # ONE engine shared by every thread, as in the daemon

    def _fake_run(self, argv, *a, **k):
        cmd = argv[-1]
        result, out, err, gate = self.scripts[cmd]
        self.entered[cmd].set()
        if gate is not None:
            self.assertTrue(gate.wait(WAIT), f"gate for {cmd!r} never opened")
        if isinstance(result, BaseException):
            raise result
        return subprocess.CompletedProcess(argv, result, stdout=out, stderr=err)

    def script(self, cmd, result, out="", err="", gate=None):
        self.scripts[cmd] = (result, out, err, gate)
        self.entered[cmd] = threading.Event()

    def receipt_for(self, root):
        rows = [json.loads(x) for x in self.receipts.read_text().splitlines() if x.strip()]
        mine = [r for r in rows if r["execution_root_id"] == root]
        self.assertEqual(len(mine), 1, f"expected one receipt for {root}")
        return mine[0]

    def run_in_thread(self, fn):
        box = {}

        def target():
            try:
                box["result"] = fn()
            except BaseException as e:  # surfaced by the caller
                box["error"] = e
        t = threading.Thread(target=target)
        t.start()
        return t, box

    def hold_after_primitive(self, *, who, until):
        """Hold the execution whose params match `who` inside _log_action (after its primitive
        returned, before its ActionResult/receipt are built) until `until` is set."""
        real = _ae.ActionEngine._log_action
        held = threading.Event()

        def hooked(eng, tier, action, reasoning, params, *rest, **kw):
            if params == who:
                held.set()
                self.assertTrue(until.wait(WAIT), "the overlapping execution never finished")
            return real(eng, tier, action, reasoning, params, *rest, **kw)
        p = mock.patch.object(_ae.ActionEngine, "_log_action", hooked)
        p.start()
        self.addCleanup(p.stop)
        return held


class OverlappingExecutionsKeepTheirOwnAnswer(_Isolated):
    def test_two_real_exit_codes_are_never_crossed(self):
        """A exits 0 and is held after its primitive returns; B exits 7 and completes meanwhile."""
        self.script("cmd_a", 0, out="answer from A\n")
        self.script("cmd_b", 7, err="answer from B\n")
        b_done = threading.Event()
        a_held = self.hold_after_primitive(who={"cmd": "cmd_a"}, until=b_done)

        ta, a = self.run_in_thread(lambda: self.engine._execute_action("run_shell", {"cmd": "cmd_a"}, "r2b", tier=0))
        self.assertTrue(a_held.wait(WAIT), "A never reached its hold")
        b = self.engine._execute_action("run_shell", {"cmd": "cmd_b"}, "r2b", tier=0)
        b_done.set()
        ta.join(WAIT)
        self.assertNotIn("error", a)
        ra = a["result"]
        self.assertEqual((ra.success, ra.returncode), (True, 0), "A must keep its own exit code")
        self.assertEqual((b.success, b.returncode), (False, 7))
        rec_a, rec_b = self.receipt_for(ra.execution_root_id), self.receipt_for(b.execution_root_id)
        self.assertEqual(rec_a["returncode"], 0)
        self.assertEqual(rec_a["stdout_sha256"], _sha("answer from A\n"), "A's receipt must hash A's own output")
        self.assertEqual(rec_b["returncode"], 7)
        self.assertEqual(rec_b["stderr_sha256"], _sha("answer from B\n"))

    def test_a_no_exit_code_outcome_never_inherits_a_code(self):
        """A times out (no exit code) only after B has run and exited 9."""
        b_done = threading.Event()
        self.script("cmd_slow", subprocess.TimeoutExpired("bash", 1), gate=b_done)
        self.script("cmd_fast", 9, err="fast\n")
        ta, a = self.run_in_thread(lambda: self.engine._execute_action("run_shell", {"cmd": "cmd_slow"}, "r2b", tier=0))
        self.assertTrue(self.entered["cmd_slow"].wait(WAIT), "A never started its process")
        b = self.engine._execute_action("run_shell", {"cmd": "cmd_fast"}, "r2b", tier=0)
        b_done.set()
        ta.join(WAIT)
        ra = a["result"]
        self.assertIs(ra.success, False)
        self.assertIsNone(ra.returncode)
        rec_a = self.receipt_for(ra.execution_root_id)
        self.assertIsNone(rec_a["returncode"], "a timed-out execution inherited another execution's code")
        self.assertNotEqual(rec_a.get("stderr_sha256"), _sha("fast\n"), "A's receipt carries B's stderr")
        self.assertEqual(self.receipt_for(b.execution_root_id)["returncode"], 9)

    def test_a_write_keeps_its_own_state_transition(self):
        """A writes a file and is held; B (a shell command) completes meanwhile."""
        home_tmp = Path(tempfile.mkdtemp(prefix=".r2b_write_", dir=str(Path.home())))
        self.addCleanup(lambda: __import__("shutil").rmtree(home_tmp, ignore_errors=True))
        target = home_tmp / "note.txt"
        self.script("cmd_b", 4, err="b\n")
        b_done = threading.Event()
        params_a = {"path": str(target), "content": "written by A"}
        a_held = self.hold_after_primitive(who=params_a, until=b_done)
        with mock.patch.object(_ae.ActionEngine, "_backup_file", lambda self, p: None):
            ta, a = self.run_in_thread(lambda: self.engine._execute_action("write_any_file", dict(params_a), "r2b", tier=0))
            self.assertTrue(a_held.wait(WAIT), "A never reached its hold")
            b = self.engine._execute_action("run_shell", {"cmd": "cmd_b"}, "r2b", tier=0)
            b_done.set()
            ta.join(WAIT)
        ra = a["result"]
        self.assertIs(ra.success, True, ra.error)
        self.assertIsNone(ra.returncode, "a file write ran no process")
        rec_a = self.receipt_for(ra.execution_root_id)
        st = rec_a["state_transition"]
        self.assertIsNotNone(st, "A's write lost its own state transition")
        self.assertEqual(st["target_path"], str(target.resolve()))
        self.assertEqual(st["post_sha256"], hashlib.sha256(b"written by A").hexdigest())
        self.assertIsNone(rec_a["returncode"], "the write's receipt inherited a shell code")
        rec_b = self.receipt_for(b.execution_root_id)
        self.assertIsNone(rec_b["state_transition"], "B's receipt inherited A's state transition")
        self.assertEqual(rec_b["returncode"], 4)


    def _home_dir(self):
        d = Path(tempfile.mkdtemp(prefix=".r2b_write_", dir=str(Path.home())))
        self.addCleanup(lambda: __import__("shutil").rmtree(d, ignore_errors=True))
        return d

    def test_two_overlapping_writes_keep_their_own_transitions(self):
        d = self._home_dir()
        pa = {"path": str(d / "a.txt"), "content": "AAAA"}
        pb = {"path": str(d / "b.txt"), "content": "BB"}
        b_done = threading.Event()
        a_held = self.hold_after_primitive(who=pa, until=b_done)
        with mock.patch.object(_ae.ActionEngine, "_backup_file", lambda self, p: None):
            ta, a = self.run_in_thread(lambda: self.engine._execute_action("write_any_file", dict(pa), "r2b", tier=0))
            self.assertTrue(a_held.wait(WAIT), "A never reached its hold")
            b = self.engine._execute_action("write_any_file", dict(pb), "r2b", tier=0)
            b_done.set()
            ta.join(WAIT)
        sa = self.receipt_for(a["result"].execution_root_id)["state_transition"]
        sb = self.receipt_for(b.execution_root_id)["state_transition"]
        self.assertEqual((sa["target_path"], sa["post_sha256"]),
                         (str(Path(pa["path"]).resolve()), hashlib.sha256(b"AAAA").hexdigest()))
        self.assertEqual((sb["target_path"], sb["post_sha256"]),
                         (str(Path(pb["path"]).resolve()), hashlib.sha256(b"BB").hexdigest()))

    def test_a_shell_success_never_inherits_a_write_transition(self):
        """B (a successful shell command) completes while A's write is held."""
        d = self._home_dir()
        pa = {"path": str(d / "a.txt"), "content": "AAAA"}
        self.script("cmd_ok", 0, out="fine\n")
        b_done = threading.Event()
        a_held = self.hold_after_primitive(who=pa, until=b_done)
        with mock.patch.object(_ae.ActionEngine, "_backup_file", lambda self, p: None):
            ta, a = self.run_in_thread(lambda: self.engine._execute_action("write_any_file", dict(pa), "r2b", tier=0))
            self.assertTrue(a_held.wait(WAIT), "A never reached its hold")
            b = self.engine._execute_action("run_shell", {"cmd": "cmd_ok"}, "r2b", tier=0)
            b_done.set()
            ta.join(WAIT)
        rec_b = self.receipt_for(b.execution_root_id)
        self.assertIsNone(rec_b["state_transition"], "the shell command's receipt carries A's write")
        self.assertEqual(rec_b["returncode"], 0)
        self.assertIsNotNone(self.receipt_for(a["result"].execution_root_id)["state_transition"])


class DetectorCrashKeepsTheRealChannel(_Isolated):
    """The process runs and returns; THEN the post-execution failure detector raises. The process
    did produce an exit code and output, so they stay on the record; the detector's exception is
    the reason the action failed. Never 'no exit code' for a process that returned one."""

    def _detector_raises(self):
        from core.actions import shell_failure_detector as sfd
        p = mock.patch.object(sfd, "detect_failures_in_output", side_effect=RuntimeError("detector broke"))
        p.start()
        self.addCleanup(p.stop)

    def test_the_real_channel_survives_a_detector_crash(self):
        self._detector_raises()
        self.script("ran_fine", 0, out="hello from the process\n", err="a warning\n")
        r = self.engine._execute_action("run_shell", {"cmd": "ran_fine"}, "r2b", tier=0)
        self.assertIs(r.success, False, "the action failed: its detector raised")
        self.assertEqual(r.returncode, 0, "the process returned 0; that is not 'no exit code'")
        self.assertIn("detector broke", r.error)
        self.assertIn("failure detector", r.failure_reason)
        rec = self.receipt_for(r.execution_root_id)
        self.assertEqual(rec["returncode"], 0)
        self.assertEqual(rec["stdout_sha256"], _sha("hello from the process\n"))
        self.assertEqual(rec["stderr_sha256"], _sha("a warning\n"))
        self.assertEqual(rec["stdout_chars"], len("hello from the process\n"))
        self.assertEqual(rec["stderr_chars"], len("a warning\n"))
        self.assertIn("hello from the process", rec["stdout_excerpt"])
        self.assertIs(rec["execution_started"], True)
        self.assertEqual(rec["result_status"], "runtime_error")
        self.assertIn("detector broke", rec["failure_reason"])
        self.assertIn("exit=0", rec["failure_reason"])

    def test_inverse_no_os_result_still_has_no_code(self):
        """Controls: when execution itself never produced an OS result, the code stays None."""
        self._detector_raises()   # never reached: no process result exists to inspect
        self.script("never_started", OSError("bash missing"))
        self.script("timed_out", subprocess.TimeoutExpired("bash", 1))
        for cmd in ("never_started", "timed_out"):
            r = self.engine._execute_action("run_shell", {"cmd": cmd}, "r2b", tier=0)
            rec = self.receipt_for(r.execution_root_id)
            self.assertIs(r.success, False, cmd)
            self.assertIsNone(r.returncode, cmd)
            self.assertIsNone(rec["returncode"], cmd)
            self.assertNotIn("detector", rec["failure_reason"], cmd)

    def test_a_detector_crash_never_borrows_another_executions_channel(self):
        """A's detector crashes only after B (exit 6) has completed; A keeps its own 0."""
        from core.actions import shell_failure_detector as sfd
        real = sfd.detect_failures_in_output
        b_done, a_in_detector = threading.Event(), threading.Event()

        def detector(*, stdout, stderr, returncode, cmd):
            if cmd == "cmd_a":
                a_in_detector.set()
                self.assertTrue(b_done.wait(WAIT))
                raise RuntimeError("detector broke for A")
            return real(stdout=stdout, stderr=stderr, returncode=returncode, cmd=cmd)
        p = mock.patch.object(sfd, "detect_failures_in_output", side_effect=detector)
        p.start()
        self.addCleanup(p.stop)
        self.script("cmd_a", 0, out="A out\n")
        self.script("cmd_b", 6, err="B err\n")
        ta, a = self.run_in_thread(lambda: self.engine._execute_action("run_shell", {"cmd": "cmd_a"}, "r2b", tier=0))
        self.assertTrue(a_in_detector.wait(WAIT))
        b = self.engine._execute_action("run_shell", {"cmd": "cmd_b"}, "r2b", tier=0)
        b_done.set()
        ta.join(WAIT)
        ra = a["result"]
        rec_a = self.receipt_for(ra.execution_root_id)
        self.assertEqual((ra.returncode, rec_a["returncode"], rec_a["stdout_sha256"]), (0, 0, _sha("A out\n")))
        self.assertEqual(self.receipt_for(b.execution_root_id)["returncode"], 6)


class ConcurrencyStress(_Isolated):
    def test_many_concurrent_executions_each_keep_their_own_answer(self):
        rng = random.Random(20261001)
        n = 64
        plan = {}
        for i in range(n):
            kind = rng.choice(["ok", "fail", "timeout", "detected"])
            cmd = f"cmd_{i}"
            if kind == "ok":
                plan[cmd] = (0, f"out {i}\n", "", 0)
            elif kind == "fail":
                code = rng.randint(1, 120)
                plan[cmd] = (code, "", f"err {i}\n", code)
            elif kind == "timeout":
                plan[cmd] = (subprocess.TimeoutExpired("bash", 1), "", "", None)
            else:
                plan[cmd] = (0, "", f"bash: line 1: tool{i}: command not found\n", 0)
            self.script(cmd, plan[cmd][0], out=plan[cmd][1], err=plan[cmd][2])
        real_run = self._fake_run

        def jittered(argv, *a, **k):
            time.sleep(rng.random() * 0.004)
            return real_run(argv, *a, **k)
        real_log = _ae.ActionEngine._log_action

        def jittered_log(*a, **k):
            time.sleep(0.002)
            return real_log(*a, **k)
        with mock.patch.object(_ae.subprocess, "run", side_effect=jittered), \
             mock.patch.object(_ae.ActionEngine, "_log_action", jittered_log):
            results = {}
            start = threading.Barrier(n)

            def go(cmd):
                start.wait(WAIT)
                results[cmd] = self.engine._execute_action("run_shell", {"cmd": cmd}, "r2b", tier=0)
            threads = [threading.Thread(target=go, args=(c,)) for c in plan]
            for t in threads:
                t.start()
            for t in threads:
                t.join(WAIT * 3)
        crossed = []
        for cmd, (_res, out, err, expected) in plan.items():
            r = results[cmd]
            rec = self.receipt_for(r.execution_root_id)
            if r.returncode != expected or rec["returncode"] != expected or r.returncode != rec["returncode"]:
                crossed.append((cmd, expected, r.returncode, rec["returncode"]))
            elif expected is not None and (rec["stdout_sha256"] != _sha(out) or rec["stderr_sha256"] != _sha(err)):
                crossed.append((cmd, "output hashes", rec["stdout_sha256"][:8], rec["stderr_sha256"][:8]))
        self.assertEqual(crossed, [], f"{len(crossed)} of {n} executions carried another execution's answer")


class SequentialBehaviourUnchanged(_Isolated):
    def test_sequential_outcomes(self):
        self.script("ok", 0, out="fine\n")
        self.script("bad", 3, err="boom\n")
        self.script("det", 0, err="bash: line 1: nope: command not found\n")
        self.script("slow", subprocess.TimeoutExpired("bash", 1))
        expect = {"ok": (True, 0, "success", True), "bad": (False, 3, "runtime_error", False),
                  "det": (False, 0, "runtime_error", False), "slow": (False, None, "runtime_error", False)}
        for cmd, (succ, code, status, completed) in expect.items():
            r = self.engine._execute_action("run_shell", {"cmd": cmd}, "r2b", tier=0)
            rec = self.receipt_for(r.execution_root_id)
            self.assertEqual((r.success, r.returncode), (succ, code), cmd)
            self.assertEqual((rec["returncode"], rec["result_status"], rec["execution_completed"]),
                             (code, status, completed), cmd)
        # a refusal (covenant) ran nothing and has no code
        r = self.engine._execute_action("run_shell", {"cmd": "systemctl stop llama-server"}, "r2b", tier=0)
        self.assertIs(r.success, False)
        self.assertIsNone(r.returncode)
        self.assertIsNone(self.receipt_for(r.execution_root_id)["returncode"])
        # a non-shell action after a shell action carries no code
        r = self.engine._execute_action("read_file", {"path": str(Path(__file__).resolve())}, "r2b", tier=0)
        self.assertIsNone(r.returncode)
        self.assertIsNone(self.receipt_for(r.execution_root_id)["returncode"])

    def test_the_engine_holds_no_per_execution_side_state(self):
        self.script("ok", 0, out="fine\n")
        self.engine._execute_action("run_shell", {"cmd": "ok"}, "r2b", tier=0)
        for name in ("_last_shell_result", "_last_state_transition"):
            self.assertFalse(hasattr(self.engine, name), f"shared per-execution attribute {name} still exists")


if __name__ == "__main__":
    unittest.main()
