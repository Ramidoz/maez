# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""An interval on the clock is not evidence that the organism inhabited it.

Frozen from 2026-09-01: after a reboot Maez said "I've been quiet and
stable while you were gone" and, in the same sentence, "since you powered
down". It knew WHY the gap happened and had no way to know THAT IT HAD
STOPPED.
"""
from __future__ import annotations

import ast
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from core.body import runtime_presence as rp

T0 = datetime(2026, 9, 1, 14, 0, tzinfo=timezone.utc)


def _p(d):
    return Path(d) / "runtime_presence.json"


class OrdinaryRuntimeInventsNoGap(unittest.TestCase):
    def test_a_first_ever_instance_reports_no_fabricated_gap(self):
        with tempfile.TemporaryDirectory() as d:
            c = rp.begin_instance(now=T0, state_path=_p(d))
        self.assertEqual(c.classification, rp.FIRST_OBSERVED)
        self.assertFalse(c.continuity_break)
        self.assertIsNone(c.offline_seconds_exact)
        self.assertIsNone(c.offline_seconds_upper_bound)
        text = rp.describe(c)
        self.assertIn("no previous runtime instance recorded", text)
        self.assertNotIn("offline interval", text)

    def test_heartbeats_alone_never_create_a_break(self):
        with tempfile.TemporaryDirectory() as d:
            path = _p(d)
            rp.begin_instance(now=T0, state_path=path)
            for m in (5, 10, 15):
                rp.heartbeat(now=T0 + timedelta(minutes=m), state_path=path)
            state = json.loads(path.read_text())
        self.assertNotIn("clean_shutdown_at", state)
        self.assertEqual(state["last_seen_alive"],
                         (T0 + timedelta(minutes=15)).isoformat())


class GracefulRestartIsExact(unittest.TestCase):
    def test_a_clean_shutdown_gives_a_known_interval(self):
        with tempfile.TemporaryDirectory() as d:
            path = _p(d)
            rp.begin_instance(now=T0, state_path=path)
            rp.heartbeat(now=T0 + timedelta(minutes=12), state_path=path)
            rp.mark_clean_shutdown(now=T0 + timedelta(minutes=13), state_path=path)
            c = rp.begin_instance(now=T0 + timedelta(hours=4, minutes=42),
                                  state_path=path)
        self.assertEqual(c.classification, rp.BREAK_EXACT)
        self.assertTrue(c.continuity_break)
        self.assertTrue(c.shutdown_time_known)
        self.assertAlmostEqual(c.offline_seconds_exact, (4 * 3600) + (29 * 60))
        self.assertIsNone(c.offline_seconds_upper_bound)
        text = rp.describe(c)
        self.assertIn("continuous presence across interval: no", text)
        self.assertIn("completed offline interval: ~4h 29m", text)


class UncleanStopStaysUncertain(unittest.TestCase):
    def test_a_crash_yields_a_break_with_an_unknown_beginning(self):
        with tempfile.TemporaryDirectory() as d:
            path = _p(d)
            rp.begin_instance(now=T0, state_path=path)
            rp.heartbeat(now=T0 + timedelta(minutes=12), state_path=path)
            # no clean shutdown — the process died
            c = rp.begin_instance(now=T0 + timedelta(hours=4, minutes=42),
                                  state_path=path)
        self.assertEqual(c.classification, rp.BREAK_BOUNDED)
        self.assertTrue(c.continuity_break)
        self.assertFalse(c.shutdown_time_known)
        self.assertIsNone(c.offline_seconds_exact,
                          "two timestamps must not become a precise death")
        self.assertAlmostEqual(c.offline_seconds_upper_bound, (4 * 3600) + (30 * 60))

    def test_the_rendering_says_unknown_rather_than_guessing(self):
        with tempfile.TemporaryDirectory() as d:
            path = _p(d)
            rp.begin_instance(now=T0, state_path=path)
            rp.heartbeat(now=T0 + timedelta(minutes=12), state_path=path)
            c = rp.begin_instance(now=T0 + timedelta(hours=4), state_path=path)
        text = rp.describe(c)
        self.assertIn("exact shutdown time: unknown", text)
        self.assertIn("at most", text)
        self.assertIn("start unknown", text)
        self.assertNotIn("completed offline interval", text)

    def test_an_unreadable_state_file_is_unknown_not_absent(self):
        with tempfile.TemporaryDirectory() as d:
            path = _p(d)
            path.write_text("{not json")
            c = rp.begin_instance(now=T0, state_path=path)
        self.assertNotEqual(c.classification, rp.FIRST_OBSERVED)
        self.assertTrue(c.continuity_break)


class PresentHealthCannotImplyPastPresence(unittest.TestCase):
    def test_the_block_never_describes_the_interval_as_healthy(self):
        with tempfile.TemporaryDirectory() as d:
            path = _p(d)
            rp.begin_instance(now=T0, state_path=path)
            rp.mark_clean_shutdown(now=T0 + timedelta(minutes=1), state_path=path)
            c = rp.begin_instance(now=T0 + timedelta(hours=2), state_path=path)
        text = rp.describe(c).lower()
        for word in ("healthy", "stable", "quiet", "running", "calm", "steady"):
            self.assertNotIn(word, text,
                             "the organ reports presence, never wellbeing")

    def test_it_states_no_cause(self):
        """The body knows it was not running; WHY is the dialogue's fact."""
        with tempfile.TemporaryDirectory() as d:
            path = _p(d)
            rp.begin_instance(now=T0, state_path=path)
            rp.mark_clean_shutdown(now=T0 + timedelta(minutes=1), state_path=path)
            c = rp.begin_instance(now=T0 + timedelta(hours=2), state_path=path)
        text = rp.describe(c).lower()
        for word in ("windows", "reboot", "owner", "because", "shutdown by"):
            self.assertNotIn(word, text)
        src = Path("core/body/runtime_presence.py").read_text()
        tree = ast.parse(src)
        for node in ast.walk(tree):
            mod = ""
            if isinstance(node, ast.ImportFrom):
                mod = node.module or ""
            elif isinstance(node, ast.Import):
                mod = " ".join(a.name for a in node.names)
            for forbidden in ("conversation_history", "memory_manager", "llm_client"):
                self.assertNotIn(forbidden, mod)


