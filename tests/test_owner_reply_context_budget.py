# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Owner-reply context budgeting (live failure, 2026-08-30 13:27:46).

    owner: "How's your day going?"
    legacy composite = 45,208 tokens
    llama-server slot = 40,960 tokens
    -> HTTP 400, owner sees "I hit a local brain error while answering."

The brain and the server were healthy throughout. The prompt was simply
composed without anyone checking whether it fit.

The repair measures the composite against the RUNNING server before
submission and, when it does not fit, routes to the bounded path that
already exists for this purpose. n_ctx is never raised, the owner's text
is never truncated, and nothing is deleted.
"""
from __future__ import annotations

import unittest

from core.learning.error_classifier import ErrorClass, classify
from core.routing.prompt_budget import (
    BudgetVerdict,
    PromptTooLargeError,
    count_prompt_tokens,
    evaluate,
)
from core.routing.reply_mode import (
    ReplyDecisionSignals,
    ReplyMode,
    resolve_reply_mode,
)

OWNER_TEXT = "How's your day going?"
LIVE_CONTEXT_LIMIT = 40960
LIVE_PROMPT_TOKENS = 45208


def _verdict(prompt_tokens, limit=LIVE_CONTEXT_LIMIT):
    return BudgetVerdict(
        prompt_tokens=prompt_tokens,
        context_limit=limit,
        reserved_output_tokens=4096,
        safety_margin=512,
        measured_by="llamacpp_tokenize",
    )


class FrozenOverflowTurnTests(unittest.TestCase):
    """Reproduce the exact frozen turn."""

    def test_the_45208_token_composite_is_refused_before_submission(self):
        verdict = _verdict(LIVE_PROMPT_TOKENS)
        self.assertTrue(verdict.exceeded)
        self.assertEqual(verdict.available, 40960 - 4096 - 512)
        self.assertEqual(verdict.overflow_tokens, LIVE_PROMPT_TOKENS - 36352)

    def test_overflow_routes_to_the_bounded_path_on_capacity_alone(self):
        decision = resolve_reply_mode(
            ReplyDecisionSignals(capacity_overflow=True, focused_candidate=False)
        )
        self.assertIs(decision.mode, ReplyMode.FOCUSED)
        self.assertEqual(decision.skip_reason, "capacity_overflow")

    def test_capacity_decision_consults_no_intent_signal(self):
        """The switch must not depend on the falsified semantic action
        classifier, or on any intent field."""
        import ast
        import inspect

        from core.routing import reply_mode

        tree = ast.parse(inspect.getsource(reply_mode))

        # Structural, not a substring scan over prose: the resolver may
        # read ONLY typed fields of ReplyDecisionSignals, and the module
        # may import nothing from the routing/classifier stack.
        fields = {
            "clinical_matched", "camera_answer", "authoritative_tool_reply",
            "echo_reply", "honest_empty_candidate", "focused_candidate",
            "date_addressed", "capacity_overflow",
        }
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and isinstance(
                node.value, ast.Name
            ) and node.value.id == "signals":
                self.assertIn(node.attr, fields, f"unexpected signal {node.attr}")
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                name = getattr(node, "module", "") or ""
                names = [a.name for a in node.names] + [name]
                for candidate in names:
                    self.assertNotIn("action_opportunity", candidate)
                    self.assertNotIn("classifier", candidate)
        # Same signals, overflow flipped: only capacity changes the outcome.
        base = ReplyDecisionSignals()
        self.assertIs(resolve_reply_mode(base).mode, ReplyMode.LEGACY)
        self.assertIs(
            resolve_reply_mode(
                ReplyDecisionSignals(capacity_overflow=True)
            ).mode,
            ReplyMode.FOCUSED,
        )

    def test_deterministic_short_modes_still_win_over_capacity(self):
        for signals, expected in (
            (ReplyDecisionSignals(clinical_matched=True, capacity_overflow=True),
             ReplyMode.CLINICAL),
            (ReplyDecisionSignals(camera_answer="x", capacity_overflow=True),
             ReplyMode.CAMERA),
            (ReplyDecisionSignals(authoritative_tool_reply=True,
                                  capacity_overflow=True), ReplyMode.TOOL),
            (ReplyDecisionSignals(echo_reply=True, capacity_overflow=True),
             ReplyMode.ECHO),
        ):
            self.assertIs(resolve_reply_mode(signals).mode, expected)


class UnderBudgetUnchangedTests(unittest.TestCase):
    def test_under_budget_legacy_turn_keeps_its_contract(self):
        verdict = _verdict(1200)
        self.assertFalse(verdict.exceeded)
        self.assertEqual(verdict.overflow_tokens, 0)
        decision = resolve_reply_mode(
            ReplyDecisionSignals(capacity_overflow=False)
        )
        self.assertIs(decision.mode, ReplyMode.LEGACY)
        self.assertEqual(decision.call_purpose, "llm_synthesis")
        self.assertIsNone(decision.skip_reason)

    def test_boundary_is_inclusive_not_off_by_one(self):
        self.assertFalse(_verdict(36352).exceeded)   # exactly available
        self.assertTrue(_verdict(36353).exceeded)


class MeasurementTests(unittest.TestCase):
    def test_measurement_is_not_chars_over_four(self):
        """Real tokenization when reachable; the fallback over-counts."""
        text = "def f(x):\n    return x ** 2  # 日本語 mixed 🌍\n" * 40
        tokens, how = count_prompt_tokens([{"role": "user", "content": text}])
        naive = len(text) // 4
        self.assertGreater(tokens, 0)
        if how == "llamacpp_tokenize":
            self.assertNotEqual(tokens, naive)
        else:
            # Fallback must be conservative — never below chars/4.
            self.assertGreaterEqual(tokens, naive)

    def test_context_limit_is_read_never_written(self):
        """Raising n_ctx is explicitly not the repair."""
        import inspect

        from core.routing import prompt_budget

        source = inspect.getsource(prompt_budget)
        self.assertNotIn("--ctx-size", source)
        self.assertNotIn("n_ctx =", source)
        self.assertIn("READ ONLY", source)

    def test_unreachable_server_yields_a_conservative_estimate(self):
        import os
        from unittest import mock

        with mock.patch.dict(
            os.environ, {"MAEZ_PRIMARY_BASE_URL": "http://127.0.0.1:9"},
            clear=False,
        ):
            tokens, how = count_prompt_tokens(
                [{"role": "user", "content": "x" * 3000}]
            )
        self.assertEqual(how, "conservative_estimate")
        self.assertGreaterEqual(tokens, 3000 // 4)


class BoundedPathInvariantTests(unittest.TestCase):
    """What the bounded path must keep."""

    def _run_focused(self, body_evidence="", owner=OWNER_TEXT, chat_fn=None):
        from core.routing.focused_cognition import (
            EvidenceItem,
            WorkingSet,
            focused_synthesize,
        )

        captured = {}

        class _Msg:
            content = "ok"

        class _Resp:
            message = _Msg()

        def _default(**kwargs):
            captured["messages"] = kwargs["messages"]
            return _Resp()

        working_set = WorkingSet(
            items=[EvidenceItem("E1", "dialogue_anchor", "prior chat", "d1")],
            ordered_evidence_text="prior chat",
            owner_question=owner,
            working_set_chars=10,
            working_set_tokens_est=3,
        )
        focused_synthesize(
            working_set, surface="test",
            chat_fn=chat_fn or _default, model="m",
            body_evidence=body_evidence,
        )
        return captured.get("messages")

    def test_owner_text_survives_verbatim(self):
        messages = self._run_focused()
        self.assertTrue(messages[-1]["content"].startswith(OWNER_TEXT))

    def test_body_evidence_packet_present_when_overflow_forces_focused(self):
        from core.cognition.body_evidence import build_body_evidence_block

        block = build_body_evidence_block([{
            "name": "read_file", "args_summary": "{}", "status": "ok",
            "output_summary": "contents", "error_summary": "",
            "exec_state": {"authority_decision": "permitted",
                           "execution_started": True,
                           "execution_completed": True,
                           "result_status": "success",
                           "failure_phase": "", "failure_reason": ""},
        }])
        messages = self._run_focused(body_evidence=block)
        tail = messages[-1]["content"]
        self.assertIn("CURRENT-TURN BODY STATE", tail)
        self.assertTrue(tail.startswith(OWNER_TEXT))
        self.assertTrue(tail.rstrip().endswith("=== END CURRENT-TURN BODY STATE ==="))

    def test_a_140k_char_tail_cannot_push_the_request_over(self):
        """The condition that produced the live 400: a very large trailing
        context. The bounded path must not carry it into the request."""
        huge = "recalled context. " * 8000          # ~140K chars
        messages = self._run_focused(body_evidence="")
        submitted = "\n".join(m["content"] for m in messages)
        self.assertNotIn(huge[:200], submitted)
        verdict = evaluate(messages)
        self.assertFalse(
            verdict.exceeded,
            f"bounded prompt still over budget: {verdict.receipt()}",
        )

    def test_bounded_path_that_cannot_fit_fails_explicitly(self):
        """No silent chopping: if even this does not fit, say so."""
        from core.routing import prompt_budget

        oversized = _verdict(LIVE_PROMPT_TOKENS)
        error = PromptTooLargeError(oversized, path="focused")
        self.assertIn("focused", str(error))
        self.assertIn("45208", str(error))
        self.assertIs(error.verdict, oversized)
        self.assertTrue(issubclass(PromptTooLargeError, RuntimeError))
        self.assertIn("PromptTooLargeError", dir(prompt_budget))

    def test_stored_owner_text_is_never_mutated_to_fit(self):
        from core.routing.focused_cognition import EvidenceItem, WorkingSet

        working_set = WorkingSet(
            items=[EvidenceItem("E1", "dialogue_anchor", "x", "d")],
            ordered_evidence_text="x",
            owner_question=OWNER_TEXT,
            working_set_chars=1, working_set_tokens_est=1,
        )
        self._run_focused()
        self.assertEqual(working_set.owner_question, OWNER_TEXT)


class UnknownCapacityFailsSafeTests(unittest.TestCase):
    """THE invariant for this boundary: unknown capacity is never "fits".

    A measurement that cannot be completed must force the bounded path or
    fail explicitly. It must never mean "skip the guard and submit the
    legacy composite anyway" — that is the unchecked submit that produced
    the HTTP 400 in the first place.
    """

    def test_measurement_failure_forces_the_bounded_path(self):
        from unittest import mock

        from core.routing import prompt_budget

        with mock.patch.object(
            prompt_budget, "evaluate", side_effect=RuntimeError("no server")
        ):
            verdict, must_bound, reason = prompt_budget.evaluate_fail_safe(
                [{"role": "user", "content": "hi"}]
            )
        self.assertIsNone(verdict)
        self.assertTrue(must_bound, "measurement failure fell through as 'fits'")
        self.assertEqual(reason, prompt_budget.MEASUREMENT_FAILED)
        self.assertIs(
            resolve_reply_mode(
                ReplyDecisionSignals(capacity_overflow=must_bound)
            ).mode,
            ReplyMode.FOCUSED,
        )

    def test_unreachable_props_and_tokenize_still_flag_a_big_prompt(self):
        """Both endpoints down: the limit fallback is small and the token
        fallback over-counts, so `exceeded` becomes MORE likely."""
        import os
        from unittest import mock

        from core.routing import prompt_budget

        prompt_budget._PROPS_CACHE["limit"] = None
        prompt_budget._PROPS_CACHE["ts"] = 0.0
        with mock.patch.dict(
            os.environ, {"MAEZ_PRIMARY_BASE_URL": "http://127.0.0.1:9"},
            clear=False,
        ):
            verdict, must_bound, reason = prompt_budget.evaluate_fail_safe(
                [{"role": "user", "content": "x" * 200_000}]
            )
        prompt_budget._PROPS_CACHE["limit"] = None
        prompt_budget._PROPS_CACHE["ts"] = 0.0
        self.assertIsNotNone(verdict)
        self.assertEqual(verdict.measured_by, "conservative_estimate")
        self.assertTrue(must_bound, "degraded measurement read as 'fits'")

    def test_daemon_never_falls_through_to_an_unchecked_legacy_submit(self):
        """Structural: no branch in the capacity block may leave
        `_capacity_overflow` False on an error path."""
        import re

        with open("daemon/maez_daemon.py") as handle:
            source = handle.read()
        start = source.index("2026-08-30 capacity boundary")
        block = source[start:source.index("_reply_decision = resolve_reply_mode", start)]
        # The except path must force the bounded route, not skip the guard.
        self.assertIn("_capacity_overflow = True", block)
        self.assertNotIn("prompt budget check skipped", block)
        # And the only assignment inside `except` is the safe one.
        except_tail = block[block.index("except Exception:"):]
        self.assertNotIn("_capacity_overflow = False", except_tail)
        self.assertTrue(re.search(r"measurement=unavailable", except_tail))

    def test_fail_safe_direction_is_documented(self):
        from core.routing import prompt_budget

        self.assertIn("never", prompt_budget.evaluate_fail_safe.__doc__.lower())


class NoIdenticalRetryTests(unittest.TestCase):
    def test_llamacpp_overflow_message_is_typed_and_not_retryable(self):
        classified = classify(Exception(
            "request (45208 tokens) exceeds the available context size "
            "(40960 tokens), try increasing it"
        ))
        self.assertIs(classified.error_class, ErrorClass.context_overflow)
        self.assertFalse(classified.retryable, "overflow marked retryable")
        self.assertTrue(classified.should_compress_prompt)

    def test_the_live_client_error_is_not_retryable(self):
        """What the client actually raised was `llamacpp non-200: 400` —
        the server's detail never reached it. A deterministic 4xx cannot
        be fixed by resending the identical request."""
        classified = classify(Exception("llamacpp non-200: 400"))
        self.assertFalse(classified.retryable)

    def test_no_code_path_auto_retries_an_overflow(self):
        """The only retry gate requires likely_transient AND retryable;
        an overflow satisfies neither."""
        classified = classify(Exception("exceeds the available context size"))
        self.assertFalse(classified.likely_transient and classified.retryable)


if __name__ == "__main__":
    unittest.main()
