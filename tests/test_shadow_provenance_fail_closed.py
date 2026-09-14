"""Canonical-shadow provenance (prepared 2026-09-13, not activated).

`shadow` is a provenance class mechanically distinct from ordinary_life. These
tests prove the structural invariants: no ordinary-life standing, no E1
eligibility, no ordinary sink, no model / memory / learning / Formation /
Recognition / Delivery / Dream path, and fail-closed treatment by every
reader that only knows "ordinary or not".
"""
from __future__ import annotations

import ast
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from core.actions import execution_identity as ei  # noqa: E402
from core.actions import witness as w  # noqa: E402


class ShadowIsNotOrdinaryLife(unittest.TestCase):
    def test_the_class_exists_and_resolves_only_when_explicit(self):
        self.assertEqual(ei.PROVENANCE_SHADOW, "shadow")
        self.assertEqual(ei.provenance_class({"MAEZ_PROVENANCE_CLASS": "shadow"}), "shadow")
        self.assertEqual(ei.provenance_class({}), "ordinary_life")
        self.assertEqual(ei.provenance_class({"MAEZ_PROVENANCE_CLASS": "shadoww"}), "unknown")

    def test_shadow_rows_have_no_ordinary_life_standing(self):
        self.assertFalse(w.is_ordinary_life({"provenance_class": "shadow", "execution_root_id": "a" * 32}))

    def test_shadow_rows_are_never_e1_eligible(self):
        row = {"execution_root_id": "a" * 32, "execution_completed": True, "returncode": 0,
               "provenance_class": "shadow"}
        self.assertEqual(w.executed_transitions([row]), [])
        self.assertIsNotNone(w.witness_class(acted=row, sensed=row), "witnessed, yet still excluded: provenance decides")

    def test_shadow_never_receives_the_ordinary_sinks(self):
        with mock.patch.dict(os.environ, {"MAEZ_PROVENANCE_CLASS": "shadow"}):
            sink = ei.isolated_sink(Path("/home/rohit/maez/logs/execution_receipts.jsonl"))
            self.assertNotEqual(str(sink), "/home/rohit/maez/logs/execution_receipts.jsonl")
            self.assertIn("maez-shadow-sinks", str(sink))
            self.assertIn("maez-shadow-sinks", str(ei.receipts_path()))

    def test_a_reader_unaware_of_shadow_fails_closed(self):
        # every canonical reader that partitions by provenance does so with an
        # equality test against ordinary_life, never a "not test" test
        for path in (REPO / "core").rglob("*.py"):
            src = path.read_text(encoding="utf-8", errors="replace")
            self.assertNotIn('!= "test"', src, f"{path}: a 'not test' partition would admit shadow")
            self.assertNotIn("!= 'test'", src, str(path))


class ShadowHasNoPathIntoCognition(unittest.TestCase):
    """The shadow organ package may exist; nothing cognitive may import it, and it
    may import nothing cognitive."""

    SHADOW = REPO / "core" / "body" / "shadow"
    COGNITIVE_PREFIXES = ("core.cognition", "core.brain", "core.memory", "memory", "core.decision",
                          "core.learning", "core.evolution", "core.routing", "core.egress", "core.consolidation",
                          "daemon", "skills")

    def _imports(self, path: Path):
        out = []
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                out += [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                out += [node.module] + [f"{node.module}.{a.name}" for a in node.names]
        return out

    def test_nothing_cognitive_imports_the_shadow_package(self):
        for top in ("core", "daemon", "skills", "memory"):
            for path in (REPO / top).rglob("*.py"):
                if self.SHADOW in path.parents:
                    continue
                self.assertNotIn("core.body.shadow", path.read_text(encoding="utf-8", errors="replace"), str(path))

    def test_the_shadow_package_imports_nothing_cognitive_or_model_facing(self):
        if not self.SHADOW.is_dir():
            self.skipTest("shadow package not present")
        for path in self.SHADOW.rglob("*.py"):
            for m in self._imports(path):
                self.assertFalse(m.startswith(self.COGNITIVE_PREFIXES), f"{path.name} imports {m}")
                self.assertFalse(m.split(".")[0] in ("openai", "anthropic", "llama_cpp", "requests", "httpx"), f"{path.name} imports {m}")

    def test_formation_recognition_delivery_dream_do_not_read_shadow_evidence(self):
        # no cognitive organ names the body evidence root or the shadow class as
        # acceptable; the body machinery (core/body/{afferent,senses,shadow}) is the
        # only writer and reader of logs/body
        cognitive = ("core/cognition", "core/brain", "core/memory", "core/decision", "core/learning", "core/routing",
                     "core/egress", "core/consolidation", "core/evolution", "daemon", "skills", "memory")
        for top in cognitive:
            for path in (REPO / top).rglob("*.py"):
                src = path.read_text(encoding="utf-8", errors="replace")
                self.assertNotIn("logs/body", src, str(path))
                self.assertNotIn('"logs" / "body"', src, str(path))
                self.assertNotIn('== "shadow"', src, str(path))
                self.assertNotIn("PROVENANCE_SHADOW", src, str(path))


if __name__ == "__main__":
    unittest.main()
