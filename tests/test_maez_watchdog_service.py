from __future__ import annotations

import subprocess
import unittest
from unittest.mock import Mock, patch

from skills import maez_watchdog


class MaezWatchdogLivenessTests(unittest.TestCase):
    def test_active_requires_systemd_active_and_http_health(self):
        with (
            patch.object(maez_watchdog.subprocess, "run") as run,
            patch.object(maez_watchdog.requests, "get") as get,
        ):
            run.return_value = subprocess.CompletedProcess(
                ["systemctl"], 0, stdout="active\n", stderr="",
            )
            response = Mock()
            response.json.return_value = {
                "route": "/operator/health",
                "service_mode": "running",
            }
            get.return_value = response

            self.assertTrue(maez_watchdog.is_maez_active())

        run.assert_called_once_with(
            ["systemctl", "--user", "is-active", "maez.service"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        get.assert_called_once_with(maez_watchdog.OPERATOR_HEALTH_URL, timeout=3)
        self.assertEqual(
            maez_watchdog.OPERATOR_HEALTH_URL,
            "http://127.0.0.1:11435/operator/health",
        )

    def test_active_is_false_when_systemd_active_but_health_probe_fails(self):
        with (
            patch.object(maez_watchdog.subprocess, "run") as run,
            patch.object(maez_watchdog.requests, "get") as get,
        ):
            run.return_value = subprocess.CompletedProcess(
                ["systemctl"], 0, stdout="active\n", stderr="",
            )
            get.side_effect = maez_watchdog.requests.Timeout("health timed out")

            self.assertFalse(maez_watchdog.is_maez_active())

    def test_active_is_false_when_operator_health_reports_degraded_service(self):
        with (
            patch.object(maez_watchdog.subprocess, "run") as run,
            patch.object(maez_watchdog.requests, "get") as get,
        ):
            run.return_value = subprocess.CompletedProcess(
                ["systemctl"], 0, stdout="active\n", stderr="",
            )
            response = Mock()
            response.json.return_value = {
                "route": "/operator/health",
                "service_mode": "degraded",
            }
            get.return_value = response

            self.assertFalse(maez_watchdog.is_maez_active())

    def test_cycle_count_uses_full_health_payload_only_for_recovery_detail(self):
        with patch.object(maez_watchdog.requests, "get") as get:
            response = Mock()
            response.json.return_value = {"status": "alive", "cycle_count": 42}
            get.return_value = response

            self.assertEqual(maez_watchdog.get_cycle_count(), "42")

        get.assert_called_once_with(maez_watchdog.FULL_HEALTH_URL, timeout=3)
        self.assertEqual(maez_watchdog.FULL_HEALTH_URL, "http://127.0.0.1:11435/health")

    def test_confirm_maez_active_retries_transient_http_timeout_with_learned_patience(self):
        from devices.jetson_physiology.jetson_physiology.aurora_witness import AdaptiveWitness

        patience = AdaptiveWitness()
        for ms in (1200.0, 1400.0, 1300.0):
            patience.observe({"state": "aurora_alive", "rtt_ms": ms})
        first_timeout = patience.next_timeout()
        self.assertGreater(first_timeout, 2.5)

        ok_resp = Mock()
        ok_resp.json.return_value = {
            "route": "/operator/health",
            "service_mode": "running",
        }
        with (
            patch.object(maez_watchdog.subprocess, "run") as run,
            patch.object(maez_watchdog.requests, "get") as get,
            patch.object(maez_watchdog.time, "sleep") as sleep,
        ):
            run.return_value = subprocess.CompletedProcess(
                ["systemctl"], 0, stdout="active\n", stderr="",
            )
            get.side_effect = [maez_watchdog.requests.Timeout("busy"), ok_resp]

            active, reason = maez_watchdog.confirm_maez_active(patience=patience)

        self.assertTrue(active)
        self.assertEqual(reason, "ok")
        self.assertEqual(get.call_count, 2)
        # First call used learned timeout; retry used backed-off (2x) learned timeout.
        self.assertAlmostEqual(get.call_args_list[0].kwargs["timeout"], first_timeout, places=3)
        self.assertGreater(get.call_args_list[1].kwargs["timeout"], first_timeout)
        # Retry delay came from AdaptiveWitness.next_interval(), not a hardcoded constant.
        sleep.assert_called_once()
        self.assertGreater(sleep.call_args.args[0], 0.0)
        # Recovery resets backoff to 1.
        self.assertEqual(patience.backoff, 1)

    def test_confirm_maez_active_cold_start_uses_uncensored_socket_cap_and_adapts(self):
        from devices.jetson_physiology.jetson_physiology.aurora_witness import (
            AdaptiveWitness,
            MAX_TIMEOUT,
        )

        patience = AdaptiveWitness()
        ok_resp = Mock()
        ok_resp.json.return_value = {
            "route": "/operator/health",
            "service_mode": "running",
        }
        with (
            patch.object(maez_watchdog.subprocess, "run") as run,
            patch.object(maez_watchdog.requests, "get") as get,
        ):
            run.return_value = subprocess.CompletedProcess(
                ["systemctl"], 0, stdout="active\n", stderr="",
            )
            get.return_value = ok_resp

            active, reason = maez_watchdog.confirm_maez_active(patience=patience)

        self.assertTrue(active)
        self.assertEqual(reason, "ok")
        self.assertEqual(get.call_args.kwargs["timeout"], MAX_TIMEOUT)
        self.assertEqual(len(patience.rtts), 1)
        # After a fast reply, learned timeout shrinks well below MAX_TIMEOUT.
        self.assertLess(patience.next_timeout(), MAX_TIMEOUT)

    def test_confirm_maez_active_alerts_immediately_when_systemd_inactive(self):
        from devices.jetson_physiology.jetson_physiology.aurora_witness import AdaptiveWitness

        patience = AdaptiveWitness()
        with (
            patch.object(maez_watchdog.subprocess, "run") as run,
            patch.object(maez_watchdog.requests, "get") as get,
            patch.object(maez_watchdog.time, "sleep") as sleep,
        ):
            run.return_value = subprocess.CompletedProcess(
                ["systemctl"], 3, stdout="inactive\n", stderr="",
            )

            active, reason = maez_watchdog.confirm_maez_active(patience=patience)

        self.assertFalse(active)
        self.assertIn("systemd_inactive", reason)
        get.assert_not_called()
        sleep.assert_not_called()

    def test_confirm_maez_active_fails_after_consecutive_http_timeouts(self):
        from devices.jetson_physiology.jetson_physiology.aurora_witness import AdaptiveWitness

        patience = AdaptiveWitness()
        patience.observe({"state": "aurora_alive", "rtt_ms": 10.0})
        with (
            patch.object(maez_watchdog.subprocess, "run") as run,
            patch.object(maez_watchdog.requests, "get") as get,
            patch.object(maez_watchdog.time, "sleep") as sleep,
        ):
            run.return_value = subprocess.CompletedProcess(
                ["systemctl"], 0, stdout="active\n", stderr="",
            )
            get.side_effect = maez_watchdog.requests.Timeout("hung")

            active, reason = maez_watchdog.confirm_maez_active(patience=patience)

        self.assertFalse(active)
        self.assertIn("http_timeout", reason)
        self.assertEqual(get.call_count, maez_watchdog.CONFIRM_ATTEMPTS)
        self.assertEqual(sleep.call_count, maez_watchdog.CONFIRM_ATTEMPTS - 1)
        # Timed-out waits must never pollute the observed RTT window.
        self.assertEqual(len(patience.rtts), 1)
        self.assertGreater(patience.backoff, 1)

    def test_patience_state_persists_atomically_across_restarts(self):
        import tempfile
        from pathlib import Path
        from devices.jetson_physiology.jetson_physiology.aurora_witness import AdaptiveWitness

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "patience.json"
            w = AdaptiveWitness()
            for ms in (8.0, 12.0, 25.0):
                w.observe({"state": "aurora_alive", "rtt_ms": ms})
            maez_watchdog.save_patience(w, path=state_path)
            reloaded = maez_watchdog.load_patience(path=state_path)
            self.assertEqual(list(reloaded.rtts), list(w.rtts))
            self.assertAlmostEqual(reloaded.srtt, w.srtt, places=9)
            self.assertAlmostEqual(reloaded.rttvar, w.rttvar, places=9)
            self.assertAlmostEqual(reloaded.next_timeout(), w.next_timeout(), places=9)

    def test_health_server_serves_operator_health_concurrently_during_slow_health(self):
        import threading
        import time
        import urllib.request
        import werkzeug.serving
        import daemon.maez_daemon as md

        started = threading.Event()
        release = threading.Event()
        d = md.MaezDaemon.__new__(md.MaezDaemon)
        d._health_server = None
        d.boot_time = "2026-12-30T00:00:00+00:00"
        d.cycle_count = 7
        d.last_cycle_time = "2026-12-30T00:00:00+00:00"
        d.watchdog_state = "running"
        d._watchdog_operator_resume_required = False
        d._watchdog_halted_at = None
        d._watchdog_halt_summary = None
        d.telegram = None
        d.dream = None
        d.memory = Mock(memory_stats=Mock(return_value={}))
        d._cycle_heartbeat_health = lambda: {"status": "alive"}
        d._health_status_from_reasoning_loop = lambda _rl: "alive"
        d._camera_presence_health = lambda: {}
        d._desktop_presence_health = lambda: {}
        d._m1_staleness_health = lambda: {}
        d._m1_status_health = lambda: {}
        d._calendar_health = lambda: {}
        d._github_health = lambda: {}
        d._voice_continuity_health = lambda: {}
        d._jetson_physiology_health = lambda: {}
        d._body_health = lambda **kw: {}

        def slow_snap():
            started.set()
            release.wait(timeout=2.0)
            return {"cpu": {"percent": 1.0}, "ram": {"percent": 10.0}, "gpu": {}}

        real_make_server = werkzeug.serving.make_server
        chosen_port = []

        def ephemeral_make_server(host, _port, app, **kwargs):
            srv = real_make_server(host, 0, app, **kwargs)
            chosen_port.append(srv.server_port)
            return srv

        with (
            patch.object(werkzeug.serving, "make_server", side_effect=ephemeral_make_server),
            patch.object(md, "perception_snapshot", side_effect=slow_snap),
            patch.object(md, "_credential_health", return_value={}),
            patch.object(md, "temporal_spine_health", return_value={}),
            patch.object(md, "clinical_boundary_health", return_value={}),
            patch.object(md, "successor_governance_health", return_value={}),
            patch.object(md, "_write_operator_startup_status", return_value=True),
        ):
            thread = threading.Thread(target=d._run_health_server, daemon=True)
            thread.start()
            deadline = time.monotonic() + 3.0
            while not chosen_port and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertTrue(chosen_port, "health server failed to bind")
            port = chosen_port[0]
            try:
                bg_done = threading.Event()

                def call_slow_health():
                    with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=3.0):
                        pass
                    bg_done.set()

                bg = threading.Thread(target=call_slow_health, daemon=True)
                bg.start()
                self.assertTrue(started.wait(timeout=2.0), "/health did not start")

                t0 = time.monotonic()
                with urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/operator/health", timeout=0.5
                ) as resp:
                    status = resp.status
                elapsed = time.monotonic() - t0
                self.assertEqual(status, 200)
                self.assertLess(elapsed, 0.4)
            finally:
                release.set()
                if d._health_server is not None:
                    d._health_server.shutdown()
                thread.join(timeout=3.0)


if __name__ == "__main__":
    unittest.main()
