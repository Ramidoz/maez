# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Moving a sensory aperture is a different action request (2026-08-31).

The planner pass suppressed repeats with
`(action, params.get("cmd") or params.get("path") or "")`. For read_file
that is (action, path) — the offset is not in it — so the second window
of a file was suppressed as a repeat of the first, and cognition was
told "you proposed 'read_file' with the same parameters ... The
transcript above has the result." Both halves were false.

Live consequence, four consecutive turns: the planner emitted the
correct continuation every time and was blocked every time. Because a
suppressed attempt never became a tool call, the trace showed only the
call that ran, and the behaviour was misread — by the reviewer, not by
Maez — as a choice to stop after one observation. Maez itself caught the
contradiction: "The system says I already ran the read at offset 1200,
but I don't see the result in the transcript."

search_files escaped only by accident: its params carry pattern and
directory, so its key was (action, "") and the guard required a
non-empty second element. Neither the blocking nor the exemption was
principled.
"""
from __future__ import annotations

import unittest

from core.actions.action_identity import (
    execution_fingerprint,
    execution_params,
)

PATH = "/home/rohit/maez/core/some_module.py"


def _fp(action, **params):
    return execution_fingerprint(action, params)


class ApertureMovementIsADifferentRequestTests(unittest.TestCase):
    def test_1_sequential_read_windows_are_all_distinct(self):
        seen, executed = {}, []
        for offset in (0, 1186, 2372, 3558):
            fp = _fp("read_file", path=PATH, offset=offset, limit=1186)
            if fp in seen:
                continue
            seen[fp] = True
            executed.append(offset)
        self.assertEqual(executed, [0, 1186, 2372, 3558])

    def test_2_the_exact_same_window_twice_is_suppressed(self):
        a = _fp("read_file", path=PATH, offset=1186, limit=1186)
        b = _fp("read_file", path=PATH, offset=1186, limit=1186)
        self.assertEqual(a, b)

    def test_3_a_reworded_reason_is_still_the_same_request(self):
        """Explanatory prose must never smuggle a repeat past the guard."""
        a = _fp("read_file", path=PATH, offset=0, reason="first look")
        b = _fp("read_file", path=PATH, offset=0,
                reason="checking this again because the owner asked")
        c = _fp("read_file", path=PATH, offset=0, plain_english="have a look")
        self.assertEqual(a, b)
        self.assertEqual(a, c)

    def test_4_omitted_offset_and_explicit_zero_are_one_request(self):
        self.assertEqual(
            _fp("read_file", path=PATH),
            _fp("read_file", path=PATH, offset=0),
        )
        self.assertEqual(
            _fp("read_file", path=PATH, offset="0"),
            _fp("read_file", path=PATH, offset=0),
        )

    def test_5_search_pages_are_distinct(self):
        seen, executed = set(), []
        for offset in (0, 30, 60):
            fp = _fp("search_files", pattern="*x*", directory="/d",
                     offset=offset, limit=30)
            if fp in seen:
                continue
            seen.add(fp)
            executed.append(offset)
        self.assertEqual(executed, [0, 30, 60])

    def test_6_the_exact_same_search_page_twice_is_suppressed(self):
        """Its former immunity was an accident of the old key shape."""
        a = _fp("search_files", pattern="*x*", directory="/d", offset=30)
        b = _fp("search_files", pattern="*x*", directory="/d", offset=30)
        self.assertEqual(a, b)

    def test_7_identical_shell_commands_still_collide(self):
        a = _fp("run_shell", cmd="df -h /home", reason="check disk")
        b = _fp("run_shell", cmd="df -h /home", reason="check disk again")
        self.assertEqual(a, b)

    def test_8_different_shell_commands_stay_distinct(self):
        self.assertNotEqual(
            _fp("run_shell", cmd="df -h /home"),
            _fp("run_shell", cmd="df -h /var"),
        )

    def test_11_the_april_loop_case_is_still_prevented(self):
        """The motivating defect: a planner re-issuing one command until
        it burned every iteration."""
        seen, ran = set(), 0
        for _ in range(4):
            fp = _fp("run_shell", cmd="systemctl status maez.service",
                     reason="check the service")
            if fp in seen:
                continue
            seen.add(fp)
            ran += 1
        self.assertEqual(ran, 1)

    def test_explanatory_keys_are_excluded_from_identity(self):
        params = execution_params(
            "read_file",
            {"path": PATH, "offset": 5, "reason": "r", "reasoning": "r2",
             "plain_english": "p", "why": "w", "purpose": "u", "intent": "i"},
        )
        self.assertEqual(set(params), {"path", "offset"})


class NegativeControlTests(unittest.TestCase):
    """The old key, reproduced, so the defect stays documented."""

    @staticmethod
    def _old_key(action, params):
        return (action, str(params.get("cmd") or params.get("path") or ""))

    def test_the_old_key_collapsed_every_window_of_a_file(self):
        keys = {
            self._old_key("read_file", {"path": PATH, "offset": o})
            for o in (0, 1186, 2372, 3558)
        }
        self.assertEqual(len(keys), 1, "the historical defect")
        new = {
            _fp("read_file", path=PATH, offset=o)
            for o in (0, 1186, 2372, 3558)
        }
        self.assertEqual(len(new), 4)

    def test_the_old_key_exempted_search_files_entirely(self):
        key = self._old_key("search_files",
                            {"pattern": "*x*", "directory": "/d", "offset": 30})
        # The guard was `if key in seen and key[1]` — an empty second
        # element could never suppress anything.
        self.assertEqual(key[1], "")
        self.assertTrue(_fp("search_files", pattern="*x*", directory="/d",
                            offset=30))

    def test_the_old_key_ignored_a_changed_shell_command_suffix(self):
        """It keyed on cmd, so shell was handled correctly — the defect
        was specific to actions whose identity lives outside cmd/path."""
        a = self._old_key("run_shell", {"cmd": "df -h /home"})
        b = self._old_key("run_shell", {"cmd": "df -h /var"})
        self.assertNotEqual(a, b)


class SuppressionMessageTruthTests(unittest.TestCase):
    """The message is a claim about what happened. It must be true."""

    def _source(self):
        import inspect

        from core.brain import brain_loop

        return inspect.getsource(brain_loop)

    def test_10_no_unconditional_claim_that_a_result_is_visible(self):
        from core.brain.brain_loop import repeat_suppressed_message

        text = repeat_suppressed_message(result_recorded=False)
        self.assertIn("REPEAT_SUPPRESSED", text)
        self.assertIn("No new execution occurred", text)
        self.assertNotIn("transcript", text)
        self.assertNotIn("already executed", text)
        self.assertIn("change the execution-relevant parameters", text)

    def test_the_result_pointer_appears_only_when_one_was_recorded(self):
        from core.brain.brain_loop import repeat_suppressed_message

        self.assertIn("appears above",
                      repeat_suppressed_message(result_recorded=True))
        self.assertNotIn("appears above",
                         repeat_suppressed_message(result_recorded=False))

    def test_the_old_false_claims_are_gone_from_the_loop(self):
        source = self._source()
        self.assertNotIn("The transcript above has the result", source)
        self.assertNotIn("ALREADY_RAN", source)
        self.assertIn("REPEAT_SUPPRESSED", source)


class SuppressedAttemptIsVisibleTests(unittest.TestCase):
    """9. A suppressed attempt never reaches ActionEngine, but it is a
    real cognitive event and must not vanish from the causal record."""

    def test_the_attempt_is_appended_to_the_transcript(self):
        import inspect

        from core.brain import brain_loop

        source = inspect.getsource(brain_loop)
        head, _, tail = source.partition("_prior = _seen_keys.get(_fingerprint)")
        window = tail[:1800]
        self.assertIn("transcript.append", window)
        self.assertIn('"result_status": "duplicate_suppressed"', window)
        self.assertIn('"failure_phase": "dedup"', window)
        self.assertIn('"execution_started": False', window)

    def test_the_body_packet_can_render_the_state(self):
        from core.cognition.body_evidence import _TYPED_STATUS

        self.assertIn("duplicate_suppressed", _TYPED_STATUS)

    def test_a_suppressed_event_never_reads_as_executed(self):
        from core.cognition.body_evidence import (
            STATUS_EXECUTED,
            _event_from_typed_state,
        )

        event = _event_from_typed_state(
            "read_file",
            {"authority_decision": "unknown", "execution_started": False,
             "execution_completed": False,
             "result_status": "duplicate_suppressed",
             "failure_phase": "dedup", "failure_reason": "collision"},
            {"args_summary": "{}"}, "", "",
        )
        self.assertNotEqual(event.status, STATUS_EXECUTED)
        self.assertFalse(event.execution_started)
        self.assertEqual(event.observation_returned, "no")


class NoPromptChangeTests(unittest.TestCase):
    """The 2x2 falsified the wording hypothesis; production wording stays."""

    def test_planner_system_prompt_is_unchanged(self):
        import inspect

        from core.brain import brain_loop

        self.assertIn(
            "For the tool step emit ONE TOOL_CALL line or DONE.",
            inspect.getsource(brain_loop),
        )


if __name__ == "__main__":
    unittest.main()
