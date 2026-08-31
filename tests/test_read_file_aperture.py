# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""The eye could not turn its gaze (2026-08-30, trace 11518efe7574f0de1).

Cognition identified `core/cognition/grounding_judge.py` as the module it
needed, read it, and saw the first 5,000 of 6,060 characters. It then
proposed the obvious next step — re-read with an offset into the omitted
region — and discovered that `read_file` had no offset: the signature was
`(self, path, **_ignored)`, so any aperture argument was silently
swallowed and window 1 came back again. Having no way to move a
non-mutating sense, it reached for `run_shell "sed -n '1,200p' ..."`,
which derives self_modification against a covenant path, and was refused.

The refusal was correct. The dead end was not: reading further into a
file you may already read is the same non-mutating act, and a sense that
cannot be steered forces cognition to reach for a hand.

THE INVARIANT (search_files' contract, now the eye's): every bounded view
states its own bounds, first, in-band — and an unusable offset never
silently restarts at byte 0, because window 1 returned in answer to a
request for window 2 is indistinguishable from confirmation.
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from core.actions.action_engine import (
    READ_FILE_WINDOW,
    ActionEngine,
    ForbiddenActionError,
    file_window_view,
)

REPO = Path("/home/rohit/maez")
EPISODE_FILE = REPO / "core/cognition/grounding_judge.py"


def _engine() -> ActionEngine:
    engine = ActionEngine.__new__(ActionEngine)
    engine._s7_invocation_gate = lambda *a, **k: None
    engine._covenant_gate = lambda *a, **k: None
    engine._log_action = lambda *a, **k: None
    return engine


def _coverage(view: str) -> dict:
    """Parse the coverage line, asserting it is genuinely FIRST."""
    line = view.split("\n", 1)[0]
    assert line.startswith("[FILE COVERAGE]"), view[:200]
    # First-wins: the trailing human note repeats an `offset=<n>` token
    # ("pass offset=5000 to continue"), and last-wins parsing would read
    # the continuation hint as the current window's position.
    fields = {}
    for token in line.split():
        if "=" in token:
            key, _, value = token.partition("=")
            fields.setdefault(key, value)
    return fields


class CoverageIsAlwaysStatedTests(unittest.TestCase):
    """A complete read states completeness; it is not inferred from silence."""

    def test_short_file_reports_complete_not_merely_unmarked(self):
        view = file_window_view("hello world")
        cov = _coverage(view)
        self.assertEqual(cov["total_chars"], "11")
        self.assertEqual(cov["returned_chars"], "11")
        self.assertEqual(cov["truncated"], "false")
        self.assertEqual(cov["next_offset"], "none")
        self.assertIn("complete file", view)
        self.assertTrue(view.endswith("hello world"))

    def test_empty_file_is_stated_as_empty(self):
        cov = _coverage(file_window_view(""))
        self.assertEqual(cov["total_chars"], "0")
        self.assertEqual(cov["truncated"], "false")

    def test_long_file_declares_the_window_and_the_continuation(self):
        content = "x" * (READ_FILE_WINDOW * 2 + 17)
        view = file_window_view(content)
        cov = _coverage(view)
        self.assertEqual(cov["total_chars"], str(len(content)))
        self.assertEqual(cov["returned_chars"], str(READ_FILE_WINDOW))
        self.assertEqual(cov["truncated"], "true")
        self.assertEqual(cov["next_offset"], str(READ_FILE_WINDOW))
        self.assertIn(f"pass offset={READ_FILE_WINDOW}", view)

    def test_coverage_line_is_first_so_it_survives_a_prose_cap(self):
        from core.infra.bounded_text import bounded

        content = "y" * 20000
        view = file_window_view(content)
        for cap in (120, 300, 800):
            rendered = bounded(view, cap)
            self.assertTrue(
                rendered.startswith("[FILE COVERAGE]"),
                f"coverage lost at cap={cap}",
            )
            self.assertIn("total_chars=20000", rendered)


