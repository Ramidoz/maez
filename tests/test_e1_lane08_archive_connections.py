"""TEST_ONLY Stage-1 archive regressions. Only disposable SQLite backups are read."""

import copy
import hashlib
import io
import json
import logging
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import ExitStack, closing, redirect_stderr, redirect_stdout
from contextvars import ContextVar
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from core.actions import execution_identity as identity
from core.transitions import hooks, projection, schema, store, witness_inventory
from scripts.experiments import e1_real_transition_replay as replay


class ArchiveConnections(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.tmp = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.source = self.tmp / "source.sqlite"
        self.archive = self.tmp / "sealed #?.sqlite"
        self.stack.enter_context(patch.object(hooks, "LOSSES", {}))
        if hasattr(hooks, "_direct"):
            self.stack.enter_context(
                patch.object(hooks, "_direct", ContextVar("archive_direct", default=None))
            )
        self.stack.enter_context(patch.object(hooks, "_sink", return_value=self.source))
        self.stack.enter_context(patch.object(hooks, "_clock_domain", return_value="mono:fixture"))
        self.stack.enter_context(patch.dict(os.environ, {"MAEZ_PROVENANCE_CLASS": "ordinary_life"}))
        self.addCleanup(store._drop_writer, self.source)

    def frame(self, root):
        hooks.frame_before_action(execution_root_id=root, action="run_shell", tier=0, params={})

    def receive(self, root, *, persisted=True, rc=0):
        row = identity.build_execution_receipt(
            execution_root_id=root,
            action="run_shell",
            params={},
            tier=0,
            authority_decision="permitted",
            execution_started=True,
            execution_completed=True,
            result_status="success",
            returncode=rc,
        )
        if persisted:
            self.assertTrue(
                identity.record_execution_receipt(row, sink_path=self.tmp / "mock.jsonl")
            )
        hooks.outcome_from_receipt(row, persisted=persisted)

    def seal(self):
        store._drop_writer(self.source)
        with (
            closing(sqlite3.connect(self.source.as_uri() + "?mode=ro", uri=True)) as source,
            closing(sqlite3.connect(self.archive)) as archive,
        ):
            source.backup(archive)
        self.assertEqual(list(self.tmp.glob(self.archive.name + "-*")), [])

    def load(self):
        companions = list(self.tmp.glob(self.archive.name + "-*"))
        before = hashlib.sha256(self.archive.read_bytes()).digest()
        try:
            return replay._load_real_transitions(self.archive)
        finally:
            self.assertEqual(hashlib.sha256(self.archive.read_bytes()).digest(), before)
            self.assertEqual(list(self.tmp.glob(self.archive.name + "-*")), companions)

    def test_dropped_receipt_then_dropped_frame_never_reaches_replay(self):
        root = identity.new_root_id()
        self.frame(root)
        self.receive(root, persisted=False)
        with patch.object(store, "append_frame", side_effect=OSError("lost retry frame")):
            self.frame(root)
        self.receive(root)
        self.seal()
        atoms = store.read_atoms(self.source)
        status = projection.project(atoms)[root]["status"]
        # Earlier hooks can mint an indistinguishable positive under this loss.
        self.assertEqual(status, "CONFLICT" if hasattr(hooks, "DispatchFrame") else "WITNESSED")
        self.assertEqual(len(self.load()), 0, f"{status} does not establish a single invocation")

    def disposable_engine(self):
        self.stack.enter_context(
            patch.dict(
                os.environ,
                {
                    "MAEZ_HOME": str(self.tmp),
                    "MAEZ_DATA": str(self.tmp),
                    "MAEZ_TRANSITION_LEARNER_ENABLED": "0",
                    "MAEZ_PLASTIC_BODY_ENABLED": "0",
                    "MAEZ_EXECUTION_RECEIPTS_LOG": str(self.tmp / "native.jsonl"),
                },
            )
        )
        from core import consequence_memory
        from core.actions import action_engine
        from core.self_dev import workshop_runtime

        shop = self.tmp / "workshop"
        shop.mkdir()
        for obj, name, value in (
            (workshop_runtime, "DEFAULT_WORKSHOP_DIR", shop),
            (consequence_memory, "DB_PATH", self.tmp / "consequences.db"),
            (action_engine, "_quality_tracker", Mock()),
            (action_engine, "_trust_tracker", Mock()),
            (action_engine, "PENDING_FILE", self.tmp / "pending.json"),
            (action_engine, "BACKUP_DIR", self.tmp / "backup"),
            (action_engine.action_logger, "handlers", [logging.NullHandler()]),
            (action_engine._covenant_logger, "handlers", [logging.NullHandler()]),
        ):
            self.stack.enter_context(patch.object(obj, name, value))
        # Restore just this module. Clearing the import cache around the
        # engine would detach lazily loaded workspace request contexts.
        name = "core.plastic.transition_learner"
        if name in sys.modules:
            self.addCleanup(sys.modules.__setitem__, name, sys.modules[name])
        else:
            self.addCleanup(sys.modules.pop, name, None)
        sys.modules[name] = SimpleNamespace(
            get_live_transition_learner=None, live_transition_learner_active=lambda: False
        )
        return action_engine.ActionEngine(), shop

    def test_scoped_missing_read_path_is_an_attempt_with_unknown_authority(self):
        engine, shop = self.disposable_engine()
        from core.actions import workspace_lease

        read = Mock(side_effect=AssertionError("must not read"))
        with workspace_lease.request_scope(
            inspection=SimpleNamespace(roots=(shop,), read_text=read)
        ):
            result = engine._execute_action("self_inspect", {"operation": "read"}, "", 0)
        read.assert_not_called()
        self.assertFalse(result.success)
        self.seal()
        root = result.execution_root_id
        atoms = store.read_atoms(self.source)
        self.assertEqual(projection.project(atoms)[root]["status"], "ATTEMPT_RESOLVED")
        self.assertEqual(atoms[1]["authority_decision"], "unknown")
        self.assertEqual(atoms[1]["failure_phase"], "dispatch")
        report, calls = self.replay_cli()
        if hasattr(hooks, "DispatchFrame"):
            self.assertEqual(calls, [("predict", root), ("score", root)])
            self.assertEqual(report["standing_counts"], {"attempt_only": 1})
            self.assertEqual(report["outcome_class_counts"], {"ATTEMPT_ERROR": 1})
        else:
            self.assertEqual(calls, [])

    def test_real_write_retry_scoped_attempt_and_unfinished_dispatch(self):
        engine, shop = self.disposable_engine()
        from core.actions import action_engine, workspace_lease

        def write(path, root=""):
            result = engine._execute_action(
                "workshop_write", {"path": path, "content": "oak"}, "", 0, action_id=root
            )
            self.assertTrue(result.success, result.error)
            self.assertEqual((shop / path).read_bytes(), b"oak")
            return result.execution_root_id

        with identity.bind_turn_root(identity.new_root_id()):
            normal = write("normal")
            with patch.object(action_engine, "_record_execution_receipt", return_value=False):
                lost = write("lost")
            with patch.object(store, "append_frame", side_effect=OSError("lost retry frame")):
                write("lost", lost)
            interrupted = identity.new_root_id()
            with (
                patch.object(engine, "_receipt", side_effect=KeyboardInterrupt),
                self.assertRaises(KeyboardInterrupt),
            ):
                write("interrupted", interrupted)
            with patch.object(store, "append_frame", side_effect=OSError("missing retry")):
                write("interrupted", interrupted)
            with workspace_lease.request_scope(inspection=SimpleNamespace(roots=(shop,))):
                attempt = engine._execute_action("self_inspect", {"operation": "status"}, "", 0)
                self.assertTrue(attempt.success)
            fresh = write("lost")
            with (
                patch.object(engine, "_receipt", side_effect=KeyboardInterrupt),
                self.assertRaises(KeyboardInterrupt),
            ):
                write("pending")

        self.seal()
        atoms = store.read_atoms(self.source)
        projected = projection.project(atoms)
        self.assertEqual(len(projected), 6)
        report, calls = self.replay_cli()
        self.assertEqual(projected[attempt.execution_root_id]["status"], "ATTEMPT_RESOLVED")
        self.assertEqual(projected[normal]["status"], "WITNESSED")
        self.assertEqual(projected[fresh]["status"], "WITNESSED")
        pairs = self.load()
        if hasattr(hooks, "DispatchFrame"):
            self.assertEqual(len(atoms), 14)
            self.assertEqual(
                report["archive"]["excluded_by_reason"], {"missing_join": 2, "unresolved": 1}
            )
            self.assertEqual(report["standing_counts"], {"lived_witnessed": 2, "attempt_only": 1})
            self.assertEqual(
                report["outcome_class_counts"],
                {"WITNESSED_CHANGE": 1, "WITNESSED_NO_CHANGE": 1, "ATTEMPT_SUCCESS": 1},
            )
            self.assertEqual(
                calls,
                [
                    (k, r)
                    for r in (normal, attempt.execution_root_id, fresh)
                    for k in ("predict", "score")
                ],
            )
            self.assertEqual(
                [projected[r]["status"] for r in (lost, interrupted)], ["CONFLICT"] * 2
            )
            self.assertEqual(
                [f["execution_root_id"] for f, _ in pairs],
                [normal, attempt.execution_root_id, fresh],
            )
            self.assertEqual(
                [o["execution_boundary"] for _, o in pairs],
                ["state_transition", "none", "state_transition"],
            )
        else:
            self.assertEqual(calls, [])
            self.assertEqual(len(pairs), 0, "pre-binding dispatch ownership cannot be established")

    def test_sealed_backup_with_one_bad_chain_link_is_refused(self):
        root = identity.new_root_id()
        self.frame(root)
        self.receive(root)
        self.seal()
        with closing(sqlite3.connect(self.archive)) as db:
            db.execute("DROP TRIGGER trg_chain_no_update")
            db.execute("UPDATE chain SET head=? WHERE seq=3", ("a" * 64,))
            db.commit()
        with self.assertRaisesRegex(ValueError, "chain"):
            self.load()

    def test_ambiguous_frame_invalidates_even_an_earlier_stored_join(self):
        root = identity.new_root_id()
        self.frame(root)
        self.receive(root)
        self.frame(root)
        self.seal()
        self.assertEqual(
            projection.project(store.read_atoms(self.source))[root]["status"], "CONFLICT"
        )
        self.assertEqual(len(self.load()), 0)

    def replay_cli(self, *, refused=False):
        calls = []
        report = self.tmp / "report.json"
        before = self.archive.read_bytes()
        process = ("WITNESSED_CHANGE", "WITNESSED_NO_CHANGE", "CHANNEL_SUCCESS", "CHANNEL_FAILURE")
        attempts = ("ATTEMPT_SUCCESS", "ATTEMPT_REFUSED", "ATTEMPT_ERROR")
        probs = dict.fromkeys(process + attempts, 0.5)

        def predict(**params):
            calls.append(("predict", params["execution_root_id"]))
            return SimpleNamespace(marginal_probs=probs, empirical_probs=probs, neural_probs=probs)

        def score(row, **options):
            calls.append(("score", row["execution_root_id"]))
            self.assertFalse(options["allow_non_ordinary"])
            self.assertEqual(row["provenance_class"], "ordinary_life")
            st = row["state_transition"]
            if st and st["target_path_sha256"]:
                self.assertEqual(st["target_path"], "sha256:" + st["target_path_sha256"])
                actual = (
                    "WITNESSED_NO_CHANGE"
                    if st["pre_sha256"] == st["post_sha256"]
                    else "WITNESSED_CHANGE"
                )
            elif row["returncode"] is not None:
                actual = "CHANNEL_SUCCESS" if row["returncode"] == 0 else "CHANNEL_FAILURE"
            elif row["authority_decision"] == "refused":
                actual = "ATTEMPT_REFUSED"
            else:
                actual = "ATTEMPT_SUCCESS" if row["execution_completed"] else "ATTEMPT_ERROR"
            return SimpleNamespace(
                actual_class=actual,
                standing="lived_witnessed" if actual in process else "attempt_only",
            )

        fake = SimpleNamespace(
            predict_before_action=predict,
            record_outcome_and_learn=score,
            calibration_summary=lambda: {},
            format_lived_priors_for_planner=lambda: "",
            close=lambda: None,
        )
        ctor = Mock(return_value=fake)
        module = SimpleNamespace(
            TransitionLearner=ctor, WITNESSED_CLASSES=process, ATTEMPT_CLASSES=attempts
        )
        error = io.StringIO()
        with (
            patch.dict(sys.modules, {"core.plastic.transition_learner": module}),
            patch.object(
                sys, "argv", ["replay", "--archive-db", str(self.archive), "--report", str(report)]
            ),
            redirect_stdout(io.StringIO()),
            redirect_stderr(error),
        ):
            if refused:
                with self.assertRaises(SystemExit) as exc:
                    replay.main()
                self.assertEqual(exc.exception.code, 2)
                self.assertIn("NOT_READY", error.getvalue())
                self.assertFalse(report.exists())
            else:
                with patch.dict(os.environ, {"MAEZ_TRANSITION_LEARNER_ENABLED": "0"}):
                    replay.main()
        self.assertEqual(self.archive.read_bytes(), before)
        if not calls:
            ctor.assert_not_called()
        if not refused:
            result = json.loads(report.read_text())
            self.assertEqual(result["e1_witnessed_readiness"], "NOT_READY")
            self.assertEqual(result["population"], "historical_replay")
            self.assertEqual(result["prospective_scored"], 0)
            return result, calls

    def test_repeat_last_distinguishes_process_failure_from_success_and_no_channel(self):
        for rc in (0, 9, 9, None):
            root = identity.new_root_id()
            self.frame(root)
            self.receive(root, rc=rc)
        self.seal()
        report, calls = self.replay_cli()
        if hooks.PROCEDURE_SHA256 != replay._DISPATCH_PROCEDURE:
            self.assertEqual(calls, [])
            self.assertEqual(report["archive"]["excluded_by_reason"], {"dispatch_unverified": 4})
            return
        self.assertEqual(len(calls), 8)
        self.assertEqual(
            report["outcome_class_counts"],
            {"CHANNEL_SUCCESS": 1, "CHANNEL_FAILURE": 2, "ATTEMPT_SUCCESS": 1},
        )
        self.assertEqual(report["standing_counts"], {"lived_witnessed": 3, "attempt_only": 1})
        self.assertEqual(
            report["top1_by_standing"]["lived_witnessed"]["repeat_last_same_action"], 0.3333
        )

    def test_interleaving_keeps_prediction_and_repeat_last_at_dispatch(self):
        a, b, c, d, e = [identity.new_root_id() for _ in range(5)]
        # Wire fixtures also exercise the consumer on the unmodified pre-binding checkout.
        # Only the separate engine test uses that checkout's actual procedure.
        with patch.object(hooks, "PROCEDURE_SHA256", replay._DISPATCH_PROCEDURE):
            self.frame(a)
            self.frame(b)
            self.receive(b)
            self.receive(a)
            self.frame(c)
            self.receive(c, rc=None)
            self.frame(d)
            self.receive(d)
            self.receive(e)
        self.seal()
        self.assertEqual([f["execution_root_id"] for f, _ in self.load()], [a, b, c, d])
        report, calls = self.replay_cli()
        self.assertEqual(
            calls,
            [
                ("predict", a),
                ("predict", b),
                ("score", b),
                ("score", a),
                ("predict", c),
                ("score", c),
                ("predict", d),
                ("score", d),
            ],
        )
        self.assertEqual(report["archive"]["excluded_by_reason"], {"unframed": 1})
        self.assertEqual(report["standing_counts"], {"lived_witnessed": 3, "attempt_only": 1})
        self.assertIsNone(report["top1_accuracy"])
        metrics = report["top1_by_standing"]
        self.assertEqual(metrics["lived_witnessed"]["repeat_last_same_action"], 0.3333)
        self.assertEqual(metrics["attempt_only"]["repeat_last_same_action"], 0.0)

    def test_old_and_unknown_procedures_preserve_history_without_learning(self):
        for procedure in (
            "e26f126089208db032d05a2a1dcacac0b314becaf3189c97fb6381de1d870e85",
            "49be6620c9446002fc3e1fb18b3f7b74548ada116dc2cc2423904b9cf3544e5c",
            "a" * 64,
        ):
            with patch.object(hooks, "PROCEDURE_SHA256", procedure):
                root = identity.new_root_id()
                self.frame(root)
                self.receive(root)
        self.seal()
        self.assertEqual(
            len(projection.joins_of_class(store.read_atoms(self.source), "witnessed")), 3
        )
        self.assertEqual(len(self.load()), 0)
        report, calls = self.replay_cli()
        self.assertEqual(calls, [])
        self.assertEqual(report["archive"]["excluded_by_reason"], {"dispatch_unverified": 3})
        self.assertIsNone(report["top1_accuracy"])

    def test_nonordinary_and_unknown_process_never_reach_prediction(self):
        with patch.object(hooks, "PROCEDURE_SHA256", replay._DISPATCH_PROCEDURE):
            for provenance in ("test", "research", "shadow", "unknown"):
                with patch.dict(os.environ, {"MAEZ_PROVENANCE_CLASS": provenance}):
                    root = identity.new_root_id()
                    self.frame(root)
                    self.receive(root)
            with patch.object(hooks, "_process_instance", return_value="0:unknown"):
                root = identity.new_root_id()
                self.frame(root)
                self.receive(root)
        self.seal()
        report, calls = self.replay_cli()
        self.assertEqual(calls, [])
        self.assertEqual(report["archive"]["excluded_by_reason"]["provenance"], 4)
        self.assertEqual(sum(report["archive"]["excluded_by_reason"].values()), 5)

    def test_closed_contract_and_frozen_rules_match_the_writer(self):
        self.assertEqual(replay._FIELDS, {k: set(v) for k, v in schema.FIELDS.items()})
        self.assertEqual(replay._INVENTORY, witness_inventory.INVENTORY_SHA256)
        self.assertTrue(witness_inventory.frozen())
        if hasattr(hooks, "DispatchFrame"):
            self.assertEqual(replay._DISPATCH_PROCEDURE, hooks.PROCEDURE_SHA256)

    def test_corrupt_metadata_or_sidecar_refuses_the_whole_backup(self):
        for _ in range(2):
            root = identity.new_root_id()
            self.frame(root)
            self.receive(root)
        self.seal()
        with patch.object(replay, "_INVENTORY_PATH", self.tmp / "mock.jsonl"):
            self.replay_cli(refused=True)
        with (
            patch.object(
                sys,
                "argv",
                [
                    "replay",
                    "--archive-db",
                    str(self.archive),
                    "--report",
                    str(self.archive) + "-wal",
                ],
            ),
            redirect_stderr(io.StringIO()),
            self.assertRaises(SystemExit),
        ):
            replay.main()
        sidecar = Path(str(self.archive) + "-wal")
        self.assertFalse(sidecar.exists())
        with closing(sqlite3.connect(self.archive)) as db:
            db.execute("DROP TRIGGER trg_atoms_no_update")
            db.execute(
                "UPDATE atoms SET execution_root_id=? WHERE rowid=6", (identity.new_root_id(),)
            )
            db.commit()
        with self.assertRaisesRegex(ValueError, "index"):
            self.load()
        self.replay_cli(refused=True)
        sidecar.write_bytes(b"unsealed")
        with self.assertRaisesRegex(ValueError, "sealed"):
            self.load()
        self.assertEqual(sidecar.read_bytes(), b"unsealed")

    def wire_atoms(self):
        """Simulate the pinned wire format. Never claim a synthetic dispatch."""
        with patch.object(hooks, "PROCEDURE_SHA256", replay._DISPATCH_PROCEDURE):
            root = identity.new_root_id()
            self.frame(root)
            self.receive(root)
        store._drop_writer(self.source)
        return store.read_atoms(self.source)

    def reseal(self, atoms):
        # Deliberately hostile *new* archive, including a fresh chain over each edit.
        self.archive = self.tmp / f"{identity.new_root_id()}.sqlite"
        with closing(store.connect(self.archive)) as db:
            db.execute("BEGIN")
            for atom in atoms:
                aid = schema.atom_id(atom)
                key = None
                if atom["kind"] == schema.KIND_JOIN:
                    key = "|".join(
                        atom[k] for k in ("frame_atom_id", "outcome_atom_id", "witness_rule")
                    )
                db.execute(
                    "INSERT INTO atoms VALUES (?,?,?,?,?,?,?,?)",
                    (
                        aid,
                        atom["kind"],
                        atom["execution_root_id"],
                        atom["process_instance"],
                        atom["recorded_mono_ns"],
                        atom.get("source_sha256"),
                        key,
                        schema.canonical(atom).decode(),
                    ),
                )
                seq, head, _ = store._head(db)
                link = hashlib.sha256((head + aid).encode("ascii")).hexdigest()
                db.execute("INSERT INTO chain VALUES (?,?,?,?)", (seq + 1, aid, head, link))
            db.commit()

    def test_rehashed_connection_challenges(self):
        atoms = self.wire_atoms()
        self.reseal(atoms)
        self.assertEqual(len(self.load()), 1)
        for index, mutation, reason in (
            (0, {"semantic_phase": "decision_time"}, "origin"),
            (0, {"tier": False}, "identity"),
            (0, {"execution_fingerprint": "c" * 32}, "identity"),
            (1, {"process_instance": "other:1"}, "identity"),
            (1, {"receipt_turn_root_id": "c" * 32}, "identity"),
            (1, {"receipt_provenance_class": "unknown"}, "provenance"),
            (1, {"receipt_ended_wall": "nan"}, "receipt_time"),
            (1, {"recorded_mono_ns": atoms[0]["recorded_mono_ns"]}, "ordering"),
            (1, {"source_sha256": "short"}, "receipt_reference"),
            (1, {"observed_from": "testimony"}, "origin"),
            (1, {"returncode": False}, "boundary"),
            (1, {"execution_started": 1}, "boundary"),
            (1, {"authority_decision": "unknown"}, "boundary"),
            (1, {"returncode_origin": "absent"}, "boundary"),
            (1, {"execution_boundary": "none"}, "boundary"),
            (1, {"attempt_class": "timed_out"}, "boundary"),
            (1, {"failure_phase": "dispatch"}, "boundary"),
            (1, {"failure_phase": {}}, "boundary"),
            (
                1,
                {"state_transition": {"target_path_sha256": "b" * 64, "post_sha256": "a" * 64}},
                "boundary",
            ),
            (2, {"ordering": {}}, "ordering"),
            (2, {"recorded_mono_ns": atoms[1]["recorded_mono_ns"] - 1}, "ordering"),
            (2, {"procedure_sha256": "1" * 64}, "identity"),
            (2, {"witness_inventory_sha256": witness_inventory.INVENTORY_V1_SHA256}, "inventory"),
            (2, {"witness_inventory_sha256": "e" * 64}, "inventory"),
            (2, {"standing": "attempt_only"}, "standing"),
            (2, {"witness_rule": witness_inventory.RULE_WA}, "standing"),
            (2, {"join_class": "attributed"}, "standing"),
            (
                2,
                {
                    "frame_atom_id": schema.atom_id(atoms[1]),
                    "outcome_atom_id": schema.atom_id(atoms[0]),
                },
                "join_reference",
            ),
        ):
            with self.subTest(index=index, mutation=mutation):
                f, o, j = data = copy.deepcopy(atoms)
                data[index].update(mutation)
                if index != 2:
                    j.update(
                        frame_atom_id=schema.atom_id(f),
                        outcome_atom_id=schema.atom_id(o),
                        ordering=dict(j["ordering"], outcome_mono_ns=o["recorded_mono_ns"]),
                    )
                self.reseal(data)
                self.assertEqual(len(self.load()), 0)
                self.assertEqual(
                    replay._read_archive(self.archive)[1]["excluded_by_reason"], {reason: 1}
                )

    def test_unordered_duplicate_or_orphan_evidence(self):
        f, o, j = self.wire_atoms()
        extra = dict(o, source_sha256="a" * 64)
        for data in (
            [f],
            [o],
            [f, o],
            [f, j],
            [j],
            [f, j, o],
            [f, o, j, extra],
            [f, o, j, dict(j, witness_rule=witness_inventory.RULE_WA)],
        ):
            with self.subTest(kinds=[a["kind"] for a in data]):
                self.reseal(data)
                self.assertEqual(len(self.load()), 0)
        self.reseal(
            [dict(f, evidence_commitment=dict(f["evidence_commitment"], chain_seq=True)), o, j]
        )
        with self.assertRaisesRegex(ValueError, "commitment"):
            self.load()
        self.reseal([dict(f, unexpected="field"), o, j])
        with self.assertRaisesRegex(ValueError, "schema"):
            self.load()

    def test_reused_receipt_and_multiple_join_references_invalidate_both_roots(self):
        atoms = self.wire_atoms()
        with patch.object(hooks, "PROCEDURE_SHA256", replay._DISPATCH_PROCEDURE):
            root = identity.new_root_id()
            self.frame(root)
            self.receive(root)
        store._drop_writer(self.source)
        f, o, j = store.read_atoms(self.source)[3:]
        duplicate = dict(o, source_sha256=atoms[1]["source_sha256"])
        for outcome, oid in [(duplicate, schema.atom_id(duplicate)), (o, schema.atom_id(atoms[1]))]:
            with self.subTest(duplicate=outcome is duplicate):
                data = atoms + [f, outcome, dict(j, outcome_atom_id=oid)]
                self.reseal(data)
                self.assertEqual(len(self.load()), 0)
                report, calls = self.replay_cli()
                self.assertEqual(calls, [])
                self.assertEqual(sum(report["archive"]["excluded_by_reason"].values()), 2)

    def test_no_standing_change_on_readmission_and_no_fabricated_live_timeout(self):
        f, o, j = self.wire_atoms()
        attempt = dict(o, returncode=None, returncode_origin="absent", execution_boundary="none")
        self.reseal([f, attempt, dict(j, outcome_atom_id=schema.atom_id(attempt))])
        self.assertEqual(len(self.load()), 0)
        timeout = dict(
            attempt,
            execution_completed=False,
            result_status="runtime_error",
            failure_phase="runtime",
            attempt_class="timed_out",
            execution_boundary="process_timeout",
            raised_exception={
                "class": "subprocess.TimeoutExpired",
                "cause_class": None,
                "origin": "os_process_channel_timeout",
                "timeout_family": True,
            },
        )
        data = [f, timeout, dict(j, outcome_atom_id=schema.atom_id(timeout))]
        self.reseal(data)
        self.assertEqual(projection.project(data)[f["execution_root_id"]]["status"], "WITNESSED")
        self.assertEqual(len(self.load()), 1)
        report, calls = self.replay_cli()
        self.assertEqual(calls, [])
        self.assertEqual(report["archive"]["admitted_by_standing"], {"lived_witnessed": 1})
        self.assertEqual(report["unscored"], {"timeout_requires_live_exception": 1})

    def test_phase_completion_and_authority_must_agree_before_replay(self):
        f, o, j = self.wire_atoms()
        j.update(
            witness_rule=witness_inventory.RULE_WA,
            join_class="attempt_outcome",
            standing="attempt_only",
        )
        refusal = dict(
            o,
            authority_decision="refused",
            execution_boundary="none",
            result_status="authority_refused",
            failure_phase="authority",
            attempt_class="refused_in_handler",
        )
        dispatch = dict(
            o,
            execution_started=False,
            execution_completed=False,
            result_status="input_error",
            execution_boundary="none",
            failure_phase="dispatch",
            attempt_class="not_started_other",
        )
        for outcome in [refusal, dict(refusal, execution_completed=False), dispatch]:
            with self.subTest(
                status=outcome["result_status"], completed=outcome["execution_completed"]
            ):
                data = [f, outcome, dict(j, outcome_atom_id=schema.atom_id(outcome))]
                self.reseal(data)
                # The immutable projection is WA even on contradictory authority facts.
                self.assertEqual(
                    projection.project(data)[f["execution_root_id"]]["status"], "ATTEMPT_RESOLVED"
                )
                self.assertEqual(len(self.load()), 0)
        clean = dict(
            refusal, execution_completed=False, returncode=None, returncode_origin="absent"
        )
        self.reseal([f, clean, dict(j, outcome_atom_id=schema.atom_id(clean))])
        report, calls = self.replay_cli()
        self.assertEqual(len(calls), 2)
        self.assertEqual(report["outcome_class_counts"], {"ATTEMPT_REFUSED": 1})

    def test_rehashed_unusable_identity_never_enters_prediction(self):
        atoms = self.wire_atoms()
        for mutation in (
            {"process_instance": "bogus"},
            {"clock_domain": "unknown:boot"},
            {"clock_domain": "mono:unknown"},
            {"action": " "},
            {"tier": 2**63},
        ):
            with self.subTest(mutation=mutation):
                f, o, j = copy.deepcopy(atoms)
                for atom in (f, o, j):
                    atom.update({k: v for k, v in mutation.items() if k in atom})
                j.update(frame_atom_id=schema.atom_id(f), outcome_atom_id=schema.atom_id(o))
                self.reseal([f, o, j])
                self.assertEqual(len(self.load()), 0)

    def test_legacy_v1_join_is_preserved_but_cannot_gain_dispatch_proof(self):
        with patch.object(hooks, "PROCEDURE_SHA256", "b" * 64):
            root = identity.new_root_id()
            self.frame(root)
            self.receive(root)
        store._drop_writer(self.source)
        data = store.read_atoms(self.source)
        data[2]["witness_inventory_sha256"] = witness_inventory.INVENTORY_V1_SHA256
        self.assertEqual(projection.project(data)[root]["status"], "WITNESSED")
        self.reseal(data)
        report, calls = self.replay_cli()
        self.assertEqual(calls, [])
        self.assertEqual(report["archive"]["excluded_by_reason"], {"dispatch_unverified": 1})

    def test_armed_environment_is_refused_without_instantiating_a_learner(self):
        self.reseal(self.wire_atoms())
        with patch.object(replay, "strict_env_flag", return_value=True):
            self.replay_cli(refused=True)
