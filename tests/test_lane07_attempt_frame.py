"""TEST_ONLY. A root can survive a dispatch. Its evidence cannot be borrowed."""

import contextvars
import copy
import os
import unittest
from types import SimpleNamespace
from unittest import mock

from core.actions import execution_identity as identity
from core.actions import workspace_lease
from core.transitions import hooks, projection, schema, store
from tests import test_lane07_dispatch_settlement as previous
from tests.test_lane07_witnessed_consequences import _receipt


class AttemptFrame(unittest.TestCase):
    def setUp(self):
        # Reuse the sealed disposable engine, learner, turn and receipt log.
        self.case = case = previous.DispatchSettlement()
        self.addCleanup(case.doCleanups)
        case.setUp()

    def atoms(self, root):
        return [a for a in store.read_atoms(self.case.shadow) if a["execution_root_id"] == root]

    def assert_unpaired(self, result, score=None):
        root = result.execution_root_id
        row = self.case.assert_settlement(result, "CONFLICT", score)
        frame, outcome = self.atoms(root)
        self.assertEqual([frame["kind"], outcome["kind"]], [schema.KIND_FRAME, schema.KIND_OUTCOME])
        self.assertEqual(outcome["source_sha256"], schema.receipt_line_sha256(row))
        self.assertEqual(frame["execution_fingerprint"], outcome["execution_fingerprint"])
        return row

    def test_lost_receipt_then_lost_frame_keeps_both_facts_without_a_join(self):
        c, root = self.case, identity.new_root_id()
        with mock.patch.object(c.ae, "_record_execution_receipt", return_value=False):
            self.assertTrue(c.write(root).success)
        self.assertEqual(c.receipts(), [])
        self.assertEqual((c.workshop / "one.txt").read_text(), "oak")
        with mock.patch.object(store, "append_frame", side_effect=OSError("frame lost")):
            retry = c.write(root)
        self.assertTrue(retry.success)
        self.assertEqual(hooks.LOSSES, {"channel_outcome_receipt_not_persisted": 1, "decision_frame": 1})
        c.reopen()
        self.assertEqual(c.learner.exclusion_counts(), {"duplicate_prediction": 1})
        self.assertEqual(c.rows("SELECT * FROM scores"), [])
        state = self.assert_unpaired(retry)["state_transition"]
        self.assertTrue(state["pre_sha256"])
        self.assertEqual(state["pre_sha256"], state["post_sha256"])
        fresh = c.write()
        c.assert_settlement(fresh, "WITNESSED", "WITNESSED_NO_CHANGE")
        self.assertEqual(len(projection.joins_of_class(store.read_atoms(c.shadow), schema.JOIN_WITNESSED)), 1)

    def test_interrupted_write_cannot_supply_a_replayed_append_result(self):
        c, root = self.case, identity.new_root_id()
        with mock.patch.object(c.engine, "_receipt", side_effect=KeyboardInterrupt), \
                self.assertRaises(KeyboardInterrupt):
            c.write(root)
        self.assertEqual((c.workshop / "one.txt").read_text(), "oak")
        self.assertEqual(c.receipts(), [])
        [abandoned] = self.atoms(root)
        with mock.patch.object(store, "append_frame", return_value=schema.atom_id(abandoned)):
            retry = c.write(root)
        self.assertTrue(retry.success)
        self.assert_unpaired(retry)

    def test_scoped_retry_cannot_claim_an_old_attempt_either(self):
        c, root = self.case, identity.new_root_id()

        def inspect(r):
            return c.engine._execute_action("self_inspect", {"operation": "status"}, "", 0, action_id=r)

        with workspace_lease.request_scope(inspection=SimpleNamespace(roots=(c.workshop,))):
            with mock.patch.object(c.ae, "_record_execution_receipt", return_value=False):
                self.assertTrue(inspect(root).success)
            with mock.patch.object(store, "append_frame", side_effect=store.StoreBusy()):
                retry = inspect(root)
            fresh = inspect("")
        self.assertTrue(retry.success)
        self.assert_unpaired(retry)
        c.assert_settlement(fresh, "ATTEMPT_RESOLVED", "ATTEMPT_SUCCESS")

    def test_no_return_after_commit_and_wrong_return_cannot_authorize_a_join(self):
        c, append = self.case, store.append_frame
        first = c.write()
        c.assert_settlement(first, "WITNESSED", "WITNESSED_CHANGE")
        frame, outcome, joined = self.atoms(first.execution_root_id)
        self.assertEqual(joined["frame_atom_id"], schema.atom_id(frame))
        self.assertEqual(joined["outcome_atom_id"], schema.atom_id(outcome))
        for wrong in (None, schema.atom_id(frame), OSError("lost acknowledgement")):
            def lose_ack(*args, wrong=wrong, **kwargs):
                append(*args, **kwargs)
                if isinstance(wrong, Exception):
                    raise wrong
                return wrong

            with self.subTest(ack=wrong), mock.patch.object(store, "append_frame", lose_ack):
                result = c.write()
                self.assertTrue(result.success)
                # Its own separate learner prediction and real write remain valid.
                self.assert_unpaired(result, "WITNESSED_NO_CHANGE")

    def test_rollback_retains_receipt_and_independent_prediction_then_recovers(self):
        c, insert = self.case, store._append

        def fault(con, content, **kwargs):
            aid = insert(con, content, **kwargs)
            if content["kind"] == schema.KIND_FRAME:
                raise OSError("after inserts before commit")
            return aid

        with mock.patch.object(store, "_append", fault):
            result = c.write()
        c.reopen()
        c.assert_settlement(result, "UNFRAMED_OUTCOME", "WITNESSED_CHANGE")
        [outcome] = store.read_atoms(c.shadow)
        self.assertEqual(outcome["kind"], schema.KIND_OUTCOME)
        self.assertEqual(store.read_chain(c.shadow)[0][1], schema.atom_id(outcome))
        c.assert_settlement(c.write(), "WITNESSED", "WITNESSED_NO_CHANGE")

    def test_outcome_transaction_rollback_cannot_redeem_old_frame_on_retry(self):
        c, insert = self.case, store._append

        def rollback_join(con, content, **kwargs):
            aid = insert(con, content, **kwargs)
            if content["kind"] == schema.KIND_JOIN:
                raise OSError("lost before commit")
            return aid

        with mock.patch.object(store, "_append", rollback_join):
            first = c.write()
        row = c.assert_settlement(first, "UNRESOLVED", "WITNESSED_CHANGE")
        self.assertEqual(len(store.read_chain(c.shadow)), 1)
        c.reopen()
        hooks.outcome_from_receipt(row, persisted=True)
        self.assert_unpaired(first, "WITNESSED_CHANGE")
        fresh = c.write()
        c.assert_settlement(fresh, "WITNESSED", "WITNESSED_NO_CHANGE")
        join = self.atoms(fresh.execution_root_id)[-1]
        before = store.read_chain(c.shadow)
        con = store.connect(c.shadow)
        self.addCleanup(con.close)
        self.assertEqual(store.append_join(con, join), schema.atom_id(join))
        self.assertEqual(store.read_chain(c.shadow), before)

    def test_valid_retry_frame_does_not_make_duplicate_frames_unique(self):
        c, root = self.case, identity.new_root_id()
        with mock.patch.object(c.ae, "_record_execution_receipt", return_value=False):
            self.assertTrue(c.write(root).success)
        c.assert_settlement(c.write(root), "CONFLICT", None)
        self.assertEqual([a["kind"] for a in self.atoms(root)], [schema.KIND_FRAME] * 2 + [schema.KIND_OUTCOME])

    def test_nested_frame_failure_is_local_even_when_losses_are_cleared(self):
        c, original, nested = self.case, self.case.wr.workshop_write, []

        def outer(*args, **kwargs):
            with mock.patch.object(c.wr, "workshop_write", original), \
                    mock.patch.object(store, "append_frame", side_effect=OSError("inner only")):
                nested.append(c.write(path="nested.txt"))
            hooks.LOSSES.clear()
            return original(*args, **kwargs)

        with mock.patch.object(c.wr, "workshop_write", outer):
            result = c.write()
        c.assert_settlement(result, "WITNESSED", "WITNESSED_CHANGE")
        c.assert_settlement(nested[0], "UNFRAMED_OUTCOME", "WITNESSED_CHANGE")

    @staticmethod
    def direct_frame(root):
        hooks.frame_before_action(execution_root_id=root, action="workshop_write", tier=0,
                                  params={"path": "future.txt"})

    def test_interleaved_direct_hooks_preserve_both_commits_in_either_receipt_order(self):
        for reverse in (False, True):
            with self.subTest(reverse=reverse):
                roots = [identity.new_root_id(), identity.new_root_id()]
                for root in roots:
                    self.direct_frame(root)
                for root in reversed(roots) if reverse else roots:
                    hooks.outcome_from_receipt(_receipt(root), persisted=True)
                for root in roots:
                    self.assertEqual(projection.project(self.atoms(root))[root]["status"], "WITNESSED")

    def test_direct_hooks_consume_once_including_invalid_disabled_and_unpersisted(self):
        for fault in ("unpersisted", "malformed", "disabled", "lost_frame"):
            with self.subTest(fault=fault):
                root = identity.new_root_id()
                self.direct_frame(root)
                row = _receipt(root)
                duplicate = contextvars.copy_context()
                if fault == "lost_frame":
                    with mock.patch.object(store, "append_frame", side_effect=OSError("absent")):
                        self.direct_frame(root)
                elif fault == "disabled":
                    with mock.patch.dict(os.environ, {hooks.FLAG_ENV: "0"}):
                        hooks.outcome_from_receipt(row, persisted=True)
                elif fault == "malformed":
                    hooks.outcome_from_receipt(dict(row, tier=False), persisted=True)
                else:
                    hooks.outcome_from_receipt(row, persisted=False)
                duplicate.run(hooks.outcome_from_receipt, row, persisted=True)
                self.assertEqual([a["kind"] for a in self.atoms(root)], [schema.KIND_FRAME, schema.KIND_OUTCOME])

    def test_low_level_append_with_no_dispatch_proof_never_joins_or_retrofits(self):
        root = identity.new_root_id()
        self.direct_frame(root)
        row = _receipt(root)
        outcome = schema.outcome_content_from_receipt(
            row, raised=None, envelope=hooks._envelope(root, row["turn_root_id"]),
        )
        result = store.append_outcome(self.case.shadow, outcome, hooks._make_join)
        self.assertEqual(result["status"], "inserted")
        self.assertIsNone(result["join_atom_id"])
        hooks.outcome_from_receipt(row, persisted=True)
        self.assertEqual([a["kind"] for a in self.atoms(root)], [schema.KIND_FRAME, schema.KIND_OUTCOME])

    def test_stored_atom_id_alone_is_not_authority_to_claim_an_abandoned_frame(self):
        root = identity.new_root_id()
        self.direct_frame(root)
        row = _receipt(root)
        hooks.outcome_from_receipt(row, persisted=False)
        [abandoned] = self.atoms(root)
        outcome = schema.outcome_content_from_receipt(
            row, raised=None, envelope=hooks._envelope(root, row["turn_root_id"]),
        )
        result = store.append_outcome(
            self.case.shadow, outcome, hooks._make_join, frame_commit=schema.atom_id(abandoned),
        )
        self.assertEqual(result["status"], "inserted")
        self.assertIsNone(result["join_atom_id"])

    def test_low_level_foreign_commit_cannot_borrow_the_only_frame(self):
        root = identity.new_root_id()
        with mock.patch.object(store, "append_frame", wraps=store.append_frame) as append:
            self.direct_frame(root)
            self.direct_frame(identity.new_root_id())
        row = _receipt(root)
        outcome = schema.outcome_content_from_receipt(
            row, raised=None, envelope=hooks._envelope(root, row["turn_root_id"]),
        )
        result = store.append_outcome(self.case.shadow, outcome, hooks._make_join,
                                      frame_commit=append.call_args.kwargs["commit"])
        self.assertEqual(result["status"], "inserted")
        self.assertIsNone(result["join_atom_id"])
        self.assertEqual(projection.project(self.atoms(root))[root]["status"], "CONFLICT")

    def test_low_level_new_join_without_settlement_cannot_upgrade_a_conflict(self):
        c, root = self.case, identity.new_root_id()
        with mock.patch.object(c.ae, "_record_execution_receipt", return_value=False):
            self.assertTrue(c.write(root).success)
        with mock.patch.object(store, "append_frame", side_effect=OSError("lost")):
            retry = c.write(root)
        self.assert_unpaired(retry)
        frame, outcome = self.atoms(root)
        join, _ = hooks._make_join(frame, schema.atom_id(frame), outcome, schema.atom_id(outcome))
        self.assertIsNotNone(join)
        con = store.connect(c.shadow)
        self.addCleanup(con.close)
        with self.subTest(writer="join"), self.assertRaises(schema.AtomRefused):
            store.append_join(con, join)
        with self.subTest(writer="frame"), self.assertRaises(schema.AtomRefused):
            store.append_frame(c.shadow, lambda commitment: dict(join, recorded_wall_ns=join["recorded_wall_ns"] + 1))
        self.assert_unpaired(retry)

    def test_interrupted_append_return_cannot_leave_an_armed_direct_hook(self):
        root, append = identity.new_root_id(), store.append_frame

        def lost(*args, **kwargs):
            append(*args, **kwargs)
            raise KeyboardInterrupt

        with mock.patch.object(store, "append_frame", lost), self.assertRaises(KeyboardInterrupt):
            self.direct_frame(root)
        hooks.outcome_from_receipt(_receipt(root), persisted=True)
        self.assertEqual([a["kind"] for a in self.atoms(root)], [schema.KIND_FRAME, schema.KIND_OUTCOME])

    def test_cancelled_receipt_cannot_be_retried_with_the_original_or_copied_ack(self):
        c, receipt = self.case, self.case.engine._receipt
        for clone in (lambda item: item, copy.copy, copy.deepcopy):
            root = identity.new_root_id()
            saved = []

            def interrupt(*args, saved=saved, clone=clone, **kwargs):
                saved.append(clone(kwargs["shadow_frame"]))
                raise KeyboardInterrupt

            def substitute(*args, saved=saved, **kwargs):
                kwargs["shadow_frame"] = saved[0]
                return receipt(*args, **kwargs)

            with self.subTest(copy=clone.__name__):
                with mock.patch.object(c.engine, "_receipt", interrupt), self.assertRaises(KeyboardInterrupt):
                    c.write(root)
                with mock.patch.object(store, "append_frame", side_effect=OSError("missing")), \
                        mock.patch.object(c.engine, "_receipt", substitute):
                    self.assert_unpaired(c.write(root))

    def test_an_unreadable_boot_number_or_start_time_is_never_the_same_clock(self):
        """Two unknowns cannot be told apart. The price: there, no real action is witnessed at all."""
        for name, unknown in (("_clock_domain", "mono:node:unknown"), ("_process_instance", f"{os.getpid()}:unknown")):
            with self.subTest(name=name), mock.patch.object(hooks, name, return_value=unknown):
                self.assert_unpaired(self.case.write(path=f"{name}.txt"), "WITNESSED_CHANGE")
