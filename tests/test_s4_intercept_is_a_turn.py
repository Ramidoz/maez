# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Interception is still experience.

THE DEFECT (live, 2026-09-02 04:27:50Z)

    The S4 branch in ``run_inbound_turn`` returned the canned reply
    before ``handle_message``. Nothing recorded the turn: no trace, no
    raw-store row, and an A3 ledger that is byte-inert until birth. The
    OWNER'S OWN UTTERANCE was absent from every store. Two adapter log
    lines were the only evidence the turn ever happened.

Checks C1-C4 and C6 of the pre-registered repair
(docs/superpowers/specs/2026-09-02-medical-false-positive-repair.md).
"""
from __future__ import annotations

import ast
import asyncio
import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from core.cognition.delivered_origin import (
    ORIGIN_SUBSTRATE_CANNED_REPLY,
    NON_MAEZ_ORIGINS,
    substrate_event_text,
)

_PROBE_ROOT = os.environ.get("TMPDIR", "/tmp")
# A single-claim genuine medical-fact request. Deliberately NOT the frozen
# incident text: this test proves the RECORD, and must keep proving it
# after the classifier stops firing on mixed utterances.
_CLINICAL_TEXT = "what are the side effects of ibuprofen?"


class FakeMemory:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def store_telegram(self, content, **kwargs):
        self.calls.append({"content": content, **kwargs})
        return f"mem-{len(self.calls)}"


def _run_intercepted_turn(tmp: str, memory) -> tuple[str, list[dict]]:
    """Drive the LIVE seam, not a stub above it."""
    import daemon.inbound_core as core_mod
    from core.turn_traces import trace_writer as tw_mod
    from tests.test_inbound_core_equivalence import (
        FakeDaemon,
        _make_inline_run_in_executor,
    )

    trace_dir = Path(tmp) / "traces"
    env = {
        "MAEZ_PRIVATE_THOUGHTS_PATH": str(Path(tmp) / "pt.db"),
        "MAEZ_DATA": str(Path(tmp) / "data"),
    }
    fake_daemon = FakeDaemon([], pipe=None, memory=memory)
    loop = asyncio.new_event_loop()
    inline_run, _ = _make_inline_run_in_executor(loop)
    try:
        with mock.patch.dict(os.environ, env, clear=False):
            os.environ.pop("MAEZ_LEDGER_WRITES", None)
            with mock.patch.object(
                tw_mod, "_default_writer_singleton", tw_mod.TraceWriter(trace_dir)
            ), mock.patch.object(
                loop, "run_in_executor", inline_run
            ), mock.patch.object(
                core_mod, "surface_parity_enabled", lambda: False
            ), mock.patch.object(
                core_mod, "get_shared_executor", lambda: None
            ):
                answer = loop.run_until_complete(
                    core_mod.run_inbound_turn(
                        daemon=fake_daemon,
                        text=_CLINICAL_TEXT,
                        chat_id="222",
                        resolved_user_id="111",
                        reply_to_message_id=None,
                        context_note=None,
                        photo_analysis=None,
                        is_photo_turn=False,
                        owner_surface_label="telegram_surface",
                        user_id="rohit",
                        channel="telegram_text",
                        owner_auth_factory=lambda: None,
                        observe_turn_label="telegram_turn",
                        chat_history_turns=3,
                        action_engine="actions",
                        get_pipeline=lambda: None,
                        chat_history_provider=lambda limit: [],
                        try_proposal_intent=None,
                        try_search_commitment_intent=None,
                        search_commitment_controller=lambda: None,
                        audit_surface_reply=lambda text, surface: text,
                        clean_exchange=lambda text: text,
                        send_intermediate=lambda text: None,
                        send_progress_receipt=lambda *a, **k: None,
                    )
                )
    finally:
        loop.close()
    rows = []
    for path in sorted(trace_dir.glob("*.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rows.append(json.loads(line))
    return answer, rows


class S4InterceptIsATurnTests(unittest.TestCase):
    def test_c1_the_intercepted_turn_writes_one_canonical_trace(self):
        with TemporaryDirectory(dir=_PROBE_ROOT) as tmp:
            answer, rows = _run_intercepted_turn(tmp, FakeMemory())
        self.assertTrue(answer, "the boundary reply must still ship")
        self.assertEqual(
            len(rows), 1,
            f"an intercepted turn must produce exactly one trace; got {len(rows)}",
        )
        row = rows[0]
        self.assertEqual(row.get("terminal_state"), "s4_intercept")
        self.assertEqual(
            row.get("user_text"), _CLINICAL_TEXT,
            "the trace must carry the owner's FULL utterance",
        )
        self.assertEqual(
            row.get("inference_passes"), [],
            "cognition did not run; the empty list is the honest statement",
        )
        self.assertFalse(
            row.get("s4_intercept", {}).get("cognition_ran", True),
            "the trace must say cognition did not run",
        )
        self.assertEqual(
            row.get("s4_intercept", {}).get("trigger_class"),
            "medical_fact_request",
        )

    def test_c2_c3_the_owner_utterance_is_stored_with_substrate_authorship(self):
        memory = FakeMemory()
        with TemporaryDirectory(dir=_PROBE_ROOT) as tmp:
            answer, _ = _run_intercepted_turn(tmp, memory)
        self.assertEqual(
            len(memory.calls), 1,
            "the intercepted exchange must be stored exactly once",
        )
        call = memory.calls[0]
        self.assertIn(
            _CLINICAL_TEXT, call["content"],
            "the owner's utterance must survive into the raw store",
        )
        self.assertIn(answer, call["content"], "delivered bytes are history")
        self.assertEqual(
            call.get("delivered_text_origin"), ORIGIN_SUBSTRATE_CANNED_REPLY
        )
        self.assertIn(
            ORIGIN_SUBSTRATE_CANNED_REPLY, NON_MAEZ_ORIGINS,
            "the origin used must already forbid Maez-speech rendering",
        )

    def test_c4_history_never_renders_the_canned_reply_as_maez_speech(self):
        from core.brain.conversation_history import history_to_messages
        from skills.surface.maez_adapter import _clean_exchange

        memory = FakeMemory()
        with TemporaryDirectory(dir=_PROBE_ROOT) as tmp:
            answer, _ = _run_intercepted_turn(tmp, memory)
        stored = memory.calls[0]
        # Reproduce the LIVE chain: the raw archive row is cleaned by the
        # adapter and the metadata rides alongside as `metadata`, exactly
        # as daemon/inbound_core.py builds `chat_history`. Feeding the raw
        # document straight in would test a shape the renderer never sees.
        messages = history_to_messages([
            {
                "content": _clean_exchange(stored["content"]),
                "metadata": {
                    "type": "telegram_exchange",
                    "delivered_text_origin": stored["delivered_text_origin"],
                },
            }
        ])
        assistant = [m for m in messages if m["role"] == "assistant"]
        self.assertEqual(len(assistant), 1)
        rendered = assistant[0]["content"]
        self.assertEqual(rendered, substrate_event_text(ORIGIN_SUBSTRATE_CANNED_REPLY))
        self.assertNotIn(
            answer, rendered,
            "the canned sentence must not come back as something Maez said",
        )
        user = [m for m in messages if m["role"] == "user"]
        self.assertIn(
            _CLINICAL_TEXT, user[0]["content"],
            "the owner's words stay the owner's words",
        )

    def test_c6_the_delivered_bytes_are_unchanged_by_the_repair(self):
        from core.safety.clinical_boundary import guard_owner_text, _reset_for_tests

        _reset_for_tests()
        expected = guard_owner_text(
            _CLINICAL_TEXT, surface="telegram_surface"
        ).answer_text
        _reset_for_tests()
        with TemporaryDirectory(dir=_PROBE_ROOT) as tmp:
            answer, _ = _run_intercepted_turn(tmp, FakeMemory())
        self.assertEqual(
            answer, expected,
            "this repair changes the record, not the reply",
        )

    def test_an_untyped_s4_row_is_still_not_read_as_maez_speech(self):
        """Defense in depth for rows no producer typed.

        Identity against the templates this codebase wrote — the same
        mechanism the 2026-08-30 repair used for error fallbacks, not a
        semantic guess about medical-sounding text.
        """
        from core.cognition.delivered_origin import (
            classify_delivered_text,
            must_not_render_as_maez,
        )
        from core.safety.clinical_boundary import (
            APPROVED_TEMPLATES,
            CRISIS_BOUNDARY_PHRASE,
        )

        canned = [v for variants in APPROVED_TEMPLATES.values() for v in variants]
        canned.append(CRISIS_BOUNDARY_PHRASE)
        self.assertTrue(canned)
        for text in canned:
            with self.subTest(text=text[:40]):
                origin = classify_delivered_text(text)
                self.assertEqual(origin, ORIGIN_SUBSTRATE_CANNED_REPLY)
                self.assertTrue(must_not_render_as_maez(origin))
        self.assertEqual(
            classify_delivered_text("I made pasta and it went fine."),
            "model_output",
            "ordinary Maez speech must keep its authorship",
        )

    def test_the_record_call_precedes_the_return_on_the_live_branch(self):
        """A record written after the return would never run.

        Structural, not textual: walks the real AST of the S4 branch.
        """
        src = Path("daemon/inbound_core.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        fn = next(
            n for n in ast.walk(tree)
            if isinstance(n, ast.AsyncFunctionDef) and n.name == "run_inbound_turn"
        )
        branch = None
        for node in ast.walk(fn):
            if not isinstance(node, ast.If):
                continue
            test = node.test
            if (
                isinstance(test, ast.Attribute)
                and test.attr == "matched"
                and isinstance(test.value, ast.Name)
                and test.value.id == "_s4_result"
            ):
                branch = node
                break
        self.assertIsNotNone(branch, "the S4 matched branch must exist")
        record_lines = [
            n.lineno for n in ast.walk(branch)
            if isinstance(n, ast.Call)
            and isinstance(n.func, ast.Name)
            and n.func.id == "_s4_record_intercepted_turn"
        ]
        return_lines = [
            n.lineno for n in ast.walk(branch) if isinstance(n, ast.Return)
        ]
        self.assertEqual(
            len(record_lines), 1, "the branch records the turn exactly once"
        )
        self.assertTrue(return_lines, "the branch must still answer the owner")
        self.assertLess(
            record_lines[0], min(return_lines),
            "the record must be written BEFORE any path returns a reply",
        )
        # The mixed-utterance path falls THROUGH to cognition instead of
        # returning, so the record must also precede that fall-through.
        assigns = [
            n.lineno for n in ast.walk(branch)
            if isinstance(n, ast.Assign)
            and any(
                isinstance(t, ast.Name) and t.id == "_s4_boundary_prefix"
                for t in n.targets
            )
        ]
        self.assertTrue(assigns, "the mixed path must set the boundary prefix")
        self.assertLess(record_lines[0], min(assigns))


if __name__ == "__main__":
    unittest.main()
