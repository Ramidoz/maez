"""TEST_ONLY. File-result ownership and prediction settlement through ActionEngine."""

import copy
import dataclasses
import json
import logging
import os
import sqlite3
from contextlib import closing
from types import SimpleNamespace
from unittest import mock

from core.actions import execution_identity as identity
from core.actions import workspace_lease
from core.plastic import transition_learner as tl
from core.transitions import hooks, projection, schema, store
from tests.test_lane07_witnessed_consequences import _Disposable


class DispatchSettlement(_Disposable):
    def setUp(self):
        super().setUp()
        (self.td / "memory").mkdir()
        with mock.patch.dict(os.environ, {
            "MAEZ_HOME": str(self.td), "MAEZ_DATA": str(self.td), "MAEZ_PROVENANCE_CLASS": "test",
        }):
            from core import consequence_memory
            from core.actions import action_engine
            from core.self_dev import workshop_runtime

        self.ae, self.wr = action_engine, workshop_runtime
        self.workshop = self.td / "workshop"
        self.workshop.mkdir()
        self.shadow = self.td / "shadow.db"
        self.enterContext(mock.patch.dict(os.environ, {
            hooks.FLAG_ENV: "1", "MAEZ_TRANSITION_LEARNER_ENABLED": "1", "MAEZ_PLASTIC_BODY_ENABLED": "0",
        }))
        for module, name, value in (
            (store, "_LIVE_SINK", self.shadow),
            (hooks, "LOSSES", {}),
            (tl, "get_live_transition_learner", lambda: self.learner),
            (self.wr, "DEFAULT_WORKSHOP_DIR", self.workshop),
            (consequence_memory, "DB_PATH", self.td / "consequences.db"),
            (self.ae, "_quality_tracker", mock.Mock()),
            (self.ae, "_trust_tracker", mock.Mock()),
            (self.ae, "_TL_HOOK_LOSSES", {}),
            (self.ae, "PENDING_FILE", self.td / "pending.json"),
            (self.ae, "BACKUP_DIR", self.td / "backup"),
            (self.ae.action_logger, "handlers", [logging.NullHandler()]),
            (self.ae._covenant_logger, "handlers", [logging.NullHandler()]),
        ):
            self.enterContext(mock.patch.object(module, name, value))
        self.sensor = self.enterContext(mock.patch(
            "core.plastic.senses.sense_body", return_value=SimpleNamespace(to_vector=lambda: [0.] * 12),
        ))
        self.addCleanup(store._drop_writer, self.shadow)
        self.engine = self.ae.ActionEngine()

    def rows(self, sql):
        with closing(sqlite3.connect(self.learner.db_path)) as con:
            return con.execute(sql).fetchall()

    def receipts(self):
        log = identity.receipts_path()
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    def reopen(self):
        self.learner.close()
        store._drop_writer(self.shadow)
        self.learner = self.open_learner()

    def write(self, root="", path="one.txt"):
        return self.engine._execute_action(
            "workshop_write", {"path": path, "content": "oak"}, "", tier=0, action_id=root,
        )

    def assert_settlement(self, result, status, actual):
        root = result.execution_root_id
        [row] = [r for r in self.receipts() if r["execution_root_id"] == root]
        self.assertEqual(set(row), schema.RECEIPT_KEYS)
        self.assertEqual(row["execution_started"], result.execution_started)
        self.assertEqual(row["execution_completed"], result.execution_completed)
        self.assertEqual(row["result_status"], result.result_status)
        self.assertEqual(projection.project(store.read_atoms(self.shadow))[root]["status"], status)
        scores = dict(self.rows("SELECT execution_root_id, actual_class FROM scores"))
        self.assertEqual(scores.get(root), actual)
        return row

    def test_locked_trust_does_not_turn_a_write_into_an_attempt_error(self):
        trust = self.ae._trust_tracker.record_outcome
        trust.side_effect = sqlite3.OperationalError("database is locked")
        result = self.write()
        self.assertEqual((self.workshop / "one.txt").read_bytes(), b"oak")
        self.assertTrue(result.success, result.error)
        self.reopen()
        row = self.assert_settlement(result, "WITNESSED", "WITNESSED_CHANGE")
        self.assertTrue(row["execution_completed"])
        self.assertEqual(row["result_status"], "success")
        self.ae._quality_tracker.record_outcome.assert_called_once_with(result.execution_root_id, "executed")
        trust.assert_called_once_with("workshop_write", "executed")

    def test_locked_quality_after_proposal_preserves_write_without_new_trust(self):
        quality = self.ae._quality_tracker
        quality.record_outcome.side_effect = sqlite3.OperationalError("database is locked")
        result = self.write()
        self.assertEqual((self.workshop / "one.txt").read_bytes(), b"oak")
        self.assertTrue(result.success, result.error)
        quality.record_proposed.assert_called_once()
        quality.record_outcome.assert_called_once_with(result.execution_root_id, "executed")
        self.ae._trust_tracker.record_outcome.assert_not_called()
        self.assert_settlement(result, "WITNESSED", "WITNESSED_CHANGE")

    def test_locked_counters_do_not_swallow_the_shell_exit(self):
        for name in ("_quality_tracker", "_trust_tracker"):
            tracker = getattr(self.ae, name)
            with self.subTest(tracker=name), mock.patch.object(self.engine, "_s7_invocation_gate"), \
                    mock.patch.object(tracker, "record_outcome", side_effect=sqlite3.OperationalError("locked")):
                result = self.engine._execute_action("run_shell", {"cmd": "exit 3", "reason": "fixture"}, "", 2)
                self.assertFalse(result.success)
                self.assertEqual((result.returncode, result.error), (3, "exit=3"))
                row = self.assert_settlement(result, "WITNESSED", "CHANNEL_FAILURE")
                self.assertEqual((row["returncode"], row["failure_reason"]), (3, "exit=3"))

    def test_locked_trust_cannot_replace_a_missing_receipt_on_retry(self):
        self.ae._trust_tracker.record_outcome.side_effect = sqlite3.OperationalError("locked")
        self.check_retry(self.write, "WITNESSED", "WITNESSED_NO_CHANGE")

    def damaged(self, name):
        """The named counter's real tracker, over a file that has stopped being a database."""
        db = self.td / f"{name}.db"
        tracker = {"_quality_tracker": self.ae.QualityTracker, "_trust_tracker": self.ae.ActionTrustTracker}[name](str(db))
        db.write_bytes(b"not a database" * 99)
        return mock.patch.object(getattr(self.ae, name), "record_outcome", tracker.record_outcome)

    def test_a_damaged_counter_file_does_not_turn_a_write_into_an_attempt_error(self):
        # SQLite raises DatabaseError here, not the OperationalError of a lock.
        for name in ("_quality_tracker", "_trust_tracker"):
            with self.subTest(tracker=name), self.damaged(name), self.assertLogs("maez", "WARNING"):
                result = self.write(path=f"{name}.txt")
                self.assertEqual((self.workshop / f"{name}.txt").read_bytes(), b"oak")
                self.assertTrue(result.success, result.error)
                self.assert_settlement(result, "WITNESSED", "WITNESSED_CHANGE")

    def test_a_broken_counter_does_not_lose_a_scoped_result(self):
        for name in ("_quality_tracker", "_trust_tracker"):
            locked = mock.patch.object(getattr(self.ae, name), "record_outcome",
                                       side_effect=sqlite3.OperationalError("database is locked"))
            for fault, broken in (("locked", locked), ("damaged", self.damaged(name))):
                with self.subTest(tracker=name, fault=fault), broken, self.assertLogs("maez", "WARNING"), \
                        workspace_lease.request_scope(inspection=SimpleNamespace(roots=(self.workshop,))):
                    result = self.engine._execute_action("self_inspect", {"operation": "status"}, "", 0)
                    self.assertTrue(result.success, result.error)
                    self.assert_settlement(result, "ATTEMPT_RESOLVED", "ATTEMPT_SUCCESS")

    def test_replayed_result_and_copies_cannot_report_another_write(self):
        original = self.wr.workshop_write
        cached = []

        def capture(*args, **kwargs):
            result = original(*args, **kwargs)
            # Copy before settlement to catch per-copy state as well as late replay.
            cached.extend([result, copy.copy(result.witness), dataclasses.replace(result.witness),
                           copy.deepcopy(result.witness)])
            return result

        with mock.patch.object(self.wr, "workshop_write", capture):
            first = self.write()
        self.assertTrue(first.success, first.error)
        self.assert_settlement(first, "WITNESSED", "WITNESSED_CHANGE")
        for i, token in enumerate(cached):
            reply = token if not i else self.wr.WorkshopWriteResult(dict(cached[0]), witness=token)
            with self.subTest(copy=i), mock.patch.object(self.wr, "workshop_write", return_value=reply):
                path = f"absent-{i}.txt"
                result = self.write(path=path)
                self.assertTrue(result.success, result.error)
                self.assertEqual(first.output, result.output)
                self.assertFalse((self.workshop / path).exists())
                row = self.assert_settlement(result, "ATTEMPT_RESOLVED", "ATTEMPT_SUCCESS")
                self.assertIsNone(row["state_transition"])
        self.reopen()
        self.assertEqual(self.learner.calibration_summary()["lived_witnessed"]["count"], 1)
        self.assertEqual(self.learner.calibration_summary()["attempt_only"]["count"], 4)
        self.assertEqual(len(projection.joins_of_class(store.read_atoms(self.shadow), schema.JOIN_WITNESSED)), 1)

    def test_interrupted_after_write_cannot_donate_unused_result_to_next_invocation(self):
        original = self.wr.workshop_write
        cached = []

        def interrupt(*args, **kwargs):
            cached.append(original(*args, **kwargs))
            raise KeyboardInterrupt

        abandoned = identity.new_root_id()
        with mock.patch.object(self.wr, "workshop_write", interrupt), self.assertRaises(KeyboardInterrupt):
            self.write(abandoned)
        self.assertEqual((self.workshop / "one.txt").read_text(), "oak")
        self.assertEqual(self.receipts(), [])
        self.assertEqual(self.rows("SELECT execution_root_id FROM predictions"), [(abandoned,)])
        self.assertEqual(self.rows("SELECT * FROM scores"), [])
        self.reopen()
        with mock.patch.object(self.wr, "workshop_write", return_value=cached[0]):
            replay = self.write()
        self.assertTrue(replay.success)
        row = self.assert_settlement(replay, "ATTEMPT_RESOLVED", "ATTEMPT_SUCCESS")
        self.assertIsNone(row["state_transition"])
        fresh, repeat = self.write(), self.write()
        self.reopen()
        self.assertEqual(projection.project(store.read_atoms(self.shadow))[abandoned]["status"], "UNRESOLVED")
        self.assertNotEqual(fresh.execution_root_id, repeat.execution_root_id)
        for accepted in (fresh, repeat):
            row = self.assert_settlement(accepted, "WITNESSED", "WITNESSED_NO_CHANGE")
            state = row["state_transition"]
            self.assertTrue(state["pre_sha256"])
            self.assertEqual(state["pre_sha256"], state["post_sha256"])
        self.assertEqual(self.learner.calibration_summary()["lived_witnessed"]["count"], 2)

    def test_nested_dispatch_cannot_claim_outer_file_result(self):
        original = self.wr.workshop_write
        nested = []

        def outer(*args, **kwargs):
            result = original(*args, **kwargs)
            with mock.patch.object(self.wr, "workshop_write", return_value=result):
                nested.append(self.write(path="absent.txt"))
            return result

        with mock.patch.object(self.wr, "workshop_write", outer):
            first = self.write()
        self.assertFalse((self.workshop / "absent.txt").exists())
        self.assert_settlement(first, "WITNESSED", "WITNESSED_CHANGE")
        self.assert_settlement(nested[0], "ATTEMPT_RESOLVED", "ATTEMPT_SUCCESS")

    def check_retry(self, dispatch, fresh_status, fresh_class):
        root = identity.new_root_id()
        with mock.patch.object(self.ae, "_record_execution_receipt", return_value=False):
            self.assertTrue(dispatch(root).success)
        self.assertEqual(self.receipts(), [])
        self.assertEqual(hooks.LOSSES, {"channel_outcome_receipt_not_persisted": 1})
        self.assertEqual(self.rows("SELECT execution_root_id FROM predictions"), [(root,)])
        self.sensor.side_effect = OSError("synthetic pre-prediction interruption")
        retry = dispatch(root)
        self.sensor.side_effect = None
        self.assertTrue(retry.success)
        self.assertEqual(self.ae._TL_HOOK_LOSSES, {"predict_before_action": 1})
        self.assert_settlement(retry, "CONFLICT", None)
        fresh = dispatch("")
        self.assertTrue(fresh.success)
        self.reopen()
        self.assert_settlement(retry, "CONFLICT", None)
        self.assert_settlement(fresh, fresh_status, fresh_class)
        self.assertEqual(self.rows("SELECT execution_root_id, pred_seq FROM scores"), [(fresh.execution_root_id, 2)])

    def test_lost_receipt_and_skipped_retry_prediction_then_real_fresh_write(self):
        self.check_retry(self.write, "WITNESSED", "WITNESSED_NO_CHANGE")

    def test_scoped_dispatch_also_requires_its_own_prediction(self):
        def dispatch(root):
            return self.engine._execute_action("self_inspect", {"operation": "status"}, "", 0, action_id=root)

        with workspace_lease.request_scope(inspection=SimpleNamespace(roots=(self.workshop,))):
            self.check_retry(dispatch, "ATTEMPT_RESOLVED", "ATTEMPT_SUCCESS")

    def test_scoped_refusal_retains_receipt_and_attempt_only(self):
        refused = self.engine._execute_action("workspace_file", {}, "", tier=0)
        self.assertFalse(refused.success)
        row = self.assert_settlement(refused, "ATTEMPT_RESOLVED", "ATTEMPT_REFUSED")
        self.assertFalse(row["execution_started"])
        self.assertIsNone(row["state_transition"])

    def test_aborted_prediction_return_cannot_be_reconstructed_from_the_db(self):
        predict = self.learner.predict_before_action

        def interrupted(**kwargs):
            predict(**kwargs)
            raise OSError("fixture failed after append")

        with mock.patch.object(self.learner, "predict_before_action", interrupted):
            result = self.write()
        self.assertTrue(result.success)
        self.assertEqual(self.rows("SELECT execution_root_id FROM predictions"), [(result.execution_root_id,)])
        self.reopen()
        self.assert_settlement(result, "WITNESSED", None)

    def test_replayed_prediction_object_for_same_root_is_not_a_fresh_forecast(self):
        root = identity.new_root_id()
        predict = self.learner.predict_before_action
        previous = []

        def capture(**kwargs):
            previous.append(predict(**kwargs))
            return previous[-1]

        with mock.patch.object(self.learner, "predict_before_action", capture), \
                mock.patch.object(self.ae, "_record_execution_receipt", return_value=False):
            self.assertTrue(self.write(root).success)
        with mock.patch.object(self.learner, "predict_before_action", return_value=previous[0]):
            result = self.write(root)
        self.reopen()
        self.assert_settlement(result, "CONFLICT", None)

    def test_no_prediction_on_first_dispatch_remains_excluded_on_same_root(self):
        root = identity.new_root_id()
        self.sensor.side_effect = OSError("no sensor")
        self.assertTrue(self.write(root).success)
        self.sensor.side_effect = None
        self.assertEqual(self.learner.exclusion_counts().get("missing_prediction"), 1)
        self.assertTrue(self.write(root).success)
        self.reopen()
        self.assertEqual(len(self.receipts()), 2)
        self.assertEqual(projection.project(store.read_atoms(self.shadow))[root]["status"], "CONFLICT")
        self.assertEqual(self.rows("SELECT * FROM scores"), [])

    def test_pre_dispatch_cancel_does_not_fabricate_an_attempt(self):
        root = self.engine.queue_action("run_shell", {"cmd": "unused", "reason": "unused"}, "unused", tier=1)
        self.assertTrue(self.engine.cancel_pending(root))
        self.assertEqual(self.receipts(), [])
        self.assertFalse(self.shadow.exists())
        self.assertEqual(self.rows("SELECT * FROM predictions"), [])
        self.assertEqual(self.rows("SELECT * FROM scores"), [])

    def test_returned_cancellation_is_an_attempt_even_with_a_reported_exit_number(self):
        cancelled = self.wr.ExecResult(ok=False, returncode=-9, stdout="", stderr="", timed_out=False,
                                       cancelled=True, duration_ms=2.0, truncated=False, witness=None)
        with mock.patch.object(self.wr, "workshop_exec", return_value=cancelled):
            result = self.engine.workshop_exec(command="fixture")
        self.assertFalse(result.success)
        self.reopen()
        row = self.assert_settlement(result, "ATTEMPT_RESOLVED", "ATTEMPT_ERROR")
        self.assertIsNone(row["returncode"])
        self.assertFalse(row["execution_completed"])

    def test_disabled_learners_preserve_the_execution_receipt(self):
        with mock.patch.dict(os.environ, {
            "MAEZ_TRANSITION_LEARNER_ENABLED": "0", hooks.FLAG_ENV: "0",
        }), mock.patch.object(tl, "get_live_transition_learner") as get:
            result = self.write()
        self.assertTrue(result.success, result.error)
        get.assert_not_called()
        [row] = self.receipts()
        self.assertIsNotNone(row["state_transition"]["post_sha256"])
        self.assertFalse(self.shadow.exists())
        self.assertEqual(self.rows("SELECT * FROM predictions"), [])
