# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Silent evidence truncation (the epistemic-aperture defect, 2026-08-30).

Live failure, trace 1a250597931491bf05f4c1ea: `search_files("*judge*")`
matched 217 files; the tool returned an unordered 3,000-char prefix, the
transcript rendered 800 of that, and the nine visible entries happened to
be documentation. No layer said a slice had been taken, so cognition
reasonably inferred the thing might only be documentation — every source
file defining it fell outside the aperture, invisibly. In the same turn a
7,232-char prior reply was anchored as 900 chars with a bare
"...[truncated]", cutting the discriminating identifier at char 953.

THE INVARIANT: every bounded evidence view must state whether it is
complete. "No matching evidence exists" and "matching evidence may exist
outside the slice I was shown" must be distinguishable — everywhere.
"""
from __future__ import annotations

import subprocess
import unittest
from unittest import mock

from core.actions.action_engine import ActionEngine
from core.infra.bounded_text import TRUNCATION_MARKER_PREFIX, bounded

REPO = "/home/rohit/maez"


def _engine() -> ActionEngine:
    engine = ActionEngine.__new__(ActionEngine)
    engine._s7_invocation_gate = lambda *a, **k: None
    engine._covenant_gate = lambda *a, **k: None
    engine._log_action = lambda *a, **k: None
    return engine


def _coverage(line: str) -> dict:
    assert line.startswith("[SEARCH COVERAGE]"), line
    fields = {}
    for token in line.split():
        if "=" in token:
            key, _, value = token.partition("=")
            fields[key] = value
    return fields


class SearchFilesCoverageTests(unittest.TestCase):
    """The exact episode, against the real repository."""

    @classmethod
    def setUpClass(cls):
        find = subprocess.run(
            ["find", REPO, "-maxdepth", "5", "-name", "*judge*", "-type", "f"],
            capture_output=True, text=True, timeout=20,
        )
        cls.disk_matches = sorted(
            line for line in find.stdout.splitlines() if line.strip()
        )
        if not cls.disk_matches:
            raise unittest.SkipTest("no *judge* files on this host")

    def test_coverage_line_states_the_real_totals(self):
        out = _engine()._do_search_files("*judge*", REPO)
        header, *paths = out.splitlines()
        coverage = _coverage(header)
        # The numbers come from the world, not from this test's opinion.
        self.assertEqual(int(coverage["total_matches"]), len(self.disk_matches))
        self.assertEqual(int(coverage["returned"]), len(paths))
        self.assertEqual(coverage["truncated"], "true")
        self.assertNotEqual(coverage["next_offset"], "none")
        self.assertEqual(coverage["ordering"], "lexicographic")

    def test_absence_and_unseen_are_distinguishable(self):
        """The heart of the invariant."""
        none = _engine()._do_search_files("*zz-no-such-file-zz*", REPO)
        self.assertIn("total_matches=0", none)
        self.assertIn("no matching evidence exists", none)

        some = _engine()._do_search_files("*judge*", REPO)
        self.assertIn("truncated=true", some.splitlines()[0])
        self.assertNotIn("no matching evidence exists", some)

    def test_ordering_is_deterministic(self):
        first = _engine()._do_search_files("*judge*", REPO)
        second = _engine()._do_search_files("*judge*", REPO)
        self.assertEqual(first, second)
        _, *paths = first.splitlines()
        self.assertEqual(paths, sorted(paths))

    def test_continuation_reaches_source_files_without_shell(self):
        """Paging must eventually expose what the first slice hid — the
        source files — through the SAME tool class, no shell."""
        engine = _engine()
        seen: list[str] = []
        offset = 0
        for _ in range(40):                      # bounded walk
            out = engine._do_search_files("*judge*", REPO, offset=offset)
            header, *paths = out.splitlines()
            seen.extend(paths)
            coverage = _coverage(header)
            if coverage["next_offset"] == "none":
                break
            offset = int(coverage["next_offset"])
        self.assertEqual(len(seen), len(self.disk_matches), "paging lost matches")
        self.assertTrue(
            any(path.endswith(".py") for path in seen),
            "source files never became reachable through paging",
        )

    def test_offset_pages_do_not_overlap_or_skip(self):
        engine = _engine()
        out0 = engine._do_search_files("*judge*", REPO, offset=0, limit=10)
        cov0 = _coverage(out0.splitlines()[0])
        out1 = engine._do_search_files(
            "*judge*", REPO, offset=int(cov0["next_offset"]), limit=10
        )
        page0 = out0.splitlines()[1:]
        page1 = out1.splitlines()[1:]
        self.assertEqual(page0, self.disk_matches[: len(page0)])
        self.assertEqual(
            page1,
            self.disk_matches[len(page0): len(page0) + len(page1)],
        )

    def test_still_routine_custody(self):
        """The tool class did not change with the interface."""
        from core.governance.operator_user_boundary import (
            GUARDED_WORK_CLASSES, derive_work_class,
        )

        work_class = derive_work_class(
            action="search_files",
            params={"pattern": "*judge*", "directory": REPO, "offset": 20},
        )
        self.assertEqual(work_class, "routine_custody")
        self.assertNotIn(work_class, GUARDED_WORK_CLASSES)

    def test_coverage_survives_every_downstream_prose_cap(self):
        """The coverage line leads, so even the harshest cap keeps it."""
        out = _engine()._do_search_files("*judge*", REPO)
        for cap in (500, 700, 800):
            view = bounded(out, cap)
            self.assertIn("[SEARCH COVERAGE]", view.splitlines()[0])
            self.assertIn("total_matches=", view)


class MarkedTruncationTests(unittest.TestCase):
    def test_marker_carries_the_counts(self):
        view = bounded("x" * 3412, 800)
        # Marker sits INSIDE the cap so downstream char budgets hold.
        self.assertLessEqual(len(view), 800)
        self.assertIn("of 3412 characters;", view)
        self.assertIn("omitted]", view)
        self.assertTrue(view.startswith("x" * 700))

    def test_complete_text_gets_no_marker(self):
        self.assertEqual(bounded("hello", 800), "hello")
        self.assertNotIn(TRUNCATION_MARKER_PREFIX, bounded("hello", 800))

    def test_transcript_render_marks_the_800_cap(self):
        """The layer Maez actually reads."""
        from core.brain.brain_loop import BrainLoopResult  # noqa: F401  (import sanity)
        import core.brain.brain_loop as bl
        import inspect

        source = inspect.getsource(bl)
        self.assertNotIn('f"  → {out[:800]}"', source, "silent render cut returned")
        self.assertIn("_bounded_render(out, 800)", source)

    def test_tool_call_dict_passes_the_planner_percept_through(self):
        """AMENDED 2026-08-31. This asserted a 500-char re-bound of the
        planner's percept — which was itself the defect: the planner read
        ~1,433 characters of a window while synthesis received ~425. The
        cap is now the SHARED planner budget, so an already-bounded
        percept passes through untouched and its marker survives. The
        truncation discipline is unchanged; the second aperture is gone.
        """
        from core.brain.brain_loop import _transcript_to_tool_call_dict
        from core.infra.bounded_text import (
            PLANNER_EVIDENCE_BUDGET,
            bounded,
        )

        percept = bounded("y" * 4000, PLANNER_EVIDENCE_BUDGET)
        item = ("search_files", {"pattern": "*x*"}, percept, True,
                {"authority_decision": "permitted", "execution_started": True,
                 "execution_completed": True, "result_status": "success",
                 "failure_phase": "", "failure_reason": ""})
        call = _transcript_to_tool_call_dict(item)
        self.assertEqual(call["output_summary"], percept)
        self.assertLessEqual(len(call["output_summary"]),
                             PLANNER_EVIDENCE_BUDGET)
        self.assertIn(TRUNCATION_MARKER_PREFIX, call["output_summary"])

    def test_body_evidence_observation_marks_its_cap(self):
        from core.cognition.body_evidence import build_body_evidence_block

        block = build_body_evidence_block([{
            "name": "search_files", "args_summary": "{}", "status": "ok",
            "output_summary": "z" * 2000, "error_summary": "",
            "exec_state": {"authority_decision": "permitted",
                           "execution_started": True,
                           "execution_completed": True,
                           "result_status": "success",
                           "failure_phase": "", "failure_reason": ""},
        }])
        self.assertIn(TRUNCATION_MARKER_PREFIX, block)
        self.assertIn("omitted]", block)

    def test_caps_were_not_raised_to_hide_the_problem(self):
        """AMENDED 2026-08-31 — one number changed, deliberately, and it
        is pinned to a shared constant rather than a larger free number.

        `_MAX_OBSERVATION_CHARS` was an independent 700-char bound applied
        on top of an already-bounded percept, so the same observation
        existed at two apertures and the narrower one was never declared.
        It is now the planner budget itself: nothing unbounded reaches the
        packet, and nothing the planner saw is withheld from synthesis.
        Every other cap is unchanged.
        """
        import core.routing.focused_cognition as fc

        self.assertEqual(fc._ANCHOR_MESSAGE_CAP, 900)
        from core.cognition import body_evidence
        from core.infra.bounded_text import PLANNER_EVIDENCE_BUDGET

        self.assertEqual(body_evidence._MAX_OBSERVATION_CHARS,
                         PLANNER_EVIDENCE_BUDGET)
        self.assertEqual(body_evidence._MAX_REASON_CHARS, 300)
        self.assertEqual(body_evidence._MAX_ARGS_CHARS, 220)
        self.assertEqual(body_evidence._MAX_ACTIONS, 8)


class DialogueAnchorApertureTests(unittest.TestCase):
    """The 7,232-char reply whose identifier was cut at char 953."""

    def _long_reply(self) -> str:
        head = "Directly observed: the journal shows normal operation. " * 16
        tail = ("The discriminating identifier appears here: "
                "component-name-past-the-cap. " * 120)
        reply = head + tail
        assert len(reply) > 7000
        return reply

    def test_anchor_stays_900_but_states_the_omission(self):
        import core.routing.focused_cognition as fc

        with mock.patch.object(fc, "held_now_enabled", return_value=True):
            capped = fc._cap_anchor_message(self._long_reply())
        # The cap itself is unchanged; the marker fits inside it.
        self.assertLessEqual(len(capped), 900)
        self.assertIn(TRUNCATION_MARKER_PREFIX, capped)
        self.assertIn("of " + str(len(self._long_reply())), capped)
        self.assertIn("omitted]", capped)

    def test_short_messages_are_untouched(self):
        import core.routing.focused_cognition as fc

        with mock.patch.object(fc, "held_now_enabled", return_value=True):
            self.assertEqual(fc._cap_anchor_message("short"), "short")


class NoAnswerEncodedTests(unittest.TestCase):
    def test_repair_is_generic_not_judge_shaped(self):
        """The repair must not smuggle today's answer to Maez."""
        for path in ("core/infra/bounded_text.py",
                     "core/actions/action_engine.py"):
            with open(path) as handle:
                source = handle.read()
            for term in ("maez-judge", "8081", "grounding_judge"):
                self.assertNotIn(term, source, f"{term} encoded in {path}")
        # And the manifest's search_files entry mentions no judge.
        from core.brain.brain_loop import _TOOL_MANIFEST

        start = _TOOL_MANIFEST.index("4. search_files")
        end = _TOOL_MANIFEST.index("5. web_search")
        self.assertNotIn("judge", _TOOL_MANIFEST[start:end].lower())


if __name__ == "__main__":
    unittest.main()
