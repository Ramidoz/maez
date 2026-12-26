"""TEST_ONLY. A queued action that ran or expired is settled once, whatever its counters or the queue file do.

Real engine, counters and queue file in a temporary folder. Only the command is a stand-in that counts its runs.
`cycles()` goes on after an exception, as the daemon does: on the old code the same action then ran again every time.
Faults start while the first command runs. A disk that is full before that stops the cycle at tier 1, as before.
"""

import errno
import functools
import json
import logging
import os
import sqlite3
import tempfile
import unittest
from contextlib import ExitStack, closing, contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

BROKEN = ("locked", "damaged")
connect, write_text = sqlite3.connect, Path.write_text


class QueuedActionSettlement(unittest.TestCase):
    def setUp(self):
        self.td = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="queued-actions-")))
        (self.td / "memory").mkdir()
        self.enterContext(mock.patch.dict(os.environ, {
            "MAEZ_PROVENANCE_CLASS": "test", "MAEZ_EXECUTION_RECEIPTS_LOG": str(self.td / "receipts.jsonl"),
            "MAEZ_PLASTIC_BODY_ENABLED": "0", "MAEZ_TRANSITION_LEARNER_ENABLED": "0",
        }))
        # The engine opens its own trackers and logs on a first import. Bind those here, not in the live folders.
        with mock.patch.dict(os.environ, {"MAEZ_HOME": str(self.td), "MAEZ_DATA": str(self.td)}):
            from core.actions import action_engine
        self.ae = action_engine
        for module, name, value in (
            (self.ae, "BACKUP_DIR", self.td / "backup"),
            (self.ae.action_logger, "handlers", [logging.NullHandler()]),
            (self.ae._covenant_logger, "handlers", [logging.NullHandler()]),
            (sqlite3, "connect", functools.partial(connect, timeout=0.02)),  # the wait for a lock, cut short
        ):
            self.enterContext(mock.patch.object(module, name, value))
        self.fresh("case")

    def fresh(self, name):
        """A new engine with its own counters and its own queue file."""
        self.home = self.td / name
        self.home.mkdir()
        self.queue_file = self.home / "pending.json"
        for attribute, value in (
            ("PENDING_FILE", self.queue_file),
            ("_quality_tracker", self.ae.QualityTracker(str(self.home / "quality.db"))),
            ("_trust_tracker", self.ae.ActionTrustTracker(str(self.home / "trust.db"))),
        ):
            self.enterContext(mock.patch.object(self.ae, attribute, value))
        self.runs, self.notices, self.aborted, self.during = [], [], [], None
        self.start_engine()

    def start_engine(self):
        """What a restart does: a new engine that reads the queue file."""
        self.engine = self.ae.ActionEngine(telegram=SimpleNamespace(send_envelope=self.notices.append))
        self.engine._s7_invocation_gate = lambda *a, **k: None  # authority is tested elsewhere
        self.engine._do_run_shell = self.command

    def command(self, cmd, reason=""):
        self.runs.append(cmd)
        if self.during is not None:
            self.during()
        if cmd == "fails":
            raise self.ae.ShellCommandError("", "no such thing", 3)
        return f"ran {cmd}"

    def order(self, name, tier, minutes):
        """Queue an action that has been waiting for so many minutes."""
        root = self.engine.queue_action("run_shell", {"cmd": name, "reason": "fixture"}, "fixture", tier)
        entry = next(e for e in self.engine.get_pending() if e["id"] == root)
        entry["queued_at"] = (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat()
        self.engine._save_pending()
        return root

    def cycles(self, count=1):
        """The queue part of so many daemon cycles, and everything they returned."""
        results = []
        for _ in range(count):
            try:
                results += self.engine.execute_pending() + self.engine.execute_tier2_pending()
            except Exception as exc:
                self.aborted.append(exc)
        return results

    @contextmanager
    def fault(self, kind, counter="quality"):
        """One counter or the queue file cannot be written. All but the full disk are real."""
        db = self.home / f"{counter}.db"
        if kind == "locked":
            with closing(connect(db, isolation_level=None)) as other:
                other.execute("BEGIN EXCLUSIVE")
                yield
        elif kind == "damaged":
            db.write_bytes(b"not a database" * 99)
            yield
        elif kind == "read-only queue":  # what the file held before stays in it
            self.queue_file.chmod(0o400)
            yield
            self.queue_file.chmod(0o600)
        else:  # played back from a real write limit: no counter takes a write, and saving empties the queue file
            def cut_short(path, *args, **kwargs):
                if path != self.queue_file:
                    return write_text(path, *args, **kwargs)
                path.open("w").close()
                raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC), str(path))

            full = sqlite3.OperationalError("database or disk is full")
            with mock.patch.object(Path, "write_text", cut_short), \
                    mock.patch.object(self.ae._quality_tracker, "record_outcome", side_effect=full), \
                    mock.patch.object(self.ae._trust_tracker, "record_outcome", side_effect=full):
                yield

    @contextmanager
    def fault_from_the_first_run_on(self, kind, counter="quality"):
        begun = []
        with ExitStack() as faults:
            self.during = lambda: begun or begun.append(faults.enter_context(self.fault(kind, counter)))
            yield
        self.during = None

    def waiting(self):
        return [e["id"] for e in self.engine.get_pending()]

    def in_file(self):
        return {e["id"]: e["status"] for e in json.loads(self.queue_file.read_text())}

    def outcome(self, root):
        with closing(connect(self.home / "quality.db")) as con:
            return con.execute("SELECT outcome, rohit_feedback FROM action_outcomes WHERE action_id = ?", (root,)).fetchone()

    def trust(self):
        with closing(connect(self.home / "trust.db")) as con:
            return con.execute("SELECT proposed_count, approved_count, auto_executed FROM action_trust").fetchall()

    def assert_real(self, result, root, name):
        self.assertTrue(result.success, result.error)
        self.assertEqual((result.execution_root_id, result.output, result.result_status), (root, f"ran {name}", "success"))

    # -- healthy controls: the same before and after -------------------------------------------------------------

    def test_healthy_counters_and_queue(self):
        due, soon = self.order("due", 2, 6), self.order("soon", 2, 1)
        expired, asked = self.order("expired", 3, 11), self.order("asked", 3, 1)
        [result] = self.cycles(3)
        self.assert_real(result, due, "due")
        self.assertEqual((self.runs, self.aborted), (["due"], []))
        self.assertEqual(self.waiting(), [soon, asked])
        self.assertEqual(self.in_file(), {soon: "pending", asked: "pending"})
        self.assertEqual((self.outcome(due), self.outcome(expired)), (("executed", ""), ("rejected", "timeout")))
        self.assertEqual(self.trust(), [(1, 0, 1)])
        self.assertEqual(len(self.notices), 1)

        self.assert_real(self.engine.approve_action(asked), asked, "asked")
        self.assertIsNone(self.engine.approve_action(asked))
        self.assertEqual((self.outcome(asked), self.trust()), (("approved", ""), [(3, 1, 2)]))
        self.start_engine()
        self.assertEqual((self.cycles(), self.runs), ([], ["due", "asked"]))
        self.assertEqual(self.in_file(), {soon: "pending"})

    # -- a counter that cannot be written ------------------------------------------------------------------------

    def test_a_broken_counter_never_runs_a_due_action_again(self):
        for counter in ("quality", "trust"):
            for fault in BROKEN:
                with self.subTest(counter=counter, fault=fault):
                    self.fresh(f"{counter}-{fault}")
                    first, fails, second = self.order("first", 2, 6), self.order("fails", 2, 6), self.order("second", 2, 6)
                    soon = self.order("soon", 2, 1)
                    with self.fault_from_the_first_run_on(fault, counter), self.assertLogs("maez", "WARNING") as logs:
                        results = self.cycles()
                        self.assertEqual(self.aborted, [])
                        self.assertEqual(self.cycles(2), [])
                    self.assertEqual(self.runs, ["first", "fails", "second"])
                    self.assertEqual([r.execution_root_id for r in results], [first, fails, second])
                    self.assert_real(results[0], first, "first")
                    self.assert_real(results[2], second, "second")
                    self.assertEqual((results[1].success, results[1].returncode, results[1].result_status), (False, 3, "runtime_error"))
                    self.assertEqual(self.waiting(), [soon])
                    self.assertIn(f"{counter} counter update failed", "\n".join(logs.output))
                    self.assertEqual(self.aborted, [])
                    self.cycles()  # the first cycle after the repair
                    self.assertEqual((self.runs, self.in_file()), (["first", "fails", "second"], {soon: "pending"}))

    def test_a_broken_counter_does_not_keep_an_expired_action_waiting(self):
        for fault in BROKEN:
            with self.subTest(fault=fault):
                self.fresh(f"expiry-{fault}")
                before, expired, after = self.order("before", 2, 6), self.order("expired", 3, 11), self.order("after", 2, 6)
                with self.fault_from_the_first_run_on(fault), self.assertLogs("maez", "WARNING") as logs:
                    results = self.cycles()
                    self.assertEqual((self.aborted, self.waiting(), len(self.notices)), ([], [], 1))
                    self.assertIsNone(self.engine.approve_action(expired))
                    self.assertEqual(self.cycles(2), [])
                self.assertEqual((self.runs, len(self.notices)), (["before", "after"], 1))
                self.assertEqual(sum("counter update failed" in line for line in logs.output), 5)  # two per run, one for the expiry
                self.assertEqual([r.execution_root_id for r in results], [before, after])
                self.cycles()
                self.assertEqual((self.runs, self.in_file()), (["before", "after"], {}))

    def test_a_broken_counter_does_not_swallow_the_result_of_an_approved_action(self):
        for counter in ("quality", "trust"):
            for fault in (*BROKEN, "full disk"):
                with self.subTest(counter=counter, fault=fault):
                    self.fresh(f"approve-{counter}-{fault}")
                    asked, other = self.order("asked", 3, 1), self.order("other", 3, 1)
                    with self.fault_from_the_first_run_on(fault, counter), self.assertLogs("maez", "WARNING") as logs:
                        result = self.engine.approve_action(asked)
                        self.assertIsNone(self.engine.approve_action(asked))
                    self.assert_real(result, asked, "asked")
                    self.assertIn(f"{'quality' if fault == 'full disk' else counter} counter update failed", "\n".join(logs.output))
                    self.cycles(2)
                    self.assertEqual((self.runs, self.waiting(), self.in_file()), (["asked"], [other], {other: "pending"}))
                    if counter == "quality":
                        self.assertEqual(self.trust(), [])  # as before: no trust without the quality entry

    # -- a queue file that cannot be written ---------------------------------------------------------------------

    def test_a_failed_save_keeps_the_results_and_says_what_a_restart_can_do(self):
        due, behind, expired, soon = (self.order(*o) for o in (("due", 2, 6), ("behind", 2, 6), ("expired", 3, 11), ("soon", 2, 1)))
        with self.fault_from_the_first_run_on("read-only queue"):
            with self.assertLogs("maez", "ERROR") as logs:
                results = self.cycles()
            self.assertEqual(self.runs, ["due"])  # a restart would run any other one again as well
            self.assert_real(results[0], due, "due")
            self.assertEqual((self.aborted, self.waiting(), len(self.notices)), ([], [behind, soon], 1))
            self.assertIn("queue not saved", logs.output[0])
            self.assertIn("after a restart an action that already ran may run again", logs.output[0])
            self.assertEqual(self.in_file(), dict.fromkeys((due, expired, behind, soon), "pending"))  # what a restart would read
            self.assertEqual(self.cycles(2), [])
            self.assertEqual((self.runs, self.waiting()), (["due"], [behind, soon]))
        self.cycles()
        self.assertEqual((self.runs, len(self.notices), self.in_file()), (["due", "behind"], 1, {soon: "pending"}))

    def test_a_full_disk_repeats_nothing_and_starts_nothing_more(self):
        first, expired, second = self.order("first", 2, 6), self.order("expired", 3, 11), self.order("second", 2, 6)
        with self.fault_from_the_first_run_on("full disk"), self.assertLogs("maez", "WARNING") as logs:
            results = self.cycles(3)
            self.assertIsNone(self.engine.approve_action(expired))
            self.assertEqual((self.runs, self.waiting(), len(self.notices)), (["first"], [second], 1))
        results += self.cycles()  # there is space again
        self.assertEqual((self.runs, len(self.notices), self.in_file()), (["first", "second"], 1, {}))
        self.assert_real(results[0], first, "first")
        self.assert_real(results[1], second, "second")
        self.assertIn("quality counter update failed", "\n".join(logs.output))

    def test_a_failed_save_after_an_expiry_starts_nothing_either(self):
        self.order("expired", 3, 11)
        due = self.order("due", 2, 6)
        with self.fault("read-only queue"), self.assertLogs("maez", "ERROR"):
            self.assertEqual(self.engine.execute_tier2_pending(), [])
        self.assertEqual((self.runs, self.waiting(), len(self.notices)), ([], [due], 1))

    def test_a_failed_save_with_nothing_finished_still_reaches_the_daemon(self):
        # Its circuit breaker counts these. A queue file that stays unwritable must not go quiet.
        soon = self.order("soon", 2, 1)
        with self.fault("read-only queue"), self.assertRaises(PermissionError):
            self.engine.execute_tier2_pending()
        self.assertEqual((self.runs, self.waiting(), self.in_file()), ([], [soon], {soon: "pending"}))

    def test_an_approval_that_cannot_be_saved_runs_nothing_and_says_so(self):
        for fault in ("read-only queue", "full disk"):
            with self.subTest(fault=fault):
                self.fresh(f"approval-{fault}")
                asked = self.order("asked", 3, 1)
                with self.fault(fault), self.assertLogs("maez", "ERROR") as logs:
                    refused = self.engine.approve_action(asked)
                self.assertFalse(refused.success)
                self.assertFalse(refused.execution_started)
                self.assertIn("not run", refused.error)
                self.assertIn("file may be incomplete", logs.output[0])
                self.assertEqual((self.runs, self.waiting()), ([], [asked]))
                self.assert_real(self.engine.approve_action(asked), asked, "asked")
                self.assertEqual((self.runs, self.in_file()), (["asked"], {}))

    def test_a_failed_save_after_an_approved_action_keeps_the_real_result(self):
        asked = self.order("asked", 3, 1)
        with self.fault_from_the_first_run_on("read-only queue"):
            with self.assertLogs("maez", "ERROR") as logs:
                result = self.engine.approve_action(asked)
            self.assert_real(result, asked, "asked")
            self.assertIn("queue not saved", logs.output[0])
            self.assertEqual((self.waiting(), self.in_file()), ([], {asked: "approved"}))
        self.start_engine()  # the approval was saved before the run, so a restart does not run it again
        self.assertEqual((self.cycles(2), self.runs, self.in_file()), ([], ["asked"], {}))

    # -- each finished entry leaves the queue on its own ---------------------------------------------------------

    def test_a_malformed_neighbour_brings_nothing_back_and_is_not_dropped(self):
        # Nobody attempted it, so it stays and stops the pass, as before. Only a file written by hand can hold one.
        for field in ("queued_at", "action", "params", "reasoning", "id"):
            with self.subTest(missing=field):
                self.fresh(f"no-{field}")
                self.order("due", 2, 6), self.order("bad", 2, 6)
                bad = self.engine.get_pending()[1]
                del bad[field]
                self.assertEqual(self.cycles(3), [])
                self.assertEqual((self.runs, self.engine.get_pending()), (["due"], [bad]))
                self.assertEqual([type(e) for e in self.aborted], [KeyError] * 3)
                self.assertEqual(json.loads(self.queue_file.read_text()), [bad])

    def test_a_neighbour_without_an_id_does_not_swallow_the_result_of_an_approved_action(self):
        asked = self.order("asked", 3, 1)
        self.order("bad", 3, 1)
        bad = self.engine.get_pending()[1]
        del bad["id"]
        self.assert_real(self.engine.approve_action(asked), asked, "asked")
        self.assertEqual((self.runs, self.engine.get_pending()), (["asked"], [bad]))

    def test_an_approval_takes_every_entry_with_its_id_off_the_queue(self):
        # As before. Only a file written by hand can hold an id twice, and the owner answers for both.
        for tier, minutes in ((2, 6), (3, 11)):
            with self.subTest(tier=tier):
                self.fresh(f"same-id-{tier}")
                asked = self.order("asked", tier, minutes)
                self.order("copy", tier, minutes)
                self.engine.get_pending()[1]["id"] = asked
                self.assert_real(self.engine.approve_action(asked), asked, "asked")
                self.assertIsNone(self.engine.approve_action(asked))
                self.assertEqual((self.cycles(2), self.runs, self.notices, self.in_file()), ([], ["asked"], [], {}))

    def test_a_due_action_leaves_one_with_the_same_id_that_is_not_due_yet(self):
        # As before: nobody has attempted that one.
        due = self.order("due", 2, 6)
        self.order("later", 2, 1)
        self.engine.get_pending()[1]["id"] = due
        self.cycles(2)
        self.assertEqual((self.runs, self.waiting()), (["due"], [due]))

    def test_an_error_after_the_run_or_the_expiry_repeats_nothing(self):
        # Without a reason the engine's own log line fails, right after the command and right after the expiry.
        self.order("due", 2, 6), self.order("expired", 3, 11), self.order("behind", 2, 6)
        for entry in self.engine.get_pending()[:2]:
            entry["reasoning"] = None
        self.cycles(4)
        self.assertEqual((self.runs, self.waiting(), self.in_file()), (["due", "behind"], [], {}))
        self.assertEqual([type(e) for e in self.aborted], [TypeError] * 2)  # still loud

    def test_a_counter_error_that_is_no_database_error_stays_loud(self):
        self.order("due", 2, 6)
        with mock.patch.object(self.ae._quality_tracker, "record_outcome", side_effect=[None, RuntimeError("a bug")]):
            self.cycles(2)
        self.assertEqual((self.runs, [str(e) for e in self.aborted]), (["due"], ["a bug"]))

    def test_an_action_queued_while_another_runs_is_kept(self):
        self.order("due", 2, 6)
        self.during = lambda: self.added.append(self.engine.queue_action("run_shell", {"cmd": "added", "reason": "fixture"}, "fixture", 2))
        self.added = []
        self.cycles(2)
        self.assertEqual((self.runs, self.waiting(), list(self.in_file())), (["due"], self.added, self.added))


if __name__ == "__main__":
    unittest.main()
