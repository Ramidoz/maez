# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""C4 — the workshop apply endpoint cannot reach a file actuator.

    A self-certifying flag is not an authority decision, and this path
    edits code.
"""
import ast
import pathlib

REPO = pathlib.Path(__file__).resolve().parents[1]
SRC = (REPO / "skills" / "web_interface.py").read_text()


def _handler():
    tree = ast.parse(SRC)
    return next(n for n in ast.walk(tree)
                if isinstance(n, ast.FunctionDef) and n.name == "api_workshop_apply")


def test_the_handler_returns_before_any_statement_that_could_apply():
    """Structural: the first executable statement is the parked Return.

    A text search for 'apply_diff' matches the DOCSTRING, which explains the
    covenant gate — prose read as code for the seventh time in this program.
    """
    node = _handler()
    body = [n for n in node.body if not (isinstance(n, ast.Expr)
                                         and isinstance(n.value, ast.Constant))]
    assert isinstance(body[0], ast.Return), "the park is not the first statement"
    assert "parked" in ast.unparse(body[0])


def test_no_call_to_apply_diff_is_reachable():
    node = _handler()
    body = [n for n in node.body if not (isinstance(n, ast.Expr)
                                         and isinstance(n.value, ast.Constant))]
    reachable = body[:1]          # everything after an unconditional Return is dead
    for n in reachable:
        for sub in ast.walk(n):
            if isinstance(sub, ast.Call):
                name = getattr(sub.func, "id", None) or getattr(sub.func, "attr", None)
                assert name != "apply_diff"


def test_the_actuator_itself_is_untouched():
    """Parked at the entry point, not redesigned."""
    from core.workshop import apply_diff
    assert callable(apply_diff)
    import inspect
    src = inspect.getsource(apply_diff)
    assert "if not reviewed:" in src, "the covenant gate in the actuator was removed"


def test_other_workshop_routes_are_not_parked():
    tree = ast.parse(SRC)
    for name in ("api_workshop_create", "api_workshop_list", "api_workshop_turn"):
        fn = next((n for n in ast.walk(tree)
                   if isinstance(n, ast.FunctionDef) and n.name == name), None)
        if fn is None:
            continue
        assert "parked" not in ast.unparse(fn).lower()
