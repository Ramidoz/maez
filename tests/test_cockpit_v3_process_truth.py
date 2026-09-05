# Copyright (C) 2026 Rohit Ananthan
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Slice 1 — process truth for the cockpit read model.

Live finding (2026-09-05): `core/cockpit/state.py` asked system-scope
systemd for the MainPID of user-scope units, read 0, and rendered every
flag in the owner env file as `file_only / warning` — 82 organism warnings
manufactured by the instrument. Separately, `/proc/<pid>/environ` is the
exec-time environment only: flags the daemon loads in-process from
`config/.env` never appear there, so exec-time truth must be labelled as
such and the daemon's own in-process snapshot is the honest process truth.

Every test injects a fake command runner and a temp /proc. Nothing here
touches the live host.
"""

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock


def _runtime(root: Path, **kw):
    from core.cockpit.state import RuntimePaths

    return RuntimePaths(root / "memory", root / "logs", root / "config", **kw)


class UserScopeSystemdTests(unittest.TestCase):
    def test_main_pid_is_read_from_user_scope_systemd(self):
        from core.cockpit.state import build_state

        seen: list[list[str]] = []

        def runner(cmd):
            seen.append(list(cmd))
            return "0\n"

        with tempfile.TemporaryDirectory() as td:
            build_state(runtime=_runtime(Path(td)), command_runner=runner)

        self.assertTrue(seen, "build_state must ask systemd for MainPID")
        for cmd in seen:
            self.assertEqual(cmd[:2], ["systemctl", "--user"], cmd)
            self.assertIn("MainPID", cmd)
            self.assertIn(cmd[-1], {"maez.service", "maez-web.service"})


class ExecTimeEnvIsLabelledTests(unittest.TestCase):
    def test_process_env_is_labelled_exec_time_not_process_truth(self):
        from core.cockpit.state import build_state

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            proc_root = root / "proc"
            (proc_root / "123").mkdir(parents=True)
            (proc_root / "123" / "environ").write_bytes(b"MAEZ_BODY_LEGIBILITY=1\0")

            state = build_state(
                runtime=_runtime(root),
                command_runner=lambda _cmd: "123\n",
                proc_root=proc_root,
            )

        daemon = state["processes"]["daemon"]
        self.assertEqual(daemon["env_scope"], "exec_time")
        self.assertIn("in-process", daemon["env_scope_note"].lower())
        self.assertEqual(state["flags"]["file_process_scope"], "exec_time")

    def test_unreadable_process_renders_process_unknown_never_file_only(self):
        from core.cockpit.state import build_state

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            config = root / "config"
            config.mkdir()
            (config / "model.env").write_text("MAEZ_BODY_LEGIBILITY=1\n", encoding="utf-8")

            state = build_state(
                runtime=_runtime(root),
                command_runner=lambda _cmd: "0\n",  # both PIDs unknown
            )

        by_name = {row["name"]: row for row in state["flags"]["file_process"]}
        row = by_name["MAEZ_BODY_LEGIBILITY"]
        self.assertEqual(row["sync_state"], "process_unknown")
        self.assertEqual(row["severity"], "unknown")
        self.assertEqual(row["file_value"], "1")
        self.assertIsNone(row["process_value"])
        self.assertEqual(
            state["flags"]["process_truth_status"],
            {"daemon": "not_running", "web": "not_running"},
        )

    def test_one_readable_process_compares_only_against_that_process(self):
        from core.cockpit.state import build_state

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            config = root / "config"
            config.mkdir()
            (config / "model.env").write_text("MAEZ_BODY_LEGIBILITY=1\n", encoding="utf-8")
            proc_root = root / "proc"
            (proc_root / "111").mkdir(parents=True)
            (proc_root / "111" / "environ").write_bytes(b"MAEZ_BODY_LEGIBILITY=0\0")

            def runner(cmd):
                return "111\n" if cmd[-1] == "maez.service" else "0\n"

            state = build_state(
                runtime=_runtime(root),
                command_runner=runner,
                proc_root=proc_root,
            )

        by_name = {row["name"]: row for row in state["flags"]["file_process"]}
        row = by_name["MAEZ_BODY_LEGIBILITY"]
        self.assertEqual(row["sync_state"], "mismatch")
        self.assertEqual(row["process_values"], {"daemon": "0"})
        self.assertEqual(row["processes_unknown"], ["web"])


class DaemonReportedFlagsTests(unittest.TestCase):
    def test_in_process_snapshot_is_the_process_truth_when_provided(self):
        from core.cockpit.state import build_state

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            config = root / "config"
            config.mkdir()
            (config / "model.env").write_text(
                "MAEZ_COCKPIT_CORE=1\nMAEZ_WORKING_SELF=0\n", encoding="utf-8"
            )

            state = build_state(
                runtime=_runtime(root),
                command_runner=lambda _cmd: "0\n",
                daemon_reported_flags={
                    "MAEZ_COCKPIT_CORE": "1",
                    "MAEZ_WORKING_SELF": "1",
                    "MAEZ_LEDGER_WRITES": None,
                    "MAEZ_TELEGRAM_TOKEN": "real-token",
                },
            )

        in_proc = state["flags"]["in_process"]
        self.assertEqual(in_proc["source"], "daemon_reported")
        self.assertEqual(in_proc["scope"], "in_process")
        by_name = {row["name"]: row for row in in_proc["compared"]}
        self.assertEqual(by_name["MAEZ_COCKPIT_CORE"]["sync_state"], "in_sync")
        self.assertEqual(by_name["MAEZ_WORKING_SELF"]["sync_state"], "mismatch")
        self.assertEqual(by_name["MAEZ_WORKING_SELF"]["file_value"], "0")
        self.assertEqual(by_name["MAEZ_WORKING_SELF"]["in_process_value"], "1")
        self.assertEqual(by_name["MAEZ_LEDGER_WRITES"]["sync_state"], "unset_both")
        self.assertIsNone(by_name["MAEZ_LEDGER_WRITES"]["in_process_value"])
        self.assertEqual(by_name["MAEZ_TELEGRAM_TOKEN"]["in_process_value"], "[redacted]")
        self.assertNotIn("real-token", str(state))

    def test_missing_snapshot_is_unavailable_not_empty(self):
        from core.cockpit.state import build_state

        with tempfile.TemporaryDirectory() as td:
            state = build_state(
                runtime=_runtime(Path(td)),
                command_runner=lambda _cmd: "0\n",
            )

        in_proc = state["flags"]["in_process"]
        self.assertEqual(in_proc["source"], "unavailable")
        self.assertEqual(in_proc["compared"], [])


class WebRouteFeedsDaemonSnapshotTests(unittest.TestCase):
    def test_v2_state_route_passes_the_daemon_snapshot_to_build_state(self):
        os.environ.setdefault("MAEZ_IPHONE_INGEST_TOKEN", "dummy-test")
        os.environ.setdefault("MAEZ_SECRETS_DISABLE_NEW_LOADER", "1")
        import skills.web_interface as wi
        import core.cockpit.state as state_mod

        wi.app.config["TESTING"] = True
        client = wi.app.test_client()
        captured = {}

        def fake_build_state(**kwargs):
            captured.update(kwargs)
            return {"kind": "cockpit_v2_state", "stub": True}

        with mock.patch.object(wi, "_owner_private_auth_ok", return_value=True), \
            mock.patch.dict(os.environ, {"MAEZ_COCKPIT_V2": "1"}, clear=False), \
            mock.patch.object(
                wi, "_daemon_cockpit_state_proxy",
                return_value={"status": "alive", "flags": {"MAEZ_COCKPIT_CORE": "1"}},
            ), \
            mock.patch.object(state_mod, "build_state", side_effect=fake_build_state):
            response = client.get("/api/v2/cockpit/state")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(captured.get("daemon_reported_flags"), {"MAEZ_COCKPIT_CORE": "1"})
        response.close()

    def test_v2_state_route_passes_none_when_daemon_unreachable(self):
        os.environ.setdefault("MAEZ_IPHONE_INGEST_TOKEN", "dummy-test")
        os.environ.setdefault("MAEZ_SECRETS_DISABLE_NEW_LOADER", "1")
        import skills.web_interface as wi
        import core.cockpit.state as state_mod

        wi.app.config["TESTING"] = True
        client = wi.app.test_client()
        captured = {}

        def fake_build_state(**kwargs):
            captured.update(kwargs)
            return {"kind": "cockpit_v2_state", "stub": True}

        with mock.patch.object(wi, "_owner_private_auth_ok", return_value=True), \
            mock.patch.dict(os.environ, {"MAEZ_COCKPIT_V2": "1"}, clear=False), \
            mock.patch.object(
                wi, "_daemon_cockpit_state_proxy",
                return_value={"status": "unreachable", "reason": "daemon_error"},
            ), \
            mock.patch.object(state_mod, "build_state", side_effect=fake_build_state):
            response = client.get("/api/v2/cockpit/state")

        self.assertEqual(response.status_code, 200)
        self.assertIn("daemon_reported_flags", captured)
        self.assertIsNone(captured["daemon_reported_flags"])
        response.close()


if __name__ == "__main__":
    unittest.main()
