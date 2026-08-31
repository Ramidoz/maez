from __future__ import annotations

import ast
import unittest
from pathlib import Path

import yaml


PRODUCTION_ROOT = Path(".")
MIGRATED_HTTP_FILES = {
    "skills/web_search.py",
    "core/actions/action_engine.py",
}
DIRECT_CALLER_INVENTORY = {
    # Re-frozen 2026-08-30 after the runtime_observe organ and the
    # preceding proprioception commits shifted line numbers in
    # action_engine.py and maez_daemon.py. VERIFIED PURE LINE SHIFT:
    # 14 entries before and after, every moved entry the same
    # `from skills.web_search import ...` construct, zero callers
    # added and zero removed.
    #
    # Re-frozen again 2026-08-30 (read_file aperture). The single
    # action_engine.py entry moved 1765 -> 1944; the evidence-aperture
    # commit had already moved it to 1822 without a re-freeze, so this
    # guard had been red on an uncaught shift. VERIFIED PURE LINE
    # SHIFT: 14 entries before and after, identical per-file counts,
    # the same `from skills.web_search import search as _web_search,
    # format_for_context` construct, zero callers added or removed.
    #
    # Re-frozen a third time 2026-08-30 (read_file continuation repair):
    # 1944 -> 2028. Same verification — one import site before and after,
    # 14 entries total, no caller added or removed.
    #
    # Re-frozen a fourth time 2026-08-31 (chars_before_offset rename):
    # 2028 -> 2044. Same verification.
    #
    # Re-frozen a tenth time 2026-08-31 (phase 2B-B formation wiring):
    # verified pure shift — 14 entries, one import site, no caller added.
    #
    # Re-frozen a ninth time 2026-08-31 (synthesis role boundary):
    # verified pure shift — 14 entries, one import site, no caller added.
    #
    # Re-frozen an eighth time 2026-08-31 (ancestry receipt repair):
    # verified pure shift — 14 entries, one import site, no caller added.
    #
    # Re-frozen a seventh time 2026-08-31 (evidence ancestry seam):
    # verified pure shift — 14 entries, one import site, no caller added.
    #
    # Re-frozen a sixth time 2026-08-31 (trace output aperture):
    # verified pure shift again — one import site, 14 entries.
    #
    # Re-frozen a fifth time 2026-08-31 (typed suppression constants):
    # 2044 -> 2047. Same verification — one import site, 14 entries,
    # no caller added or removed.
    ("cli.py", 224),
    ("cli/maez_chat.py", 858),
    ("core/actions/action_engine.py", 2047),
    ("daemon/maez_daemon.py", 7639),
    ("daemon/maez_daemon.py", 8067),
    ("daemon/maez_daemon.py", 8191),
    ("daemon/maez_daemon.py", 8616),
    ("daemon/maez_daemon.py", 10689),
    ("daemon/maez_daemon.py", 10885),
    ("daemon/maez_daemon.py", 12520),
    ("gui.py", 195),
    ("skills/telegram_voice.py", 54),
    ("skills/telegram_voice.py", 2962),
    ("skills/telegram_voice.py", 3016),
}


def _name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = _name(node.value)
        return f"{base}.{node.attr}" if base else node.attr
    if isinstance(node, ast.Call) and _name(node.func) == "getattr" and len(node.args) >= 2:
        base = _name(node.args[0])
        attr = node.args[1].value if isinstance(node.args[1], ast.Constant) else None
        if base and isinstance(attr, str):
            return f"{base}.{attr}"
    return ""


class _HttpCallVisitor(ast.NodeVisitor):
    def __init__(self):
        self.aliases: dict[str, str] = {}
        self.violations: list[tuple[int, str]] = []

    def visit_Import(self, node: ast.Import):
        for alias in node.names:
            if alias.name == "urllib.request":
                self.aliases[alias.asname or "urllib.request"] = "urllib.request"
            elif alias.name in {"httpx", "requests"}:
                self.aliases[alias.asname or alias.name] = alias.name

    def visit_ImportFrom(self, node: ast.ImportFrom):
        if node.module == "urllib.request":
            for alias in node.names:
                if alias.name == "urlopen":
                    self.aliases[alias.asname or alias.name] = "urllib.request.urlopen"
        if node.module in {"httpx", "requests"}:
            for alias in node.names:
                self.aliases[alias.asname or alias.name] = f"{node.module}.{alias.name}"

    def visit_Assign(self, node: ast.Assign):
        value_name = self._resolve(_name(node.value))
        for target in node.targets:
            if isinstance(target, ast.Name) and value_name:
                if value_name in {
                    "urllib.request",
                    "urllib.request.urlopen",
                    "httpx",
                    "httpx.Client",
                    "httpx.AsyncClient",
                    "requests",
                    "requests.get",
                }:
                    self.aliases[target.id] = value_name
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call):
        resolved = self._resolve(_name(node.func))
        if resolved in {
            "urllib.request.urlopen",
            "requests.get",
            "httpx.get",
            "httpx.Client.get",
            "httpx.AsyncClient.get",
        }:
            self.violations.append((node.lineno, resolved))
        self.generic_visit(node)

    def _resolve(self, dotted: str) -> str:
        if not dotted:
            return ""
        parts = dotted.split(".")
        if parts[0] in self.aliases:
            return ".".join([self.aliases[parts[0]], *parts[1:]])
        if dotted.startswith("urllib.request.") or dotted.startswith("requests.") or dotted.startswith("httpx."):
            return dotted
        return dotted


class ExternalFetchInventoryTests(unittest.TestCase):
    def test_migrated_roots_have_no_direct_http_client_calls(self):
        violations = []
        for rel in sorted(MIGRATED_HTTP_FILES):
            tree = ast.parse(Path(rel).read_text(encoding="utf-8"), filename=rel)
            visitor = _HttpCallVisitor()
            visitor.visit(tree)
            for lineno, call in visitor.violations:
                violations.append(f"{rel}:{lineno} {call}")

        self.assertEqual(violations, [], "direct HTTP calls bypass external_fetch substrate")

    def test_web_search_direct_caller_inventory_is_stable(self):
        actual = set()
        for rel in {
            "gui.py",
            "cli.py",
            "cli/maez_chat.py",
            "daemon/maez_daemon.py",
            "skills/telegram_voice.py",
            "core/actions/action_engine.py",
        }:
            tree = ast.parse(Path(rel).read_text(encoding="utf-8"), filename=rel)
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module == "skills.web_search":
                    actual.add((rel, node.lineno))
                elif isinstance(node, ast.Call) and _name(node.func) in {
                    "web_search.search",
                    "skills.web_search.search",
                    "actions.web_search",
                }:
                    actual.add((rel, node.lineno))

        self.assertEqual(actual, DIRECT_CALLER_INVENTORY)

    def test_action_fetch_inventory_status_flips_to_substrate_shadow(self):
        payload = yaml.safe_load(
            Path("docs/slices/privacy-egress-gate/network_migration_allowlist.yaml").read_text(encoding="utf-8")
        )
        entries_by_surface = {entry["surface"]: entry for entry in payload["entries"]}
        self.assertEqual(entries_by_surface["action_engine_external_fetch"]["status"], "substrate_shadow")

        import tests.test_privacy_egress_inventory as inventory_tests

        source = Path(inventory_tests.__file__).read_text(encoding="utf-8")
        self.assertIn('"substrate_shadow"', source)


if __name__ == "__main__":
    unittest.main()
