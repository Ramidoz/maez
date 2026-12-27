# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""Tool-visible cognition routing — the replacement for Route 1.

    owner turn -> tool-visible cognition
      no tool -> transcript="" -> existing synthesis path, UNCHANGED
      tool    -> existing ActionEngine -> cards / S7 -> execution if authorized

The brain decides whether a limb is relevant. The substrate still decides
whether it may move. Seeing a capability is not authority to exercise it.

Both pre-gates built for this job were falsified on real owner language,
so no classifier verdict routes anything here. `action_intent` survives as
telemetry only.
"""

from __future__ import annotations

import inspect
import unittest
from unittest import mock

import core.brain.brain_loop as bl


class TheGateIsGoneFromRouting(unittest.TestCase):
    def test_routing_depends_only_on_the_flag(self):
        """No classifier verdict may gate access to capabilities."""
        for intent in ("none", "explicit_request", "capability_question",
                       "deterministic_fact"):
            r = bl.make_dispatcher_result(transcript="x", action_intent=intent)
            self.assertFalse(
                r.should_run_jarvis,
                "flag absent must never route into the tool loop",
            )

    def test_no_classifier_appears_in_the_routing_property(self):
        src = inspect.getsource(bl._DispatcherPathResult.should_run_jarvis.fget)
        for gone in ("action_intent ==", "explicit_request",
                     "action_opportunity", "semantic", "classify"):
            self.assertNotIn(
                gone, src.split('"""')[-1],
                f"a {gone!r} term is back in the routing decision",
            )

    def test_route_1_is_not_a_fallback(self):
        """The falsified semantic organ must not be reachable from routing."""
        src = inspect.getsource(bl)
        idx = src.find("def should_run_jarvis")
        window = src[idx: idx + 2000]
        self.assertNotIn("action_opportunity", window)


class OrdinaryTurnsReachUnchangedSynthesis(unittest.TestCase):
    """THE structural invariant, proven at the real call site.

    When the planner chooses no tool, run_brain_loop must return an empty
    transcript — because the transcript is the ONLY channel into the
    owner-facing synthesis stage. Empty transcript means synthesis receives
    byte-identical input to the ordinary conversational path, so merely
    entering tool-aware planning cannot contaminate Maez's voice.
    """

    #: MUST be an utterance that actually reaches the planner. An earlier
    #: version used "how are you feeling today?", which _should_run_jarvis_loop
    #: rejects — so run_brain_loop early-returned _empty() and the test passed
    #: on a transcript the planner never produced. A test that agrees with the
    #: code by sharing its blind spot proves nothing.
    REACHES_PLANNER = "check the disk usage"

    def _run(self, planner_reply):
        """Drive the REAL run_brain_loop with a stubbed model reply."""
        class _Resp:
            class message:  # noqa: N801
                content = planner_reply

        engine = mock.MagicMock(technical_experience=None)
        with mock.patch.object(bl._llm_client, "chat", return_value=_Resp()) as chat:
            res = bl.run_brain_loop(
                self.REACHES_PLANNER,
                action_engine=engine,
                get_pipeline=lambda: None,
                user_id="rohit", chat_id="1", surface="telegram_surface",
                return_structured=True,
            )
        # CONTROL: without this the whole class is vacuous.
        assert chat.call_count > 0, (
            "the planner never ran — this test would pass on an early return"
        )
        return res, engine

    def test_the_control_holds_the_planner_actually_runs(self):
        """If this fails, every invariant below is meaningless."""
        self.assertTrue(bl._should_run_jarvis_loop(self.REACHES_PLANNER))

    def test_done_yields_empty_transcript_and_executes_nothing(self):
        res, engine = self._run("DONE")
        self.assertEqual(
            res.transcript, "",
            "a no-tool turn produced a non-empty transcript; synthesis input "
            "would differ from the ordinary conversational path",
        )
        engine._execute_action.assert_not_called()

    def test_malformed_planner_output_fails_closed(self):
        """Unparseable output must not become an inferred action."""
        res, engine = self._run("I think maybe you should run df -h probably")
        self.assertEqual(res.transcript, "")
        engine._execute_action.assert_not_called()

    def test_prose_is_not_treated_as_a_tool_call(self):
        res, engine = self._run("I'm doing well, thanks for asking.")
        engine._execute_action.assert_not_called()


class AuthorityIsUnchangedDownstream(unittest.TestCase):
    def test_the_action_tier_map_is_untouched(self):
        from core.actions.action_engine import ACTION_TIERS

        self.assertEqual(ACTION_TIERS.get("run_shell"), 2)
        self.assertEqual(ACTION_TIERS.get("write_any_file"), 2)
        self.assertEqual(ACTION_TIERS.get("self_dev.propose_tests"), 0)

    def test_self_dev_remains_reachable_through_the_real_planner(self):
        """The D1 affordance must still be advertised and allowlisted."""
        from core.actions.action_engine import ActionEngine
        from core.cognition import capability_discovery as discovery

        engine = object.__new__(ActionEngine)
        self.assertIn("self_dev.propose_tests=selectable", discovery.bootstrap(engine))
        self.assertIn("self_dev.propose_tests", discovery.selectable_names(engine))

    def test_seeing_a_capability_is_not_authority(self):
        """Nothing in routing may grant execution."""
        src = inspect.getsource(bl._DispatcherPathResult.should_run_jarvis.fget)
        for leak in ("s7", "authoriz", "grant", "execute"):
            self.assertNotIn(leak, src.lower().split('"""')[-1])


if __name__ == "__main__":
    unittest.main()
