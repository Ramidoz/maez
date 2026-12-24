# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Stage 1 transition shadow — through the real ActionEngine (T1–T3, T8, T10, T11, T13).

The only production hooks are ActionEngine._execute_action (frame, before the gates) and
ActionEngine._receipt (outcome, after the receipt is appended). Every sink is a temp path;
live stores are witnessed unchanged. The S7 invocation gate is stubbed (as in R5/R5b) so
the engine's other branches are reachable; one test keeps it real.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from core import consequence_memory as _cm  # noqa: E402
from core.actions import action_engine as _ae  # noqa: E402
from core.transitions import hooks as hk  # noqa: E402
from core.transitions import projection as pj  # noqa: E402
from core.transitions import schema as sc  # noqa: E402
from core.transitions import store as st  # noqa: E402

LIVE = [REPO / p for p in ("memory/transition_shadow.db", "memory/transition_shadow.db-losses.jsonl", "memory/consequence_memory.db", "memory/quality.db",
                           "memory/action_trust.db", "logs/execution_receipts.jsonl", "logs/actions.log",
                           "logs/covenant.log")]


def _stat(paths):
    return {str(p): ((p.stat().st_size, p.stat().st_mtime_ns) if p.exists() else None) for p in paths}


def _cp(rc, out="ok\n", err=""):
    return subprocess.CompletedProcess(["bash"], rc, out, err)


class _Engine(unittest.TestCase):
    FLAG = "1"
    REAL_S7 = False

    def setUp(self):
        before = _stat(LIVE)
        self.addCleanup(lambda: self.assertEqual(_stat(LIVE), before, "a live store was touched"))
        td = tempfile.TemporaryDirectory(prefix="tse_")
        self.addCleanup(td.cleanup)
        self.td = Path(td.name)
        self.db = self.td / "transition_shadow.db"
        self.receipts = self.td / "execution_receipts.jsonl"
        self.events = []
        patches = [
            mock.patch.dict(os.environ, {"MAEZ_EXECUTION_RECEIPTS_LOG": str(self.receipts),
                                         "MAEZ_PROVENANCE_CLASS": "test", hk.FLAG_ENV: self.FLAG,
                                         st.DB_PATH_ENV: str(self.td / "never.db")}),
            mock.patch.object(st, "_LIVE_SINK", self.db),
            mock.patch.object(_cm, "DB_PATH", self.td / "consequence_memory.db"),
            mock.patch.object(_ae, "_quality_tracker", mock.MagicMock()),
            mock.patch.object(_ae, "_trust_tracker", mock.MagicMock()),
            mock.patch.object(_ae.action_logger, "handlers", [logging.FileHandler(self.td / "actions.log")]),
            mock.patch.object(_ae._covenant_logger, "handlers", [logging.FileHandler(self.td / "covenant.log")]),
        ]
        if not self.REAL_S7:
            patches.append(mock.patch.object(_ae.ActionEngine, "_s7_invocation_gate", self._gate))
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(lambda: [h.close() for h in _ae.action_logger.handlers + _ae._covenant_logger.handlers])
        hk.LOSSES.clear()
        self.engine = _ae.ActionEngine()

    def _gate(self, engine, *a, **k):
        self.events.append(("s7_gate", self.frames_now()))

    def frames_now(self):
        if not self.db.exists():
            return 0
        return sqlite3.connect(self.db).execute("SELECT COUNT(*) FROM atoms WHERE kind='decision_frame'").fetchone()[0]

    def atoms(self):
        return st.read_atoms(self.db) if self.db.exists() else []

    def receipt_lines(self):
        return self.receipts.read_text().splitlines() if self.receipts.exists() else []

    def run_shell(self, cmd="echo hi", **run):
        with mock.patch.object(_ae.subprocess, "run", **(run or {"return_value": _cp(0)})):
            return self.engine._execute_action("run_shell", {"cmd": cmd, "reason": "r"}, "my private reasoning", tier=0)

    def only(self, kind, r):
        (a,) = [x for x in self.atoms() if x["kind"] == kind and x["execution_root_id"] == r]
        return a


