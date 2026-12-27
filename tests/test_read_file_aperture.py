# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""The eye could not turn its gaze (2026-08-30, trace 11518efe7574f0de1).

Cognition identified the module it needed, read it, and saw only the
first window of a file many times that size. It then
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
from contextlib import contextmanager
from pathlib import Path

from core.actions.action_engine import (
    MAX_HEADER_CHARS,
    READ_FILE_WINDOW,
    ActionEngine,
    ForbiddenActionError,
    file_window_view,
)
from core.infra.bounded_text import PLANNER_EVIDENCE_BUDGET, bounded

REPO = Path(__file__).resolve().parents[1]


def _largest_source_file() -> Path:
    """A real, multi-window source file, chosen by size rather than named.

    Deliberately not the module today's investigation happens to concern:
    the standing rule is that this episode's answers must not be encoded
    into organs, prompts or tests. The tiling property needs *a* large
    real file, not *the* file, and picking by size sweeps the class.
    """
    candidates = sorted(
        (p for p in (REPO / "core").rglob("*.py") if p.is_file()),
        key=lambda p: (-p.stat().st_size, str(p)),
    )
    return candidates[0] if candidates else REPO / "core/brain/brain_loop.py"


EPISODE_FILE = _largest_source_file()


class _NullQualityTracker:
    """`action_engine._quality_tracker` is a module-global bound to the
    LIVE memory/quality.db at import. Exercising `_execute_action` in a
    test therefore writes synthetic action rows into Maez's real
    quality-tracking store. Isolate the seam rather than the env var —
    the path binds at import, long before any test can redirect it.
    """

    def record_proposed(self, *a, **k):
        return None

    def record_outcome(self, *a, **k):
        return None


@contextmanager
def _isolated_quality_tracker():
    from core.actions import action_engine as _mod

    original = _mod._quality_tracker
    _mod._quality_tracker = _NullQualityTracker()
    try:
        yield
    finally:
        _mod._quality_tracker = original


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
                self.assertEqual(cov["truncated"], "false")
                break
            offset = int(cov["next_offset"])
        self.assertEqual("".join(rebuilt), content)

    def test_final_window_terminates_cleanly_and_states_its_position(self):
        """truncated is forward-looking, so a paging run ends cleanly."""
        content = "z" * (READ_FILE_WINDOW + 10)
        cov = _coverage(file_window_view(content, offset=READ_FILE_WINDOW))
        self.assertEqual(cov["returned_chars"], "10")
        self.assertEqual(cov["next_offset"], "none")
        self.assertEqual(cov["truncated"], "false")
        self.assertEqual(cov["chars_before_offset"], str(READ_FILE_WINDOW))

    def test_first_window_of_a_long_file_has_no_position_field(self):
        cov = _coverage(file_window_view("q" * (READ_FILE_WINDOW * 2)))
        self.assertNotIn("chars_before_offset", cov)
        self.assertEqual(cov["truncated"], "true")

    def test_limit_narrows_the_window_and_next_offset_follows(self):
        content = "abcdefghijklmnopqrstuvwxyz"
        view = file_window_view(content, offset=3, limit=5)
        cov = _coverage(view)
        self.assertEqual(cov["returned_chars"], "5")
        self.assertEqual(cov["next_offset"], "8")
        self.assertEqual(view.split("\n", 1)[1], "defgh")

    def test_oversized_limit_is_clamped_and_the_coverage_says_so(self):
        """Never accept 5000 and quietly deliver a fraction of it."""
        content = "q" * 40000
        cov = _coverage(file_window_view(content, limit=5000))
        self.assertEqual(cov["returned_chars"], str(READ_FILE_WINDOW))
        self.assertEqual(cov["effective_limit"], str(READ_FILE_WINDOW))
        self.assertEqual(cov["requested_limit"], "5000")
        self.assertEqual(cov["next_offset"], str(READ_FILE_WINDOW))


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


class _LiveStoreIsolatedTestCase(unittest.TestCase):
    """Base for tests that drive the real dispatch path."""

    def setUp(self):
        from core.actions.inspection_scope import InspectionScope
        from core.actions.workspace_lease import request_scope

        self.scratch = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(request_scope(inspection=InspectionScope([REPO / "core", self.scratch])))
        self._quality_ctx = _isolated_quality_tracker()
        self._quality_ctx.__enter__()
        self.addCleanup(lambda: self._quality_ctx.__exit__(None, None, None))


class ThroughTheRealEngineTests(_LiveStoreIsolatedTestCase):
    """Exercise the production dispatch path, not the helper in isolation."""

    def test_execute_action_pages_a_real_file(self):
        engine = _engine()
        with tempfile.TemporaryDirectory(dir=self.scratch) as tmp:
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
        with tempfile.TemporaryDirectory(dir=self.scratch) as tmp:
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
        with tempfile.TemporaryDirectory(dir=self.scratch) as tmp:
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


