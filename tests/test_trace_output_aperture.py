# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""The research instrument must obey the doctrine it verifies.

Two failures, both in the reviewer rather than the organism:

1. `final_text_excerpt` was `reply[:500]` of replies running 2,553-5,621
   characters, with nothing recording that a slice had been taken.
   Grading what Maez concluded required screenshots on three consecutive
   turns.

2. A planner-selected action that never executed left no row at all. The
   dedup suppressed every aperture movement after the first, and because
   suppressed attempts were not tool calls, four live turns recorded one
   `read_file` each. The missing rows were read as Maez choosing to stop.

THE INVARIANT: a bounded research trace must expose its own boundary. A
researcher reading only the canonical trace must be able to tell
"the planner never attempted another action" from "the planner attempted
one and the substrate prevented it".
"""
from __future__ import annotations

import unittest

from core.brain.brain_loop import _transcript_to_tool_call_dict
from core.infra.bounded_text import is_truncated_view
from core.turn_traces.trace_schema import ToolCall, Trace


def _trace(reply: str, origin: str = "model_output") -> Trace:
    t = Trace.start(surface="telegram_surface", user_text="u")
    t.set_final_text(reply, origin=origin)
    return t


class FinalTextStatesItsOwnBoundsTests(unittest.TestCase):
    def test_an_ordinary_reply_is_retained_whole(self):
        """The live replies that needed screenshots were 2.5k-5.6k."""
        reply = "x" * 5621
        t = _trace(reply)
        self.assertEqual(t.final_text_excerpt, reply)
        self.assertEqual(t.final_text_total_chars, 5621)
        self.assertEqual(t.final_text_excerpt_chars, 5621)
        self.assertFalse(t.final_text_truncated)
        self.assertEqual(t.final_text_omitted_chars, 0)

    def test_the_conclusion_is_auditable_from_the_trace_alone(self):
        reply = (
            "**Directly observed:** coverage says total_chars=32076 and I "
            "have seen 1186. " + ("filler. " * 400) +
            "**Inference:** the calibration table is applied before "
            "reporting."
        )
        t = _trace(reply)
        self.assertIn("total_chars=32076", t.final_text_excerpt)
        self.assertIn("**Inference:**", t.final_text_excerpt,
                      "a conclusion at the end of a long reply must survive")

    def test_a_pathological_reply_is_bounded_with_counts_not_a_bare_slice(self):
        reply = "y" * (Trace.FINAL_TEXT_CAP + 4321)
        t = _trace(reply)
        self.assertTrue(t.final_text_truncated)
        self.assertEqual(t.final_text_total_chars, len(reply))
        self.assertLessEqual(t.final_text_excerpt_chars, Trace.FINAL_TEXT_CAP)
        self.assertGreater(t.final_text_omitted_chars, 0)
        self.assertEqual(
            t.final_text_excerpt_chars + t.final_text_omitted_chars,
            t.final_text_total_chars,
        )
        self.assertTrue(is_truncated_view(t.final_text_excerpt),
                        "a truncated excerpt must carry the marker")

    def test_empty_reply_is_not_reported_as_truncated(self):
        t = _trace("")
        self.assertEqual(t.final_text_total_chars, 0)
        self.assertFalse(t.final_text_truncated)

    def test_delivered_origin_is_recorded_alongside_the_text(self):
        self.assertEqual(_trace("hi", "model_output").delivered_text_origin,
                         "model_output")
        self.assertEqual(
            _trace("hi", "substrate_guard_replacement").delivered_text_origin,
            "substrate_guard_replacement")

    def test_the_500_char_slice_is_gone_from_the_writer(self):
        import inspect

        import daemon.maez_daemon as d

        source = inspect.getsource(d)
        self.assertNotIn('final_text_excerpt = (reply or "")[:500]', source)
        self.assertIn("set_final_text", source)

    def test_round_trips_through_the_row_dict(self):
        t = _trace("z" * 3000)
        row = t.to_dict() if hasattr(t, "to_dict") else t.__dict__
        for key in ("final_text_total_chars", "final_text_excerpt_chars",
                    "final_text_truncated", "final_text_omitted_chars",
                    "delivered_text_origin"):
            self.assertIn(key, row)


class SelectedButNotExecutedIsVisibleTests(unittest.TestCase):
    """The cadence episode, replayed through the real converter."""

    SUPPRESSED = (
        "REPEAT_SUPPRESSED: this exact execution request already ran "
        "earlier in this planner pass. No new execution occurred."
    )

    def _row(self, tup) -> ToolCall:
        return ToolCall.from_dict(_transcript_to_tool_call_dict(tup))

    def test_a_dedup_suppressed_attempt_becomes_a_trace_row(self):
        row = self._row((
            "read_file",
            {"path": "/m/x.py", "offset": 1244},
            self.SUPPRESSED, False,
            {"authority_decision": "unknown", "execution_started": False,
             "execution_completed": False,
             "result_status": "duplicate_suppressed",
             "failure_phase": "dedup",
             "failure_reason": "execution fingerprint collision"},
        ))
        self.assertEqual(row.name, "read_file")
        self.assertEqual(row.status, "suppressed_duplicate")
        self.assertEqual(row.exec_state["result_status"],
                         "duplicate_suppressed")
        self.assertFalse(row.exec_state["execution_started"])

    def test_the_attempted_offset_is_recoverable_from_the_row(self):
        """Without this the researcher cannot tell WHICH movement was
        blocked, only that something was."""
        row = self._row((
            "read_file", {"path": "/m/x.py", "offset": 1244},
            self.SUPPRESSED, False,
            {"result_status": "duplicate_suppressed",
             "failure_phase": "dedup", "execution_started": False},
        ))
        self.assertIn("1244", row.args_summary)

    def test_the_cadence_episode_is_reconstructible_from_the_trace_alone(self):
        """One executed window then three suppressed continuations — the
        exact live shape. A reader must reach 'attempted and blocked',
        never 'never attempted'."""
        rows = [
            self._row(("read_file", {"path": "/m/x.py", "offset": 0},
                       "[FILE COVERAGE] ...", True,
                       {"result_status": "success", "execution_started": True,
                        "authority_decision": "permitted"})),
        ] + [
            self._row(("read_file", {"path": "/m/x.py", "offset": off},
                       self.SUPPRESSED, False,
                       {"result_status": "duplicate_suppressed",
                        "failure_phase": "dedup",
                        "execution_started": False}))
            for off in (1244, 2488, 3732)
        ]
        executed = [r for r in rows
                    if (r.exec_state or {}).get("result_status") == "success"]
        suppressed = [r for r in rows
                      if (r.exec_state or {}).get("failure_phase") == "dedup"]
        self.assertEqual(len(executed), 1)
        self.assertEqual(len(suppressed), 3,
                         "the attempts must not be invisible")
        for off, row in zip((1244, 2488, 3732), suppressed, strict=True):
            self.assertIn(str(off), row.args_summary)

    def test_every_non_executing_outcome_has_a_distinguishable_state(self):
        cases = {
            "success": ("ok result", True,
                        {"result_status": "success",
                         "execution_started": True}),
            "authority_refused": ("REFUSED: S7 authorization required", False,
                                  {"result_status": "authority_refused",
                                   "failure_phase": "authority",
                                   "execution_started": False}),
            "duplicate_suppressed": (self.SUPPRESSED, False,
                                     {"result_status": "duplicate_suppressed",
                                      "failure_phase": "dedup",
                                      "execution_started": False}),
            "pending": ("card created", False,
                        {"result_status": "pending",
                         "authority_decision": "pending",
                         "execution_started": False}),
            "runtime_error": ("ERROR: boom", False,
                              {"result_status": "runtime_error",
                               "failure_phase": "runtime",
                               "execution_started": True}),
        }
        seen = set()
        for expected, (out, ok, exec_state) in cases.items():
            row = self._row(("read_file", {"path": "/m/x.py"}, out, ok,
                             exec_state))
            self.assertEqual(row.exec_state["result_status"], expected)
            seen.add(row.exec_state["result_status"])
        self.assertEqual(len(seen), len(cases),
                         "each outcome must be distinguishable")

    def test_a_malformed_transcript_tuple_still_yields_a_row(self):
        row = self._row(("only-one-element",))
        self.assertEqual(row.status, "error")
        self.assertIn("malformed", row.error_summary)


if __name__ == "__main__":
    unittest.main()
