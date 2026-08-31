# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""The typed read-only runtime sense (D1, 2026-08-30).

Maez reached the right question on its own — "what process is actually
running?" rather than "what does systemd report?" — and had no
body-native way to ask it. Six proposals in one day, every one an
arbitrary shell program, every one `execution_started=no`, every one
stopped because a chained shell expression cannot be classified.

This organ is the missing limb. These tests hold it to being a SENSE:
observation only, closed vocabularies, no shell, and above all no
lifecycle verb — an earlier suite pinned real `systemctl` and rebooted
this host three times, so nothing here may ever reach one.
"""
from __future__ import annotations

import ast
import unittest
from pathlib import Path
from unittest import mock

from core.actions.runtime_observe import (
    KNOWN_HEALTH_TARGETS,
    KNOWN_SERVICES,
    OPERATIONS,
    RuntimeObserveError,
    observe_process_status,
    observe_recent_service_events,
    observe_service_status,
    runtime_observe,
)

MODULE = "core.actions.runtime_observe"
LIFECYCLE_VERBS = (
    "start", "stop", "restart", "reload", "kill", "enable", "disable",
    "mask", "unmask", "poweroff", "reboot", "halt", "isolate",
)


class ReadOnlyByConstructionTests(unittest.TestCase):
    def test_no_lifecycle_verb_appears_anywhere(self):
        """The reboot scar: never a verb, in source or in any argv."""
        with open("core/actions/runtime_observe.py") as handle:
            source = handle.read()
        tree = ast.parse(source)
        literals = [
            n.value for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, str)
        ]
        for verb in LIFECYCLE_VERBS:
            self.assertNotIn(
                verb, literals, f"lifecycle verb {verb!r} is a string literal here"
            )

    def test_never_uses_a_shell(self):
        with open("core/actions/runtime_observe.py") as handle:
            tree = ast.parse(handle.read())
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                for kw in node.keywords or []:
                    self.assertNotEqual(
                        kw.arg, "shell", "subprocess shell=True is present"
                    )
        with open("core/actions/runtime_observe.py") as handle:
            source = handle.read()
        for banned in ("os.system", "shell=True", "bash -c", "sh -c", "Popen"):
            self.assertNotIn(banned, source)

    def test_no_write_path_exists(self):
        with open("core/actions/runtime_observe.py") as handle:
            source = handle.read()
        for banned in ("write_text", "write_bytes", ".unlink(", "os.remove",
                       "shutil.rmtree", "mkdir", '"w"', "'w'"):
            self.assertNotIn(banned, source, f"{banned} gives it a write path")

    def test_systemctl_is_only_ever_asked_to_show(self):
        captured = []

        def _fake_run(argv):
            captured.append(argv)
            return 0, "", ""

        with mock.patch(f"{MODULE}._run", side_effect=_fake_run):
            observe_service_status("maez")
        self.assertTrue(captured)
        for argv in captured:
            self.assertEqual(argv[0], "systemctl")
            self.assertIn("show", argv)
            for verb in LIFECYCLE_VERBS:
                self.assertNotIn(verb, argv)

    def test_work_class_is_structurally_read_only(self):
        from core.governance.operator_user_boundary import (
            GUARDED_WORK_CLASSES, derive_work_class,
        )

        work_class = derive_work_class(
            action="runtime_observe",
            params={"operation": "service_status", "target": "maez"},
        )
        self.assertEqual(work_class, "routine_custody")
        self.assertNotIn(work_class, GUARDED_WORK_CLASSES)


class NonGuardedClassificationIsConditionalTests(unittest.TestCase):
    """The read-only work class is EARNED, not granted.

    Owner ruling 2026-08-30: `runtime_observe` sits in
    `_NON_GUARDED_DIRECT_ACTIONS` as an explicit classification of a
    structurally read-only typed sensor, analogous to `read_file` — NOT
    as an exemption for arbitrary shell execution.

    This test binds the two together in one place. If the organ ever
    gains a mutation path, a lifecycle verb, a shell, a filesystem write,
    or an open target vocabulary, THIS test fails — so the classification
    cannot quietly outlive the properties that justify it. Removing the
    classification without removing the capability also fails it.
    """

    def test_classification_and_observation_only_properties_hold_together(self):
        from core.governance.operator_user_boundary import (
            _NON_GUARDED_DIRECT_ACTIONS, GUARDED_WORK_CLASSES, derive_work_class,
        )

        # (a) the classification exists
        self.assertIn(
            "runtime_observe", _NON_GUARDED_DIRECT_ACTIONS,
            "the organ lost its read-only classification",
        )
        work_class = derive_work_class(
            action="runtime_observe",
            params={"operation": "service_status", "target": "maez"},
        )
        self.assertEqual(work_class, "routine_custody")
        self.assertNotIn(work_class, GUARDED_WORK_CLASSES)

        with open("core/actions/runtime_observe.py") as handle:
            source = handle.read()
        tree = ast.parse(source)

        # (b) closed operation vocabulary, and every operation read-only
        from core.actions.runtime_observe import OPERATIONS, _DISPATCH

        self.assertEqual(set(_DISPATCH) , set(OPERATIONS))
        self.assertEqual(len(OPERATIONS), 4)
        for op in OPERATIONS:
            for verb in LIFECYCLE_VERBS:
                self.assertNotIn(verb, op, f"operation {op!r} names a verb")

        # (c) no arbitrary command execution
        for banned in ("shell=True", "os.system", "bash -c", "sh -c", "Popen",
                       "eval(", "exec("):
            self.assertNotIn(banned, source, f"{banned} breaks observation-only")

        # (d) no service/process mutation — no verb anywhere as a literal
        literals = [
            n.value for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, str)
        ]
        for verb in LIFECYCLE_VERBS:
            self.assertNotIn(verb, literals)
        for banned in ("os.kill", "signal.", "SIGTERM", "SIGKILL", "terminate("):
            self.assertNotIn(banned, source)

        # (e) no filesystem writes
        for banned in ("write_text", "write_bytes", ".unlink(", "os.remove",
                       "shutil.rmtree", "mkdir", "os.rename"):
            self.assertNotIn(banned, source)

        # (f) unknown operations and targets fail closed
        with self.assertRaises(RuntimeObserveError):
            runtime_observe("anything_else", "maez")
        with self.assertRaises(RuntimeObserveError):
            runtime_observe("service_status", "not-part-of-me")
        with self.assertRaises(RuntimeObserveError):
            runtime_observe("local_health", "not-part-of-me")

    def test_other_actions_are_still_guarded(self):
        """S7 and shell classification unchanged for everything else."""
        from core.governance.operator_user_boundary import (
            GUARDED_WORK_CLASSES, derive_work_class,
        )

        chained = ("systemctl status maez --no-pager; echo '---'; "
                   "journalctl -u maez | tail -40")
        work_class = derive_work_class(
            action="run_shell", params={"cmd": chained})
        self.assertEqual(work_class, "undeterminable_work_class")
        self.assertIn(work_class, GUARDED_WORK_CLASSES)

        # And a novel typed action still derives the guarded class, so the
        # list — not a blanket rule — is what classifies.
        novel = derive_work_class(action="some_future_action", params={})
        self.assertIn(novel, GUARDED_WORK_CLASSES)


class ClosedVocabularyTests(unittest.TestCase):
    def test_unknown_operation_is_refused_and_says_what_it_knows(self):
        with self.assertRaises(RuntimeObserveError) as ctx:
            runtime_observe("restart_service", "maez")
        message = str(ctx.exception)
        for op in OPERATIONS:
            self.assertIn(op, message)

    def test_unknown_service_is_refused(self):
        with self.assertRaises(RuntimeObserveError) as ctx:
            observe_service_status("sshd")
        self.assertIn("unknown service", str(ctx.exception))

    def test_unknown_health_target_is_refused(self):
        with self.assertRaises(RuntimeObserveError) as ctx:
            runtime_observe("local_health", "some-other-host")
        for name in KNOWN_HEALTH_TARGETS:
            self.assertIn(name, str(ctx.exception))

    def test_non_numeric_pid_is_refused_with_guidance(self):
        with self.assertRaises(RuntimeObserveError) as ctx:
            observe_process_status("maez_daemon")
        self.assertIn("numeric pid", str(ctx.exception))

    def test_targets_come_from_a_closed_list(self):
        self.assertIn("maez", KNOWN_SERVICES)
        self.assertNotIn("sshd", KNOWN_SERVICES)


class ObservationShapeTests(unittest.TestCase):
    def test_service_status_labels_the_scope_it_queried(self):
        """The D1 confusion: inactive in one scope, running in the other."""
        def _fake_run(argv):
            if "--user" in argv:
                return 0, ("ActiveState=active\nSubState=running\n"
                           "MainPID=2848863\nControlGroup=/user.slice/x\n"), ""
            return 0, "ActiveState=inactive\nSubState=dead\nMainPID=0\n", ""

        with mock.patch(f"{MODULE}._run", side_effect=_fake_run):
            obs = observe_service_status("maez")
        scopes = obs.facts["scopes"]
        self.assertEqual(scopes["user"]["active_state"], "active")
        self.assertEqual(scopes["user"]["main_pid"], "2848863")
        self.assertEqual(scopes["system"]["active_state"], "inactive")
        self.assertTrue(scopes["user"]["queried"])
        self.assertTrue(scopes["system"]["queried"])
        self.assertIn("scope", obs.note)

    def test_a_scope_that_cannot_be_queried_is_reported_not_hidden(self):
        def _fake_run(argv):
            if "--user" in argv:
                return 1, "", "Failed to connect to user scope bus"
            return 0, "ActiveState=inactive\n", ""

        with mock.patch(f"{MODULE}._run", side_effect=_fake_run):
            obs = observe_service_status("maez")
        self.assertIn("error", obs.facts["scopes"]["user"])
        self.assertTrue(obs.facts["scopes"]["user"]["queried"])

    def test_process_status_reads_this_process(self):
        import os

        obs = observe_process_status(str(os.getpid()))
        self.assertTrue(obs.facts["alive"])
        self.assertEqual(obs.facts["pid"], os.getpid())
        self.assertIn("python", obs.facts["cmdline"].lower())
        self.assertIn("ppid", obs.facts)

    def test_dead_pid_is_an_observation_not_an_error(self):
        obs = observe_process_status("999999")
        self.assertFalse(obs.facts["alive"])
        self.assertTrue(obs.ok)

    def test_recent_events_are_bounded(self):
        line = ('{"__REALTIME_TIMESTAMP":"1788125000000000","PRIORITY":"6",'
                '"MESSAGE":"x","_SYSTEMD_UNIT":"maez.service"}')

        with mock.patch(f"{MODULE}._run",
                        side_effect=lambda argv: (0, "\n".join([line] * 200), "")):
            obs = observe_recent_service_events("maez", limit=5)
        self.assertLessEqual(
            len(obs.facts["scopes"]["user"]["events"]), 5
        )

    def test_limit_is_capped_regardless_of_request(self):
        line = ('{"__REALTIME_TIMESTAMP":"1788125000000000","PRIORITY":"6",'
                '"MESSAGE":"x"}')
        with mock.patch(f"{MODULE}._run",
                        side_effect=lambda argv: (0, "\n".join([line] * 999), "")):
            obs = observe_recent_service_events("maez", limit=10_000)
        self.assertLessEqual(obs.facts["limit"], 40)

    def test_no_hypothesis_is_encoded(self):
        """A general sense for the body, not a judge debugger.

        `judge` appears as a COMPONENT NAME in the health vocabulary,
        which is correct — it is part of this body, exactly like `brain`.
        What must not exist is investigation-specific logic: no special
        casing, no timeout theory, no branch that treats one component
        differently from another.
        """
        import ast

        with open("core/actions/runtime_observe.py") as handle:
            source = handle.read()

        # Every component is handled by the same code path.
        self.assertNotIn("if name ==", source)
        self.assertNotIn('== "judge"', source)
        self.assertNotIn("if target ==", source)
        for phrase in ("timeout hypothesis", "unavailable because",
                       "why the judge", "judge failure"):
            self.assertNotIn(phrase, source.lower())

        # `judge` occurs only as a dict key in the health vocabulary.
        tree = ast.parse(source)
        judge_strings = [
            n for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and n.value == "judge"
        ]
        self.assertEqual(
            len(judge_strings), 1,
            "'judge' should appear once, as a health-target name",
        )
        self.assertIn("judge", KNOWN_HEALTH_TARGETS)
        self.assertIn("brain", KNOWN_HEALTH_TARGETS)


class SensorEnvironmentTests(unittest.TestCase):
    """The optic-nerve defect (2026-08-30).

    The organ's first live use failed to see the user systemd scope from
    a process sitting INSIDE that scope, because `_run()` built a bespoke
    {PATH, LC_ALL} environment that stripped XDG_RUNTIME_DIR and
    DBUS_SESSION_BUS_ADDRESS — coordinates the daemon actually holds.
    The repair routes through the canonical `sanitize_env()`: secrets
    stripped by name, bus coordinates passed through.

    None of these tests encode the host's current service state; they
    test reachability and labelling, never today's answer.
    """

    DAEMON_SHAPED = {
        "PATH": "/usr/bin:/bin",
        "HOME": "/home/rohit",
        "XDG_RUNTIME_DIR": "/run/user/1000",
        "DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/1000/bus",
        "OPENAI_API_KEY": "sk-not-a-real-secret-fixture",
    }

    def test_bus_coordinates_survive_the_sensor_sanitizer(self):
        from core.actions.runtime_observe import _sensor_env

        with mock.patch.dict("os.environ", self.DAEMON_SHAPED, clear=True):
            env = _sensor_env()
        self.assertEqual(env.get("XDG_RUNTIME_DIR"), "/run/user/1000")
        self.assertEqual(
            env.get("DBUS_SESSION_BUS_ADDRESS"),
            "unix:path=/run/user/1000/bus",
        )
        self.assertEqual(env.get("LC_ALL"), "C")

    def test_secrets_are_still_stripped(self):
        from core.actions.runtime_observe import _sensor_env
        from core.infra.secrets import is_secret_name

        self.assertTrue(
            is_secret_name("OPENAI_API_KEY"),
            "fixture is not a recognised secret name; pick one that is",
        )
        with mock.patch.dict("os.environ", self.DAEMON_SHAPED, clear=True):
            env = _sensor_env()
        self.assertNotIn("OPENAI_API_KEY", env)

    def test_run_passes_the_sanitized_env_to_the_subprocess(self):
        captured = {}

        def _fake(argv, **kwargs):
            captured["env"] = kwargs.get("env")
            return mock.Mock(returncode=0, stdout="", stderr="")

        from core.actions import runtime_observe as ro

        with mock.patch.dict("os.environ", self.DAEMON_SHAPED, clear=True),              mock.patch.object(ro.subprocess, "run", side_effect=_fake):
            ro._run(["systemctl", "--user", "show", "maez.service"])
        env = captured["env"]
        self.assertIn("XDG_RUNTIME_DIR", env)
        self.assertIn("DBUS_SESSION_BUS_ADDRESS", env)
        self.assertNotIn("OPENAI_API_KEY", env)

    def test_user_scope_is_queryable_through_a_daemon_shaped_env(self):
        """Against the real host: with the bus coordinates present, the
        user scope answers WITHOUT a labelled sensor error. Deliberately
        does not assert what state the unit is in."""
        import shutil as _shutil

        if _shutil.which("systemctl") is None:
            self.skipTest("no systemctl on this host")
        if not Path("/run/user/1000/bus").exists():
            self.skipTest("no user bus on this host")
        obs = observe_service_status("llama-server")
        user_scope = obs.facts["scopes"]["user"]
        self.assertTrue(user_scope["queried"])
        self.assertNotIn(
            "error", user_scope,
            f"user scope unreachable through repaired env: {user_scope}",
        )
        self.assertIn("active_state", user_scope)

    def test_scopes_stay_separately_labelled_never_merged(self):
        """A healthy user scope must never overwrite or stand in for the
        system scope, and vice versa."""
        def _fake_run(argv):
            if "--user" in argv:
                return 0, "ActiveState=active\nSubState=running\nMainPID=4242\n", ""
            return 0, "ActiveState=inactive\nSubState=dead\nMainPID=0\n", ""

        with mock.patch(f"{MODULE}._run", side_effect=_fake_run):
            obs = observe_service_status("maez")
        scopes = obs.facts["scopes"]
        self.assertEqual(set(scopes), {"user", "system"})
        self.assertEqual(scopes["user"]["active_state"], "active")
        self.assertEqual(scopes["system"]["active_state"], "inactive")
        self.assertNotEqual(scopes["user"], scopes["system"])

    def test_missing_bus_reproduces_the_labelled_failure_not_false_inactive(self):
        """Strip the coordinates: the user scope must report a labelled
        sensor error — never a fabricated 'inactive'."""
        import shutil as _shutil

        if _shutil.which("systemctl") is None:
            self.skipTest("no systemctl on this host")
        bare = {"PATH": "/usr/bin:/bin", "LC_ALL": "C"}
        from core.actions import runtime_observe as ro

        with mock.patch.object(ro, "_sensor_env", return_value=bare):
            obs = observe_service_status("llama-server")
        user_scope = obs.facts["scopes"]["user"]
        self.assertTrue(user_scope["queried"])
        self.assertIn("error", user_scope)
        self.assertNotIn(
            "active_state", user_scope,
            "a scope that could not be queried fabricated a state",
        )


class ActionEngineIntegrationTests(unittest.TestCase):
    """Results must enter the typed ActionResult/body-evidence path."""

    def _engine(self):
        from core.actions.action_engine import ActionEngine

        engine = ActionEngine.__new__(ActionEngine)
        engine._s7_invocation_gate = lambda *a, **k: None
        engine._covenant_gate = lambda *a, **k: None
        engine._log_action = lambda *a, **k: None
        return engine

    def test_successful_observation_is_a_completed_execution(self):
        import os

        result = self._engine()._execute_action(
            "runtime_observe",
            {"operation": "process_status", "target": str(os.getpid())},
            "probe", tier=0,
        )
        self.assertTrue(result.success)
        self.assertEqual(result.authority_decision, "permitted")
        self.assertTrue(result.execution_started)
        self.assertTrue(result.execution_completed)
        self.assertEqual(result.result_status, "success")
        self.assertIn("alive", result.output)

    def test_sensor_failure_is_an_observation_about_the_sensor(self):
        """Exactly the read_file episode: it ran, and it failed."""
        result = self._engine()._execute_action(
            "runtime_observe",
            {"operation": "service_status", "target": "not-part-of-me"},
            "probe", tier=0,
        )
        self.assertFalse(result.success)
        self.assertEqual(result.authority_decision, "permitted")
        self.assertTrue(result.execution_started, "the sensor did run")
        self.assertFalse(result.execution_completed)
        self.assertEqual(result.result_status, "runtime_error")
        self.assertIn("unknown service", result.error)

    def test_body_evidence_renders_it_as_limited_evidence(self):
        from core.cognition.body_evidence import build_body_evidence_block

        result = self._engine()._execute_action(
            "runtime_observe",
            {"operation": "service_status", "target": "not-part-of-me"},
            "probe", tier=0,
        )
        block = build_body_evidence_block([{
            "name": "runtime_observe", "args_summary": "{}",
            "status": "error", "output_summary": "",
            "error_summary": result.error,
            "exec_state": result.exec_state(),
        }])
        self.assertIn("authority_permitted_execution: yes", block)
        self.assertIn("execution_started: yes", block)
        self.assertIn("observation_returned: limited", block)

    def test_planner_can_reach_it(self):
        from core.brain.brain_loop import _TOOL_MANIFEST

        self.assertIn("runtime_observe", _TOOL_MANIFEST)
        for op in OPERATIONS:
            self.assertIn(op, _TOOL_MANIFEST)

    def test_manifest_entry_encodes_no_current_hypothesis(self):
        from core.brain.brain_loop import _TOOL_MANIFEST

        start = _TOOL_MANIFEST.index("11. runtime_observe")
        entry = _TOOL_MANIFEST[start:_TOOL_MANIFEST.index("COVENANT", start)]
        for term in ("judge", "timeout", "unavailable"):
            self.assertNotIn(term, entry.lower())


if __name__ == "__main__":
    unittest.main()