class ContinuationHonestyTests(unittest.TestCase):
    """The 2026-08-30 21:35 defect: a continuation offset that skips.

    The first aperture sized its window to the sensor (5,000 chars) while
    the planner received `bounded(out, 1500)` — 1,283 characters. The
    published `next_offset=5000` therefore advanced past 3,717 characters
    nobody had read. `returned_chars` was true of the tool and false of
    the reader: the same shape as the defect the aperture was built to fix.
    """

    def test_every_view_reaches_the_planner_intact(self):
        """The structural guarantee. If a view were ever truncated on the
        way to the planner, returned_chars would overstate what was
        received and next_offset would reopen the gap."""
        content = "".join(f"{i:06d} some source line here\n" for i in range(4000))
        offset, guard = 0, 0
        while True:
            guard += 1
            self.assertLess(guard, 500)
            view = file_window_view(content, offset=offset)
            self.assertEqual(
                bounded(view, PLANNER_EVIDENCE_BUDGET), view,
                "view was truncated downstream — the gap is back",
            )
            cov = _coverage(view)
            self.assertEqual(
                len(view.split("\n", 1)[1]), int(cov["returned_chars"]),
                "returned_chars disagrees with the characters delivered",
            )
            if cov["next_offset"] == "none":
                break
            offset = int(cov["next_offset"])

    def test_negative_control_the_old_sizing_would_skip(self):
        """Reproduce the defect with the old constant, then show the
        repaired sizing makes it structurally impossible."""
        content = "c" * 32076
        header_len = len(file_window_view(content).split("\n", 1)[0])

        # OLD: a 5,000-char window through a 1,500-char planner budget.
        old_view = f"{'x' * header_len}\n" + content[:5000]
        old_delivered = bounded(old_view, PLANNER_EVIDENCE_BUDGET)
        old_exposed = len(old_delivered.split("\n", 1)[1])
        self.assertLess(old_exposed, 5000)
        self.assertGreater(
            5000 - old_exposed, 3000,
            "the historical defect should skip thousands of characters",
        )

        # NEW: what the sensor advertises is what the planner receives.
        cov = _coverage(file_window_view(content, limit=5000))
        self.assertEqual(int(cov["next_offset"]), int(cov["returned_chars"]))
        self.assertLessEqual(int(cov["returned_chars"]), READ_FILE_WINDOW)

    def test_window_is_derived_from_the_budget_not_hand_set(self):
        self.assertEqual(
            READ_FILE_WINDOW, PLANNER_EVIDENCE_BUDGET - MAX_HEADER_CHARS - 1
        )
        self.assertGreater(READ_FILE_WINDOW, 0)

    def test_the_consumer_applies_the_same_budget_constant(self):
        """Producer and consumer must not drift. When they did, the
        sensor advertised 5,000 and the planner received 1,283."""
        import inspect

        from core.brain import brain_loop

        source = inspect.getsource(brain_loop)
        self.assertIn("PLANNER_EVIDENCE_BUDGET", source)
        self.assertNotIn(
            '_bounded_text((result.output or "").strip(), 1500)', source,
            "the planner cap is hard-coded again; it must import the shared "
            "constant or the producer/consumer gap returns",
        )

    def test_manifest_never_advertises_an_impossible_limit(self):
        import inspect
        import re

        from core.cognition.capability_discovery import PARAMETER_FACTS
        contract = " ".join(PARAMETER_FACTS["read_file"])
        self.assertEqual(inspect.signature(ActionEngine._do_read_file).parameters["limit"].default,
                         READ_FILE_WINDOW)
        for limit in re.findall(r'limit\D{0,12}(\d+)', contract):
            self.assertLessEqual(int(limit), READ_FILE_WINDOW)
        self.assertIn("READ_FILE_WINDOW", contract)
        self.assertIn("next_offset", contract)
        self.assertIn("start_line", contract)