class RepresentationIsFixedSize(unittest.TestCase):
    def test_length_does_not_grow_with_reboot_count(self):
        with tempfile.TemporaryDirectory() as d:
            path = _p(d)
            rp.begin_instance(now=T0, state_path=path)
            first = None
            for i in range(1, 51):
                t = T0 + timedelta(hours=i)
                rp.mark_clean_shutdown(now=t, state_path=path)
                c = rp.begin_instance(now=t + timedelta(minutes=30), state_path=path)
                if i == 1:
                    first = rp.describe(c)
            fiftieth = rp.describe(c)
        self.assertLess(len(fiftieth), 260)
        self.assertLess(abs(len(fiftieth) - len(first)), 20)

    def test_only_the_immediately_previous_instance_is_described(self):
        with tempfile.TemporaryDirectory() as d:
            path = _p(d)
            rp.begin_instance(now=T0, state_path=path)
            for i in range(1, 6):
                t = T0 + timedelta(hours=i)
                rp.mark_clean_shutdown(now=t, state_path=path)
                c = rp.begin_instance(now=t + timedelta(minutes=10), state_path=path)
        self.assertEqual(rp.describe(c).count("previous runtime"), 1)


class TheTwoClocksStaySeparate(unittest.TestCase):
    def test_this_organ_does_not_read_the_owner_gap_measurement(self):
        """Structural, not a substring hunt — the docstring names
        `completed_gap_rhythm_context` precisely to say it is NOT
        repurposed, and a text scan would trip on that sentence.

        The real invariant is that this module imports and calls nothing
        from the subjective-duration / rhythm path, so the two clocks
        cannot silently become one.
        """
        tree = ast.parse(Path("core/body/runtime_presence.py").read_text())
        imported, called = set(), set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                imported.add(node.module or "")
                imported |= {a.name for a in node.names}
            elif isinstance(node, ast.Import):
                imported |= {a.name for a in node.names}
            elif isinstance(node, ast.Call):
                f = node.func
                if isinstance(f, ast.Name):
                    called.add(f.id)
                elif isinstance(f, ast.Attribute):
                    called.add(f.attr)
        for banned in ("subjective_duration", "self_card_time",
                       "rhythm_time_line_provider", "build_self_card_time_line",
                       "completed_gap_rhythm_context"):
            self.assertFalse(any(banned in m for m in imported),
                             f"must not import {banned}")
            self.assertNotIn(banned, called, f"must not call {banned}")