class FrameComesFirst(_Engine):
    """T1/I2: the frame exists before the gates, before the primitive, before the outcome."""

    def test_frame_precedes_gates_execution_and_outcome(self):
        mono_at_exec = []

        def fake_run(*a, **k):
            mono_at_exec.append((self.frames_now(), hk.time.monotonic_ns()))
            return _cp(0)
        r = self.run_shell(side_effect=fake_run)
        self.assertEqual(self.events, [("s7_gate", 1)], "the frame was written before the S7 gate ran")
        frame, outcome = self.only(sc.KIND_FRAME, r.execution_root_id), self.only(sc.KIND_OUTCOME, r.execution_root_id)
        (count_at_exec, exec_mono), = mono_at_exec
        self.assertEqual(count_at_exec, 1)
        self.assertLess(frame["recorded_mono_ns"], exec_mono)
        self.assertLess(exec_mono, outcome["recorded_mono_ns"])
        self.assertEqual(pj.project(self.atoms(), hk._process_instance())[r.execution_root_id]["status"], "WITNESSED")

    def test_frame_precedes_a_covenant_refusal(self):
        seen = []
        real = _ae.ActionEngine._covenant_gate

        def spy(engine, action, params):
            seen.append(self.frames_now())
            return real(engine, action, params)
        with mock.patch.object(_ae.ActionEngine, "_covenant_gate", spy):
            r = self.run_shell("rm -rf /home/rohit/maez/core")
        self.assertEqual(seen, [1])
        self.assertEqual(self.only(sc.KIND_OUTCOME, r.execution_root_id)["attempt_class"], "refused")

    def test_the_frame_learns_nothing_after_dispatch(self):
        r = self.run_shell(return_value=_cp(5, "secret-output", "secret-err"))
        f = self.only(sc.KIND_FRAME, r.execution_root_id)
        self.assertEqual(set(f), set(sc.FRAME_FIELDS))
        blob = json.dumps(f)
        for later in ("secret", "runtime_error", "returncode", "my private reasoning", "echo hi"):
            self.assertNotIn(later, blob)

    def test_the_frame_binds_the_root_turn_and_the_engine_fingerprint(self):
        from core.actions.action_identity import execution_fingerprint
        r = self.run_shell()
        f = self.only(sc.KIND_FRAME, r.execution_root_id)
        (row,) = [json.loads(x) for x in self.receipt_lines()]
        self.assertEqual(f["execution_root_id"], row["execution_root_id"])
        self.assertEqual(f["execution_fingerprint"], row["execution_fingerprint"])
        self.assertEqual(f["execution_fingerprint"], execution_fingerprint("run_shell", {"cmd": "echo hi", "reason": "r"}))
        self.assertEqual(f["turn_root_id"], row["turn_root_id"] or "unknown")


class RealS7GateStillFramesFirst(_Engine):
    REAL_S7 = True

    def test_an_s7_refusal_is_a_framed_attempt(self):
        r = self.run_shell()
        o = self.only(sc.KIND_OUTCOME, r.execution_root_id)
        self.assertEqual((o["attempt_class"], o["execution_started"]), ("refused", False))
        self.assertEqual(pj.project(self.atoms(), hk._process_instance())[r.execution_root_id]["status"],
                         "ATTEMPT_RESOLVED")


