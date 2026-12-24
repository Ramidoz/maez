# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Stage 1 transition shadow — sink authority and structural zero-effect (T10 static, T12).

Zero behavioural effect is proven two ways: the engine run comparison
(test_transition_shadow_engine.ZeroEffect) and the structure here — the organ is imported
only by the two ActionEngine hooks and the daemon's flag-gated arming, it imports nothing
that reaches prompts, routing, salience, memory durability, wants or model output, and it
writes only to its own sink.
"""

from __future__ import annotations

import ast
import importlib
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

PRODUCTION_DIRS = ("core", "daemon", "skills", "web", "scripts", "config")
ALLOWED_IMPORTERS = {"core/actions/action_engine.py", "daemon/maez_daemon.py"}


def _imports_transitions(tree) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("core.transitions"):
            return True
        if isinstance(node, ast.Import) and any(a.name.startswith("core.transitions") for a in node.names):
            return True
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value.startswith("core.transitions"):
            return True
    return False


class SinkAuthority(unittest.TestCase):
    def test_importing_grants_no_sink_and_the_flag_is_off_by_default(self):
        from core.transitions import hooks, store
        fresh = importlib.reload(store)
        try:
            self.assertIsNone(fresh._LIVE_SINK)
        finally:
            importlib.reload(hooks)
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(hooks.FLAG_ENV, None)
            with mock.patch.object(store, "_LIVE_SINK", Path("/nonexistent/should-not-be-used.db")):
                self.assertIsNone(hooks._sink(), "flag absent means off")

    def test_a_none_sink_writes_nothing_even_with_the_flag_on(self):
        from core.transitions import hooks, store
        with mock.patch.dict(os.environ, {hooks.FLAG_ENV: "1"}), mock.patch.object(store, "_LIVE_SINK", None), \
                mock.patch.object(store, "connect", side_effect=AssertionError("must not open a store")):
            hooks.frame_before_action(execution_root_id="a" * 32, action="run_shell", tier=0, params={})
            hooks.outcome_from_receipt({}, persisted=True)

    def test_the_path_helper_does_not_initialise_anything(self):
        from core.transitions import store
        with mock.patch.dict(os.environ, {store.DB_PATH_ENV: "/nonexistent/dir/t.db"}):
            self.assertEqual(store.transition_shadow_db_path(), Path("/nonexistent/dir/t.db"))
        self.assertFalse(Path("/nonexistent/dir").exists())

    def test_the_daemon_refuses_to_arm_until_the_inventory_is_frozen(self):
        src = (REPO / "daemon" / "maez_daemon.py").read_text()
        arm = src[src.index("def _arm_live_witness_sinks"):]
        arm = arm[: arm.index("\ndef ", 1)]
        block = arm[arm.index("Stage 1 transition shadow"):]
        refuse = block.index("and not _inventory_frozen()")
        self.assertLess(refuse, block.index("_set_transition_sink(_transition_db())"))
        from core.transitions import witness_inventory as wi
        self.assertTrue(wi.frozen(), "Witness Inventory V2 is frozen by the owner")
        self.assertIn('os.environ.get("MAEZ_TRANSITION_SHADOW") == "1"', block, "arming still needs the flag")

    def test_only_the_daemon_names_the_live_store_and_only_behind_the_flag(self):
        src = (REPO / "daemon" / "maez_daemon.py").read_text()
        arm = src[src.index("def _arm_live_witness_sinks"):]
        arm = arm[: arm.index("\ndef ", 1)]
        block = arm[arm.index("MAEZ_TRANSITION_SHADOW"):]
        self.assertIn('os.environ.get("MAEZ_TRANSITION_SHADOW") == "1"', arm)
        self.assertLess(block.index("== \"1\""), block.index("_set_transition_sink(_transition_db())"))
        for rel in self._production_files():
            if rel == "daemon/maez_daemon.py":
                continue
            text = (REPO / rel).read_text(errors="replace")
            self.assertNotIn("set_live_sink(transition", text, rel)
            if rel.startswith("core/transitions/"):
                continue
            self.assertNotIn("transition_shadow.db", text, rel)

    def _production_files(self):
        out = []
        for d in PRODUCTION_DIRS:
            for p in (REPO / d).rglob("*.py"):
                out.append(str(p.relative_to(REPO)))
        return out


def _engine_functions():
    tree = ast.parse((REPO / "core" / "actions" / "action_engine.py").read_text())
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "ActionEngine")
    return {f.name: f for f in cls.body if isinstance(f, ast.FunctionDef)}


class BoundaryProducersArePinned(unittest.TestCase):
    """A2's boundary evidence rests on three structural facts; pin them so a later change cannot
    silently create false witnesses (review 5, LOW 1)."""

    def test_run_shell_spawns_exactly_one_process(self):
        fn = _engine_functions()["_do_run_shell"]
        calls = [n for n in ast.walk(fn) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                 and isinstance(n.func.value, ast.Name) and n.func.value.id in ("subprocess", "os")
                 and n.func.attr in ("run", "Popen", "call", "check_call", "check_output", "system", "spawnv", "execv")]
        self.assertEqual(len(calls), 1, "a probe spawn before the effect would make a timeout ambiguous")

    def test_only_os_substrate_producers_build_witnessed_boundaries_and_never_raw_dicts(self):
        channel_builders, transition_builders, raw_dict_builders = set(), set(), set()
        witness_minters = set()
        for name, fn in _engine_functions().items():
            for n in ast.walk(fn):
                if isinstance(n, ast.Call):
                    fname = getattr(n.func, "id", getattr(n.func, "attr", ""))
                    if fname in ("ExecutionOutput", "ShellCommandError", "PostExecutionError", "ProcessExecutionError"):
                        # Inspect keyword arguments
                        for k in n.keywords:
                            if k.arg == "channel":
                                channel_builders.add(name)
                                if isinstance(k.value, ast.Dict):
                                    raw_dict_builders.add((name, "channel"))
                            if k.arg == "state_transition":
                                transition_builders.add(name)
                                if isinstance(k.value, ast.Dict):
                                    raw_dict_builders.add((name, "state_transition"))
                        # Inspect positional channel arg on PostExecutionError(stage, cause, channel)
                        if fname == "PostExecutionError" and len(n.args) >= 3:
                            channel_builders.add(name)
                            if isinstance(n.args[2], ast.Dict):
                                raw_dict_builders.add((name, "channel_pos"))
                    if isinstance(n.func, ast.Attribute) and isinstance(n.func.value, ast.Name):
                        if n.func.value.id == "ProcessChannelWitness" and n.func.attr.startswith("from_"):
                            witness_minters.add((name, "process"))
                        if n.func.value.id == "FileTransitionWitness" and n.func.attr == "mint":
                            witness_minters.add((name, "file"))
        self.assertEqual(raw_dict_builders, set(), "handlers must mint sealed OS witnesses, never raw dicts")
        self.assertEqual(channel_builders, {"_do_run_shell", "_do_workshop_exec"})
        self.assertEqual(transition_builders, {"_do_write_any_file", "_do_workshop_write"})
        self.assertEqual(witness_minters, {("_do_run_shell", "process"), ("_do_write_any_file", "file")})

    def test_v2_witnessing_has_zero_hardcoded_action_name_allowlists(self):
        from core.transitions import schema
        self.assertFalse(hasattr(schema, "PROCESS_CHANNEL_ACTIONS"))
        self.assertFalse(hasattr(schema, "STATE_TRANSITION_ACTIONS"))
        import json
        doc = json.loads((REPO / "docs/provenance/transition_witness_inventory_v2.json").read_text())
        self.assertEqual(doc["schema"], "transition-witness-inventory-v2")
        self.assertEqual(doc["witnessing_model"], "os_substrate_boundary_no_tool_allowlist")
        self.assertNotIn("process_channel_actions", doc)
        self.assertNotIn("state_transition_actions", doc)


class StructuralZeroEffect(unittest.TestCase):
    def test_no_production_module_outside_the_hooks_imports_the_organ(self):
        importers = set()
        for d in PRODUCTION_DIRS:
            for p in (REPO / d).rglob("*.py"):
                rel = str(p.relative_to(REPO))
                if rel.startswith("core/transitions/"):
                    continue
                try:
                    tree = ast.parse(p.read_text(encoding="utf-8"))
                except (SyntaxError, UnicodeDecodeError):
                    continue
                if _imports_transitions(tree):
                    importers.add(rel)
        self.assertEqual(importers, ALLOWED_IMPORTERS)

    def test_the_engine_calls_the_organ_at_exactly_the_two_approved_sites(self):
        src = (REPO / "core" / "actions" / "action_engine.py").read_text()
        self.assertEqual(src.count("_transition_hooks."), 2)
        tree = ast.parse(src)
        sites = {}
        for fn in ast.walk(tree):
            if isinstance(fn, ast.FunctionDef):
                for node in ast.walk(fn):
                    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) \
                            and node.value.id == "_transition_hooks":
                        sites.setdefault(fn.name, []).append(node.attr)
        self.assertEqual(sites, {"_execute_action": ["frame_before_action"], "_receipt": ["outcome_from_receipt"]})

    def test_the_frame_hook_precedes_every_gate_in_program_order(self):
        src = (REPO / "core" / "actions" / "action_engine.py").read_text()
        body = src[src.index("    def _execute_action("):]
        body = body[: body.index("\n    def ", 10)]
        hook = body.index("_transition_hooks.frame_before_action(")
        for gate in ("self._s7_invocation_gate(", "self._covenant_gate(", "method(**params)", "self._receipt("):
            self.assertLess(hook, body.index(gate), gate)

    def test_the_outcome_hook_follows_the_receipt_append(self):
        src = (REPO / "core" / "actions" / "action_engine.py").read_text()
        body = src[src.index("    def _receipt("):]
        body = body[: body.index("\n    def ", 10)]
        self.assertLess(body.index("_persisted = _record_execution_receipt(row)"),
                        body.index("_transition_hooks.outcome_from_receipt(row, persisted=_persisted)"))

    def test_the_organ_imports_nothing_that_reaches_behaviour(self):
        forbidden = ("core.cognition", "core.memory", "core.routing", "core.brain", "core.evolution", "core.learning",
                     "core.decision", "daemon", "skills", "core.consequence_memory", "core.llm")
        files = sorted((REPO / "core" / "transitions").glob("*.py"))
        self.assertGreaterEqual(len(files), 5, "the organ's modules must exist to be checked")
        for p in files:
            tree = ast.parse(p.read_text())
            for node in ast.walk(tree):
                mods = []
                if isinstance(node, ast.ImportFrom):
                    mods = [node.module or ""]
                elif isinstance(node, ast.Import):
                    mods = [a.name for a in node.names]
                for m in mods:
                    with self.subTest(file=p.name, module=m):
                        self.assertFalse(m.startswith(forbidden), f"{p.name} imports {m}")

    def test_the_organ_writes_only_through_its_store(self):
        files = sorted((REPO / "core" / "transitions").glob("*.py"))
        self.assertGreaterEqual(len(files), 5, "the organ's modules must exist to be checked")
        for p in files:
            src = p.read_text()
            for w in ("write_text(", "write_bytes(", "open(", ".append_durably(", "record_execution_receipt("):
                if p.name == "store.py" and w == "open(":
                    continue
                with self.subTest(file=p.name, writer=w):
                    self.assertNotIn(w, src)

    def test_no_prediction_learning_or_b0_exists(self):
        """Code identifiers and non-docstring strings only (docstrings may say what is absent)."""
        words = []
        for p in (REPO / "core" / "transitions").glob("*.py"):
            tree = ast.parse(p.read_text())
            docs = {id(n.body[0].value) for n in ast.walk(tree)
                    if isinstance(n, (ast.Module, ast.FunctionDef, ast.ClassDef)) and n.body
                    and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant)}
            for n in ast.walk(tree):
                if isinstance(n, (ast.FunctionDef, ast.ClassDef)):
                    words.append(n.name)
                elif isinstance(n, ast.Name):
                    words.append(n.id)
                elif isinstance(n, ast.Attribute):
                    words.append(n.attr)
                elif isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs:
                    words.append(n.value)
        blob = "\n".join(words).lower()
        for banned in ("family_marginal", "surprise", "predictor", "predict(", "learning_rate"):
            self.assertNotIn(banned, blob)
        import re
        self.assertIsNone(re.search(r"(?<![0-9a-f])b0(?![0-9a-f])", blob), "B0 as a word, not inside a hex digest")
        # the frame's prediction slot exists only to stay empty
        from core.transitions import schema
        self.assertIn("predictions", schema.FRAME_FIELDS)


if __name__ == "__main__":
    unittest.main()
