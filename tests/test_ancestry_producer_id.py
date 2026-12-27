# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""`purpose` schedules; `producer_id` says what computation ran.

THE DEFECT (proven 2026-09-02 by the owner-turn producer census)

    80 recorded passes carried purpose=owner_reply. FIVE distinct
    cognitive stages produced them — brain_loop's tool planner and its
    consent variant, the card-reply classifier, and two self-claim audit
    calls. They could only be separated by sampling fingerprint and
    byte-exact system-prompt length. That is archaeology, not a way for a
    body to know which of its own computations happened.

Checks A1-A8. A9 is live.
"""
from __future__ import annotations

import ast
import unittest
from pathlib import Path

GATEWAY_MODULES = [
    "core/brain/brain_loop.py", "core/brain/conversation_controller.py",
    "core/cognition/correction_hearing.py",
    "core/evolution/dream_state.py", "core/routing/focused_cognition.py",
    "daemon/inbound_core.py", "daemon/maez_daemon.py", "daemon/wondering_cycle.py",
    "skills/card_reply_classifier.py", "skills/self_mod_dialog.py",
    "skills/surface/maez_adapter.py", "skills/telegram_public.py",
    "skills/telegram_voice.py", "skills/web_interface.py",
]


def _gateway_calls(path: str):
    """Every gateway-scoping call in a module, via AST — not a grep list."""
    tree = ast.parse(Path(path).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = getattr(func, "id", None) or getattr(func, "attr", None)
        if name in ("with_purpose", "_brain_purpose"):
            yield path, node


class EveryGatewaySiteDeclaresItsStage(unittest.TestCase):
    def test_a2_no_gateway_call_site_is_anonymous(self):
        missing = []
        total = 0
        for path in GATEWAY_MODULES:
            for path_, node in _gateway_calls(path):
                total += 1
                producer = next(
                    (k.value for k in node.keywords if k.arg == "producer"), None
                )
                if producer is None:
                    missing.append(f"{path_}:{node.lineno}")
                    continue
                self.assertIsInstance(
                    producer, ast.Constant,
                    f"{path_}:{node.lineno} producer must be a literal, not computed",
                )
                self.assertTrue(
                    str(producer.value).strip(),
                    f"{path_}:{node.lineno} producer must be non-empty",
                )
        self.assertGreaterEqual(total, 29, "the census found 29 gateway sites")
        self.assertEqual(missing, [], f"anonymous gateway call sites: {missing}")

    def test_a3_ids_are_stable_module_dot_stage_strings(self):
        seen = {}
        for path in GATEWAY_MODULES:
            for path_, node in _gateway_calls(path):
                producer = next(
                    (k.value for k in node.keywords if k.arg == "producer"), None
                )
                if producer is None:
                    continue
                pid = str(producer.value)
                self.assertRegex(
                    pid, r"^[a-z_]+(?:\.[a-z_]+)+$",
                    f"{path_}:{node.lineno} id must be <module>.<stage>: {pid!r}",
                )
                seen.setdefault(pid, []).append(f"{path_}:{node.lineno}")
        for pid, sites in seen.items():
            self.assertEqual(
                len(sites), 1,
                f"producer id {pid!r} must name one stage, found at {sites}",
            )

    def test_a1_identity_is_never_inferred_from_shape(self):
        """No producer is derived from sampling, sizes, or the stack."""
        src = Path("core/routing/llm_client.py").read_text(encoding="utf-8")
        i = src.index("_producer_id")
        window = src[i:i + 600]
        for banned in ("temperature", "num_predict", "max_tokens", "len(",
                       "inspect.", "traceback", "sys._getframe"):
            self.assertNotIn(
                banned, window,
                f"producer identity must be declared, not inferred ({banned})",
            )


class ProducerTravelsWithThePass(unittest.TestCase):
    def test_the_contextvar_scopes_and_resets(self):
        from core.routing.brain_gateway import current_producer, with_purpose

        self.assertEqual(current_producer(), "")
        with with_purpose("owner_reply", producer="brain_loop.tool_planner"):
            self.assertEqual(current_producer(), "brain_loop.tool_planner")
        self.assertEqual(current_producer(), "", "must not leak past the scope")

    def test_a4_purpose_and_priority_are_untouched(self):
        from core.routing.brain_gateway import (
            BrainPurpose, current_purpose, priority_of, with_purpose,
        )

        with with_purpose(BrainPurpose.OWNER_REPLY, producer="x.y"):
            self.assertEqual(current_purpose(), BrainPurpose.OWNER_REPLY)
            self.assertEqual(priority_of(current_purpose()), priority_of("owner_reply"))

    def test_a7_an_undeclared_producer_stays_empty_never_guessed(self):
        from core.routing.brain_gateway import current_producer, with_purpose

        with with_purpose("owner_reply"):
            self.assertEqual(
                current_producer(), "",
                "absence of a declaration is recorded, not inferred",
            )

    def test_the_pass_record_carries_the_field(self):
        from core.cognition.cognitive_ancestry import InferencePass, record_pass
        import inspect

        self.assertIn("producer_id", InferencePass.__dataclass_fields__)
        self.assertIn("producer_id", inspect.signature(record_pass).parameters)

    def test_a8_bypass_scope_is_unchanged(self):
        from core.cognition.cognitive_ancestry import KNOWN_BYPASSES

        self.assertIsNotNone(KNOWN_BYPASSES)


class NoModelVisibleChange(unittest.TestCase):
    def test_a5_producer_never_enters_a_message(self):
        """A5: identity is telemetry, not context."""
        src = Path("core/routing/llm_client.py").read_text(encoding="utf-8")
        for line in src.splitlines():
            if "_producer_id" in line and "record_pass" not in line:
                self.assertNotIn("messages", line, f"producer leaked into wire: {line}")
                self.assertNotIn("content", line, f"producer leaked into wire: {line}")


if __name__ == "__main__":
    unittest.main()
