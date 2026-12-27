# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""Local D1 evidence only. Never import inspected code, consult, or access private tests."""
from __future__ import annotations

import ast
import hashlib
from dataclasses import dataclass
from pathlib import Path

from core.actions.inspection_scope import ScopeRefused
from core.actions.workspace_lease import readable_scope
from core.infra.bounded_text import PLANNER_EVIDENCE_BUDGET, bounded


@dataclass(frozen=True)
class EvidenceRef:
    path: str
    start_line: int
    end_line: int
    sha256: str
    kind: str

    def as_dict(self):
        return dict(path=self.path, lines=f"{self.start_line}-{self.end_line}",
                    sha256=self.sha256, kind=self.kind)


@dataclass(frozen=True)
class TestGapEvidence:
    module: str
    public_functions: tuple[str, ...]
    uncovered_functions: tuple[str, ...]
    refs: tuple[EvidenceRef, ...]

    def render(self):
        count = len(self.refs) - 1
        unknown = "test coverage unknown" if not count else "name matches only"
        return bounded(
            f"INSPECTED {self.module} sha256={self.refs[0].sha256}\n"
            f"scope_only=true tests_scanned={count} ({unknown}; excluded files not assessed)\n"
            f"unreferenced={','.join(self.uncovered_functions) if count else 'unknown'}\n"
            f"public={','.join(self.public_functions)}", PLANNER_EVIDENCE_BUDGET,
        )


def _inspect(scope, path, kind):
    source = scope.read_text(path)
    if len(source) > 131072:
        raise ValueError("module exceeds bounded AST scan")
    tree = ast.parse(source)
    ref = EvidenceRef(scope.relative(path), 1, len(source.splitlines()),
                      hashlib.sha256(source.encode()).hexdigest(), kind)
    return tree, ref


def gather(module: str | None = None) -> TestGapEvidence:
    """Look for direct and attribute calls by name, never infer global absence."""
    scope = readable_scope()
    selected = None
    if module:
        path = Path(module)
        if path.suffix != ".py" or ".." in path.parts:
            raise ScopeRefused("expected a scoped Python source path")
        if not path.is_absolute():
            roots = [r for r in scope.roots if r.name == path.parts[0]]
            if len(roots) != 1:
                raise ScopeRefused("module outside selected roots")
            path = roots[0].parent / path
        selected = _inspect(scope, path, "module_source")

    paths = sorted(p for r in scope.roots for p in scope.files("*.py", r)[0])
    calls, tests = set(), []
    for path in [p for p in paths if Path(p).name.startswith("test_")][:32]:
        try:
            tree, ref = _inspect(scope, path, "test_reference")
        except (OSError, SyntaxError, ValueError, RecursionError):
            continue
        tests.append(ref)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                if isinstance(node.func, ast.Name):
                    calls.add(node.func.id)
                elif isinstance(node.func, ast.Attribute):
                    calls.add(node.func.attr)

    def candidates():
        if selected is not None:
            yield selected
            return
        for path in [p for p in paths if not Path(p).name.startswith(("test_", "__"))][:48]:
            try:
                yield _inspect(scope, path, "module_source")
            except (OSError, SyntaxError, ValueError, RecursionError):
                continue

    best = None
    for tree, ref in candidates():
        public = tuple(n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                       and not n.name.startswith("_"))
        missing = tuple(name for name in public if name not in calls) if tests else ()
        row = TestGapEvidence(ref.path, public, missing, (ref, *tests))
        if best is None or (len(missing), len(public)) > (len(best.uncovered_functions), len(best.public_functions)):
            best = row
    if best is None:
        raise ValueError("no bounded Python modules in the selected scope")
    return best
