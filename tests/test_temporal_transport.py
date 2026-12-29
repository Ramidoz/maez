# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""One "now", handed to the stage that acts and the stage that speaks.

THE DEFECT (proven 2026-09-02 by the owner-turn prompt-topology census)

    The planner had NO representation of the present — a 79-character
    tool-planning instruction and conversation history. Focused synthesis
    had none either. Only the proactive mouth had a clock. Asked "what
    time do you think it is now?", Maez spent a tool call on `date`.

Checks T1-T3, T8-T15. T4-T7 are the live witness.
"""
from __future__ import annotations

import ast
import unittest
from pathlib import Path


def _fn(path: str, name: str):
    tree = ast.parse(Path(path).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            return node
    raise AssertionError(f"{name} not found in {path}")


def _calls(node) -> set:
    return {
        (getattr(c.func, "id", None) or getattr(c.func, "attr", None))
        for c in ast.walk(node) if isinstance(c, ast.Call)
    }


class OnePacketPerTurn(unittest.TestCase):
    def test_t1_t2_t3_one_read_one_summary_one_packet(self):
        from core.body.runtime_presence import temporal_packet

        src = Path("core/body/runtime_presence.py").read_text(encoding="utf-8")
        node = _fn("core/body/runtime_presence.py", "temporal_packet")
        called = _calls(node)
        self.assertIn("current_clock_fact", called)
        self.assertIn("summarize_since", called)
        # exactly one of each inside the builder
        names = [
            (getattr(c.func, "id", None) or getattr(c.func, "attr", None))
            for c in ast.walk(node) if isinstance(c, ast.Call)
        ]
        self.assertEqual(names.count("current_clock_fact"), 1)
        self.assertEqual(names.count("summarize_since"), 1)
        del src, temporal_packet

    def test_t13_the_packet_carries_both_facts_and_their_provenance(self):
        import os
        from unittest import mock
        from core.body import runtime_presence as rp

        with mock.patch.dict(os.environ, {rp.FLAG: "1"}, clear=False):
            text, receipt = rp.temporal_packet(None)
        self.assertIn("TEMPORAL PROPRIOCEPTION", text)
        self.assertIn("CURRENT CLOCK", text)
        self.assertIn("provenance", text)
        for field in ("local_human", "timezone_name", "utc_offset",
                      "observed_at_utc", "provenance"):
            self.assertTrue(receipt["clock_fact"].get(field), f"missing {field}")
        self.assertTrue(receipt["sha256"])

    def test_t7_the_packet_is_deterministic_for_its_inputs(self):
        """Same artifact to both consumers, so the hash must be the artifact."""
        import hashlib
        import os
        from unittest import mock
        from core.body import runtime_presence as rp

        with mock.patch.dict(os.environ, {rp.FLAG: "1"}, clear=False):
            text, receipt = rp.temporal_packet(None)
        self.assertEqual(
            receipt["sha256"], hashlib.sha256(text.encode("utf-8")).hexdigest()
        )


class BothConsumersReceiveTheSameArtifact(unittest.TestCase):
    def test_t8_neither_consumer_reads_a_clock_of_its_own(self):
        for path, fname in (("core/brain/brain_loop.py", "run_brain_loop"),
                            ("core/routing/focused_cognition.py", "focused_synthesize")):
            node = _fn(path, fname)
            called = _calls(node)
            for banned in ("current_clock_fact", "temporal_packet",
                           "summarize_since", "now", "utcnow"):
                self.assertNotIn(
                    banned, called,
                    f"{fname} must receive the packet, not build one ({banned})",
                )
            self.assertIn(
                "temporal_packet",
                {a.arg for a in node.args.args + node.args.kwonlyargs},
                f"{fname} must accept the packet",
            )

    def test_the_packet_is_built_once_upstream_of_the_planner(self):
        src = Path("daemon/inbound_core.py").read_text(encoding="utf-8")
        build = src.index("_temporal_packet, _temporal_receipt = _tp(")
        planner = src.index('producer="inbound_core.brain_loop_dispatch"')
        self.assertLess(build, planner, "built before the planner runs")
        self.assertIn("temporal_packet=_temporal_packet", src)
        self.assertIn("temporal_receipt=_temporal_receipt", src)

    def test_both_consumers_declare_it_for_frame_addressed_proof(self):
        for path in ("core/brain/brain_loop.py", "core/routing/focused_cognition.py"):
            src = Path(path).read_text(encoding="utf-8")
            self.assertIn("with_declared_artifacts", src)
            self.assertIn('"temporal_proprioception"', src)

    def test_t9_out_of_scope_stages_do_not_receive_it(self):
        for path in ("skills/card_reply_classifier.py", "core/cognition/audit.py"):
            src = Path(path).read_text(encoding="utf-8")
            self.assertNotIn(
                "temporal_proprioception", src,
                f"{path} is out of coverage by role",
            )

    def test_t10_the_dormant_proposer_is_declared_not_wired(self):
        src = Path("core/brain/conversation_controller.py").read_text(encoding="utf-8")
        self.assertIn("conversation_controller.next_step_proposer", src)
        self.assertNotIn("temporal_packet", src, "known_conditional_unwired")


class NothingElseMoved(unittest.TestCase):
    def test_t11_sys_prompt_is_untouched(self):
        """Structural: nothing appends the packet to the legacy composite.

        A window scan flagged the packet's own construction, which happens
        nearby but never enters sys_prompt.
        """
        tree = ast.parse(Path("daemon/maez_daemon.py").read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (isinstance(node, ast.AugAssign)
                    and isinstance(node.target, ast.Name)
                    and node.target.id == "sys_prompt"):
                self.assertNotIn(
                    "_temporal_packet", ast.dump(node.value),
                    "the legacy composite must not carry the packet",
                )
            if (isinstance(node, ast.Assign)
                    and any(isinstance(t, ast.Name) and t.id == "sys_prompt"
                            for t in node.targets)):
                self.assertNotIn("_temporal_packet", ast.dump(node.value))

    def test_t12_the_autonomous_cycle_system_message_is_byte_stable(self):
        src = Path("daemon/maez_daemon.py").read_text(encoding="utf-8")
        self.assertIn(
            "instructions = _QUIET_CYCLE_INSTRUCTIONS if quiet_reads else _STATIC_CYCLE_INSTRUCTIONS\n"
            '        system_content = self.system_prompt + "\\n\\n" + instructions',
            src,
            "the KV-stable cycle system message must not gain a mutating packet",
        )

    def test_t14_no_temporal_fact_is_inferred_from_history_timestamps(self):
        """Code only — the docstring names what it refuses to do."""
        node = _fn("core/body/runtime_presence.py", "temporal_packet")
        body = list(node.body)
        if (body and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)):
            body = body[1:]          # drop the docstring
        code = "\n".join(ast.unparse(stmt) for stmt in body)
        for banned in ("age_seconds", "oldest_timestamp", "newest_timestamp"):
            self.assertNotIn(
                banned, code,
                "now is read from the clock, never reconstructed from ages",
            )


if __name__ == "__main__":
    unittest.main()
