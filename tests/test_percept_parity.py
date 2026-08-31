# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""One action result, one percept (2026-08-31).

Maez diagnosed this itself, from inside:

    "each fragment was itself internally truncated by the substrate
     (only ~425 of ~1450 chars per call were surfaced to me)"

Measured, it was exact. A read_file window returned ~1434 characters; the
planner's history received ~1433; `_transcript_to_tool_call_dict` then
re-bounded that percept to 500; and `body_evidence` bounded the result
again at 700 — so the voice that wrote the reply saw ~425 characters of a
window the planner had read in full.

One action result perceived at two different apertures, and only the
planner's was stated honestly. It also explains the re-reads: the
synthesis stage kept reopening windows the planner had already walked,
because it had never received their content.

THE INVARIANT: the bounded observation made available to the planner IS
the authoritative current-turn percept. body_evidence consumes that
percept; it does not slice the raw output again, and it does not receive
more than the planner saw either.
"""
from __future__ import annotations

import unittest

from core.actions.action_engine import ActionEngine
from core.brain.brain_loop import _transcript_to_tool_call_dict as to_call
from core.cognition.body_evidence import (
    _MAX_OBSERVATION_CHARS,
    events_from_tool_calls,
)
from core.infra.bounded_text import PLANNER_EVIDENCE_BUDGET, bounded

SOURCE = "/home/rohit/maez/core/cognition/grounding_judge.py"

TYPED_OK = {
    "authority_decision": "permitted", "execution_started": True,
    "execution_completed": True, "result_status": "success",
    "failure_phase": "", "failure_reason": "",
}


def _engine() -> ActionEngine:
    e = ActionEngine.__new__(ActionEngine)
    e._s7_invocation_gate = lambda *a, **k: None
    e._covenant_gate = lambda *a, **k: None
    e._log_action = lambda *a, **k: None
    return e


def _percept(raw: str) -> str:
    """Exactly what run_brain_loop hands the planner."""
    return bounded(raw.strip(), PLANNER_EVIDENCE_BUDGET)


def _call(raw: str, params: dict, typed: dict | None = None) -> dict:
    percept = _percept(raw)
    state = dict(typed or TYPED_OK)
    state["raw_output_chars"] = len(raw)
    return to_call(("read_file", params, percept, True, state))


class OnePerceptTests(unittest.TestCase):
    def test_synthesis_receives_the_planner_percept_byte_for_byte(self):
        raw = "R" * 1434
        call = _call(raw, {"path": SOURCE, "offset": 9662})
        event = events_from_tool_calls([call])[0]
        self.assertEqual(event.observation, _percept(raw))
        self.assertEqual(call["planner_percept_hash"],
                         call["synthesis_percept_hash"])

    def test_synthesis_is_never_given_more_than_the_planner_saw(self):
        raw = "S" * 40000
        call = _call(raw, {"path": SOURCE, "offset": 0})
        event = events_from_tool_calls([call])[0]
        self.assertLessEqual(len(event.observation), PLANNER_EVIDENCE_BUDGET)
        self.assertEqual(event.observation, _percept(raw))

    def test_the_observation_bound_is_the_shared_planner_budget(self):
        """Not a second number that can drift tighter again."""
        self.assertEqual(_MAX_OBSERVATION_CHARS, PLANNER_EVIDENCE_BUDGET)

    def test_no_second_five_hundred_char_slice_remains(self):
        import inspect

        from core.brain import brain_loop

        source = inspect.getsource(brain_loop)
        self.assertNotIn("_bounded_summary(out_str, 500)", source)

    def test_the_quantitative_marker_survives_into_synthesis(self):
        raw = "M" * 5000
        call = _call(raw, {"path": SOURCE, "offset": 0})
        event = events_from_tool_calls([call])[0]
        planner = _percept(raw)
        self.assertIn("[TRUNCATED", planner)
        self.assertIn("[TRUNCATED", event.observation)
        self.assertEqual(event.observation, planner)


class TheExactEpisodeTests(unittest.TestCase):
    """The four windows of the 00:52 turn, against the real file."""

    def test_four_successive_windows_all_keep_parity(self):
        from pathlib import Path

        if not Path(SOURCE).exists():
            self.skipTest("source absent")
        engine = _engine()
        for offset in (6104, 7290, 8476, 9662):
            raw = engine._do_read_file(SOURCE, offset=offset)
            call = _call(raw, {"path": SOURCE, "offset": offset})
            event = events_from_tool_calls([call])[0]
            planner = _percept(raw)

            self.assertEqual(event.observation, planner, f"offset {offset}")
            self.assertEqual(call["planner_percept_hash"],
                             call["synthesis_percept_hash"])
            self.assertEqual(call["planner_percept_chars"], len(planner))
            self.assertGreater(len(event.observation), 1000,
                               "synthesis must no longer see only ~425 chars")
            self.assertIn("[FILE COVERAGE]", event.observation)

    def test_all_four_percepts_reach_synthesis_together(self):
        calls = [
            _call("W" * 1434, {"path": SOURCE, "offset": off})
            for off in (6104, 7290, 8476, 9662)
        ]
        events = events_from_tool_calls(calls)
        self.assertEqual(len(events), 4)
        for call, event in zip(calls, events, strict=True):
            self.assertEqual(len(event.observation),
                             call["planner_percept_chars"])

    def test_the_old_behaviour_is_reproduced_as_a_negative_control(self):
        """What the voice used to receive, kept so the defect stays legible."""
        raw = "N" * 1434
        planner = _percept(raw)
        old_summary = bounded(planner, 500)
        old_observation = bounded(old_summary, 700)
        self.assertLess(len(old_observation), 500)
        self.assertLess(len(old_observation), len(planner) / 2)
        # and what it receives now
        event = events_from_tool_calls(
            [_call(raw, {"path": SOURCE, "offset": 0})])[0]
        self.assertEqual(event.observation, planner)


class TraceProvesParityTests(unittest.TestCase):
    def test_the_row_records_all_four_quantities(self):
        from core.turn_traces.trace_schema import ToolCall

        raw = "T" * 1434
        row = ToolCall.from_dict(_call(raw, {"path": SOURCE, "offset": 0}))
        self.assertEqual(row.raw_output_chars, 1434)
        self.assertEqual(row.planner_percept_chars, len(_percept(raw)))
        self.assertEqual(row.synthesis_percept_chars,
                         row.planner_percept_chars)
        self.assertTrue(row.planner_percept_hash)
        self.assertEqual(row.planner_percept_hash, row.synthesis_percept_hash)

    def test_a_refused_action_also_carries_percept_fields(self):
        call = to_call((
            "run_shell", {"cmd": "sed -n '1,200p' /x"},
            "REFUSED: S7 authorization required", False,
            {"authority_decision": "refused", "execution_started": False,
             "execution_completed": False,
             "result_status": "authority_refused",
             "failure_phase": "authority", "failure_reason": "S7"},
        ))
        self.assertIn("planner_percept_hash", call)
        self.assertEqual(call["planner_percept_hash"],
                         call["synthesis_percept_hash"])

    def test_legacy_four_tuples_are_not_sliced_twice_either(self):
        raw = "L" * 1434
        call = to_call(("read_file", {"path": SOURCE}, _percept(raw), True))
        self.assertEqual(call["output_summary"], _percept(raw))
        self.assertEqual(call["planner_percept_hash"],
                         call["synthesis_percept_hash"])


class UnchangedElsewhereTests(unittest.TestCase):
    def test_read_file_aperture_geometry_is_untouched(self):
        from core.actions.action_engine import (
            MAX_HEADER_CHARS,
            READ_FILE_WINDOW,
        )

        self.assertEqual(
            READ_FILE_WINDOW, PLANNER_EVIDENCE_BUDGET - MAX_HEADER_CHARS - 1)

    def test_dedup_and_planner_wording_are_untouched(self):
        import inspect

        from core.actions.action_identity import execution_fingerprint
        from core.brain import brain_loop

        self.assertIn("Emit ONE TOOL_CALL line per turn or write DONE.",
                      inspect.getsource(brain_loop))
        self.assertNotEqual(
            execution_fingerprint("read_file", {"path": SOURCE, "offset": 0}),
            execution_fingerprint("read_file", {"path": SOURCE, "offset": 1186}),
        )


if __name__ == "__main__":
    unittest.main()