if __name__ == "__main__":
    unittest.main()


class BothPartsOfCognitionReceiveIt(unittest.TestCase):
    """A continuing self requires shared perception: the part that acts
    and the part that speaks must inhabit the same evidence."""

    SRC = Path("daemon/maez_daemon.py").read_text()

    def test_the_planner_seam_carries_the_block(self):
        """Structural, not a character window.

        2026-09-02: this asserted the assignment fell within 900 chars of
        the sys_prompt line. Adding a comment above the call moved it out
        of the window and failed a test whose invariant still held. The
        invariant is 'the block is built from _rp_block and appended to
        sys_prompt', so assert that.
        """
        import ast

        tree = ast.parse(self.SRC)
        assigned_from_rp_block = False
        appended_to_sys_prompt = False
        for node in ast.walk(tree):
            if (isinstance(node, ast.Assign)
                    and any(isinstance(t, ast.Name)
                            and t.id == "_runtime_presence_block"
                            for t in node.targets)
                    and isinstance(node.value, ast.Call)
                    and isinstance(node.value.func, ast.Name)
                    and node.value.func.id == "_rp_block"):
                assigned_from_rp_block = True
            if (isinstance(node, ast.AugAssign)
                    and isinstance(node.target, ast.Name)
                    and node.target.id == "sys_prompt"
                    and "_runtime_presence_block" in ast.dump(node.value)):
                appended_to_sys_prompt = True
        self.assertTrue(assigned_from_rp_block,
                        "the block must come from runtime_presence.current_block")
        self.assertTrue(appended_to_sys_prompt,
                        "the block must reach the planner's system prompt")

    def test_the_synthesis_seam_carries_the_same_variable(self):
        i = self.SRC.index("_body_evidence_block = _build_body_evidence(")
        window = self.SRC[i:i + 600]
        self.assertIn("_runtime_presence_block", window)

    def test_the_planner_seam_precedes_any_tool_call(self):
        """Runtime presence is known at startup, so it must not arrive
        only in the post-tool body packet."""
        planner = self.SRC.index('sys_prompt += "\\n\\n" + _runtime_presence_block')
        body = self.SRC.index("_body_evidence_events = _body_events_from(tool_calls)")
        self.assertLess(planner, body)

    def test_one_source_feeds_both_so_they_cannot_diverge(self):
        """Exactly one call to _rp_block, so planner and synthesis cannot
        be handed different runtime evidence. AST, so the argument list is
        free to change (it now carries the owner-gap anchor)."""
        import ast

        calls = [
            n for n in ast.walk(ast.parse(self.SRC))
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
            and n.func.id == "_rp_block"
        ]
        self.assertEqual(len(calls), 1, "one source, or the two parts can diverge")

    def test_startup_holds_a_handle_and_shutdown_marks_it(self):
        """2026-09-02: the daemon HOLDS its identity for its whole life.

        It used to call module-level heartbeat()/mark_clean_shutdown(),
        which re-derived "who am I" from the shared state file — the exact
        route by which a probe made this process stamp a stranger's id.
        """
        self.assertIn("begin_runtime_instance()", self.SRC)
        self.assertIn("self._runtime_handle", self.SRC)
        self.assertIn("_rp_handle.heartbeat()", self.SRC)
        self.assertIn("_rp_handle.mark_clean_shutdown()", self.SRC)
        self.assertNotIn("_open_runtime", self.SRC)
        i = self.SRC.index("SHUTDOWN_FILE.write_text")
        self.assertIn("_rp_handle.mark_clean_shutdown()", self.SRC[i:i + 900])