class OutcomeCases(_Engine):
    """Refusal, unavailable tool, dispatch failure, timeout, started-failed, success: all
    distinct, all copied from the receipt; the channel code is the receipt's own."""

    def outcome_of(self, r):
        o = self.only(sc.KIND_OUTCOME, r.execution_root_id)
        (row,) = [json.loads(x) for x in self.receipt_lines() if json.loads(x)["execution_root_id"] == r.execution_root_id]
        for k in ("authority_decision", "execution_started", "execution_completed", "result_status", "failure_phase",
                  "returncode", "output_sha256", "stdout_sha256", "stderr_sha256"):
            self.assertEqual(o[k], row[k], f"{k} must be copied verbatim from the receipt")
        line = next(x for x in self.receipt_lines() if json.loads(x)["execution_root_id"] == r.execution_root_id)
        self.assertEqual(o["source_sha256"], sc.hashlib.sha256((line + "\n").encode()).hexdigest(),
                         "source_sha256 is the exact receipt line written")
        return o

    def test_every_case_is_distinguishable(self):
        cases = {
            "completed_reported_success": self.run_shell(return_value=_cp(0)),
            "refused_in_handler": self.engine._execute_action("write_any_file", {"path": "/tmp/outside-home.txt", "content": "x"}, "r", tier=0),
            "started_failed": self.run_shell("false", return_value=_cp(3, "")),
            "timed_out": self.run_shell("sleep 9", side_effect=subprocess.TimeoutExpired("bash", 1)),
            "unavailable_tool": self.engine._execute_action("no_such_action", {}, "r", tier=0),
            "dispatch_mismatch": self.engine._execute_action("run_shell", {"cmd": "x", "bogus": 1}, "r", tier=0),
            "refused": self.run_shell("rm -rf /home/rohit/maez/core"),
        }
        pi = hk._process_instance()
        proj = pj.project(self.atoms(), pi)
        want_status = {"completed_reported_success": "WITNESSED", "refused_in_handler": "ATTEMPT_RESOLVED", "started_failed": "WITNESSED", "timed_out": "WITNESSED",
                       "unavailable_tool": "ATTEMPT_RESOLVED", "dispatch_mismatch": "ATTEMPT_RESOLVED",
                       "refused": "ATTEMPT_RESOLVED"}
        for cls, r in cases.items():
            with self.subTest(cls=cls):
                o = self.outcome_of(r)
                self.assertEqual(o["attempt_class"], cls)
                self.assertEqual(proj[r.execution_root_id]["status"], want_status[cls])
        self.assertEqual(self.outcome_of(cases["started_failed"])["returncode"], 3)
        self.assertEqual(self.outcome_of(cases["started_failed"])["returncode_origin"], "channel")
        self.assertIsNone(self.outcome_of(cases["timed_out"])["returncode"], "a timeout returned no code")
        self.assertEqual(self.outcome_of(cases["timed_out"])["raised_exception"]["class"], "subprocess.TimeoutExpired")

    def test_no_exception_message_or_command_text_reaches_an_outcome(self):
        r = self.run_shell("sleep 9 --token=SECRET123",
                           side_effect=subprocess.TimeoutExpired("bash -c 'sleep 9 --token=SECRET123'", 1))
        o = self.only(sc.KIND_OUTCOME, r.execution_root_id)
        self.assertEqual(o["attempt_class"], "timed_out")
        self.assertEqual(set(o["raised_exception"]), {"class", "cause_class", "timeout_family", "origin"})
        raw = "".join(x[0] for x in sqlite3.connect(self.db).execute("SELECT content FROM atoms"))
        self.assertNotIn("SECRET123", raw)
        self.assertNotIn("timed out after", raw)

    def test_a_refusal_inside_a_handler_is_kept_apart_from_a_gate_refusal(self):
        r = self.engine._execute_action("write_any_file", {"path": "/tmp/outside-home.txt", "content": "x"}, "r", tier=0)
        o = self.only(sc.KIND_OUTCOME, r.execution_root_id)
        self.assertEqual((o["attempt_class"], o["execution_started"], o["authority_decision"]),
                         ("refused_in_handler", True, "refused"))
        self.assertFalse(Path("/tmp/outside-home.txt").exists())

    def test_a_post_execution_failure_is_not_called_a_timeout(self):
        """The process returned 0; only post-processing raised (whatever its cause)."""
        cause = subprocess.TimeoutExpired("bash", 1)

        def raise_like_the_engine(*a, **k):                  # action_engine: raise PostExecutionError(...) from det_exc
            from core.actions.os_witness import ProcessChannelWitness
            ch = ProcessChannelWitness.from_completed_process(_cp(0, "", ""), substrate="run_shell")
            raise _ae.PostExecutionError("detector", cause, ch) from cause
        with mock.patch.object(_ae.ActionEngine, "_do_run_shell", side_effect=raise_like_the_engine, autospec=True):
            r = self.engine._execute_action("run_shell", {"cmd": "x", "reason": "r"}, "r", tier=0)
        o = self.only(sc.KIND_OUTCOME, r.execution_root_id)
        self.assertEqual((o["attempt_class"], o["returncode"], o["returncode_origin"]), ("post_execution_failed", 0, "channel"))

    def test_an_unknown_action_hashes_identically_on_both_sides(self):
        for name in ("call_mom_about_her_diagnosis", "please do the thing", "run_shell\n", None, ""):
            with self.subTest(name=name):
                r = self.engine._execute_action(name, {}, "r", tier=0)
                f, o = self.only(sc.KIND_FRAME, r.execution_root_id), self.only(sc.KIND_OUTCOME, r.execution_root_id)
                self.assertTrue(f["action"].startswith("sha256:"))
                self.assertEqual(f["action"], o["action"])
                self.assertNotIn("mom", json.dumps(f) + json.dumps(o))
                self.assertEqual(pj.project(self.atoms(), hk._process_instance())[r.execution_root_id]["status"],
                                 "ATTEMPT_RESOLVED")

    def test_an_unpersisted_receipt_loss_names_no_foreign_exception(self):
        with mock.patch.object(_ae, "_record_execution_receipt", return_value=False):
            r = self.run_shell("false", return_value=_cp(3, ""))
        (line,) = [json.loads(x) for x in st.losses_path(self.db).read_text().splitlines()]
        self.assertEqual((line["what"], line["execution_root_id"], line["error_class"]),
                         ("channel_outcome_receipt_not_persisted", r.execution_root_id, None))

    def test_a_success_never_inherits_an_outer_exception(self):
        try:
            raise KeyError("outer caller's exception")
        except KeyError:
            r = self.run_shell()
        self.assertIsNone(self.only(sc.KIND_OUTCOME, r.execution_root_id)["raised_exception"])

    def test_cancellation_mid_execution_leaves_the_frame_unresolved_never_an_outcome(self):
        with self.assertRaises(KeyboardInterrupt):
            self.run_shell(side_effect=KeyboardInterrupt())
        (f,) = self.atoms()
        self.assertEqual(f["kind"], sc.KIND_FRAME)
        self.assertEqual(self.receipt_lines(), [])
        self.assertEqual(pj.project(self.atoms(), hk._process_instance())[f["execution_root_id"]]["status"], "FRAMED")
        self.assertEqual(pj.project(self.atoms(), "restarted:1")[f["execution_root_id"]]["status"], "UNRESOLVED")

    def test_a_queued_entry_cancelled_before_dispatch_is_never_framed(self):
        rid = self.engine.queue_action("run_shell", {"cmd": "echo hi", "reason": "r"}, "r", tier=1)
        self.engine.cancel_pending(rid)
        self.assertEqual(self.atoms(), [])


