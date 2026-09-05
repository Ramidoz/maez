# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""The cockpit approval action cannot manufacture an `applied` state.

    applied means the application event occurred and its required execution
    evidence exists.
"""
import ast
import pathlib

REPO = pathlib.Path(__file__).resolve().parents[1]
SRC = (REPO / "skills" / "web_interface.py").read_text()


def _endpoint():
    tree = ast.parse(SRC)
    return next(n for n in ast.walk(tree)
                if isinstance(n, ast.FunctionDef) and n.name == "api_dream_action")


def test_approve_returns_before_any_write():
    """Structural: the approve branch contains a Return and no SQL execution."""
    node = _endpoint()
    guard = next(n for n in ast.walk(node) if isinstance(n, ast.If)
                 and ast.unparse(n.test) == "action == 'approve'")
    branch = ast.unparse(ast.Module(body=guard.body, type_ignores=[]))
    assert "return" in branch
    for writer in ("UPDATE", ".execute(", "commit"):
        assert writer not in branch, f"approval branch reaches {writer}"


def test_approve_cannot_set_applied():
    """No ASSIGNMENT of an applied state survives on the approve branch.

    A plain substring check failed on the branch's own error message, which
    explains why setting state='applied' is refused — a guard reading prose as
    code for the sixth time in this program.
    """
    node = _endpoint()
    guard = next(n for n in ast.walk(node) if isinstance(n, ast.If)
                 and ast.unparse(n.test) == "action == 'approve'")
    for n in ast.walk(guard):
        if isinstance(n, ast.Assign):
            assert "applied" not in ast.unparse(n.value)
        if isinstance(n, ast.IfExp):
            assert "applied" not in ast.unparse(n)


def test_rejection_is_untouched():
    body = ast.unparse(_endpoint())
    assert "rejected" in body, "rejection was removed rather than left alone"


def test_the_canonical_apply_path_still_refuses_applied():
    """Why the false state is worse than a no-op: it forecloses application."""
    src = (REPO / "skills" / "evolution_engine.py").read_text()
    assert "state not in ('validated', 'queued')" in src


def test_the_two_historical_applied_rows_are_not_touched_by_this_change():
    assert "UPDATE candidates SET state='applied'" not in SRC