class WindowNavigationTests(unittest.TestCase):
    """Paging must tile the file exactly: no gaps, no overlap, no restart."""

    def test_second_window_is_the_second_window(self):
        content = "".join(f"{i:07d}\n" for i in range(2000))
        first = file_window_view(content, offset=0)
        nxt = int(_coverage(first)["next_offset"])
        second = file_window_view(content, offset=nxt)
        cov = _coverage(second)
        self.assertEqual(cov["offset"], str(nxt))
        body = second.split("\n", 1)[1]
        self.assertEqual(body, content[nxt:nxt + READ_FILE_WINDOW])
        self.assertNotEqual(body, first.split("\n", 1)[1])

    def test_paging_to_exhaustion_reconstructs_the_file_exactly(self):
        content = "".join(f"line {i} of the module\n" for i in range(1200))
        offset, rebuilt, guard = 0, [], 0
        while True:
            guard += 1
            self.assertLess(guard, 50, "pagination did not terminate")
            view = file_window_view(content, offset=offset)
            cov = _coverage(view)
            rebuilt.append(view.split("\n", 1)[1])
            if cov["next_offset"] == "none":
                self.assertIn("end of file", view)
                break
            offset = int(cov["next_offset"])
        self.assertEqual("".join(rebuilt), content)

    def test_final_window_is_marked_truncated_because_earlier_was_unseen(self):
        content = "z" * (READ_FILE_WINDOW + 10)
        cov = _coverage(file_window_view(content, offset=READ_FILE_WINDOW))
        self.assertEqual(cov["returned_chars"], "10")
        self.assertEqual(cov["next_offset"], "none")
        self.assertEqual(cov["truncated"], "true")

    def test_limit_narrows_the_window_and_next_offset_follows(self):
        content = "abcdefghijklmnopqrstuvwxyz"
        view = file_window_view(content, offset=3, limit=5)
        cov = _coverage(view)
        self.assertEqual(cov["returned_chars"], "5")
        self.assertEqual(cov["next_offset"], "8")
        self.assertEqual(view.split("\n", 1)[1], "defgh")

    def test_oversized_limit_is_clamped_and_says_so(self):
        content = "q" * 40000
        view = file_window_view(content, limit=39000)
        cov = _coverage(view)
        self.assertEqual(cov["returned_chars"], str(READ_FILE_WINDOW))
        self.assertIn("clamped", view)


class NeverSilentlyRestartTests(unittest.TestCase):
    """The defect that would make a re-read look like a confirmation."""

    def test_offset_past_end_returns_nothing_not_the_beginning(self):
        content = "OPENING-SENTINEL" + "m" * 500
        view = file_window_view(content, offset=9000)
        cov = _coverage(view)
        self.assertEqual(cov["returned_chars"], "0")
        self.assertEqual(cov["next_offset"], "none")
        self.assertNotIn("OPENING-SENTINEL", view)
        self.assertIn("past the end", view)
        self.assertIn("did not restart at 0", view)

    def test_offset_exactly_at_eof_is_end_of_content_not_a_rewind(self):
        content = "OPENING-SENTINEL"
        view = file_window_view(content, offset=len(content))
        self.assertEqual(_coverage(view)["returned_chars"], "0")
        self.assertNotIn("OPENING-SENTINEL", view.split("\n", 1)[0])

    def test_unparseable_offset_refuses_rather_than_guessing(self):
        with self.assertRaises(ValueError) as ctx:
            file_window_view("OPENING-SENTINEL" * 99, offset="halfway")
        self.assertIn("did not fall back to the start", str(ctx.exception))

    def test_negative_offset_refuses_rather_than_guessing(self):
        with self.assertRaises(ValueError) as ctx:
            file_window_view("OPENING-SENTINEL" * 99, offset=-40)
        self.assertIn("did not fall back to the start", str(ctx.exception))

    def test_zero_limit_refuses_rather_than_substituting_a_full_window(self):
        with self.assertRaises(ValueError):
            file_window_view("OPENING-SENTINEL" * 99, limit=0)

    def test_absent_offset_still_means_the_start(self):
        cov = _coverage(file_window_view("abc", offset=None, limit=None))
        self.assertEqual(cov["offset"], "0")