class ExecutionBoundary(_Engine):
    """Owner amendment A2: lived_witnessed only when the effectful primitive genuinely began;
    a refusal before its boundary (even inside the handler) is attempt_only."""

    def standing(self, r):
        """(status, standing) asserted first so a semantic regression shows as such, then the boundary."""
        p = pj.project(self.atoms(), hk._process_instance())[r.execution_root_id]
        (j,) = [a for a in self.atoms() if a["kind"] == sc.KIND_JOIN and a["execution_root_id"] == r.execution_root_id]
        o = self.only(sc.KIND_OUTCOME, r.execution_root_id)
        return p["status"], j["standing"], o.get("execution_boundary")

    def assertStanding(self, r, status, standing, boundary):
        got = self.standing(r)
        self.assertEqual(got[:2], (status, standing), f"standing (boundary field {got[2]!r})")
        self.assertEqual(got[2], boundary)

    def test_handler_entered_then_guard_refusal_is_attempt_only(self):
        r = self.engine._execute_action("write_any_file", {"path": "/tmp/outside-home.txt", "content": "x"}, "r", tier=0)
        self.assertTrue(r.execution_started, "the receipt says the handler was entered")
        self.assertStanding(r, "ATTEMPT_RESOLVED", "attempt_only", "none")

    def test_process_started_then_exit_failure_is_lived_witnessed(self):
        r = self.run_shell("false", return_value=_cp(3, ""))
        self.assertStanding(r, "WITNESSED", "lived_witnessed", "process_returncode")

    def test_process_started_then_post_processing_failure_is_lived_witnessed(self):
        cause = RuntimeError("detector broke")

        def raise_like_the_engine(*a, **k):
            from core.actions.os_witness import ProcessChannelWitness
            ch = ProcessChannelWitness.from_completed_process(_cp(0, "ok", ""), substrate="run_shell")
            raise _ae.PostExecutionError("detector", cause, ch) from cause
        with mock.patch.object(_ae.ActionEngine, "_do_run_shell", side_effect=raise_like_the_engine, autospec=True):
            r = self.engine._execute_action("run_shell", {"cmd": "x", "reason": "r"}, "r", tier=0)
        self.assertEqual(self.only(sc.KIND_OUTCOME, r.execution_root_id)["attempt_class"], "post_execution_failed")
        self.assertStanding(r, "WITNESSED", "lived_witnessed", "process_returncode")

    def test_dispatch_rejection_without_primitive_execution_is_attempt_only(self):
        for r in (self.engine._execute_action("run_shell", {"cmd": "x", "bogus": 1}, "r", tier=0),
                  self.engine._execute_action("no_such_action", {}, "r", tier=0)):
            with self.subTest(r=r.result_status):
                self.assertStanding(r, "ATTEMPT_RESOLVED", "attempt_only", "none")

    def test_a_process_timeout_is_lived_witnessed(self):
        r = self.run_shell("sleep 9", side_effect=subprocess.TimeoutExpired("bash", 1))
        self.assertStanding(r, "WITNESSED", "lived_witnessed", "process_timeout")

    def test_a_started_handler_with_no_channel_evidence_is_attempt_only(self):
        for exc in (OSError("bash missing"), TimeoutError("not a process timeout")):
            with self.subTest(exc=type(exc).__name__):
                r = self.run_shell(side_effect=exc)
                self.assertTrue(r.execution_started)
                self.assertStanding(r, "ATTEMPT_RESOLVED", "attempt_only", "none")

    def test_a_gate_refusal_is_attempt_only(self):
        r = self.run_shell("rm -rf /home/rohit/maez/core")
        self.assertStanding(r, "ATTEMPT_RESOLVED", "attempt_only", "none")

    def test_a_spawned_process_that_exits_zero_is_lived_witnessed(self):
        r = self.run_shell(return_value=_cp(0))
        self.assertStanding(r, "WITNESSED", "lived_witnessed", "process_returncode")

    def test_a_handler_that_returns_a_refusal_string_is_attempt_only(self):
        """A normal return is not boundary evidence: these return without doing the effect."""
        spawned = []
        with mock.patch.object(_ae.subprocess, "run", side_effect=lambda *a, **k: spawned.append(a) or _cp(0)):
            cases = [self.engine._execute_action("run_shell", {"cmd": "", "reason": "r"}, "r", tier=0),
                     self.engine._execute_action("read_file", {"path": "/home/rohit/definitely-missing-x.txt"}, "r", tier=0),
                     self.engine._execute_action("fetch_url", {"url": ""}, "r", tier=0)]
        self.assertEqual(spawned, [])
        for r in cases:
            with self.subTest(action=self.only(sc.KIND_OUTCOME, r.execution_root_id)["action"]):
                self.assertEqual(pj.project(self.atoms(), hk._process_instance())[r.execution_root_id]["status"],
                                 "ATTEMPT_RESOLVED")
                self.assertEqual(self.only(sc.KIND_OUTCOME, r.execution_root_id)["execution_boundary"], "none")

    def test_a_run_shell_alias_with_a_spawned_process_is_lived_witnessed(self):
        with mock.patch.object(_ae.subprocess, "run", return_value=_cp(2, "", "nope")) as spawn:
            r = self.engine._execute_action("run_readonly_command", {"cmd": "ls /nonexistent"}, "r", tier=0)
        self.assertEqual(spawn.call_count, 1)
        self.assertStanding(r, "WITNESSED", "lived_witnessed", "process_returncode")

    def test_a_failed_partial_write_without_wc3_is_attempt_only_and_not_proof_of_no_effect(self):
        """V1 limitation: the write changed the file, then failed before WC3. Standing is attempt_only,
        which records an absence of admissible evidence, not the absence of an effect."""
        target = self.td / "partial.txt"
        target.write_text("before")

        def partial_then_fail(engine, path, content):
            Path(path).write_text(content[: len(content) // 2])        # the world changed
            raise OSError("disk full mid-write")
        with mock.patch.object(_ae.ActionEngine, "_do_write_any_file", autospec=True, side_effect=partial_then_fail):
            r = self.engine._execute_action("write_any_file", {"path": str(target), "content": "after-after"}, "r", tier=0)
        self.assertEqual(target.read_text(), "after", "an external effect really occurred")
        o = self.only(sc.KIND_OUTCOME, r.execution_root_id)
        self.assertIsNone(o["state_transition"])
        self.assertStanding(r, "ATTEMPT_RESOLVED", "attempt_only", "none")
        self.assertEqual(pj.joins_of_class(self.atoms(), sc.JOIN_WITNESSED), [])
        meaning = sc.STANDING_MEANING["attempt_only"]
        self.assertIn("does not assert that no external effect occurred", meaning)
        self.assertNotIn("no_effect", json.dumps(self.atoms()))
        self.assertNotIn("no_effect", json.dumps(pj.project(self.atoms(), hk._process_instance())))

    def test_successful_unmarked_non_shell_actions_remain_attempt_only(self):
        for action, params in (("web_search", {"query": "weather"}), ("fetch_url", {"url": "https://example.org"}),
                               ("read_file", {"path": "/home/rohit/x"}), ("convert_currency", {"amount": 1, "from_currency": "USD", "to_currency": "EUR"})):
            with self.subTest(action=action):
                with mock.patch.object(_ae.ActionEngine, f"_do_{action}", autospec=True, return_value="a real result"):
                    r = self.engine._execute_action(action, params, "r", tier=0)
                self.assertTrue(r.success)
                o = self.only(sc.KIND_OUTCOME, r.execution_root_id)
                self.assertEqual(o["attempt_class"], "completed_reported_success")
                self.assertStanding(r, "ATTEMPT_RESOLVED", "attempt_only", "none")

    def test_a_shell_126_or_127_is_the_process_channel_result(self):
        for rc in (126, 127):
            with self.subTest(rc=rc):
                r = self.run_shell("definitely-not-a-command", return_value=_cp(rc, "", "command not found"))
                self.assertStanding(r, "WITNESSED", "lived_witnessed", "process_returncode")
                self.assertEqual(self.only(sc.KIND_OUTCOME, r.execution_root_id)["returncode"], rc)

    def test_a_non_channel_success_is_attempt_only(self):
        with mock.patch.object(_ae.ActionEngine, "_do_read_file", autospec=True, return_value="contents"):
            r = self.engine._execute_action("read_file", {"path": "/home/rohit/x"}, "r", tier=0)
        self.assertTrue(r.success)
        self.assertStanding(r, "ATTEMPT_RESOLVED", "attempt_only", "none")

    def test_a_timeout_outside_the_run_shell_channel_is_attempt_only(self):
        with mock.patch.object(_ae.ActionEngine, "_do_read_file", autospec=True,
                               side_effect=subprocess.TimeoutExpired(["df", "-h", "/"], 5)):
            r = self.engine._execute_action("read_file", {"path": "/home/rohit/x"}, "r", tier=0)
        self.assertStanding(r, "ATTEMPT_RESOLVED", "attempt_only", "none")


class FramePhase(_Engine):
    """Owner amendment A2: a frame is a pre-execution-state record at dispatch, never a
    planner-decision snapshot."""

    def test_every_frame_declares_its_pre_execution_phase(self):
        r = self.run_shell()
        f = self.only(sc.KIND_FRAME, r.execution_root_id)
        self.assertEqual((f["semantic_phase"], f["frame_site"]), ("pre_execution_state", sc.FRAME_SITE))
        for wrong in ("decision_time", "planner_decision", "pre_dispatch_decision"):
            with self.assertRaises(sc.AtomRefused):
                sc.validate(dict(f, semantic_phase=wrong))

    def test_a_queued_action_is_framed_at_dispatch_not_at_decision(self):
        rid = self.engine.queue_action("run_shell", {"cmd": "echo hi", "reason": "r"}, "r", tier=1)
        self.assertEqual(self.atoms(), [], "nothing is framed when the decision is queued")
        self.run_shell()                                   # unrelated activity between decision and dispatch
        with mock.patch.object(_ae.subprocess, "run", return_value=_cp(0)):
            self.engine.execute_pending()
        f = self.only(sc.KIND_FRAME, rid)
        self.assertEqual(f["semantic_phase"], "pre_execution_state")
        self.assertEqual(f["evidence_commitment"]["chain_seq"], 3,
                         "the frame commits to atoms recorded AFTER the queued decision: it is no decision snapshot")

    def test_the_documents_never_call_a_frame_a_decision_snapshot(self):
        from core.transitions import schema
        doc = " ".join((schema.__doc__ or "").split())
        self.assertIn("NOT a planner-decision snapshot", doc)
        self.assertIn("never be evidence of what information existed when that decision was made", doc)
        spec = " ".join((REPO / "docs/superpowers/specs/2026-09-30-stage1-transition-shadow-design.md").read_text().split())
        self.assertIn("cannot be evidence of what information existed when that decision was made", spec)
        organ = " ".join(" ".join(p.read_text().split()) for p in (REPO / "core" / "transitions").glob("*.py"))
        inventory_v1 = (REPO / "docs/provenance/transition_witness_inventory_v1.json").read_text()
        inventory_v2 = (REPO / "docs/provenance/transition_witness_inventory_v2.json").read_text()
        for claim in ("evidence-at-decision", "decision-time commitment", "that is the decision",
                      "decision-time snapshot of", "a permitted primitive that returned", "primitive_returned",
                      "`execution_started = true`", "the only class Stage 1 mints", "same_root_same_process_receipt'",
                      "in-process receipt for same root, started=true"):
            with self.subTest(claim=claim):
                self.assertNotIn(claim, spec)
                self.assertNotIn(claim, organ)
                self.assertNotIn(claim, inventory_v1)
                self.assertNotIn(claim, inventory_v2)


class RestartReplay(_Engine):
    """Crash/restart: replay of the persisted store is deterministic and honest."""

    def test_crash_restart_and_reexecution_under_the_same_root(self):
        with mock.patch.object(hk, "_process_instance", lambda: "1111:1"):
            with self.assertRaises(SystemExit):                       # the process dies mid-action
                self.run_shell(side_effect=SystemExit(1))
            done = self.run_shell()
        crashed = next(a for a in self.atoms() if a["kind"] == sc.KIND_FRAME and a["execution_root_id"] != done.execution_root_id)
        replay = lambda live: {r: v["status"] for r, v in pj.project(st.read_atoms(self.db), live).items()}
        after_restart = replay("2222:1")
        self.assertEqual(after_restart, {crashed["execution_root_id"]: "UNRESOLVED", done.execution_root_id: "WITNESSED"})
        self.assertEqual(replay("2222:1"), after_restart, "replay is deterministic")
        # the restarted process re-executes the crashed (queued) root
        with mock.patch.object(hk, "_process_instance", lambda: "2222:1"):
            with mock.patch.object(_ae.subprocess, "run", return_value=_cp(0)):
                self.engine._execute_action("run_shell", {"cmd": "echo hi", "reason": "r"}, "r", tier=1,
                                            action_id=crashed["execution_root_id"])
        final = replay("2222:1")
        self.assertEqual(final[crashed["execution_root_id"]], "CONFLICT")
        self.assertEqual(final[done.execution_root_id], "WITNESSED")
        p = pj.project(st.read_atoms(self.db), "2222:1")[crashed["execution_root_id"]]
        self.assertEqual((len(p["frames"]), len(p["outcomes"])), (2, 1), "both frames kept, nothing overwritten")


class DuplicateDelivery(_Engine):
    def test_a_replayed_receipt_creates_no_transition(self):
        self.run_shell()
        before = self.atoms()
        (row,) = [json.loads(x) for x in self.receipt_lines()]
        for _ in range(3):
            hk.outcome_from_receipt(row, persisted=True)
        self.assertEqual(self.atoms(), before)

    def test_no_backfill_from_an_existing_receipts_log(self):
        self.receipts.write_text(json.dumps({"execution_root_id": "a" * 32, "schema_version": "execution-receipt-v1"}) + "\n")
        self.run_shell()
        roots = {a["execution_root_id"] for a in self.atoms()}
        self.assertNotIn("a" * 32, roots)


class NeverRaises(_Engine):
    """T11: an organ failure never changes the action, never stalls it, and is never silent."""

    def test_a_held_organ_lock_costs_the_action_at_most_the_bounded_wait(self):
        import threading
        import time as _time
        held, release = threading.Event(), threading.Event()

        def holder():
            with st._LOCK:
                held.set(); release.wait(5)
        t = threading.Thread(target=holder); t.start(); held.wait(5)
        try:
            t0 = _time.perf_counter()
            r = self.run_shell()
            spent = _time.perf_counter() - t0
        finally:
            release.set(); t.join()
        self.assertTrue(r.success)
        self.assertLess(spent, 0.5)
        self.assertEqual(hk.LOSSES, {"decision_frame": 1, "channel_outcome": 1})
        self.assertEqual({json.loads(x)["error_class"] for x in st.losses_path(self.db).read_text().splitlines()},
                         {"StoreBusy"})

    def test_a_broken_writer_connection_is_dropped_and_the_organ_recovers(self):
        self.run_shell()
        st._writer(self.db).close()                              # the cached connection breaks
        lost = self.run_shell()
        self.assertEqual(hk.LOSSES.get("decision_frame"), 1)
        ok = self.run_shell()
        self.assertEqual(hk.LOSSES.get("decision_frame"), 1, "the next action must be recorded again")
        statuses = pj.project(self.atoms(), hk._process_instance())
        self.assertEqual(statuses[ok.execution_root_id]["status"], "WITNESSED")
        self.assertEqual(statuses[lost.execution_root_id]["status"], "UNFRAMED_OUTCOME")

    def test_a_locked_store_costs_the_action_no_wait_and_is_recorded(self):
        import time as _time
        self.run_shell()                                         # create the store
        blocker = sqlite3.connect(self.db, isolation_level=None)
        blocker.execute("BEGIN IMMEDIATE")
        try:
            with self.assertLogs("maez.transitions", level="WARNING") as logs:
                t0 = _time.perf_counter()
                r = self.run_shell()
                spent = _time.perf_counter() - t0
        finally:
            blocker.execute("ROLLBACK"); blocker.close()
        self.assertTrue(r.success)
        self.assertLess(spent, 0.5, "the action must not wait on the organ")
        self.assertEqual(hk.LOSSES, {"decision_frame": 1, "channel_outcome": 1})
        self.assertEqual(len([m for m in logs.output if "WARNING" in m]), 2, "first loss of each kind is a WARNING")
        losses = [json.loads(x) for x in st.losses_path(self.db).read_text().splitlines()]
        self.assertEqual({(x["what"], x["execution_root_id"]) for x in losses},
                         {("decision_frame", r.execution_root_id), ("channel_outcome", r.execution_root_id)})

    def test_a_broken_store_changes_nothing_in_the_action_path(self):
        def boom(*a, **k):
            raise sqlite3.OperationalError("disk I/O error")
        with mock.patch.object(st, "connect", boom):
            r = self.run_shell(return_value=_cp(0))
        self.assertTrue(r.success)
        self.assertEqual(len(self.receipt_lines()), 1)
        self.assertEqual(hk.LOSSES, {"decision_frame": 1, "channel_outcome": 1})


_NORMALISE = re.compile(r"^\S+ \S+ ")


def _scripted_run(test: "_Engine"):
    """A fixed sequence through the real engine with clock and root identity pinned."""
    roots = iter("%032x" % n for n in range(1, 100))
    clock = iter(float(x) for x in range(1000, 2000))
    results = []
    with mock.patch.object(_ae, "_new_root_id", lambda: next(roots)), mock.patch.object(_ae.time, "time", lambda: next(clock)):
        results.append(test.run_shell(return_value=_cp(0, "hello")))
        results.append(test.run_shell("false", return_value=_cp(3, "", "bad")))
        results.append(test.run_shell("sleep 9", side_effect=subprocess.TimeoutExpired("bash", 1)))
        results.append(test.engine._execute_action("no_such_action", {}, "r", tier=0))
        results.append(test.run_shell("rm -rf /home/rohit/maez/core"))
    receipts = test.receipts.read_bytes()
    actions = [_NORMALISE.sub("", x) for x in (test.td / "actions.log").read_text().splitlines()]
    cm_rows = []
    if (test.td / "consequence_memory.db").exists():
        con = sqlite3.connect(test.td / "consequence_memory.db")
        for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table'"):
            cm_rows.append((t, con.execute(f"SELECT * FROM {t}").fetchall()))
    calls = (_ae._quality_tracker.mock_calls, _ae._trust_tracker.mock_calls)
    return [r.__dict__ for r in results], receipts, actions, cm_rows, [str(c) for c in calls]


class ZeroEffectOff(_Engine):
    FLAG = "0"

    def test_flag_off_writes_nothing(self):
        self.run_shell()
        self.assertFalse(self.db.exists())


class ZeroEffect(_Engine):
    """T10/I10: flag on vs off over the same scripted run gives identical ActionResults,
    identical receipt bytes, identical action log, consequence rows and tracker calls."""

    def test_on_and_off_are_identical(self):
        on = _scripted_run(self)
        self.assertTrue(self.atoms(), "the organ did record (flag on)")
        self.assertEqual(hk.LOSSES, {}, "the flag-on run recorded everything (no silent loss)")
        self.tearDown_and_reset()
        with mock.patch.dict(os.environ, {hk.FLAG_ENV: "0"}):
            off = _scripted_run(self)
        for name, a, b in zip(("results", "receipts", "actions.log", "consequence_memory", "trackers"), on, off, strict=True):
            self.assertEqual(a, b, f"{name} differ between flag on and off")

    def tearDown_and_reset(self):
        for f in ("execution_receipts.jsonl", "actions.log", "consequence_memory.db"):
            p = self.td / f
            if p.exists():
                p.write_bytes(b"") if f.endswith((".jsonl", ".log")) else p.unlink()
        _ae._quality_tracker.reset_mock(); _ae._trust_tracker.reset_mock()
        self.engine = _ae.ActionEngine()


if __name__ == "__main__":
    unittest.main()
