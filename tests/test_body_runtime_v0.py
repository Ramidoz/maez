# Copyright (C) 2026 Rohit Ananthan
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Body Runtime V0 — runtime and deployment mechanics contracts.

What these tests pin:

* **no semantic verdicts**: the runtime vocabulary contains no health word.
  `process_state` is a Unix lifecycle fact; the mapping from these facts to
  organ availability or coverage is Core's and is not pre-empted here.
* **failure isolation**: each organ gets its own process group; a signal to one
  can never reach another; one organ's restart budget is its own.
* **restart policy** is mechanical: never / on_failure / always, a burst budget
  inside a window, exponential backoff with a ceiling, and a suppression record
  that names the reason.
* **shutdown ordering** is the reverse of start ordering, by declared rank.
* **preconditions** are probed, not assumed; a probe that breaks reports
  `probe_failed`, which is never the same as `absent`.
* **scenario construction is honest**: a scenario that cannot be produced by
  removing environment variables is refused rather than faked.
* **isolation**: no canonical import, no canonical sink, no canonical unit named
  in any mutating command.
"""
from __future__ import annotations

import ast
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PKG = REPO / "research" / "body_runtime_v0"
sys.path.insert(0, str(REPO))

from research.body_runtime_v0 import preconditions as pc  # noqa: E402
from research.body_runtime_v0 import supervisor as sv  # noqa: E402

SLEEPER = [sys.executable, "-c", "import time,sys; time.sleep(float(sys.argv[1]))", "30"]


def _spec(organ_id, argv, **kw):
    return sv.OrganSpec(organ_id=organ_id, argv=argv, env=dict(os.environ), **kw)


class VocabularyTests(unittest.TestCase):
    """The runtime may not emit a judgement about an organ."""

    FORBIDDEN = ("healthy", "unhealthy", "degraded", "available", "unavailable",
                 "ok", "good", "bad", "fine", "alive_and_well")

    def test_no_health_word_is_a_runtime_state(self):
        states = {sv.NOT_STARTED, sv.RUNNING, sv.EXITED, sv.SIGNALLED,
                  sv.RESTART_PENDING, sv.RESTART_SUPPRESSED, sv.STOPPED}
        for word in self.FORBIDDEN:
            self.assertNotIn(word, states)

    def test_supervisor_source_defines_no_health_verdict(self):
        src = (PKG / "supervisor.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        assigned = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                for t in node.targets:
                    if isinstance(t, ast.Name) and isinstance(node.value, ast.Constant) \
                            and isinstance(node.value.value, str):
                        assigned.add(node.value.value)
        for word in self.FORBIDDEN:
            self.assertNotIn(word, assigned,
                             f"{word!r} is a semantic verdict and belongs to Core")

    def test_precondition_states_are_three_and_probe_failure_is_not_absence(self):
        self.assertEqual({pc.PRESENT, pc.ABSENT, pc.PROBE_FAILED},
                         {"present", "absent", "probe_failed"})
        self.assertNotEqual(pc.PROBE_FAILED, pc.ABSENT)


class PreconditionTests(unittest.TestCase):
    def test_every_organ_names_only_known_preconditions(self):
        for organ, spec in pc.ORGANS.items():
            for name in list(spec["requires"]) + list(spec["optional"]):
                self.assertIn(name, pc.PROBES, f"{organ} names unknown precondition {name}")

    def test_gui_organs_are_exactly_the_compositor_bound_ones(self):
        gui = {o for o, s in pc.ORGANS.items() if s["requires_gui"]}
        self.assertEqual(gui, {"rendered_surface_nerve", "active_window_sensor", "atspi_sensor"})

    def test_no_headless_organ_requires_a_gui_precondition(self):
        gui_preconditions = {"display_env", "wayland_env", "wayland_socket", "x11_socket",
                             "portal_desktop", "a11y_bus", "gnome_shell"}
        for organ, spec in pc.ORGANS.items():
            if spec["requires_gui"]:
                continue
            self.assertFalse(set(spec["requires"]) & gui_preconditions,
                             f"{organ} is declared headless but requires a GUI resource")

    def test_a_raising_probe_reports_probe_failed_not_absent(self):
        original = pc.PROBES["proc_fs"]
        try:
            pc.PROBES["proc_fs"] = lambda: (_ for _ in ()).throw(RuntimeError("boom"))
            out = pc.probe_all(["proc_fs"])
        finally:
            pc.PROBES["proc_fs"] = original
        self.assertEqual(out["proc_fs"]["state"], pc.PROBE_FAILED)

    def test_startability_names_the_missing_preconditions(self):
        probes = {"session_bus": {"state": pc.ABSENT}, "gnome_shell": {"state": pc.ABSENT},
                  "proc_fs": {"state": pc.PRESENT}}
        out = pc.organ_startability(probes)
        self.assertFalse(out["active_window_sensor"]["startable"])
        self.assertEqual(sorted(out["active_window_sensor"]["missing_preconditions"]),
                         ["gnome_shell", "session_bus"])
        self.assertTrue(out["process_sense"]["startable"])

    def test_scenarios_that_cannot_be_built_by_removal_are_refused(self):
        base = {"DISPLAY": ":0", "WAYLAND_DISPLAY": "wayland-0", "KEEP": "1"}
        h1 = pc.scenario_env("H1", base)
        self.assertNotIn("DISPLAY", h1)
        self.assertNotIn("WAYLAND_DISPLAY", h1)
        self.assertEqual(h1["KEEP"], "1")
        for scenario in ("H3", "H4"):
            with self.assertRaises(ValueError):
                pc.scenario_env(scenario, base)

    def test_scenario_construction_only_removes_never_adds(self):
        base = {"DISPLAY": ":0", "A": "1", "B": "2"}
        for scenario in ("H0", "H1", "H2"):
            env = pc.scenario_env(scenario, base)
            self.assertTrue(set(env).issubset(set(base)),
                            "a scenario may only remove variables, never invent one")

    def test_manager_answered_set_includes_degraded(self):
        # A degraded user manager exits nonzero and is plainly present; reading
        # exit status as presence is the instrument mistake this pins shut.
        self.assertIn("degraded", pc._MANAGER_ANSWERED)
        self.assertIn("running", pc._MANAGER_ANSWERED)


class SupervisorLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.log = Path(self.tmp.name) / "events.jsonl"

    def tearDown(self):
        self.tmp.cleanup()

    def test_start_reports_a_pid_and_stop_reports_termination(self):
        s = sv.Supervisor(log_path=self.log)
        s.add(_spec("a", SLEEPER, restart=sv.NEVER))
        rt = s.start("a")
        self.assertEqual(rt.state, sv.RUNNING)
        self.assertIsInstance(rt.pid, int)
        rec = s.stop("a")
        self.assertEqual(rec["event"], "stopped")
        self.assertEqual(s.organs["a"].state, sv.STOPPED)

    def test_each_organ_gets_its_own_process_group(self):
        s = sv.Supervisor(log_path=self.log)
        s.add(_spec("a", SLEEPER))
        s.add(_spec("b", SLEEPER))
        try:
            pgid_a = os.getpgid(s.start("a").pid)
            pgid_b = os.getpgid(s.start("b").pid)
            self.assertNotEqual(pgid_a, pgid_b,
                                "organs sharing a process group can signal each other")
            self.assertNotEqual(pgid_a, os.getpgid(os.getpid()))
        finally:
            s.stop_all()

    def test_killing_one_organ_leaves_the_other_running(self):
        s = sv.Supervisor(log_path=self.log)
        s.add(_spec("victim", SLEEPER, restart=sv.NEVER))
        s.add(_spec("survivor", SLEEPER, restart=sv.NEVER))
        try:
            victim = s.start("victim")
            survivor = s.start("survivor")
            os.kill(victim.pid, signal.SIGKILL)
            s.pump(2.0)
            self.assertEqual(s.organs["victim"].state, sv.RESTART_SUPPRESSED
                             if s.organs["victim"].state == sv.RESTART_SUPPRESSED
                             else sv.SIGNALLED)
            self.assertEqual(s.organs["victim"].last_term_signal, signal.SIGKILL)
            self.assertEqual(s.organs["survivor"].state, sv.RUNNING)
            self.assertIsNone(survivor.proc.poll())
        finally:
            s.stop_all()

    def test_on_failure_restarts_a_failure_and_not_a_clean_exit(self):
        s = sv.Supervisor(log_path=self.log)
        s.add(_spec("clean", [sys.executable, "-c", "raise SystemExit(0)"],
                    restart=sv.ON_FAILURE, restart_delay_s=0.05))
        s.add(_spec("failing", [sys.executable, "-c", "raise SystemExit(7)"],
                    restart=sv.ON_FAILURE, restart_delay_s=0.05, restart_burst=5))
        try:
            s.start_all()
            s.pump(2.0)
            self.assertEqual(s.organs["clean"].last_exit_code, 0)
            self.assertEqual(s.organs["clean"].restart_count, 0)
            self.assertEqual(s.organs["clean"].suppressed_reason, "policy:on_failure")
            self.assertGreaterEqual(s.organs["failing"].restart_count, 1)
            self.assertEqual(s.organs["failing"].last_exit_code, 7)
        finally:
            s.stop_all()

    def test_never_policy_does_not_restart_even_on_failure(self):
        s = sv.Supervisor(log_path=self.log)
        s.add(_spec("once", [sys.executable, "-c", "raise SystemExit(9)"], restart=sv.NEVER))
        s.start_all()
        s.pump(1.0)
        self.assertEqual(s.organs["once"].restart_count, 0)
        self.assertEqual(s.organs["once"].suppressed_reason, "policy:never")

    def test_restart_burst_budget_is_enforced_and_names_its_reason(self):
        s = sv.Supervisor(log_path=self.log)
        s.add(_spec("flapping", [sys.executable, "-c", "raise SystemExit(1)"],
                    restart=sv.ON_FAILURE, restart_delay_s=0.02,
                    restart_burst=2, restart_window_s=60.0))
        s.start_all()
        s.pump(3.0)
        rt = s.organs["flapping"]
        self.assertEqual(rt.state, sv.RESTART_SUPPRESSED)
        self.assertTrue(rt.suppressed_reason.startswith("burst:"), rt.suppressed_reason)
        self.assertLessEqual(rt.restart_count, 2)

    def test_backoff_grows_and_is_capped(self):
        s = sv.Supervisor(log_path=self.log)
        spec = _spec("b", [sys.executable, "-c", "raise SystemExit(1)"],
                     restart=sv.ON_FAILURE, restart_delay_s=0.1,
                     restart_backoff_factor=2.0, restart_max_delay_s=0.3,
                     restart_burst=10, restart_window_s=60.0)
        s.add(spec)
        s.start_all()
        s.pump(2.5)
        delays = [e for e in _events(self.log) if e.get("event") == "restart_scheduled"]
        self.assertGreaterEqual(len(delays), 3)
        seen = [d["delay_s"] for d in delays]
        self.assertLessEqual(max(seen), spec.restart_max_delay_s + 1e-9)
        self.assertGreaterEqual(seen[1], seen[0])

    def test_shutdown_runs_in_reverse_start_rank(self):
        s = sv.Supervisor(log_path=self.log)
        s.add(_spec("first", SLEEPER, start_rank=1))
        s.add(_spec("second", SLEEPER, start_rank=2))
        s.add(_spec("third", SLEEPER, start_rank=3))
        s.start_all()
        s.stop_all()
        order = [e["organ_id"] for e in _events(self.log) if e.get("event") == "stop_requested"]
        self.assertEqual(order, ["third", "second", "first"])

    def test_a_spawn_failure_is_recorded_and_does_not_raise(self):
        s = sv.Supervisor(log_path=self.log)
        s.add(_spec("missing", ["/nonexistent/binary/for/this/test"], restart=sv.NEVER))
        rt = s.start("missing")
        self.assertTrue(rt.suppressed_reason.startswith("spawn_failed:"))
        self.assertTrue(any(e.get("event") == "spawn_failed" for e in _events(self.log)))

    def test_start_all_continues_past_an_organ_that_cannot_spawn(self):
        s = sv.Supervisor(log_path=self.log)
        s.add(_spec("broken", ["/nonexistent/binary"], start_rank=1, restart=sv.NEVER))
        s.add(_spec("fine", SLEEPER, start_rank=2, restart=sv.NEVER))
        try:
            s.start_all()
            self.assertEqual(s.organs["fine"].state, sv.RUNNING)
        finally:
            s.stop_all()

    def test_resource_limits_reach_the_child(self):
        code = ("import resource,sys;"
                "print(resource.getrlimit(resource.RLIMIT_NOFILE)[0])")
        s = sv.Supervisor(log_path=self.log)
        s.add(_spec("limited", [sys.executable, "-c", code], restart=sv.NEVER,
                    limits=sv.ResourceLimits(open_files=256)))
        # read the limit the child sees, through its own report
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                              preexec_fn=sv._preexec(sv.ResourceLimits(open_files=256)))
        self.assertEqual(proc.stdout.strip(), "256")

    def test_snapshot_reports_facts_and_no_verdict(self):
        s = sv.Supervisor(log_path=self.log)
        s.add(_spec("a", SLEEPER, restart=sv.NEVER))
        s.start_all()
        try:
            snap = s.snapshot()
            self.assertEqual(set(snap["organs"]["a"]),
                             {"organ_id", "process_state", "pid", "last_exit_code",
                              "last_term_signal", "restart_count", "started_at_wall",
                              "suppressed_reason"})
        finally:
            s.stop_all()


def _events(path: Path) -> list:
    import json
    if not path.exists():
        return []
    return [json.loads(x) for x in path.read_text().splitlines() if x.strip()]


class IsolationTests(unittest.TestCase):
    PKG_FILES = sorted(PKG.glob("*.py"))

    def test_no_canonical_module_is_imported(self):
        allowed_prefixes = ("research.",)
        for f in self.PKG_FILES:
            tree = ast.parse(f.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                names = []
                if isinstance(node, ast.Import):
                    names = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom) and node.module:
                    names = [node.module]
                for name in names:
                    if name.startswith(("core.", "daemon.", "skills.", "memory.")):
                        self.fail(f"{f.name} imports canonical module {name}")
                    if name.startswith("research.") and not name.startswith(allowed_prefixes):
                        self.fail(f"{f.name} imports {name}")

    def test_nothing_canonical_imports_this_package(self):
        hits = subprocess.run(
            ["grep", "-rln", "body_runtime_v0", "core", "daemon", "skills", "memory"],
            cwd=str(REPO), capture_output=True, text=True, check=False)
        self.assertEqual(hits.stdout.strip(), "",
                         "a canonical module references the research runtime package")

    def test_no_canonical_unit_is_named_in_a_mutating_command(self):
        mutating = ("start", "stop", "restart", "kill", "enable", "disable",
                    "enable-linger", "disable-linger", "daemon-reload")
        canonical_units = ("maez.service", "maez-web.service", "llama-server.service",
                           "llama-judge.service", "minicheck-verifier.service",
                           "maez-searxng.service", "maez-watchdog.service")
        for f in self.PKG_FILES:
            src = f.read_text(encoding="utf-8")
            for unit in canonical_units:
                if unit in src:
                    for verb in mutating:
                        self.assertNotIn(f'"{verb}", "{unit}"', src,
                                         f"{f.name} would {verb} the canonical unit {unit}")

    def test_linger_is_never_enabled_by_this_package(self):
        """Prose may DESCRIBE linger; no executed argv may enable it.

        A raw substring check fails on the X-H5 explanation of what linger
        would do, which is exactly the sentence the owner asked for. The
        contract is about commands, so the check reads the command lists.
        """
        forbidden = {"enable-linger", "disable-linger"}
        for f in self.PKG_FILES:
            tree = ast.parse(f.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if not isinstance(node, (ast.List, ast.Tuple)):
                    continue
                literals = {e.value for e in node.elts
                            if isinstance(e, ast.Constant) and isinstance(e.value, str)}
                if literals & forbidden:
                    self.fail(f"{f.name} builds a command containing "
                              f"{sorted(literals & forbidden)}; linger is an owner action")

    def test_mutating_verbs_never_target_a_literal_unit_name(self):
        """A mutating verb is allowed only against a COMPUTED research unit.

        The closure stage legitimately creates and stops a transient
        research-named unit — the brief asks for exactly that. What must never
        appear is a mutating verb beside a literal unit name, because a literal
        is how a canonical unit would get touched.
        """
        mutating = {"start", "stop", "restart", "reload", "enable", "disable",
                    "kill", "daemon-reload", "set-property", "terminate-user",
                    "terminate-session", "lock-session", "enable-linger",
                    "disable-linger"}
        for f in self.PKG_FILES:
            tree = ast.parse(f.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if not isinstance(node, (ast.List, ast.Tuple)):
                    continue
                elts = [e.value for e in node.elts
                        if isinstance(e, ast.Constant) and isinstance(e.value, str)]
                if not elts or elts[0] not in ("systemctl", "loginctl", "busctl",
                                               "systemd-run"):
                    continue
                verbs = set(elts) & mutating
                if not verbs:
                    continue
                unit_like = [v for v in elts
                             if v.endswith((".service", ".target", ".socket", ".slice"))]
                self.assertFalse(
                    unit_like,
                    f"{f.name} runs {elts[0]} {sorted(verbs)} against literal "
                    f"unit name(s) {unit_like}; only computed research names may be mutated")

    def test_no_canonical_unit_name_appears_beside_a_mutating_verb(self):
        canonical = {"maez.service", "maez-web.service", "llama-server.service",
                     "llama-judge.service", "minicheck-verifier.service",
                     "maez-searxng.service", "maez-watchdog.service",
                     "user@1000.service", "maez-subscription-proxy.service"}
        mutating = {"start", "stop", "restart", "kill", "enable", "disable"}
        for f in self.PKG_FILES:
            tree = ast.parse(f.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if not isinstance(node, (ast.List, ast.Tuple)):
                    continue
                elts = {e.value for e in node.elts
                        if isinstance(e, ast.Constant) and isinstance(e.value, str)}
                if elts & canonical and elts & mutating:
                    self.fail(f"{f.name}: {sorted(elts & mutating)} against "
                              f"{sorted(elts & canonical)}")

    def test_every_sink_goes_through_research_isolation(self):
        runner = (PKG / "run_qualification.py").read_text(encoding="utf-8")
        self.assertIn("iso.require_research()", runner)
        self.assertIn("iso.sink(", runner)

    def test_the_worker_refuses_to_fabricate_a_reading_without_preconditions(self):
        src = (PKG / "organ_worker.py").read_text(encoding="utf-8")
        self.assertIn("EXIT_PRECONDITION_ABSENT", src)
        self.assertIn("PRECONDITION_ABSENT", src)
        self.assertNotIn("fake", src.lower())


class WorkerBehaviourTests(unittest.TestCase):
    def test_gui_worker_refuses_when_its_bus_is_absent(self):
        with tempfile.TemporaryDirectory() as td:
            sink = Path(td) / "out.jsonl"
            env = dict(os.environ)
            env["MAEZ_PROVENANCE_CLASS"] = "research"
            env["PYTHONPATH"] = str(REPO)
            # a bus address that cannot connect; the organ must name it, not guess
            env["DBUS_SESSION_BUS_ADDRESS"] = "unix:path=/nonexistent/bus"
            env["XDG_RUNTIME_DIR"] = td
            r = subprocess.run(
                [sys.executable, str(PKG / "organ_worker.py"),
                 "--channel", "gui_atspi", "--sink", str(sink), "--iterations", "1"],
                env=env, capture_output=True, text=True, timeout=90, check=False)
            self.assertEqual(r.returncode, 3, r.stderr[-300:])
            body = sink.read_text()
            self.assertIn("PRECONDITION_ABSENT", body)
            self.assertIn("session_bus", body)

    def test_headless_worker_produces_sensor_records_with_no_gui_variables(self):
        with tempfile.TemporaryDirectory() as td:
            sink = Path(td) / "out.jsonl"
            env = pc.scenario_env("H1")
            env["MAEZ_PROVENANCE_CLASS"] = "research"
            env["PYTHONPATH"] = str(REPO)
            r = subprocess.run(
                [sys.executable, str(PKG / "organ_worker.py"),
                 "--channel", "res", "--sink", str(sink),
                 "--iterations", "2", "--interval", "0.05"],
                env=env, capture_output=True, text=True, timeout=90, check=False)
            self.assertEqual(r.returncode, 0, r.stderr[-300:])
            import json
            recs = [json.loads(x) for x in sink.read_text().splitlines() if x.strip()]
            sensor = [x for x in recs if x.get("record_kind") == "sensor_record"]
            self.assertGreaterEqual(len(sensor), 2)
            self.assertNotIn("DISPLAY", env)


if __name__ == "__main__":
    unittest.main()
