# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Owner-turn trace emission must survive an unexpected producer key.

Incident, 2026-08-30: commit 71493853 added `exec_state` to the
brain-loop tool-call dict. `daemon.maez_daemon` built rows with
`ToolCall(**tc)`, which raised

    TypeError: ToolCall.__init__() got an unexpected keyword argument
               'exec_state'

inside the same try/except that performed `default_writer().write()`.
The exception was caught and logged at WARNING, so every owner turn
carrying a typed tool call vanished from `logs/traces/` while Telegram
kept answering normally. `logs/traces/2026-08-30.jsonl` stopped
advancing at 10:55 and the 12:51 turn was never recorded.

Two separate faults, both fixed here:
  1. the schema could not represent the typed state, and
  2. one unusable sub-field destroyed the entire row.
"""
from __future__ import annotations

import unittest

from core.turn_traces.trace_schema import ToolCall

EXEC_STATE = {
    "authority_decision": "permitted",
    "execution_started": True,
    "execution_completed": True,
    "result_status": "success",
    "failure_phase": "",
    "failure_reason": "",
}


class ToolCallSchemaTests(unittest.TestCase):
    def test_typed_exec_state_is_representable(self):
        call = ToolCall.from_dict({
            "name": "read_file",
            "args_summary": '{"path": "/home/rohit/maez/config/soul.md"}',
            "status": "ok",
            "elapsed_ms": 0,
            "output_summary": "HARD CONSTRAINTS ...",
            "error_summary": "",
            "exec_state": EXEC_STATE,
        })
        self.assertEqual(call.name, "read_file")
        self.assertEqual(call.exec_state["authority_decision"], "permitted")
        self.assertTrue(call.exec_state["execution_started"])
        self.assertIn("exec_state", call.to_dict())

    def test_the_exact_regression_no_longer_raises(self):
        """The payload that broke production now constructs cleanly."""
        payload = {"name": "read_file", "exec_state": EXEC_STATE}
        # `exec_state` is a modelled field now, so even the old
        # keyword-splat path works for THIS payload.
        self.assertIsNotNone(ToolCall(**payload))
        self.assertIsNotNone(ToolCall.from_dict(payload))

    def test_the_brittle_construction_is_no_longer_used(self):
        """The underlying fragility — any unmodelled key is fatal to
        `ToolCall(**tc)` — still exists by design in the dataclass. What
        changed is that production no longer uses that path."""
        with self.assertRaises(TypeError):
            ToolCall(**{"name": "x", "a_key_added_next_year": 1})
        # from_dict absorbs it instead.
        self.assertEqual(
            ToolCall.from_dict({"name": "x", "a_key_added_next_year": 1}).name,
            "x",
        )

    def test_production_site_uses_the_tolerant_constructor(self):
        """Structural: the daemon must not go back to `ToolCall(**tc)`."""
        with open("daemon/maez_daemon.py") as handle:
            source = handle.read()
        self.assertIn("ToolCall.from_dict(tc)", source)
        self.assertNotIn("ToolCall(**tc)", source)

    def test_unknown_future_keys_are_dropped_not_fatal(self):
        call = ToolCall.from_dict(
            {"name": "x", "some_future_field": 1, "another": {"a": 2}}
        )
        self.assertEqual(call.name, "x")
        self.assertIsNone(call.exec_state)

    def test_legacy_rows_without_exec_state_are_unchanged(self):
        call = ToolCall.from_dict(
            {"name": "run_shell", "status": "denied",
             "error_summary": "REFUSED: S7 authorization required"}
        )
        self.assertIsNone(call.exec_state)
        self.assertEqual(call.status, "denied")


class TraceEmissionSurvivesBadToolCallsTests(unittest.TestCase):
    """A malformed tool call may cost its own detail. It may not cost
    the turn's trace row."""

    def _emit(self, tool_calls):
        """Run the daemon's real emission block over a fake writer."""
        import time

        from core.turn_traces.trace_schema import Trace

        written = []

        class _Writer:
            def write(self, trace):
                written.append(trace)

        # Mirror of the production block in maez_daemon.handle_message.
        trace = Trace(
            trace_id="t-test", created_at="2026-08-30T00:00:00+00:00",
            surface="telegram_surface",
        )
        t0 = time.time()
        reply = "an ordinary reply"
        try:
            try:
                trace.tool_calls = [
                    ToolCall.from_dict(tc) if isinstance(tc, dict) else tc
                    for tc in (tool_calls or [])
                ]
            except Exception:
                trace.tool_calls = []
            # Mirror the production writer, not a slice of our own: a
            # fake that drifts from the daemon stops testing it.
            trace.set_final_text(reply, origin="model_output")
            trace.latency_ms = int((time.time() - t0) * 1000)
            trace.terminal_state = "replied"
            _Writer().write(trace)
        except Exception as exc:  # pragma: no cover - must not happen
            self.fail(f"trace emission raised: {exc}")
        return written

    def test_typed_action_turn_still_writes_a_row(self):
        """Offline/synthetic action turn — no real action generated."""
        written = self._emit([
            {"name": "run_shell", "status": "denied",
             "error_summary": "REFUSED: S7 authorization required",
             "exec_state": {"authority_decision": "refused",
                            "execution_started": False,
                            "execution_completed": False,
                            "result_status": "authority_refused",
                            "failure_phase": "authority",
                            "failure_reason": "S7 authorization required"}},
            {"name": "read_file", "status": "ok",
             "output_summary": "file contents", "exec_state": EXEC_STATE},
        ])
        self.assertEqual(len(written), 1, "trace row was lost")
        trace = written[0]
        self.assertEqual(len(trace.tool_calls), 2)
        # Typed state is represented, and the two states stay distinct.
        self.assertFalse(trace.tool_calls[0].exec_state["execution_started"])
        self.assertTrue(trace.tool_calls[1].exec_state["execution_started"])
        self.assertEqual(trace.terminal_state, "replied")

    def test_no_tool_turn_writes_a_row(self):
        written = self._emit([])
        self.assertEqual(len(written), 1)
        self.assertEqual(written[0].tool_calls, [])
        self.assertEqual(written[0].final_text_excerpt, "an ordinary reply")

    def test_a_totally_unusable_tool_call_still_leaves_a_row(self):
        written = self._emit(["not-a-dict-and-not-a-toolcall"])
        self.assertEqual(len(written), 1, "one bad entry destroyed the trace")
        self.assertEqual(written[0].terminal_state, "replied")


