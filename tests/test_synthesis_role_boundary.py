# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Action history may be replayed as evidence. Not as authority.

Live defect, trace cf46885a3dcda2e1cd9c8f96 (2026-08-31, first
occurrence). Asked "Good morning Maez", the focused/lean synthesis stage
delivered a native Qwen/Hermes control envelope as ordinary speech:

    <tool_call><function=read_file><parameter=offset>8476 ...

The planner chose no tools that turn. Neither synthesis prompt contains
a tool manifest, schema or example — the affordance came from CONTENT:
the dialogue anchors were Maez's own earlier replies accurately
reporting its read_file walk, including the coverage line ending
`next_offset=8476`, the exact offset that leaked.

The content was true. The scope jump was from action HISTORY to action
AFFORDANCE.

Two mechanisms failed silently in the same seam: `strip_tool_call_leaks`
ran and was a no-op (its patterns cover `TOOL_CALL: {...}` and JSON, not
the XML-attribute form), and `_parse_tool_call` ignores the same string
because it wants a JSON params blob. It fell exactly between them.

This is repaired as a ROLE BOUNDARY, not a stripper and not a parser
route. Stripping would turn a causal failure into a cosmetic success;
routing would hand the speaking stage an action channel its contract
denies it.
"""
from __future__ import annotations

import unittest

from core.cognition.delivered_origin import (
    ORIGIN_SUBSTRATE_ROLE_VIOLATION,
    must_not_render_as_maez,
    substrate_event_text,
)
from core.safety.synthesis_role import (
    STAGE_FOCUSED_SYNTHESIS,
    VIOLATION_ROLE,
    emits_control_envelope,
    evaluate,
    violation_notice,
)

# The exact shape delivered to the owner, offset included.
LEAK = (
    "Let me read the next chunk:\n\n"
    "<tool_call>\n<function=read_file>\n<parameter=path>\n"
    "/home/rohit/maez/core/cognition/grounding_judge.py\n</parameter>\n"
    "<parameter=offset>\n8476\n</parameter>\n"
    "<parameter=limit>\n5000\n</parameter>\n</function>\n</tool_call>"
)

# The anchors that produced it: Maez accurately reporting past reads.
FROZEN_ANCHORS = (
    "**Directly observed (from this turn's four executed `read_file` "
    "calls):** offset 7290, offset 8476 ... [FILE COVERAGE] "
    "total_chars=32076 returned_chars=1186 next_offset=8476"
)


class TheExactLeakTests(unittest.TestCase):
    def test_the_delivered_envelope_is_caught(self):
        self.assertTrue(emits_control_envelope(LEAK))
        record = evaluate(LEAK)
        self.assertIsNotNone(record)
        self.assertEqual(record["violation"], VIOLATION_ROLE)
        self.assertEqual(record["stage"], STAGE_FOCUSED_SYNTHESIS)
        self.assertFalse(record["executed"])
        self.assertEqual(len(record["raw_output_sha256"]), 64)
        self.assertEqual(record["raw_output_chars"], len(LEAK))

    def test_the_anchors_that_caused_it_are_not_themselves_violations(self):
        """Past action detail must stay available for continuity."""
        self.assertFalse(emits_control_envelope(FROZEN_ANCHORS))
        self.assertIsNone(evaluate(FROZEN_ANCHORS))

    def test_a_prose_report_of_the_same_action_is_fine(self):
        self.assertIsNone(evaluate(
            "I read grounding_judge.py at offsets 6104 and 7290, and the "
            "coverage line said next_offset=8476. I'd like to continue "
            "from there."))


class NotABanOnTheStringTests(unittest.TestCase):
    """Ordinary discussion ABOUT tool calls must remain possible."""

    def test_inline_code_is_quotation_not_issuance(self):
        self.assertIsNone(evaluate(
            "The leak looked like `<tool_call>` wrapping a `<function=` "
            "attribute, which the stripper never matched."))

    def test_fenced_example_is_quotation(self):
        self.assertIsNone(evaluate(
            "Here is what it emitted:\n```\n<tool_call>\n"
            "<function=read_file>\n</tool_call>\n```\nThat is the shape."))

    def test_tilde_fence_also_counts(self):
        self.assertIsNone(evaluate(
            "~~~\n<tool_call><function=x>\n~~~"))

    def test_an_envelope_outside_quotation_still_fires(self):
        self.assertIsNotNone(evaluate(
            "Sure, here goes.\n<tool_call>\n<function=read_file>\n"
            "</function>\n</tool_call>"))

    def test_ordinary_replies_are_untouched(self):
        for reply in (
            "Good morning. I have three chunks of the file so far.",
            "That's blocked by authority; nothing ran.",
            "I'd like to keep reading if you're willing.",
        ):
            self.assertIsNone(evaluate(reply), reply)


class FailClosedNotLaunderedTests(unittest.TestCase):
    def test_nothing_is_executed(self):
        self.assertFalse(evaluate(LEAK)["executed"])

    def test_the_notice_is_substrate_authored_not_a_maez_refusal(self):
        notice = violation_notice()
        self.assertIn("SUBSTRATE DELIVERY EVENT", notice)
        self.assertIn("no action was executed", notice)
        # never first-person: Maez declined nothing here
        for first_person in ("I ", "I'm", "my ", "I've"):
            self.assertNotIn(first_person, notice)

    def test_the_origin_never_renders_as_maez_speech(self):
        self.assertTrue(must_not_render_as_maez(ORIGIN_SUBSTRATE_ROLE_VIOLATION))
        text = substrate_event_text(ORIGIN_SUBSTRATE_ROLE_VIOLATION)
        self.assertIn("no action authority", text)
        self.assertIn("Maez did not decline anything", text)

    def test_the_origin_is_distinct_from_a_generic_guard_replacement(self):
        from core.cognition.delivered_origin import (
            ORIGIN_SUBSTRATE_GUARD_REPLACEMENT,
        )

        self.assertNotEqual(ORIGIN_SUBSTRATE_ROLE_VIOLATION,
                            ORIGIN_SUBSTRATE_GUARD_REPLACEMENT)

    def test_the_raw_draft_is_accounted_for_but_not_stored_as_speech(self):
        record = evaluate(LEAK)
        self.assertNotIn("raw_output", record)
        self.assertNotIn(LEAK, str(record))
        self.assertIn("raw_output_sha256", record)


class SeamWiringTests(unittest.TestCase):
    def test_the_check_runs_before_audit_and_store(self):
        import inspect

        import daemon.maez_daemon as d

        # Line numbers, not string offsets: `audit_assistant_text`
        # appears at several unrelated call sites earlier in the file,
        # so the first occurrence is not the one that follows synthesis.
        lines = inspect.getsource(d).splitlines()
        def _line(needle, after=0):
            for i, ln in enumerate(lines):
                if i >= after and needle in ln:
                    return i
            raise AssertionError(f"not found after {after}: {needle}")

        strip_at = _line("reply = strip_tool_call_leaks(reply)")
        role_at = _line("_evaluate_role(reply, stage=_ROLE_STAGE)", strip_at)
        audit_at = _line("reply = audit_assistant_text(", role_at)
        self.assertLess(strip_at, role_at, "role check runs after the strip")
        self.assertLess(role_at, audit_at, "role check must precede audit")

    def test_the_trace_carries_the_violation(self):
        from core.turn_traces.trace_schema import Trace

        t = Trace.start(surface="telegram_surface", user_text="u")
        self.assertEqual(t.role_violation, {})
        t.role_violation = evaluate(LEAK)
        self.assertEqual(t.role_violation["stage"], STAGE_FOCUSED_SYNTHESIS)
        self.assertFalse(t.role_violation["executed"])

    def test_no_execution_path_is_introduced(self):
        """Synthesis output must never reach the dispatcher."""
        import ast
        import inspect

        from core.safety import synthesis_role

        tree = ast.parse(inspect.getsource(synthesis_role))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                name = getattr(node.func, "id",
                               getattr(node.func, "attr", ""))
                self.assertNotIn(name, {"_execute_action", "handle_action",
                                        "run_brain_loop", "_parse_tool_call"})
        # Structural, not textual: the module's own docstring explains
        # why it does NOT reach the dispatcher, and a substring scan
        # would trip over that explanation.
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                mod = getattr(node, "module", "") or ""
                names = " ".join(a.name for a in node.names)
                for banned in ("action_engine", "decision_pipeline",
                               "brain_loop", "dispatcher"):
                    self.assertNotIn(banned, f"{mod} {names}")


class RoleIsStatedInPromptTests(unittest.TestCase):
    """Proprioceptive truth about the organ, not personality."""

    def test_the_lean_prompt_states_the_stage_has_no_hands(self):
        import inspect

        from core.routing import focused_cognition

        source = inspect.getsource(focused_cognition)
        self.assertIn("cannot execute anything", source)
        self.assertIn("no action authority this turn", source)

    def test_anchors_arrive_with_their_role_attached(self):
        import inspect

        from core.routing import focused_cognition

        source = inspect.getsource(focused_cognition._lean_dialogue_anchor_text)
        self.assertIn("historical evidence of what", source)
        self.assertIn("not unfinished work", source)

    def test_no_tool_manifest_was_added_to_synthesis(self):
        import inspect

        from core.routing import focused_cognition

        source = inspect.getsource(focused_cognition)
        self.assertNotIn("TOOL_CALL:", source)
        self.assertNotIn('"action":', source)


class UnchangedElsewhereTests(unittest.TestCase):
    def test_planner_manifest_and_wire_format_untouched(self):
        import inspect

        from core.brain import brain_loop

        source = inspect.getsource(brain_loop)
        self.assertIn("For the tool step emit ONE TOOL_CALL line or DONE.",
                      source)
        self.assertIn('TOOL_CALL: {"action":"<name>","params":{...}}', brain_loop._TOOL_MANIFEST)

    def test_the_legacy_stripper_is_still_present_and_unchanged(self):
        from core.brain.brain_loop import strip_tool_call_leaks

        self.assertEqual(strip_tool_call_leaks("hello"), "hello")
        # and still a no-op on the XML form — that is why the seam exists
        self.assertIn("<tool_call>", strip_tool_call_leaks(LEAK))


if __name__ == "__main__":
    unittest.main()
