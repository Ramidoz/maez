import ast
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SRC_PATH = REPO / "daemon" / "maez_daemon.py"


def _handle_message_node() -> ast.FunctionDef:
    tree = ast.parse(SRC_PATH.read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "handle_message":
            return node
    raise AssertionError("handle_message not found")


class DaemonClaimReceiptPlumbing(unittest.TestCase):
    def test_synthesis_cannot_invent_a_parallel_search_receipt(self):
        source = ast.unparse(_handle_message_node())
        self.assertIn("tool_calls", source)
        self.assertIn("_trace.tool_calls", source)
        self.assertNotIn("build_search_tool_result", source)
        self.assertNotIn("daemon_web_search", source)
        self.assertNotIn("daemon_photo_freshness_web_search", source)


if __name__ == "__main__":
    unittest.main()