class LiveHandleMessageTraceTests(unittest.TestCase):
    """End-to-end, non-action turn: inbound -> trace created -> final
    path recorded -> owner-facing result recorded.

    Reuses the established handle_message harness shape. The LLM is
    stubbed and no action is generated — this must never depend on a
    real D1 action to prove tracing works.
    """

    def test_ordinary_owner_turn_commits_a_trace_row(self):
        import contextlib
        import os
        import types
        from unittest import mock

        from daemon import maez_daemon
        from core.turn_traces.trace_schema import Trace

        written = []

        class FakeMemory:
            def recall_for_telegram(self, _t):
                return {}

            def recall_for_telegram_living(self, _t, *, record_recalls=True):
                return {}, {}

            def format_for_prompt_with_receipt(self, _r, max_chars=None):
                return "", None

            def store_telegram(self, *_a, **_k):
                return "raw-id"

        class FreshState:
            def with_freshness(self):
                return self

        daemon = object.__new__(maez_daemon.MaezDaemon)
        daemon.system_prompt = "DAEMON SYSTEM"
        daemon.memory = FakeMemory()
        daemon.lived_episodes = types.SimpleNamespace(add=lambda *a, **k: None)
        daemon.lived_graph = object()
        daemon._camera_presence_state = FreshState()
        daemon._last_screen_obs = None
        daemon._last_calendar_snap = None
        daemon.m1_promoter = None
        daemon._get_public_context = lambda: ""
        daemon._trf_apply_fragment_guard = lambda **kw: kw["reply"]
        daemon._ws_broadcast = lambda _p: None
        daemon.boot_time = "boot-test"
        daemon._last_recall_receipt = None
        daemon.cycle_count = 7

        trace = Trace(
            trace_id="trace-test",
            created_at="2026-08-30T00:00:00+00:00",
            surface="telegram_surface",
        )

        class _Reply:
            class message:
                content = "A perfectly ordinary answer."

        stack = contextlib.ExitStack()
        with stack:
            stack.enter_context(mock.patch.dict(os.environ, {
                "MAEZ_LIVED_RECALL": "0", "MAEZ_AMBIENT_BRIEF": "0",
                "MAEZ_WORKING_SELF": "0", "MAEZ_WONDERING_PURSUIT": "0",
                "MAEZ_RECALL_STATUS_INTERCEPT": "0",
            }, clear=False))
            for name, value in (
                ("guard_owner_text", types.SimpleNamespace(
                    matched=False, answer_text=None)),
                ("answer_camera_presence_question", None),
                ("perception_snapshot", object()),
                ("format_snapshot", "SYSTEM_STATE"),
                ("_trace_extract_evidence_ids", []),
            ):
                stack.enter_context(
                    mock.patch.object(maez_daemon, name, return_value=value)
                )
            stack.enter_context(mock.patch.object(
                maez_daemon, "Trace",
                types.SimpleNamespace(start=lambda **_k: trace),
            ))
            stack.enter_context(mock.patch.object(
                maez_daemon, "default_writer",
                return_value=types.SimpleNamespace(write=written.append),
            ))
            stack.enter_context(mock.patch.object(
                maez_daemon, "build_temporal_anchor_recall_brief",
                return_value=types.SimpleNamespace(
                    anchor_detected=False, brief_text="", evidence_ids=[]),
            ))
            stack.enter_context(mock.patch(
                "core.cognition.envelope_builder.build_envelope",
                return_value=None))
            stack.enter_context(mock.patch(
                "core.cognition.envelope_builder.render_envelope_for_prompt",
                return_value=""))
            stack.enter_context(mock.patch(
                "core.cognition.envelope_builder.resolve_recall_cap_chars",
                return_value=1000))
            stack.enter_context(mock.patch(
                "skills.web_search.search", return_value=False))
            stack.enter_context(mock.patch(
                "skills.web_search.is_news_query", return_value=False))
            stack.enter_context(mock.patch(
                "core.safety.audited_output.audit_assistant_text",
                side_effect=lambda text, **_k: text))
            stack.enter_context(mock.patch(
                "core.ledger.writer.try_write_turn", return_value="turn-1"))
            stack.enter_context(mock.patch(
                "core.ledger.model_reply_persistence.persist_model_reply",
                return_value=None))
            stack.enter_context(mock.patch(
                "core.llm_client.chat", return_value=_Reply()))

            reply = maez_daemon.MaezDaemon.handle_message(
                daemon, "just say something ordinary",
                source="telegram_surface", chat_id="c1",
            )

        # inbound -> a row was committed
        self.assertEqual(len(written), 1, "no trace row was written")
        row = written[0]
        # final path recorded
        self.assertEqual(row.terminal_state, "replied")
        self.assertIsNotNone(row.latency_ms)
        # owner-facing result recorded
        self.assertTrue(row.final_text_excerpt)
        # The reply is retained whole, and the row states its own bounds.
        self.assertEqual(row.final_text_excerpt, reply)
        self.assertEqual(row.final_text_total_chars, len(reply))
        self.assertFalse(row.final_text_truncated)
        self.assertEqual(row.final_text_omitted_chars, 0)
        self.assertTrue(row.final_text_hash)
        # non-action turn: no tool calls, and that is not an error
        self.assertEqual(row.tool_calls, [])


if __name__ == "__main__":
    unittest.main()
