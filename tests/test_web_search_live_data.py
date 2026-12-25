"""Conversation and ambient prose cannot authorize searches, under any flags."""
import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("filename", [
    "daemon/maez_daemon.py",
    "skills/telegram_voice.py",
    "cli/maez_chat.py",
    "core/dispatcher/external_sources.py",
])
def test_conversation_surfaces_have_no_search_side_path(filename):
    tree = ast.parse((ROOT / filename).read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "skills.web_search":
            assert not {"needs_web_search", "search"} & {alias.name for alias in node.names}
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            assert node.func.attr not in {
                "_should_search", "_try_web_search_intent", "maybe_store_probe_bridge_offer",
                "maybe_store_offer", "store_search_offer",
            }
            if isinstance(node.func.value, ast.Name) and node.func.value.id == "web_search":
                assert node.func.attr not in {"search", "search_rss"}
