# Copyright (C) 2026 Rohit Ananthan
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Headless Deployment Closure V0 — contracts for the inert patch set.

What these tests pin:

* **inertness**: nothing canonical references `deploy/headless_v0/`; no unit
  there is installed; the patch is not applied to the template it targets.
* **no session constants**: no unit, drop-in, helper or discovery module carries
  a display number or a Mutter auth filename. Discovery reads; it never builds.
* **the headless body inherits no GUI environment**, and no headless unit
  depends on a graphical one in either direction.
* **capacity is loud**: a refusal always leaves a record, a cadence change is
  always recorded, and there is no code path that samples less silently.
* **the governor rules on nothing**: it reports refused counts and spans and
  names Core as the owner of the coverage question.
* **linger is never enabled** and no canonical unit is ever mutated.
"""
from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DEPLOY = REPO / "deploy" / "headless_v0"
UNITS = DEPLOY / "units"
PKG = REPO / "research" / "body_runtime_v0"
sys.path.insert(0, str(REPO))

from research.body_runtime_v0 import capacity as cap  # noqa: E402
from research.body_runtime_v0 import session_discovery as sd  # noqa: E402

SERVICE_UNITS = ("maez-organ@.service", "maez-browser-body.service",
                 "maez-gui-organ@.service")
ALL_UNITS = SERVICE_UNITS + ("maez-body.target", "maez-gui.target")


def _unit(name: str) -> str:
    return (UNITS / name).read_text(encoding="utf-8")


def _section(text: str, name: str) -> str:
    """Lines of one unit section.

    Line-based on purpose: a comment in these units legitimately mentions
    `[Service]` while explaining why StartLimit* moved out of it, and a
    substring split would cut the section there and report directives missing
    that are plainly present.
    """
    out, inside = [], False
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            inside = stripped == f"[{name}]"
            continue
        if inside:
            out.append(line)
    return "\n".join(out)


def _directives(section: str) -> list:
    out = []
    for line in section.splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            out.append(line)
    return out


class InertnessTests(unittest.TestCase):
    def test_every_prepared_file_exists(self):
        for name in ALL_UNITS:
            self.assertTrue((UNITS / name).is_file(), name)
        self.assertTrue((DEPLOY / "APPLY.md").is_file())
        self.assertTrue((DEPLOY / "README.md").is_file())
        self.assertTrue((DEPLOY / "bin" / "maez-discover-session-env").is_file())
        self.assertTrue((DEPLOY / "dropins" / "maez.service.d" /
                         "10-no-gui-coupling.conf").is_file())
        self.assertTrue(next(( DEPLOY / "patches").glob("*.patch"), None))

    def test_nothing_canonical_references_the_deploy_set(self):
        hits = subprocess.run(
            ["grep", "-rln", "headless_v0", "core", "daemon", "skills", "memory", "scripts"],
            cwd=str(REPO), capture_output=True, text=True, check=False)
        self.assertEqual(hits.stdout.strip(), "",
                         "a canonical path references the inert deploy set")

    def test_no_future_body_unit_is_installed(self):
        """The unit files stay inert; they reference modules that do not exist.

        The GUI-coupling drop-ins are NOT covered by this: the owner separately
        authorized those on 2026-09-13 and they are installed. What must stay
        uninstalled is anything that would start a body organ.
        """
        installed = Path.home() / ".config" / "systemd" / "user"
        if not installed.is_dir():
            self.skipTest("no user unit directory on this host")
        for name in ALL_UNITS:
            self.assertFalse((installed / name).exists(),
                             f"{name} is installed; it references a module that does not exist")
        for stem in ("maez-body", "maez-organ", "maez-gui", "maez-browser-body"):
            self.assertEqual(
                sorted(p.name for p in installed.glob(f"{stem}*")), [],
                f"a {stem} unit is installed; the future body units must stay inert")

    def test_the_referenced_body_modules_really_do_not_exist_yet(self):
        """The reason the units stay uninstalled, asserted rather than assumed."""
        for module in ("maez_body/organ.py", "maez_body/browser.py", "maez_body/gui_organ.py"):
            self.assertFalse((REPO / module).exists(),
                             f"{module} now exists; the unit blocker may be liftable")

    def test_the_template_patch_is_not_applied(self):
        template = (REPO / "scripts" / "maez.template.service").read_text(encoding="utf-8")
        self.assertIn("Environment=DISPLAY=:1", template,
                      "the canonical template was modified; this closure must not apply it")

    def test_the_patch_applies_cleanly_without_being_applied(self):
        patch = next((DEPLOY / "patches").glob("*.patch"))
        r = subprocess.run(["git", "apply", "--check", str(patch)],
                           cwd=str(REPO), capture_output=True, text=True, check=False)
        self.assertEqual(r.returncode, 0,
                         f"the prepared patch no longer applies: {r.stderr[-300:]}")


class NoSessionConstantTests(unittest.TestCase):
    FORBIDDEN = (":0", ":1", "gdm/Xauthority", "mutter-Xwaylandauth.")

    def test_no_unit_or_dropin_carries_a_display_number_or_auth_filename(self):
        files = [UNITS / n for n in ALL_UNITS]
        files.append(DEPLOY / "dropins" / "maez.service.d" / "10-no-gui-coupling.conf")
        for f in files:
            for line in f.read_text(encoding="utf-8").splitlines():
                if line.strip().startswith("#") or "=" not in line:
                    continue
                for bad in self.FORBIDDEN:
                    self.assertNotIn(bad, line,
                                     f"{f.name} directive carries {bad!r}: {line}")

    def test_discovery_module_builds_no_session_constant_in_code(self):
        tree = ast.parse((PKG / "session_discovery.py").read_text(encoding="utf-8"))
        exempt = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                for t in node.targets:
                    if isinstance(t, ast.Name) and t.id == "FORBIDDEN_CONSTANTS":
                        exempt.update(id(n) for n in ast.walk(node))
            if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef,
                                 ast.ClassDef)):
                if ast.get_docstring(node, clean=False) is not None and node.body \
                        and isinstance(node.body[0], ast.Expr):
                    exempt.update(id(n) for n in ast.walk(node.body[0]))
        literals = [n.value for n in ast.walk(tree)
                    if isinstance(n, ast.Constant) and isinstance(n.value, str)
                    and id(n) not in exempt]
        for bad in sd.FORBIDDEN_CONSTANTS:
            self.assertFalse(any(bad in lit for lit in literals),
                             f"session_discovery builds the constant {bad!r} in code")

    def test_discovery_exports_only_the_declared_variable_set(self):
        found = sd.discover()
        self.assertTrue(set(found["exported_environment"]).issubset(set(sd.EXPORTABLE)),
                        "discovery exported a variable outside EXPORTABLE")

    def test_discovery_refuses_without_fabricating(self):
        # A hostile environment: variables present, nothing behind them.
        env = dict(os.environ)
        env.update({"DISPLAY": ":99", "WAYLAND_DISPLAY": "wayland-99",
                    "XAUTHORITY": "/nonexistent/auth"})
        found = sd.discover(env=env)
        exported = found["exported_environment"]
        self.assertNotEqual(exported.get("DISPLAY"), ":99",
                            "discovery echoed an ambient DISPLAY instead of reading the session")
        self.assertNotEqual(exported.get("XAUTHORITY"), "/nonexistent/auth")


class HeadlessUnitTests(unittest.TestCase):
    GRAPHICAL = ("graphical-session.target", "maez-gui.target", "display-manager")

    def test_headless_units_declare_no_dependency_on_a_graphical_unit(self):
        for name in ("maez-body.target", "maez-organ@.service", "maez-browser-body.service"):
            for line in _directives(_section(_unit(name), "Unit")):
                for g in self.GRAPHICAL:
                    self.assertNotIn(g, line, f"{name} references {g}: {line}")

    def test_headless_units_unset_the_gui_environment(self):
        for name in ("maez-organ@.service", "maez-browser-body.service"):
            body = _section(_unit(name), "Service")
            self.assertIn("UnsetEnvironment=", body, name)
            unset = [d for d in _directives(body) if d.startswith("UnsetEnvironment=")][0]
            for var in ("DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY"):
                self.assertIn(var, unset, f"{name} does not unset {var}")

    def test_no_headless_unit_sets_a_gui_environment_variable(self):
        for name in ("maez-organ@.service", "maez-browser-body.service", "maez-body.target"):
            for line in _directives(_section(_unit(name), "Service")):
                if line.startswith("Environment="):
                    for var in ("DISPLAY=", "WAYLAND_DISPLAY=", "XAUTHORITY="):
                        self.assertNotIn(var, line, f"{name}: {line}")

    def test_gui_target_is_started_by_the_session_never_by_default(self):
        text = _unit("maez-gui.target")
        install = _directives(_section(text, "Install"))
        self.assertTrue(any("WantedBy=graphical-session.target" in d for d in install))
        self.assertFalse(any("default.target" in d for d in install),
                         "the GUI target must not start on a headless node")

    def test_gui_organ_discovers_rather_than_hardcodes(self):
        body = _section(_unit("maez-gui-organ@.service"), "Service")
        self.assertIn("ExecStartPre=", body)
        self.assertIn("maez-discover-session-env", body)
        self.assertIn("EnvironmentFile=-", body,
                      "the environment file must be optional so a refusal is not a config error")

    def test_precondition_refusal_is_not_restarted_as_a_fault(self):
        for name in SERVICE_UNITS:
            body = _section(_unit(name), "Service")
            self.assertIn("SuccessExitStatus=3", body,
                          f"{name}: exit 3 is a truthful refusal, not a fault to retry")

    def test_every_service_unit_declares_a_resource_ceiling(self):
        for name in SERVICE_UNITS:
            body = _section(_unit(name), "Service")
            for directive in ("MemoryMax=", "TasksMax=", "CPUQuota="):
                self.assertIn(directive, body, f"{name} lacks {directive}")

    def test_no_unit_requests_a_privilege_or_capability(self):
        for name in SERVICE_UNITS:
            body = _section(_unit(name), "Service")
            self.assertIn("NoNewPrivileges=true", body, name)
            self.assertIn("CapabilityBoundingSet=", body, name)
            bounding = [d for d in _directives(body)
                        if d.startswith("CapabilityBoundingSet=")][0]
            self.assertEqual(bounding.strip(), "CapabilityBoundingSet=",
                             f"{name} grants a capability")
            for forbidden in ("AmbientCapabilities=", "PrivateDevices=no",
                              "DeviceAllow=", "User=root", "SupplementaryGroups="):
                self.assertNotIn(forbidden, body, f"{name}: {forbidden}")

    def test_browser_unit_stops_the_whole_process_tree(self):
        body = _section(_unit("maez-browser-body.service"), "Service")
        self.assertIn("KillMode=control-group", body,
                      "X-H2 found 7 descendants; a process-only stop leaks them")

    def test_start_limits_live_in_the_unit_section(self):
        for name in SERVICE_UNITS:
            text = _unit(name)
            self.assertIn("StartLimitBurst=", _section(text, "Unit"), name)
            self.assertNotIn("StartLimit", _section(text, "Service"),
                             f"{name}: systemd ignores StartLimit* in [Service]")


class CapacityTests(unittest.TestCase):
    def test_a_refusal_always_leaves_a_record(self):
        with tempfile.TemporaryDirectory() as td:
            sink = Path(td) / "cap.jsonl"
            gov = cap.CapacityGovernor(budget=cap.Budget(max_total_bytes=100),
                                       sink_path=sink, channel_id="t")
            decisions = [gov.admit(60)["decision"] for _ in range(3)]
            gov.close()
            recs = [json.loads(x) for x in sink.read_text().splitlines() if x.strip()]
            refused = [d for d in decisions if d != cap.ADMITTED]
            records = [r for r in recs if r.get("event") == "record_refused"]
            self.assertEqual(len(refused), len(records))
            self.assertTrue(refused)

    def test_the_closing_record_carries_refused_counts_and_the_span(self):
        with tempfile.TemporaryDirectory() as td:
            sink = Path(td) / "cap.jsonl"
            gov = cap.CapacityGovernor(budget=cap.Budget(max_total_bytes=10),
                                       sink_path=sink, channel_id="t")
            gov.admit(100)
            closing = gov.close()
            self.assertEqual(closing["refused_records"], 1)
            self.assertEqual(closing["refused_bytes"], 100)
            self.assertIsNotNone(closing["refused_span"]["first"])

    def test_a_cadence_change_cannot_happen_without_a_record(self):
        with tempfile.TemporaryDirectory() as td:
            sink = Path(td) / "cap.jsonl"
            gov = cap.CapacityGovernor(budget=cap.Budget(), sink_path=sink, channel_id="t")
            gov.note_cadence_change(channel_id="t", from_interval_s=1.0,
                                    to_interval_s=60.0, reason="core_contract")
            recs = [json.loads(x) for x in sink.read_text().splitlines() if x.strip()]
            changes = [r for r in recs if r.get("event") == "cadence_changed"]
            self.assertEqual(len(changes), 1)
            self.assertEqual(changes[0]["from_interval_s"], 1.0)
            self.assertEqual(changes[0]["to_interval_s"], 60.0)
            self.assertEqual(changes[0]["reason"], "core_contract")

    def test_the_governor_has_no_silent_enforcement_mode(self):
        modes = {v for k, v in vars(cap).items()
                 if k.startswith("MODE_") and isinstance(v, str)}
        self.assertEqual(modes, {cap.MODE_REFUSE, cap.MODE_CADENCE_CHANGE})
        self.assertFalse(any("silent" in m for m in modes))

    def test_the_governor_rules_on_nothing_and_names_core(self):
        with tempfile.TemporaryDirectory() as td:
            sink = Path(td) / "cap.jsonl"
            gov = cap.CapacityGovernor(budget=cap.Budget(), sink_path=sink, channel_id="t")
            closing = gov.close()
            self.assertIn("Core", closing["note"])
            for verdict in ("healthy", "degraded", "coverage_gap", "gapped"):
                self.assertNotIn(verdict, json.dumps(closing).replace(closing["note"], ""))

    def test_disk_floor_refuses_rather_than_reducing_the_sample(self):
        import shutil as _sh
        with tempfile.TemporaryDirectory() as td:
            sink = Path(td) / "cap.jsonl"
            free = _sh.disk_usage(td).free
            gov = cap.CapacityGovernor(
                budget=cap.Budget(min_free_disk_bytes=free + 10 ** 12),
                sink_path=sink, channel_id="t")
            self.assertEqual(gov.admit(1)["decision"], cap.REFUSED_DISK_FLOOR)
            self.assertEqual(gov.cadence_changes, [],
                             "the governor must not change cadence on its own")

    def test_projection_and_horizon_are_arithmetic_not_estimate(self):
        p = cap.project(bytes_observed=1000, seconds_observed=10.0)
        self.assertEqual(p["bytes_per_hour"], 360_000)
        self.assertEqual(p["bytes_per_day"], 8_640_000)
        h = cap.horizon(bytes_per_day=8_640_000, free_bytes=86_400_000)
        self.assertEqual(h["days"], 10.0)


class NoMutationTests(unittest.TestCase):
    CLOSURE_FILES = sorted(PKG.glob("*.py")) + [DEPLOY / "bin" / "maez-discover-session-env"]

    def test_no_executed_argv_enables_linger(self):
        for f in self.CLOSURE_FILES:
            tree = ast.parse(f.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, (ast.List, ast.Tuple)):
                    literals = {e.value for e in node.elts
                                if isinstance(e, ast.Constant) and isinstance(e.value, str)}
                    self.assertFalse(literals & {"enable-linger", "disable-linger"},
                                     f"{f.name} builds a linger command")

    def test_no_canonical_unit_is_mutated_by_the_closure_runner(self):
        src = (PKG / "run_closure.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        canonical = {"maez.service", "maez-web.service", "llama-server.service",
                     "user@1000.service"}
        mutating = {"start", "stop", "restart", "kill", "enable", "disable"}
        for node in ast.walk(tree):
            if isinstance(node, (ast.List, ast.Tuple)):
                literals = [e.value for e in node.elts
                            if isinstance(e, ast.Constant) and isinstance(e.value, str)]
                if set(literals) & canonical and set(literals) & mutating:
                    self.fail(f"a mutating command targets a canonical unit: {literals}")

    def test_the_only_stopped_unit_name_is_computed_never_a_literal(self):
        """`systemctl --user stop X` must take a computed research name.

        A literal there would mean a fixed unit is being stopped; the research
        fixture's name is built from RESEARCH_UNIT_PREFIX plus a fresh uuid, so
        the argv element is an f-string, never a constant.
        """
        src = (PKG / "run_closure.py").read_text(encoding="utf-8")
        self.assertIn('RESEARCH_UNIT_PREFIX = "maez-research-closure-"', src)
        tree = ast.parse(src)
        stop_calls = 0
        for node in ast.walk(tree):
            if not isinstance(node, (ast.List, ast.Tuple)):
                continue
            literals = [e.value for e in node.elts
                        if isinstance(e, ast.Constant) and isinstance(e.value, str)]
            if "systemctl" not in literals or "stop" not in literals:
                continue
            stop_calls += 1
            target = node.elts[-1]
            self.assertIsInstance(
                target, ast.JoinedStr,
                "the stopped unit name must be computed from the research prefix")
        self.assertEqual(stop_calls, 1, "exactly one stop call is expected")

    def test_linger_state_matches_the_authorized_activation(self):
        """Linger is the owner's switch, never this package's.

        It was `no` through the closure stage and the owner enabled it on
        2026-09-13 as an explicit, separately authorized step. The durable
        contract is the AST one above — no code here builds a linger command —
        so this test records the host state rather than forbidding a value the
        owner has since chosen.
        """
        r = subprocess.run(["loginctl", "show-user", os.environ.get("USER", "rohit"),
                            "-p", "Linger", "--value"],
                           capture_output=True, text=True, check=False)
        state = (r.stdout or "").strip()
        self.assertIn(state, {"yes", "no"}, f"unreadable linger state: {state!r}")
        if state == "yes":
            self.assertTrue(Path("/var/lib/systemd/linger").joinpath(
                os.environ.get("USER", "rohit")).exists(),
                "Linger=yes without the marker file is an inconsistent host state")

    def test_the_authorized_gui_coupling_dropins_contain_only_unset_environment(self):
        """If installed, a drop-in may carry nothing beyond the authorized line."""
        installed = Path.home() / ".config" / "systemd" / "user"
        found = sorted(installed.glob("maez*.service.d/*no-gui-coupling.conf"))
        if not found:
            self.skipTest("the GUI-coupling drop-ins are not installed on this host")
        for f in found:
            directives = [ln.strip() for ln in f.read_text().splitlines()
                          if ln.strip() and not ln.strip().startswith("#")]
            self.assertEqual(directives, ["[Service]", "UnsetEnvironment=DISPLAY XAUTHORITY"],
                             f"{f} carries more than the authorized directive")


if __name__ == "__main__":
    unittest.main()
