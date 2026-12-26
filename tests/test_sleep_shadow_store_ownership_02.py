# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""Offline scheduler/CLI ownership tests on the paired A12 writer."""
from __future__ import annotations

from contextlib import closing, contextmanager, redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from io import StringIO
import json
import os
from pathlib import Path
import select
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tests import test_scheduled_a12_sleep as sleep


def _hold_startup(data, ready):
    """Import in empty scratch, then reserve only the requested synthetic root."""
    from daemon.maez_daemon import MaezDaemon

    def hold():
        os.write(ready, b"1")
        os.read(0, 1)
        os._exit(0)  # abrupt exit without Python cleanup

    with (
        patch.dict(os.environ, MAEZ_DATA=data),
        patch("core.memory.recall_activation_config.log_activation_startup_state", side_effect=hold),
    ):
        MaezDaemon.__new__(MaezDaemon).start()
    raise AssertionError("startup did not reach the reservation boundary")


class OutputOwnership(unittest.TestCase):
    def setUp(self):
        self.fx = sleep.ScheduledSleepTests()
        self.addCleanup(self.fx.doCleanups)
        self.fx.setUp()
        self.root = self.fx.root
        self.paths = self.fx.paths
        self.anchor = self.fx.birth()

    @staticmethod
    def one_poll(daemon):
        """The rehearsal's own loop until it first pauses."""
        from core.cognition.organic_rhythm import OrganicRhythm

        daemon._organic_rhythm, daemon.running = OrganicRhythm(), True
        with patch("time.sleep", side_effect=lambda _: setattr(daemon, "running", False)):
            daemon._sleep_shadow_loop()

    def cli(self, ledger=None, root=None):
        from scripts import run_consolidation_shadow as runner

        args = []
        if ledger is not None:
            args.extend(["--ledger-db", str(ledger)])
        if root is not None:
            args.extend(["--output-root", str(root)])
        with redirect_stdout(StringIO()) as output, redirect_stderr(StringIO()):
            result = runner.main(args)
        return result, json.loads(output.getvalue()) if output.getvalue() else {}

    def refused(self, *args):
        from scripts import run_consolidation_shadow as runner

        with (
            patch.object(runner, "run_consolidation_pass", wraps=runner.run_consolidation_pass) as plan,
            patch.object(runner, "build_shadow_metrics", wraps=runner.build_shadow_metrics) as metrics,
        ):
            self.assertEqual(self.cli(*args)[0], 2)
        plan.assert_not_called()
        metrics.assert_not_called()

    def assert_unopened(self):
        for path in (self.paths.spine_db_path, self.paths.episode_digests_db_path,
                     self.paths.receipts_path, self.paths.live_wonderings_db_path):
            self.assertFalse(path.exists())
        self.fx.assert_legacy_untouched()

    def other(self):
        from core.ledger import migrate
        from core.ledger.writer import LedgerWriter

        root = self.root / "isolated"
        root.mkdir()
        db = root / "fiction.db"
        migrate.run(str(db))
        with closing(LedgerWriter(str(db))) as writer:
            turn = writer.write_turn("system_event", '{"event":"birth"}', birth_anchor=True,
                                     taint_labels=["self_generated"], privacy_access="public")
        self.assertTrue(turn)
        return db

    @contextmanager
    def starting_scheduler(self):
        """An independent scheduler must not inherit the test process's other leases."""
        import yaml

        source = Path(__file__).resolve().parents[1]
        deps = Path(yaml.__file__).resolve().parents[1]
        data = Path(os.environ["MAEZ_DATA"]).resolve()
        self.assertTrue(data.is_relative_to(self.root.resolve()))
        bootstrap = (
            "import sys; sys.path[:0] = sys.argv[1:3]; "
            "from tests.test_sleep_shadow_store_ownership_02 import _hold_startup; "
            "_hold_startup(sys.argv[3], int(sys.argv[4]))"
        )
        with tempfile.TemporaryDirectory() as home:
            env = dict(
                HOME=home, TMPDIR=home, MAEZ_HOME=home, MAEZ_DATA=home,
                MAEZ_PROVENANCE_CLASS="test", MAEZ_SECRETS_DISABLE_NEW_LOADER="1",
                MAEZ_LEDGER_COMMITS_PAUSED=os.environ["MAEZ_LEDGER_COMMITS_PAUSED"],
                MAEZ_CONSOLIDATION_SCHEDULE_SHADOW_ONLY=os.environ[sleep._SCHEDULE],
                PATH="/usr/bin:/bin", LD_LIBRARY_PATH=str(source / "vendor/sqlite/lib"),
                CUDA_VISIBLE_DEVICES="", TRANSFORMERS_OFFLINE="1", HF_HUB_OFFLINE="1",
                OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1",
                RAYON_NUM_THREADS="1", NUMEXPR_NUM_THREADS="1", BLIS_NUM_THREADS="1",
            )
            ready, tell = os.pipe()
            try:
                try:
                    proc = subprocess.Popen(
                        [sys.executable, "-I", "-S", "-B", "-c", bootstrap, source, deps, data, str(tell)],
                        pass_fds=(tell,), stdin=subprocess.PIPE, cwd=home, env=env,
                    )
                finally:
                    os.close(tell)
                with proc:
                    try:
                        self.assertTrue(select.select([ready], [], [], 15)[0])
                        self.assertEqual(os.read(ready, 1), b"1")
                        yield
                    finally:
                        proc.stdin.close()
                        try:
                            self.assertEqual(proc.wait(timeout=15), 0)
                        except subprocess.TimeoutExpired:
                            proc.kill()
                            raise
            finally:
                os.close(ready)

    def test_boot_reservation_before_idle_cross_environment_then_process_exit(self):
        from core.consolidation import span_planner as a12

        os.environ["MAEZ_LEDGER_COMMITS_PAUSED"] = "1"
        with self.starting_scheduler(), patch.dict(os.environ, {
            sleep._SCHEDULE: "0", "MAEZ_LEDGER_COMMITS_PAUSED": "0",
        }):
            self.assert_unopened()
            self.refused()
            self.refused(self.other(), self.root)
            self.assert_unopened()
            self.fx.brain.assert_not_called()
        with patch.dict(os.environ, {sleep._SCHEDULE: "0", "MAEZ_LEDGER_COMMITS_PAUSED": "0"}):
            rc, payload = self.cli()
            self.assertEqual((rc, payload["status"]), (0, "completed"))
            self.assertEqual(self.fx.citations(), [self.anchor])
            self.assertEqual(a12.read_verified_artifacts(self.paths)[0].end_chain_position, 1)

    def test_armed_same_process_and_isolated_rehearsal(self):
        from core.consolidation import span_planner as a12
        from scripts.run_consolidation_shadow import _paths_for_args

        other = self.other()
        target = other.parent / "new-rehearsal"
        with self.starting_scheduler():
            self.refused()
            self.refused(other, self.root)
            rc, payload = self.cli(other, target)
            self.assertEqual((rc, payload["status"]), (0, "completed"))
            paths = _paths_for_args(ledger_db=other, output_root=target)
            self.assertEqual(len(a12.read_verified_artifacts(paths)), 1)
        self.assert_unopened()

    def test_changed_data_root_and_aliases_cannot_reach_any_shared_output(self):
        other = self.other()
        alias = other.parent / "alias"
        alias.symlink_to(self.root, target_is_directory=True)
        with self.starting_scheduler(), patch.dict(os.environ, {
            sleep._SCHEDULE: "0", "MAEZ_DATA": str(other.parent),
            "MAEZ_LEDGER_DB_PATH": str(other),
        }):
            self.refused(other, alias)
            self.refused(other, self.root / "missing" / "..")
            for part in ("logs", "memory", "memory/consolidation",
                         "memory/consolidation/spine.sqlite3",
                         "memory/consolidation/spine.sqlite3-wal",
                         "memory/consolidation/episode_digests.sqlite3",
                         "memory/consolidation/episode_digests.sqlite3-journal",
                         "logs/consolidation_receipts.jsonl"):
                with self.subTest(link=part):
                    fake = other.parent / part.replace("/", "_")
                    local = fake / part
                    local.parent.mkdir(parents=True)
                    local.symlink_to(self.root / part)
                    self.refused(other, fake)
                    self.assert_unopened()
            self.fx.brain.assert_not_called()

    def test_existing_hardlinked_output_refuses_without_mutation(self):
        self.fx.daemon()._run_scheduled_sleep_shadow()
        other = self.other()
        for path in (self.paths.spine_db_path, self.paths.episode_digests_db_path,
                     self.paths.receipts_path):
            fake = other.parent / path.name
            local = fake / path.relative_to(self.root)
            local.parent.mkdir(parents=True)
            local.hardlink_to(path)
            before = path.read_bytes()
            with self.subTest(output=path.name), patch.dict(os.environ, {sleep._SCHEDULE: "0"}):
                self.refused(other, fake)
                self.assertEqual(path.read_bytes(), before)

    def test_no_active_owner_and_disabled_writer_stay_dormant(self):
        with patch.dict(os.environ, {sleep._SCHEDULE: "0", "MAEZ_LEDGER_WRITES": "0"}):
            target = self.root / "absent"
            rc, payload = self.cli(self.paths.ledger_db_path, target)
            self.assertEqual((rc, payload["status"]), (0, "disabled"))
            self.assertFalse(target.exists())
        self.assert_unopened()

    def test_planner_interrupt_releases_manual_ownership_for_retry(self):
        from scripts import run_consolidation_shadow as runner

        os.environ.pop(sleep._SCHEDULE)
        with patch.object(runner, "run_consolidation_pass", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.cli()
        self.assert_unopened()
        rc, payload = self.cli()
        self.assertEqual((rc, payload["status"]), (0, "completed"))
        self.assertEqual(self.fx.citations(), [self.anchor])

    def test_selection_alone_protects_default_before_boot_and_allows_disjoint_run(self):
        from core.consolidation import span_planner as a12
        from scripts.run_consolidation_shadow import _paths_for_args

        other = self.other()
        alias = other.parent / "default"
        alias.symlink_to(self.root)
        self.refused()
        self.refused(other, alias)
        self.refused(other, self.root)
        target = other.parent / "witness"
        self.assertEqual(self.cli(other, target)[0], 0)
        self.assertEqual(len(a12.read_verified_artifacts(
            _paths_for_args(ledger_db=other, output_root=target)
        )), 1)
        self.assert_unopened()

    def test_unresolved_paths_refuse_before_opening_any_destination(self):
        other = self.other()
        dangling = other.parent / "dangling"
        dangling.symlink_to(other.parent / "does-not-exist")
        loop = other.parent / "loop"
        loop.symlink_to(loop)
        for target in (dangling, loop, other, other / "child", dangling / "child"):
            with self.subTest(target=target.name):
                self.refused(other, target)
        self.assert_unopened()
        self.fx.brain.assert_not_called()

    def test_inconclusive_root_lookup_cannot_skip_the_lease(self):
        # An exists() miss is not proof that no scheduler owns the directory.
        exists = Path.exists
        with self.starting_scheduler(), patch.dict(os.environ, {sleep._SCHEDULE: "0"}):
            with patch.object(Path, "exists", lambda path: path != self.root and exists(path)):
                self.refused()
        self.assert_unopened()

    def test_paused_scheduler_keeps_existing_shadow_unmodified(self):
        from core.consolidation import span_planner as a12

        self.fx.daemon()._run_scheduled_sleep_shadow()
        before = a12.read_verified_artifacts(self.paths)
        self.fx.write("Another source contradicted the first.")
        outputs = (self.paths.spine_db_path, self.paths.episode_digests_db_path, self.paths.receipts_path)
        initial = [p.read_bytes() for p in outputs]
        os.environ["MAEZ_LEDGER_COMMITS_PAUSED"] = "1"
        with self.starting_scheduler(), patch.dict(os.environ, {
            sleep._SCHEDULE: "0", "MAEZ_LEDGER_COMMITS_PAUSED": "0",
        }):
            self.refused()
            self.refused(self.other(), self.root)
        self.assertEqual([p.read_bytes() for p in outputs], initial)
        self.assertEqual(a12.read_verified_artifacts(self.paths), before)
        self.assertEqual(self.fx.citations(), [self.anchor])

    def test_scheduler_excludes_changed_environment_cli_between_polls(self):
        from core.consolidation import span_planner as a12

        daemon = self.fx.daemon()
        self.one_poll(daemon)
        before = a12.read_verified_artifacts(self.paths)
        self.assertEqual([m.end_chain_position for m in before], [1])
        late = self.fx.write("A different path was open.")
        with patch.dict(os.environ, {sleep._SCHEDULE: "0", "MAEZ_S1_PHASE_TRUTH": "0"}):
            self.refused()
            self.refused(self.other(), self.root)
        self.assertEqual(a12.read_verified_artifacts(self.paths), before)
        self.assertEqual(self.fx.citations(), [self.anchor])
        daemon._run_scheduled_sleep_shadow()
        self.assertEqual([m.end_chain_position for m in a12.read_verified_artifacts(self.paths)], [1, 2])
        self.assertEqual(self.fx.citations(), [self.anchor, late])
        self.fx.assert_legacy_untouched()

    def test_manual_owns_through_metrics_fault_then_scheduler_recovers(self):
        from core.consolidation import span_planner as a12
        from scripts import run_consolidation_shadow as runner

        daemon = self.fx.daemon()
        original = runner.build_shadow_metrics
        late = []

        def interrupt(paths):
            late.append(self.fx.write("Another observation."))
            with patch.dict(os.environ, {sleep._SCHEDULE: "1"}), self.assertRaises(BlockingIOError):
                daemon._run_scheduled_sleep_shadow()
            self.assertEqual(self.fx.citations(), [self.anchor])
            original(paths)
            raise InterruptedError

        with patch.dict(os.environ, {sleep._SCHEDULE: "0"}), patch.object(
            runner, "build_shadow_metrics", side_effect=interrupt
        ):
            with self.assertRaises(InterruptedError):
                self.cli()
        self.assertEqual([m.end_chain_position for m in a12.read_verified_artifacts(self.paths)], [1])
        daemon._run_scheduled_sleep_shadow()
        self.assertEqual([m.end_chain_position for m in a12.read_verified_artifacts(self.paths)], [1, 2])
        self.assertEqual(self.fx.citations(), [self.anchor, *late])

    def journal_tick(self, reply):
        from core.brain.developmental_heartbeat import source_for_date
        from core.consolidation import span_planner as a12
        from daemon import maez_daemon

        daemon = self.fx.daemon()
        self.one_poll(daemon)
        late = self.fx.write("The earlier observation was incomplete.")
        before = a12.read_verified_artifacts(self.paths)
        self.assertEqual([m.end_chain_position for m in before], [1])
        outputs = (self.paths.spine_db_path, self.paths.episode_digests_db_path, self.paths.receipts_path)
        initial = [p.read_bytes() for p in outputs]
        daemon.running = True
        daemon.boot_time = datetime.now(timezone.utc).isoformat()
        daemon.system_prompt = "fixture"
        ticks = []

        def stop_after_offer(_seconds):
            ticks.append(_seconds)
            if len(ticks) == 2:
                daemon.running = False

        def response(value):
            return SimpleNamespace(message=SimpleNamespace(content=value))

        self.fx.brain.reset_mock()
        self.fx.brain.side_effect = [response(reply), response("Synthetic continuity observation.")]
        stats = {"raw": 2, "daily": 0, "core": 0}
        snap = {"cpu": {"percent": 0}, "ram": {"percent": 0}, "disk": {}}
        with (
            patch.dict(os.environ, {"MAEZ_LEGACY_CLOCK_SCHEDULES": "1"}),
            patch.object(maez_daemon, "datetime", wraps=datetime) as clock,
            patch.object(maez_daemon, "BASE_DIR", self.root),
            patch("time.sleep", side_effect=stop_after_offer),
            patch.object(daemon, "_curiosity_checkin"),
            patch.object(daemon, "_build_audit_evidence_envelope", return_value=None),
            patch.object(self.fx.mm, "memory_stats", return_value=stats),
            patch.object(maez_daemon, "perception_snapshot", return_value=snap),
            patch("core.plastic.bridge.live_plastic_active", return_value=False),
            patch("core.memory.identity.display_name", return_value="fixture"),
            patch("core.brain.continuity_ledger.summarize_day", return_value="fixture"),
            patch("core.safety.audited_output.audit_assistant_text", side_effect=lambda s, **_: s),
        ):
            clock.now.return_value = datetime(2041, 2, 9, 22, 59, 59).astimezone()
            daemon._nightly_journal_loop()
        progress = self.root / "PROGRESS.md"
        sources = [row["metadata"]["source"] for row in self.fx.mm.core._rows]
        if reply == "NOTHING_NOTABLE":
            self.fx.brain.assert_called_once()
            self.assertFalse(progress.exists())
            self.assertEqual(sources, [])
        else:
            self.assertEqual(self.fx.brain.call_count, 2)
            self.assertIn(reply, progress.read_text())
            self.assertEqual(sources, ["nightly_journal", source_for_date("2041-02-09")])
        self.assertEqual([p.read_bytes() for p in outputs], initial)
        self.assertEqual(a12.read_verified_artifacts(self.paths), before)
        self.assertEqual(self.fx.citations(), [self.anchor])
        self.assertEqual(self.fx.watermarks(), self.fx.original)
        self.assertEqual(self.fx.mm.daily.add_calls, [])
        self.assertEqual(self.fx.mm.external_digests.add_calls, [])
        self.fx.brain.side_effect = sleep._response
        daemon._run_scheduled_sleep_shadow()
        self.assertEqual([m.end_chain_position for m in a12.read_verified_artifacts(self.paths)], [1, 2])
        self.assertEqual(self.fx.citations(), [self.anchor, late])

    def test_legacy_2300_quiet_does_not_consume_pending_input(self):
        self.journal_tick("NOTHING_NOTABLE")

    def test_legacy_2300_journal_and_heartbeat_do_not_consume_pending_input(self):
        self.journal_tick("I am uncertain about this observation.")

    def test_earlier_manual_cannot_leave_a_paused_boot_unreserved(self):
        from core.consolidation import span_planner as a12
        from scripts import run_consolidation_shadow as runner

        daemon = self.fx.daemon()
        daemon.running = True
        original = runner.build_shadow_metrics
        late = []

        def boot_during_metrics(paths):
            late.append(self.fx.write("The first report was incomplete."))
            with patch.dict(os.environ, {
                sleep._SCHEDULE: "1", "MAEZ_LEDGER_COMMITS_PAUSED": "1",
            }):
                self.one_poll(daemon)
            return original(paths)

        with patch.dict(os.environ, {sleep._SCHEDULE: "0"}):
            with patch.object(runner, "build_shadow_metrics", side_effect=boot_during_metrics):
                self.assertEqual(self.cli()[0], 0)
            self.assertEqual(len(late), 1)
            self.refused()
        self.assertEqual([m.end_chain_position for m in a12.read_verified_artifacts(self.paths)], [1])
        daemon._run_scheduled_sleep_shadow()
        self.assertEqual(self.fx.citations(), [self.anchor, *late])
        self.assertEqual([m.end_chain_position for m in a12.read_verified_artifacts(self.paths)], [1, 2])

    def test_new_manual_directory_cannot_displace_scheduled_files(self):
        other = self.other()
        alias = other.parent / "alias"
        alias.symlink_to(self.root)
        with self.starting_scheduler(), patch.dict(os.environ, {
            sleep._SCHEDULE: "0", "MAEZ_DATA": str(other.parent),
        }):
            for target in (self.paths.spine_db_path, self.paths.episode_digests_db_path / "witness",
                           self.paths.receipts_path, alias / "memory/consolidation/spine.sqlite3-journal"):
                with self.subTest(path=target.name):
                    self.refused(other, target)
                    self.assertFalse(target.exists())
        self.assert_unopened()

    def test_startup_racing_a_manual_admission_probe_reserves_before_callbacks(self):
        import fcntl

        daemon = self.fx.daemon()
        probe = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY)
        self.addCleanup(os.close, probe)
        real_lock = fcntl.flock
        real_lock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)

        def settle_probe(fd, operation):
            # Hold through any non-blocking attempt. Complete the brief probe
            # when startup waits, or when it has reached its first callback.
            if operation == fcntl.LOCK_SH:
                real_lock(probe, fcntl.LOCK_UN)
            real_lock(fd, operation)

        def first_callback():
            real_lock(probe, fcntl.LOCK_UN)
            raise StopIteration

        with (
            patch("fcntl.flock", side_effect=settle_probe),
            patch("core.memory.recall_activation_config.log_activation_startup_state",
                  side_effect=first_callback),
            self.assertRaises(StopIteration),
        ):
            daemon.start()
        with patch.dict(os.environ, {sleep._SCHEDULE: "0"}):
            self.refused()
        self.assert_unopened()

    def test_missing_source_stores_are_not_manual_directories(self):
        other = self.other()
        cold = self.root / "cold"
        cold.mkdir()
        with patch.dict(os.environ, {
            "MAEZ_DATA": str(cold), "MAEZ_LEDGER_DB_PATH": str(cold / "memory/ledger.db"),
        }), self.starting_scheduler(), patch.dict(os.environ, {
            sleep._SCHEDULE: "0", "MAEZ_DATA": str(other.parent),
        }):
            for name in ("ledger.db", "wonderings.db"):
                with self.subTest(name=name):
                    target = cold / "memory" / name
                    self.refused(other, target)
                    self.assertFalse(target.exists())
        self.assertEqual(list(cold.iterdir()), [])

    def test_direct_scheduled_caller_retains_ownership_even_on_a_hold(self):
        daemon = self.fx.daemon()
        with patch.dict(os.environ, {"MAEZ_LEDGER_COMMITS_PAUSED": "1"}):
            daemon._run_scheduled_sleep_shadow()
        with patch.dict(os.environ, {sleep._SCHEDULE: "0"}):
            self.refused()
        self.assert_unopened()
        daemon._run_scheduled_sleep_shadow()
        self.assertEqual(self.fx.citations(), [self.anchor])
