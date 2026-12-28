import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BRIDGE = ROOT / "core" / "evolution" / "want_pursuit_bridge.py"
WORKER = ROOT / "daemon" / "wondering_cycle.py"


class BoundaryTests(unittest.TestCase):
    def test_only_owner_confirmation_can_write_lifecycle(self):
        tree = ast.parse(BRIDGE.read_text(encoding="utf-8"))
        writers = []
        for fn in tree.body:
            if not isinstance(fn, ast.FunctionDef):
                continue
            for node in ast.walk(fn):
                if isinstance(node, ast.Attribute) and node.attr == "record_event":
                    writers.append(fn.name)
                if isinstance(node, ast.Name):
                    self.assertNotEqual(node.id, "record_terminal_approval_satisfaction")
        self.assertEqual(writers, ["record_terminal_approval_satisfaction"])

    def test_bridge_imports_no_lifecycle_writer(self):
        tree = ast.parse(BRIDGE.read_text(encoding="utf-8"))
        names = []
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                names.append(node.module or "")
            elif isinstance(node, ast.Import):
                names.extend(alias.name for alias in node.names)
        for name in names:
            self.assertNotIn("wants", name.split("."))

    def test_worker_cannot_grant_want_authority(self):
        # The worker has evolved since the original bridge landed. Check
        # its authority boundary directly, including uncommitted code.
        tree = ast.parse(WORKER.read_text(encoding="utf-8"))
        forbidden = {"want_pursuit_bridge", "record_event", "record_terminal_approval_satisfaction"}
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute):
                self.assertNotIn(node.attr, forbidden)
            if isinstance(node, ast.alias):
                self.assertFalse(forbidden.intersection(node.name.split(".")))
            if isinstance(node, ast.ImportFrom):
                self.assertFalse(forbidden.intersection((node.module or "").split(".")))
