# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""The proactive mouth must know what time it is.

THE DEFECT (live, 2026-09-02 07:34:29Z = 02:34 AM CDT)

    "It's 5:00 AM where you are, and you're heading to sleep—get some rest."

    The proactive prompt carried the archive window — UTC stamps and
    relative ages — and no statement of the current time, and no timezone.
    The host clock was correct and was already rendered into the cycle,
    voice and briefing prompts. The one prompt missing it was the only one
    whose output is sent to the owner unprompted.

    Past timestamps are not a clock.

Checks P1-P7 of the pre-registered claim
(docs/superpowers/specs/2026-09-02-proactive-current-time-proprioception.md).
P8 is live and cannot be asserted here.
"""
from __future__ import annotations

import ast
import re
import time
import unittest
from pathlib import Path

from core.memory.perception import (
    ClockFact,
    current_clock_fact,
    render_clock_fact,
)


class ClockFactTests(unittest.TestCase):
    @staticmethod
    def _clock_call_count(tree: ast.AST) -> int:
        """Count real `datetime.now(...).astimezone()` CALLS.

        AST, not substring: this module's own docstrings name the pattern
        they are documenting, and a text search counts those too.
        """
        found = 0
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if not (isinstance(func, ast.Attribute) and func.attr == "astimezone"):
                continue
            inner = func.value
            if (
                isinstance(inner, ast.Call)
                and isinstance(inner.func, ast.Attribute)
                and inner.func.attr == "now"
            ):
                found += 1
        return found

    @staticmethod
    def _proactive_ast() -> ast.AST:
        tree = ast.parse(Path("daemon/maez_daemon.py").read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name == "_check_proactive_opinion"
            ):
                return node
        raise AssertionError("_check_proactive_opinion not found")

    def test_p1_there_is_exactly_one_clock_read_in_the_producer(self):
        src = Path("core/memory/perception.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        self.assertEqual(
            self._clock_call_count(tree), 1,
            "one producer: a second clock read is a second source of truth",
        )
        fns = {
            n.name for n in ast.walk(tree)
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
        }
        self.assertIn("current_clock_fact", fns)
        self.assertIn("render_clock_fact", fns)

    def test_p1_the_proactive_path_defines_no_clock_of_its_own(self):
        fn = self._proactive_ast()
        names = {
            n.id for n in ast.walk(fn) if isinstance(n, ast.Name)
        } | {
            n.attr for n in ast.walk(fn) if isinstance(n, ast.Attribute)
        } | {
            a.asname or a.name
            for imp in ast.walk(fn) if isinstance(imp, ast.ImportFrom)
            for a in imp.names
        }
        self.assertIn(
            "_clock_fact_now", names, "it must use the shared producer"
        )
        self.assertEqual(
            self._clock_call_count(fn), 0,
            "proactive speech must not build its own clock",
        )
        for banned in ("strftime", "utcnow"):
            self.assertNotIn(
                banned, names,
                f"proactive speech must not format its own time ({banned})",
            )

    def test_p2_the_packet_is_mechanically_complete(self):
        fact = current_clock_fact()
        self.assertIsInstance(fact, ClockFact)
        packet = fact.to_dict()
        for field in (
            "observed_at_utc", "local_iso", "local_human",
            "timezone_name", "utc_offset", "provenance",
        ):
            with self.subTest(field=field):
                self.assertIn(field, packet)
                self.assertTrue(str(packet[field]).strip(), f"{field} is empty")
        self.assertEqual(packet["provenance"], "host_system_clock")
        self.assertRegex(packet["utc_offset"], r"^[+-]\d{2}:\d{2}$")
        self.assertTrue(packet["observed_at_utc"].endswith("+00:00"))

    def test_p2_the_fact_agrees_with_the_host_clock(self):
        from datetime import datetime, timezone

        before = datetime.now(timezone.utc)
        fact = current_clock_fact()
        after = datetime.now(timezone.utc)
        observed = datetime.fromisoformat(fact.observed_at_utc)
        self.assertLessEqual(before, observed)
        self.assertLessEqual(observed, after)
        # The local rendering must describe the SAME instant, not a second read.
        self.assertEqual(
            datetime.fromisoformat(fact.local_iso).astimezone(timezone.utc),
            observed,
        )

    def test_p4_now_is_never_cached(self):
        first = current_clock_fact()
        time.sleep(0.01)
        second = current_clock_fact()
        self.assertNotEqual(
            first.observed_at_utc, second.observed_at_utc,
            "a cached `now` is not a clock",
        )

    def test_p6_the_block_is_declarative_only(self):
        block = render_clock_fact(current_clock_fact())
        lowered = block.lower()
        for marker in (
            "do not", "don't", "you should", "you must", "avoid",
            "never ", "make sure", "remember to", "be careful",
        ):
            with self.subTest(marker=marker):
                self.assertNotIn(marker, lowered, "this is a fact, not an instruction")
        for daypart in ("morning", "afternoon", "evening", "night"):
            with self.subTest(daypart=daypart):
                self.assertNotIn(
                    daypart, lowered,
                    "a daypart bucket cannot tell 2:34 AM from 4:59 AM",
                )
        for feeling in ("tired", "rest", "late", "should sleep", "wellbeing"):
            with self.subTest(feeling=feeling):
                self.assertNotIn(feeling, lowered, "no reading of the moment")

    def test_p2_the_block_states_time_zone_and_provenance(self):
        fact = current_clock_fact()
        block = render_clock_fact(fact)
        self.assertIn(fact.local_human, block)
        self.assertIn(fact.timezone_name, block)
        self.assertIn(fact.utc_offset, block)
        self.assertIn(fact.observed_at_utc, block)
        self.assertIn("provenance", block.lower())
        self.assertIn("present moment", block.lower())

    def test_p7_the_snapshot_fields_keep_their_exact_formats(self):
        from core.memory.perception import snapshot

        snap = snapshot()
        self.assertRegex(
            snap["timestamp"], r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}( \w+)?$"
        )
        self.assertIn(
            snap["day_of_week"],
            ["Monday", "Tuesday", "Wednesday", "Thursday",
             "Friday", "Saturday", "Sunday"],
        )
        self.assertIsInstance(snap["hour"], int)
        self.assertIn(
            snap["time_of_day"], ["morning", "afternoon", "evening", "night"]
        )


class ProactiveWiringTests(unittest.TestCase):
    """P3 and P5 — structural, against the live assembly."""

    def _proactive_body(self) -> str:
        src = Path("daemon/maez_daemon.py").read_text(encoding="utf-8")
        start = src.index("def _check_proactive_opinion(self):")
        end = src.index("\n    def ", start + 10)
        return src[start:end]

    def test_p3_the_clock_block_leads_the_prompt(self):
        body = self._proactive_body()
        clock_at = body.index("_clock_block")
        prompt_at = body.index("prompt = (")
        window_at = body.index("{thoughts_text}")
        self.assertLess(
            clock_at, prompt_at,
            "the clock is read before the prompt is assembled",
        )
        assembled = body[prompt_at:window_at]
        self.assertIn(
            "_clock_block", assembled,
            "the clock block must be part of the assembled prompt, "
            "ahead of the archive window",
        )

    def test_p5_every_transition_record_carries_the_clock_and_prompt_hash(self):
        body = self._proactive_body()
        records = body.count("self._record_speech_transition(")
        carried = body.count("clock_fact=_clock_receipt, prompt_sha256=_prompt_sha256")
        self.assertGreaterEqual(records, 3, "speak, decline and abort all record")
        self.assertEqual(
            records, carried,
            "every proactive transition record must carry the clock receipt "
            f"({carried} of {records} do)",
        )

    def test_p5_the_prompt_hash_is_taken_after_the_last_append(self):
        body = self._proactive_body()
        envelope_at = body.index('prompt += "\\n\\n" + _envelope_block')
        hash_at = body.index("_prompt_sha256 = hashlib.sha256(prompt")
        self.assertLess(
            envelope_at, hash_at,
            "hashing before the last append would hash a string that was "
            "never sent",
        )

    def test_the_receipt_schema_holds_both_fields(self):
        from core.cognition.speech_transition import SpeechTransition, build

        transition = build(
            candidate_id="c1", cycle=7, surface="daemon_proactive",
            context_aperture={}, draft_text="d", decision="speak",
            clock_fact={"local_human": "x", "timezone_name": "CDT"},
            prompt_sha256="deadbeef",
        )
        self.assertIn("clock_fact", SpeechTransition.__dataclass_fields__)
        self.assertIn("prompt_sha256", SpeechTransition.__dataclass_fields__)
        self.assertEqual(transition.prompt_sha256, "deadbeef")
        self.assertEqual(transition.clock_fact["timezone_name"], "CDT")


if __name__ == "__main__":
    unittest.main()