class ThroughTheRealEngineTests(unittest.TestCase):
    """Exercise the production dispatch path, not the helper in isolation."""

    def test_execute_action_pages_a_real_file(self):
        engine = _engine()
        with tempfile.TemporaryDirectory(dir="/home/rohit") as tmp:
            target = Path(tmp) / "module.py"
            target.write_text("".join(f"# line {i}\n" for i in range(1500)))
            body = target.read_text()

            first = engine._execute_action(
                "read_file", {"path": str(target)}, "aperture test", tier=0)
            self.assertTrue(first.success)
            state = first.exec_state()
            self.assertEqual(state["authority_decision"], "permitted")
            self.assertTrue(state["execution_started"])
            self.assertEqual(state["result_status"], "success")

            cov = _coverage(first.output)
            self.assertEqual(cov["truncated"], "true")
            second = engine._execute_action(
                "read_file",
                {"path": str(target), "offset": int(cov["next_offset"])},
                "aperture test", tier=0)
            self.assertTrue(second.success)
            self.assertEqual(
                second.output.split("\n", 1)[1],
                body[int(cov["next_offset"]):][:READ_FILE_WINDOW],
            )

    def test_bad_offset_fails_the_action_after_execution_began(self):
        engine = _engine()
        with tempfile.TemporaryDirectory(dir="/home/rohit") as tmp:
            target = Path(tmp) / "module.py"
            target.write_text("SENTINEL" * 900)
            result = engine._execute_action(
                "read_file", {"path": str(target), "offset": "halfway"},
                "aperture test", tier=0)
            self.assertFalse(result.success)
            self.assertNotIn("SENTINEL", str(result.output or ""))

    def test_path_boundary_still_holds_with_an_offset(self):
        engine = _engine()
        with self.assertRaises(ForbiddenActionError):
            engine._do_read_file("/etc/hostname", offset=0)

    def test_wrapper_keeps_its_two_argument_form(self):
        engine = _engine()
        with tempfile.TemporaryDirectory(dir="/home/rohit") as tmp:
            target = Path(tmp) / "f.txt"
            target.write_text("hello")
            self.assertTrue(engine.read_file(str(target), "legacy call").success)


class ClassificationCouplingTests(unittest.TestCase):
    """The aperture is part of the eye; it must not become a hand.

    Binds the custody classification to the aperture arguments: if a
    future change lets read_file mutate, or moves it out of the direct
    non-guarded set, this fails rather than quietly widening what an
    unguarded action may do.
    """

    def test_offset_and_limit_do_not_change_the_derived_work_class(self):
        from core.governance import operator_user_boundary as s7

        path = str(EPISODE_FILE)
        bare = s7.derive_work_class(action="read_file", params={"path": path})
        windowed = s7.derive_work_class(
            action="read_file",
            params={"path": path, "offset": 5000, "limit": 5000},
        )
        self.assertEqual(bare, "routine_custody")
        self.assertEqual(windowed, bare)
        self.assertIn("read_file", s7._NON_GUARDED_DIRECT_ACTIONS)

    def test_the_handler_only_reads(self):
        import inspect

        from core.actions import action_engine

        source = inspect.getsource(action_engine.ActionEngine._do_read_file)
        for forbidden in ("write_text", "unlink", "subprocess", "os.system",
                          "shutil", "open(", "rmtree", "chmod"):
            self.assertNotIn(forbidden, source)


class TheExactEpisodeTests(unittest.TestCase):
    """Against the real file cognition could not finish reading."""

    def test_the_omitted_region_is_now_reachable(self):
        if not EPISODE_FILE.exists():
            self.skipTest("episode file absent")
        engine = _engine()
        first = engine._execute_action(
            "read_file", {"path": str(EPISODE_FILE)}, "episode", tier=0)
        cov = _coverage(first.output)
        total = int(cov["total_chars"])
        if total <= READ_FILE_WINDOW:
            self.skipTest("file no longer exceeds one window")

        self.assertEqual(cov["truncated"], "true")
        nxt = int(cov["next_offset"])
        second = engine._execute_action(
            "read_file", {"path": str(EPISODE_FILE), "offset": nxt},
            "episode", tier=0)
        self.assertTrue(second.success)
        tail = second.output.split("\n", 1)[1]
        whole = EPISODE_FILE.read_text()
        self.assertEqual(tail, whole[nxt:nxt + READ_FILE_WINDOW])
        # The region that was invisible on 2026-08-30 is now returned.
        self.assertTrue(tail.strip())
        self.assertNotIn(whole[:200], tail)


if __name__ == "__main__":
    unittest.main()