class PositionIsNotHistoryTests(unittest.TestCase):
    """The sensor knows position. It does not know the reader.

    2026-08-31, live false self-report: a caller that had walked
    0 -> 1244 -> 2488 contiguously under the current sense was told
    `preceding_unseen=2488` and reasonably proposed re-reading
    [0, 2488) "to fill the gap". The characters were not unseen; the
    field simply had no standing to say so. A file handle knows where a
    window sits, never what its reader has already read.
    """

    def test_no_coverage_field_asserts_anything_about_being_unseen(self):
        for offset in (0, 500, 5000):
            view = file_window_view("v" * 20000, offset=offset)
            header = view.split("\n", 1)[0]
            self.assertNotIn("unseen", header, header)

    def test_sequential_paging_never_calls_traversed_text_unseen(self):
        """Walk contiguously and read every header as cognition would."""
        content = "".join(f"line {i}\n" for i in range(3000))
        offset, traversed, guard = 0, 0, 0
        while True:
            guard += 1
            self.assertLess(guard, 500)
            view = file_window_view(content, offset=offset)
            header = view.split("\n", 1)[0]
            cov = _coverage(view)

            # Everything before this window has, in fact, been read.
            self.assertEqual(int(cov["offset"]), traversed)
            if traversed:
                self.assertEqual(cov["chars_before_offset"], str(traversed))
                self.assertNotIn("unseen", header)
                self.assertIn("position only", header)

            traversed += int(cov["returned_chars"])
            if cov["next_offset"] == "none":
                break
            offset = int(cov["next_offset"])
        self.assertEqual(traversed, len(content))

    def test_the_position_field_is_history_neutral_by_name(self):
        cov = _coverage(file_window_view("w" * 9000, offset=3000))
        self.assertEqual(cov["chars_before_offset"], "3000")
        self.assertNotIn("preceding_unseen", cov)

    def test_the_field_disclaims_the_inference_in_band(self):
        """The false report reached cognition in-band, so the correction
        travels with the evidence rather than only in the manifest."""
        view = file_window_view("w" * 9000, offset=3000)
        header = view.split("\n", 1)[0]
        self.assertIn("not a claim about what you have read", header)

    def test_no_persistent_coverage_store_was_introduced(self):
        """The repair must not give the sensor a memory of its readers.

        Structural rather than textual: a per-reader history would make
        an observation depend on who is asking, which is a far larger
        change than this defect warrants.
        """
        import ast
        import inspect
        import textwrap

        from core.actions import action_engine

        forbidden_calls = {"open", "connect", "load", "dump", "read_text",
                           "write_text", "get", "set", "append"}
        for fn in (action_engine.file_window_view,
                   action_engine._coverage_header):
            tree = ast.parse(textwrap.dedent(inspect.getsource(fn)))
            for node in ast.walk(tree):
                self.assertNotIsInstance(node, ast.Global)
                self.assertNotIsInstance(node, ast.Nonlocal)
                self.assertNotIsInstance(node, (ast.Import, ast.ImportFrom))
                if isinstance(node, ast.Call):
                    name = getattr(node.func, "id",
                                   getattr(node.func, "attr", ""))
                    self.assertNotIn(name, forbidden_calls,
                                     f"{fn.__name__} calls {name}")


class RealFileTilingTests(_LiveStoreIsolatedTestCase):
    """Against the real 32,076-character module, following only next_offset."""

    def test_paging_the_episode_file_covers_it_exactly_once(self):
        if not EPISODE_FILE.exists():
            self.skipTest("episode file absent")
        whole = EPISODE_FILE.read_text()
        engine = _engine()

        offset, pieces, spans, guard = 0, [], [], 0
        while True:
            guard += 1
            self.assertLess(guard, 500, "pagination did not terminate")
            result = engine._execute_action(
                "read_file", {"path": str(EPISODE_FILE), "offset": offset},
                "tiling", tier=0)
            self.assertTrue(result.success)
            view = result.output
            cov = _coverage(view)
            body = view.split("\n", 1)[1]

            self.assertEqual(int(cov["total_chars"]), len(whole))
            self.assertEqual(int(cov["offset"]), offset)
            self.assertEqual(int(cov["returned_chars"]), len(body))
            self.assertEqual(body, whole[offset:offset + len(body)])
            spans.append((offset, offset + len(body)))
            pieces.append(body)

            if cov["next_offset"] == "none":
                self.assertEqual(cov["truncated"], "false")
                break
            nxt = int(cov["next_offset"])
            self.assertEqual(
                nxt, offset + len(body),
                "next_offset must advance by the characters actually exposed",
            )
            offset = nxt

        self.assertEqual("".join(pieces), whole, "reconstruction is not exact")
        # zero gaps and zero accidental duplicate regions
        # pairwise-adjacent: spans[1:] is deliberately one shorter
        for (_, prev_end), (nxt_start, _) in zip(spans, spans[1:], strict=False):
            self.assertEqual(prev_end, nxt_start)
        self.assertEqual(spans[0][0], 0)
        self.assertEqual(spans[-1][1], len(whole))


class UnchangedElsewhereTests(unittest.TestCase):
    """This repair touches the sensor only."""

    def test_shell_reach_for_the_same_file_is_still_guarded(self):
        """Widening the eye must not widen the hand. Which guarded class
        applies depends on the path, so assert the property that matters."""
        from core.governance import operator_user_boundary as s7

        cmd = f"sed -n '1,200p' {EPISODE_FILE}"
        self.assertIn(
            s7.derive_work_class(action="run_shell", params={"cmd": cmd}),
            s7.GUARDED_WORK_CLASSES,
        )
        self.assertNotIn("run_shell", s7._NON_GUARDED_DIRECT_ACTIONS)


class TheExactEpisodeTests(_LiveStoreIsolatedTestCase):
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