class GatedAndNonDestructive(unittest.TestCase):
    def test_disabled_by_default_yields_no_block(self):
        import os
        from unittest import mock
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(rp.FLAG, None)
            self.assertEqual(rp.current_block(), "")
            self.assertIsNone(rp.begin_runtime_instance())

    def test_the_organ_writes_only_its_own_state_file(self):
        src = Path("core/body/runtime_presence.py").read_text()
        self.assertIn("_STATE_NAME = \"runtime_presence.json\"", src)
        for forbidden in ("ledger", "soul", "dream_proposals", "chroma"):
            self.assertNotIn(forbidden, src.lower())


class InspectionCannotMutate(unittest.TestCase):
    """2026-09-02 scar: I verified the organ with open_runtime() and
    overwrote the running daemon's instance record."""

    def test_inspect_state_writes_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            path = _p(d)
            rp.begin_instance(now=T0, state_path=path)
            before = path.read_bytes()
            for _ in range(3):
                rp.inspect_state(state_path=path)
            self.assertEqual(path.read_bytes(), before)

    def test_inspect_state_reports_the_live_instance(self):
        with tempfile.TemporaryDirectory() as d:
            path = _p(d)
            c = rp.begin_instance(now=T0, state_path=path)
            self.assertEqual(rp.inspect_state(state_path=path)["instance_id"],
                             c.instance_id)

    # Every function that can reach lifecycle mutation, transitively.
    # `open_runtime` contained no _write_state call and reached one through
    # begin_instance; a direct-call audit called it read-only and I used it
    # to "verify" the organ — twice. The set is pinned by REACHABILITY now.
    PINNED_WRITERS = {
        "begin_instance",
        "heartbeat",
        "mark_clean_shutdown",
        # typed recovery path: records a supersession and restores the
        # persisted identity to the runtime that actually kept running.
        "invalidate_lifecycle_boundary",
        # the owning opener; reaches begin_instance by design
        "begin_runtime_instance",
    }

    def test_no_function_reaches_state_mutation_unless_pinned(self):
        """Follows CALLS, not just direct _write_state references."""
        import ast

        tree = ast.parse(Path("core/body/runtime_presence.py").read_text())
        # Union callees per NAME: RuntimeHandle.heartbeat and the module
        # function share a name, and keying by name alone let the method
        # shadow the real writer — the same shallowness that started this.
        calls: dict[str, set] = {}
        for n in ast.walk(tree):
            if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            callees = {
                (getattr(c.func, "id", None) or getattr(c.func, "attr", None))
                for c in ast.walk(n) if isinstance(c, ast.Call)
            }
            calls.setdefault(n.name, set()).update(callees)
        fns = set(calls)
        # transitive closure: who can reach a mutator through any call chain
        mutators = {"_write_state"}
        changed = True
        while changed:
            changed = False
            for name, callees in calls.items():
                if name in mutators:
                    continue
                if callees & mutators:
                    mutators.add(name)
                    changed = True
        # the primitive itself is the mutation, not a caller of it
        reachers = {m for m in mutators if m in fns} - {"_write_state"}
        self.assertEqual(
            reachers, self.PINNED_WRITERS,
            "a function can now reach lifecycle mutation without being "
            f"pinned as a writer: {sorted(reachers - self.PINNED_WRITERS)}",
        )

    def test_the_public_reader_cannot_reach_mutation(self):
        """The door an inspector is supposed to use."""
        self.assertNotIn("inspect_state", self.PINNED_WRITERS)
        self.assertNotIn("read_boundaries", self.PINNED_WRITERS)
        self.assertNotIn("summarize_since", self.PINNED_WRITERS)
        self.assertNotIn("describe", self.PINNED_WRITERS)
        self.assertNotIn("temporal_packet", self.PINNED_WRITERS)
