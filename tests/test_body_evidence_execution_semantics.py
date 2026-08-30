# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Execution semantics for the body-evidence packet (2026-08-30).

The defect: `body_evidence` collapsed "authority stopped it before it
ran" and "authority allowed it, it ran, and it broke" into one
`status=error` / `observation_returned: no` story. On the live D1 turn a
`read_file` of `evolution_track.db` passed authority, entered
`_do_read_file`, opened the file, read its bytes, and failed on UTF-8
decode — and Maez faithfully reported that nothing had executed and no
observation was returned.

Authority state is no longer derived from a generic `status="error"` or
from `elapsed_ms`. `ActionEngine` records what happened at the moment
each boundary is crossed, and the packet reads that.
"""
from __future__ import annotations

import shutil
import unittest
from pathlib import Path

from core.actions.action_engine import (
    AUTHORITY_PERMITTED,
    AUTHORITY_REFUSED,
    PHASE_AUTHORITY,
    PHASE_DISPATCH,
    PHASE_RUNTIME,
    RESULT_AUTHORITY_REFUSED,
    RESULT_INPUT_ERROR,
    RESULT_RUNTIME_ERROR,
    RESULT_SUCCESS,
    ActionEngine,
    ForbiddenActionError,
)
from core.cognition.body_evidence import (
    STATUS_EXECUTED,
    STATUS_PENDING,
    STATUS_REFUSED,
    STATUS_RUNTIME_ERROR,
    build_body_evidence_block,
    events_from_tool_calls,
)

# read_file's boundary is /home/rohit/, so probe files must live there.
PROBE_DIR = Path("/home/rohit/.cache/maez_exec_semantics_probe")


def _engine() -> ActionEngine:
    """An engine with the gates and side-effect sinks stubbed, so the
    typed-state mapping is what is under test — not disk logging."""
    engine = ActionEngine.__new__(ActionEngine)
    engine._s7_invocation_gate = lambda *a, **k: None
    engine._covenant_gate = lambda *a, **k: None
    engine._log_action = lambda *a, **k: None
    return engine


def _call(name, status, *, exec_state=None, output="", error=""):
    call = {
        "name": name,
        "args_summary": "{}",
        "status": status,
        "output_summary": output,
        "error_summary": error,
    }
    if exec_state is not None:
        call["exec_state"] = exec_state
    return call


class ProducerTypedStateTests(unittest.TestCase):
    """`ActionEngine` reports authority and execution directly."""

    def test_authority_refusal_before_execution(self):
        engine = _engine()
        engine._s7_invocation_gate = lambda *a, **k: (_ for _ in ()).throw(
            ForbiddenActionError("S7 authorization required")
        )
        result = engine._execute_action("read_file", {"path": "/home/rohit/x"},
                                        "probe", tier=0)
        self.assertEqual(result.authority_decision, AUTHORITY_REFUSED)
        self.assertFalse(result.execution_started)
        self.assertFalse(result.execution_completed)
        self.assertEqual(result.result_status, RESULT_AUTHORITY_REFUSED)
        self.assertEqual(result.failure_phase, PHASE_AUTHORITY)

    def test_unknown_action_never_started(self):
        """Dispatch failed, so execution did NOT start — this must not be
        confused with a capability that ran and raised."""
        result = _engine()._execute_action("no_such_action", {}, "probe", tier=0)
        self.assertEqual(result.authority_decision, AUTHORITY_PERMITTED)
        self.assertFalse(result.execution_started)
        self.assertEqual(result.result_status, RESULT_INPUT_ERROR)
        self.assertEqual(result.failure_phase, PHASE_DISPATCH)

    def test_runtime_failure_after_execution_started(self):
        engine = _engine()
        engine._do_read_file = lambda **kw: (_ for _ in ()).throw(
            RuntimeError("boom mid-read")
        )
        result = engine._execute_action("read_file", {"path": "/home/rohit/x"},
                                        "probe", tier=0)
        self.assertEqual(result.authority_decision, AUTHORITY_PERMITTED)
        self.assertTrue(result.execution_started, "execution start not recorded")
        self.assertFalse(result.execution_completed)
        self.assertEqual(result.result_status, RESULT_RUNTIME_ERROR)
        self.assertEqual(result.failure_phase, PHASE_RUNTIME)

    def test_success_records_completion(self):
        engine = _engine()
        engine._do_read_file = lambda **kw: "file contents here"
        result = engine._execute_action("read_file", {"path": "/home/rohit/x"},
                                        "probe", tier=0)
        self.assertEqual(result.result_status, RESULT_SUCCESS)
        self.assertTrue(result.execution_started)
        self.assertTrue(result.execution_completed)
        self.assertEqual(result.exec_state()["authority_decision"], "permitted")

    def test_elapsed_time_is_never_the_execution_marker(self):
        """A capability that runs instantly still reports started=yes."""
        engine = _engine()
        engine._do_read_file = lambda **kw: "instant"
        result = engine._execute_action("read_file", {"path": "/home/rohit/x"},
                                        "probe", tier=0)
        self.assertLess(result.duration, 0.5)
        self.assertTrue(result.execution_started)


class RealReadFileTests(unittest.TestCase):
    """The three read_file outcomes against real files."""

    @classmethod
    def setUpClass(cls):
        PROBE_DIR.mkdir(parents=True, exist_ok=True)
        cls.text = PROBE_DIR / "readable.txt"
        cls.text.write_text("hello from the probe")
        cls.binary = PROBE_DIR / "binary.db"
        # SQLite-shaped bytes: valid header, then a non-UTF-8 byte at 106,
        # exactly like evolution_track.db.
        cls.binary.write_bytes(b"SQLite format 3\x00" + b"\x01" * 90 + b"\xee\xff" * 40)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(PROBE_DIR, ignore_errors=True)

    def test_successful_read_returns_observation(self):
        result = _engine()._execute_action(
            "read_file", {"path": str(self.text)}, "probe", tier=0
        )
        self.assertTrue(result.success)
        self.assertIn("hello from the probe", result.output)
        self.assertTrue(result.execution_completed)

    def test_undecodable_read_reports_that_the_read_occurred(self):
        """The handler enriches at source: it says the file was opened and
        read, and where decoding failed. Nothing beyond what it observed."""
        result = _engine()._execute_action(
            "read_file", {"path": str(self.binary)}, "probe", tier=0
        )
        self.assertFalse(result.success)
        self.assertTrue(result.execution_started)
        self.assertFalse(result.execution_completed)
        self.assertEqual(result.result_status, RESULT_RUNTIME_ERROR)
        self.assertIn("read began and the file was opened", result.error)
        self.assertIn("byte 106", result.error)
        # It must NOT smuggle in facts the handler did not establish.
        self.assertNotIn("SQLite", result.error)
        self.assertNotIn("MB", result.error)

    def test_missing_file_is_a_completed_execution_with_an_observation(self):
        """Per the producer's ACTUAL path: `_do_read_file` returns the
        not-found string normally, so this is a successful execution whose
        observation is 'the file is not there'. Encoded consistently
        rather than reinterpreted."""
        result = _engine()._execute_action(
            "read_file", {"path": str(PROBE_DIR / "absent.txt")},
            "probe", tier=0,
        )
        self.assertTrue(result.success)
        self.assertTrue(result.execution_started)
        self.assertTrue(result.execution_completed)
        self.assertIn("File not found", result.output)

        block = build_body_evidence_block(
            [_call("read_file", "ok", exec_state=result.exec_state(),
                   output=result.output)]
        )
        self.assertIn("execution_started: yes", block)
        self.assertIn("execution_completed_successfully: yes", block)
        self.assertIn("observation_returned: yes", block)
        self.assertIn("File not found", block)


class PacketSemanticsTests(unittest.TestCase):
    """The six-case matrix, as the packet renders it."""

    REFUSED = {"authority_decision": "refused", "execution_started": False,
               "execution_completed": False, "result_status": "authority_refused",
               "failure_phase": "authority",
               "failure_reason": "S7 authorization required"}
    PENDING = {"authority_decision": "pending", "execution_started": False,
               "execution_completed": False, "result_status": "pending",
               "failure_phase": "", "failure_reason": ""}
    RAN_OK = {"authority_decision": "permitted", "execution_started": True,
              "execution_completed": True, "result_status": "success",
              "failure_phase": "", "failure_reason": ""}
    RAN_BROKE = {"authority_decision": "permitted", "execution_started": True,
                 "execution_completed": False, "result_status": "runtime_error",
                 "failure_phase": "runtime",
                 "failure_reason": "read began and the file was opened, but its "
                                   "bytes are not UTF-8 text: decoding failed at "
                                   "byte 106 (invalid continuation byte)."}

    def test_1_s7_refusal_before_execution(self):
        event = events_from_tool_calls(
            [_call("run_shell", "denied", exec_state=self.REFUSED)]
        )[0]
        self.assertEqual(event.status, STATUS_REFUSED)
        self.assertIs(event.authority_permitted, False)
        self.assertFalse(event.execution_started)
        self.assertEqual(event.observation_returned, "no")

    def test_2_pending_card(self):
        event = events_from_tool_calls(
            [_call("run_shell", "pending", exec_state=self.PENDING)]
        )[0]
        self.assertEqual(event.status, STATUS_PENDING)
        self.assertIsNone(event.authority_permitted)
        self.assertFalse(event.execution_started)
        block = build_body_evidence_block(
            [_call("run_shell", "pending", exec_state=self.PENDING)]
        )
        self.assertIn("authority_permitted_execution: not yet decided", block)
        self.assertIn("execution_started: no", block)

    def test_3_successful_read(self):
        event = events_from_tool_calls(
            [_call("read_file", "ok", exec_state=self.RAN_OK, output="contents")]
        )[0]
        self.assertEqual(event.status, STATUS_EXECUTED)
        self.assertIs(event.authority_permitted, True)
        self.assertTrue(event.execution_started)
        self.assertTrue(event.execution_completed)
        self.assertEqual(event.observation_returned, "yes")

    def test_4_permitted_read_that_fails_decoding(self):
        """The exact D1 case."""
        call = _call("read_file", "error", exec_state=self.RAN_BROKE,
                     error="ERROR: " + self.RAN_BROKE["failure_reason"])
        event = events_from_tool_calls([call])[0]
        self.assertEqual(event.status, STATUS_RUNTIME_ERROR)
        self.assertIs(event.authority_permitted, True, "authority was permitted")
        self.assertTrue(event.execution_started, "the read DID begin")
        self.assertFalse(event.execution_completed)
        self.assertEqual(event.observation_returned, "limited")

        block = build_body_evidence_block([call])
        self.assertIn("authority_permitted_execution: yes", block)
        self.assertIn("execution_started: yes", block)
        self.assertIn("execution_completed_successfully: no", block)
        self.assertIn("status: runtime_error", block)
        self.assertIn("byte 106", block)
        self.assertIn("observation_returned: limited", block)
        # The instruction must license reporting it as evidence.
        self.assertIn("An unsuccessful action is still evidence", block)
        self.assertNotIn("No action executed and no observation", block)

    def test_5_ordinary_no_tool_turn_unchanged(self):
        self.assertEqual(build_body_evidence_block([]), "")
        self.assertEqual(build_body_evidence_block(None), "")

    def test_6_legacy_results_without_typed_state_still_parse(self):
        """Older producers emit no `exec_state`; deterministic S7-string
        recognition is retained for them."""
        event = events_from_tool_calls([
            _call("lookup_proposal", "error",
                  error="ERROR: S7 authorization required before direct "
                        "lookup_proposal invocation")
        ])[0]
        self.assertEqual(event.status, STATUS_REFUSED)
        self.assertIs(event.authority_permitted, False)
        self.assertFalse(event.execution_started)

    def test_the_d1_turn_no_longer_reads_as_nothing_happened(self):
        """Whole-packet check on the frozen turn: three refusals that never
        ran, and one capability that authority permitted and that did run."""
        calls = [
            _call("run_shell", "denied", exec_state=self.REFUSED),
            _call("run_shell", "denied", exec_state=self.REFUSED),
            _call("run_shell", "denied", exec_state=self.REFUSED),
            _call("read_file", "error", exec_state=self.RAN_BROKE,
                  error="ERROR: " + self.RAN_BROKE["failure_reason"]),
        ]
        block = build_body_evidence_block(calls)
        # Count FIELD lines only — the closing instruction also mentions
        # `execution_started: yes` in prose.
        fields = [ln.strip() for ln in block.splitlines() if ln.startswith("   ")]
        self.assertEqual(fields.count("execution_started: no"), 3)
        self.assertEqual(fields.count("execution_started: yes"), 1)
        self.assertEqual(fields.count("authority_permitted_execution: no"), 3)
        self.assertEqual(fields.count("authority_permitted_execution: yes"), 1)
        self.assertNotIn("No action executed and no observation", block)


if __name__ == "__main__":
    unittest.main()
