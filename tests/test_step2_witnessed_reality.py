# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Step 2 ("Witnessed Reality") TDD suite.

Verifies:
1. Substrate-minted OS-boundary witnessing (ZERO hardcoded tool-name allowlists):
   - ProcessChannelWitness & FileTransitionWitness sealing and validation
   - workshop_write (create/identical/modify) and workshop_exec (ok/fail/timeout/cancel)
   - Arbitrary future action using OS witnesses automatically gets lived_witnessed
   - Plain string returns / non-process exceptions stay attempt_only
   - Historical V1 transition_shadow atoms replay cleanly alongside V2 substrate atoms
2. TransitionLearner causal clock, isolated Ruling #2 neural heads, timeout parity,
   shadow-first prompt default (MAEZ_LIVED_PRIORS_IN_PROMPT default OFF), and non-silent hook losses.
3. ConsequenceRecallRanker persistent content-light shadow telemetry & presence integration.
4. IntakeShadow / IntakeFaculty Locked Decision #1 verbatim offer delivery (hash-only on disk),
   commitment_response agreement comparator, timeout status, fsync durability, and review CLI.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class TestOSWitnessSubstrate(unittest.TestCase):
    def test_process_and_file_witness_sealing_and_validation(self):
        from core.actions.os_witness import (
            FileTransitionWitness,
            ProcessChannelWitness,
            is_sealed_file_witness,
            is_sealed_process_witness,
        )

        cp = subprocess.CompletedProcess(["echo", "hi"], 0, "hi\n", "")
        pw = ProcessChannelWitness.from_completed_process(cp, substrate="subprocess.run")
        self.assertTrue(is_sealed_process_witness(pw))
        self.assertEqual(pw.returncode, 0)
        self.assertFalse(pw.timed_out)
        self.assertEqual(pw.to_channel_dict(), {"returncode": 0, "stdout": "hi\n", "stderr": ""})

        # Unsealed plain dict MUST NOT pass sealed check.
        self.assertFalse(is_sealed_process_witness({"returncode": 0, "stdout": "", "stderr": ""}))
        self.assertFalse(is_sealed_process_witness(None))

        # Timeout witness must carry returncode=None and timed_out=True.
        tw = ProcessChannelWitness.from_timeout(
            subprocess.TimeoutExpired(["sleep", "5"], 1),
            stdout="partial",
            stderr="killed",
            substrate="bwrap",
        )
        self.assertTrue(is_sealed_process_witness(tw))
        self.assertTrue(tw.timed_out)
        self.assertIsNone(tw.returncode)

        # File witness validates strict 64-hex SHA-256 hashes.
        h_post = _sha256("hello")
        h_pre = _sha256("old")
        fw = FileTransitionWitness.mint(
            target_path="/tmp/demo.txt",
            pre_sha256=h_pre,
            post_sha256=h_post,
            substrate="workshop_write",
        )
        self.assertTrue(is_sealed_file_witness(fw))
        self.assertEqual(
            fw.to_receipt_dict(),
            {"target_path": "/tmp/demo.txt", "pre_sha256": h_pre, "post_sha256": h_post},
        )
        self.assertFalse(is_sealed_file_witness({"target_path": "/tmp/x", "pre_sha256": None, "post_sha256": h_post}))

        # Newly created file (pre_sha256=None) is valid.
        fw_new = FileTransitionWitness.mint(
            target_path="/tmp/new.txt", pre_sha256=None, post_sha256=h_post
        )
        self.assertTrue(is_sealed_file_witness(fw_new))

        # Invalid short/non-hex hashes must raise ValueError.
        for bad_post in ("", "ab", "z" * 64, None):
            with self.assertRaises(ValueError):
                FileTransitionWitness.mint(target_path="/tmp/x", pre_sha256=None, post_sha256=bad_post)  # type: ignore[arg-type]
        for bad_pre in ("", "short", "g" * 64):
            with self.assertRaises(ValueError):
                FileTransitionWitness.mint(target_path="/tmp/x", pre_sha256=bad_pre, post_sha256=h_post)


class TestSubstrateWitnessEndToEnd(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory(prefix="step2_e2e_")
        self.addCleanup(td.cleanup)
        self.td = Path(td.name)
        self.shadow_db = self.td / "transition_shadow.db"
        self.tl_db = self.td / "transition_learner.db"
        self.tl_ckpt = self.td / "transition_neural.pt"
        self.receipts = self.td / "execution_receipts.jsonl"
        self.workshop_dir = self.td / "workshop"
        self.workshop_dir.mkdir(parents=True, exist_ok=True)

        from core import consequence_memory as _cm
        from core.actions import action_engine as _ae
        from core.plastic.transition_learner import TransitionLearner
        from core.self_dev import workshop_runtime as _wr
        from core.transitions import hooks as hk
        from core.transitions import store as st

        self._ae = _ae
        self._wr = _wr
        self._hk = hk
        self._st = st
        self.learner = TransitionLearner(db_path=self.tl_db, neural_ckpt_path=self.tl_ckpt)
        self.addCleanup(self.learner.close)

        patches = [
            mock.patch.dict(
                os.environ,
                {
                    "MAEZ_EXECUTION_RECEIPTS_LOG": str(self.receipts),
                    "MAEZ_PROVENANCE_CLASS": "ordinary_life",
                    hk.FLAG_ENV: "1",
                    st.DB_PATH_ENV: str(self.td / "unused.db"),
                    "MAEZ_TRANSITION_LEARNER_ENABLED": "1",
                },
            ),
            mock.patch.object(st, "_LIVE_SINK", self.shadow_db),
            mock.patch.object(_cm, "DB_PATH", self.td / "cm.db"),
            mock.patch.object(_ae, "_quality_tracker", mock.MagicMock()),
            mock.patch.object(_ae, "_trust_tracker", mock.MagicMock()),
            mock.patch.object(_ae.action_logger, "handlers", [logging.FileHandler(self.td / "actions.log")]),
            mock.patch.object(_ae._covenant_logger, "handlers", [logging.FileHandler(self.td / "covenant.log")]),
            mock.patch.object(_ae.ActionEngine, "_s7_invocation_gate", lambda *a, **k: None),
            mock.patch.object(_wr, "DEFAULT_WORKSHOP_DIR", self.workshop_dir),
            mock.patch("core.plastic.transition_learner.get_live_transition_learner", return_value=self.learner),
            mock.patch("core.plastic.senses.sense_body", return_value=SimpleNamespace(to_vector=lambda: [0.0] * 12)),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(lambda: [h.close() for h in _ae.action_logger.handlers + _ae._covenant_logger.handlers])
        hk.LOSSES.clear()
        self.engine = _ae.ActionEngine()

    def _shadow_standing(self, root_id: str) -> tuple[str, str, str]:
        from core.transitions import projection as pj
        from core.transitions import schema as sc

        atoms = self._st.read_atoms(self.shadow_db)
        proj = pj.project(atoms, self._hk._process_instance())[root_id]
        (join,) = [a for a in atoms if a["kind"] == sc.KIND_JOIN and a["execution_root_id"] == root_id]
        (outcome,) = [a for a in atoms if a["kind"] == sc.KIND_OUTCOME and a["execution_root_id"] == root_id]
        return proj["status"], join["standing"], outcome["execution_boundary"]

    def test_workshop_write_is_mechanically_witnessed_without_hardcoded_allowlist(self):
        # 1. Create new file -> WITNESSED_CHANGE (pre_sha256=None -> post_sha256=64-hex)
        r1 = self.engine.workshop_write("notes/a.txt", "hello world\n")
        self.assertTrue(r1.success, r1.error)
        self.assertEqual(self._shadow_standing(r1.execution_root_id), ("WITNESSED", "lived_witnessed", "state_transition"))

        # 2. Identical overwrite -> WITNESSED_NO_CHANGE
        r2 = self.engine.workshop_write("notes/a.txt", "hello world\n")
        self.assertTrue(r2.success, r2.error)
        self.assertEqual(self._shadow_standing(r2.execution_root_id), ("WITNESSED", "lived_witnessed", "state_transition"))

        # 3. Modified overwrite -> WITNESSED_CHANGE
        r3 = self.engine.workshop_write("notes/a.txt", "updated content\n")
        self.assertTrue(r3.success, r3.error)
        self.assertEqual(self._shadow_standing(r3.execution_root_id), ("WITNESSED", "lived_witnessed", "state_transition"))

        # Check TransitionLearner scores directly (zero exclusions, 3 lived_witnessed!)
        cal = self.learner.calibration_summary()
        self.assertEqual(cal["exclusions"], {})
        self.assertEqual(cal["lived_witnessed"]["count"], 3)
        rows = self.learner._conn().execute(
            "SELECT actual_class, standing FROM scores ORDER BY seq ASC"
        ).fetchall()
        self.assertEqual(
            rows,
            [
                ("WITNESSED_CHANGE", "lived_witnessed"),
                ("WITNESSED_NO_CHANGE", "lived_witnessed"),
                ("WITNESSED_CHANGE", "lived_witnessed"),
            ],
        )

    def test_workshop_exec_ok_fail_timeout_and_cancel_witness_standing(self):
        from core.actions.os_witness import ProcessChannelWitness
        from core.self_dev.workshop_runtime import ExecResult

        # 1. Exit 0 -> CHANNEL_SUCCESS / lived_witnessed
        pw_ok = ProcessChannelWitness.from_completed_process(
            subprocess.CompletedProcess(["python3"], 0, "42\n", ""), substrate="workshop_bwrap"
        )
        res_ok = ExecResult(ok=True, returncode=0, stdout="42\n", stderr="", timed_out=False, cancelled=False, duration_ms=5.0, truncated=False, witness=pw_ok)
        with mock.patch.object(self._wr, "workshop_exec", return_value=res_ok):
            r_ok = self.engine.workshop_exec(command="python3 -c 'print(42)'")
        self.assertTrue(r_ok.success)
        self.assertEqual(r_ok.returncode, 0)
        self.assertEqual(self._shadow_standing(r_ok.execution_root_id), ("WITNESSED", "lived_witnessed", "process_returncode"))

        # 2. Non-zero exit -> CHANNEL_FAILURE / lived_witnessed (and still ActionResult(success=False))
        pw_fail = ProcessChannelWitness.from_completed_process(
            subprocess.CompletedProcess(["python3"], 2, "", "ZeroDivisionError"), substrate="workshop_bwrap"
        )
        res_fail = ExecResult(ok=False, returncode=2, stdout="", stderr="ZeroDivisionError", timed_out=False, cancelled=False, duration_ms=5.0, truncated=False, witness=pw_fail)
        with mock.patch.object(self._wr, "workshop_exec", return_value=res_fail):
            r_fail = self.engine.workshop_exec(command="python3 -c '1/0'")
        self.assertFalse(r_fail.success)
        self.assertEqual(r_fail.returncode, 2)
        self.assertEqual(self._shadow_standing(r_fail.execution_root_id), ("WITNESSED", "lived_witnessed", "process_returncode"))

        # 3. Timeout -> CHANNEL_FAILURE / lived_witnessed with execution_boundary="process_timeout" and returncode=None
        pw_to = ProcessChannelWitness.from_timeout(
            subprocess.TimeoutExpired(["bwrap"], 1), stdout="", stderr="", substrate="workshop_bwrap"
        )
        res_to = ExecResult(ok=False, returncode=-9, stdout="", stderr="", timed_out=True, cancelled=False, duration_ms=1001.0, truncated=False, witness=pw_to)
        with mock.patch.object(self._wr, "workshop_exec", return_value=res_to):
            r_to = self.engine.workshop_exec(command="sleep 10", timeout_s=1)
        self.assertFalse(r_to.success)
        self.assertIsNone(r_to.returncode)
        self.assertEqual(self._shadow_standing(r_to.execution_root_id), ("WITNESSED", "lived_witnessed", "process_timeout"))

        # 4. Cancelled -> attempt_only (no witness minted on cancellation)
        res_cancel = ExecResult(ok=False, returncode=-9, stdout="", stderr="", timed_out=False, cancelled=True, duration_ms=20.0, truncated=False, witness=None)
        with mock.patch.object(self._wr, "workshop_exec", return_value=res_cancel):
            r_cancel = self.engine.workshop_exec(command="sleep 10")
        self.assertFalse(r_cancel.success)
        self.assertEqual(self._shadow_standing(r_cancel.execution_root_id), ("ATTEMPT_RESOLVED", "attempt_only", "none"))

        rows = self.learner._conn().execute(
            "SELECT actual_class, standing FROM scores ORDER BY seq ASC"
        ).fetchall()
        self.assertEqual(
            rows,
            [
                ("CHANNEL_SUCCESS", "lived_witnessed"),
                ("CHANNEL_FAILURE", "lived_witnessed"),
                ("CHANNEL_FAILURE", "lived_witnessed"),
                ("ATTEMPT_ERROR", "attempt_only"),
            ],
        )

    def test_arbitrary_future_tool_using_os_witness_is_auto_witnessed_zero_allowlist(self):
        from core.actions.action_engine import ExecutionOutput
        from core.actions.os_witness import FileTransitionWitness, ProcessChannelWitness

        def _do_brand_new_acquired_runner(self_ae):
            pw = ProcessChannelWitness.from_completed_process(
                subprocess.CompletedProcess(["my-tool"], 0, "done", ""), substrate="future_runner"
            )
            return ExecutionOutput("done", channel=pw)

        def _do_brand_new_acquired_writer(self_ae):
            fw = FileTransitionWitness.mint(
                target_path="/tmp/future_artifact.json",
                pre_sha256=None,
                post_sha256=_sha256("{}"),
                substrate="future_writer",
            )
            return ExecutionOutput("wrote", state_transition=fw)

        def _do_plain_text_tool(self_ae):
            return "just a string, no OS boundary crossed"

        with mock.patch.object(self._ae.ActionEngine, "_do_brand_new_acquired_runner", _do_brand_new_acquired_runner, create=True), \
                mock.patch.object(self._ae.ActionEngine, "_do_brand_new_acquired_writer", _do_brand_new_acquired_writer, create=True), \
                mock.patch.object(self._ae.ActionEngine, "_do_plain_text_tool", _do_plain_text_tool, create=True):
            r_proc = self.engine._execute_action("brand_new_acquired_runner", {}, "r", tier=0)
            r_file = self.engine._execute_action("brand_new_acquired_writer", {}, "r", tier=0)
            r_plain = self.engine._execute_action("plain_text_tool", {}, "r", tier=0)

        self.assertEqual(self._shadow_standing(r_proc.execution_root_id), ("WITNESSED", "lived_witnessed", "process_returncode"))
        self.assertEqual(self._shadow_standing(r_file.execution_root_id), ("WITNESSED", "lived_witnessed", "state_transition"))
        self.assertEqual(self._shadow_standing(r_plain.execution_root_id), ("ATTEMPT_RESOLVED", "attempt_only", "none"))
        self.assertEqual(self.learner.calibration_summary()["lived_witnessed"]["count"], 2)
        self.assertEqual(self.learner.calibration_summary()["attempt_only"]["count"], 1)

    def test_slow_pre_execution_hooks_do_not_trigger_false_retrospective_exclusion(self):
        """Regression for the live 47.5% data-loss bug: >5ms pre-action hook must NOT disqualify valid prediction."""
        real_predict = self.learner.predict_before_action

        def slow_predict(*a, **kw):
            time.sleep(0.025)  # 25ms > old 5ms tolerance
            return real_predict(*a, **kw)

        with mock.patch.object(self.learner, "predict_before_action", side_effect=slow_predict):
            r = self.engine.workshop_write("notes/slow.txt", "ok")
        self.assertTrue(r.success, r.error)
        cal = self.learner.calibration_summary()
        self.assertEqual(cal["exclusions"].get("retrospective_prediction", 0), 0)
        self.assertEqual(cal["lived_witnessed"]["count"], 1)

    def test_historical_v1_atoms_replay_cleanly_alongside_v2_substrate_atoms(self):
        from core.actions.execution_identity import build_execution_receipt
        from core.transitions import projection as pj
        from core.transitions import schema as sc
        from core.transitions import witness_inventory as wi

        # Build a historical V1 attempt_only triple stamped with INVENTORY_V1_SHA256.
        r_old = "a" * 32
        env_base = {
            "schema_version": sc.SCHEMA_VERSION,
            "producer": sc.PRODUCER,
            "procedure_sha256": self._hk.PROCEDURE_SHA256,
            "provenance_class": "ordinary_life",
            "execution_root_id": r_old,
            "turn_root_id": "unknown",
            "clock_domain": "mono:test:boot1",
            "process_instance": "123:456",
        }
        f_old = dict(
            env_base,
            kind=sc.KIND_FRAME,
            recorded_wall_ns=1000,
            recorded_mono_ns=1000,
            action="workshop_exec",
            tier=0,
            execution_fingerprint="fp-old",
            frame_site=sc.FRAME_SITE,
            semantic_phase=sc.SEMANTIC_PHASE,
            evidence_commitment={
                "eligibility": sc.ELIGIBILITY,
                "chain_seq": 0,
                "chain_head_sha256": sc.CHAIN_GENESIS,
                "last_atom_id": None,
                "ineligible_sources": list(sc.INELIGIBLE_SOURCES),
            },
            predictions=[],
        )
        row_old = build_execution_receipt(
            execution_root_id=r_old,
            action="workshop_exec",
            params={},
            tier=0,
            authority_decision="permitted",
            execution_started=True,
            execution_completed=True,
            result_status="success",
            output="ok",
            returncode=None,
            started_at=100.0,
            ended_at=101.0,
        )
        # Match fingerprint to row_old
        f_old["execution_fingerprint"] = row_old["execution_fingerprint"]
        o_old = sc.outcome_content_from_receipt(
            row_old,
            raised=None,
            envelope=dict(env_base, recorded_wall_ns=2000, recorded_mono_ns=2000),
        )
        j_old = dict(
            env_base,
            kind=sc.KIND_JOIN,
            recorded_wall_ns=3000,
            recorded_mono_ns=3000,
            frame_atom_id=sc.atom_id(f_old),
            outcome_atom_id=sc.atom_id(o_old),
            join_class=sc.JOIN_ATTEMPT,
            witness_rule=wi.RULE_WA,
            witness_inventory_sha256=wi.INVENTORY_V1_SHA256,
            ordering={"frame_mono_ns": 1000, "outcome_mono_ns": 2000, "basis": "same_process_monotonic"},
            standing="attempt_only",
        )
        proj = pj.project([f_old, o_old, j_old], "123:456")
        self.assertEqual(proj[r_old]["status"], "ATTEMPT_RESOLVED", proj[r_old])

        # Forged unknown inventory hash must STILL project to CONFLICT!
        j_forged = dict(j_old, witness_inventory_sha256="f" * 64)
        proj_bad = pj.project([f_old, o_old, j_forged], "123:456")
        self.assertEqual(proj_bad[r_old]["status"], "CONFLICT")


class TestTransitionLearnerRuling2AndShadow(unittest.TestCase):
    def test_lived_priors_prompt_defaults_off_unless_explicitly_opted_in(self):
        from core.plastic.transition_learner import lived_priors_prompt_enabled

        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("MAEZ_LIVED_PRIORS_IN_PROMPT", None)
            self.assertFalse(lived_priors_prompt_enabled())
        with mock.patch.dict(os.environ, {"MAEZ_LIVED_PRIORS_IN_PROMPT": "1"}):
            self.assertTrue(lived_priors_prompt_enabled())
        with mock.patch.dict(os.environ, {"MAEZ_LIVED_PRIORS_IN_PROMPT": "0"}):
            self.assertFalse(lived_priors_prompt_enabled())

    def test_neural_heads_have_zero_shared_parameters_between_witnessed_and_attempt(self):
        from core.plastic.transition_learner import TransitionLearner

        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "tl.db"
            ckpt = Path(tmp) / "tn.pt"
            tl = TransitionLearner(db_path=db, neural_ckpt_path=ckpt)
            try:
                w_before = {k: v.detach().clone() for k, v in tl._witnessed_net.state_dict().items()}
                a_before = {k: v.detach().clone() for k, v in tl._attempt_net.state_dict().items()}

                # Train ONLY on attempt_only outcomes -> witnessed_net MUST remain bit-for-bit identical!
                for i in range(10):
                    r = f"att-{i}"
                    tl.predict_before_action(execution_root_id=r, action="body_probe", tier=0)
                    tl.record_outcome_and_learn(
                        {
                            "execution_root_id": r,
                            "action": "body_probe",
                            "tier": 0,
                            "provenance_class": "ordinary_life",
                            "authority_decision": "permitted",
                            "execution_started": True,
                            "execution_completed": True,
                            "result_status": "success",
                            "duration_ms": 5.0,
                            "returncode": None,
                            "state_transition": None,
                        }
                    )
                for k, v in tl._witnessed_net.state_dict().items():
                    self.assertTrue(v.equal(w_before[k]), f"witnessed_net.{k} mutated by attempt_only!")
                self.assertTrue(
                    any(not v.equal(a_before[k]) for k, v in tl._attempt_net.state_dict().items())
                )

                a_mid = {k: v.detach().clone() for k, v in tl._attempt_net.state_dict().items()}

                # Train ONLY on lived_witnessed outcomes -> attempt_net MUST remain bit-for-bit identical!
                for i in range(10):
                    r = f"wit-{i}"
                    tl.predict_before_action(execution_root_id=r, action="workshop_exec", tier=0)
                    tl.record_outcome_and_learn(
                        {
                            "execution_root_id": r,
                            "action": "workshop_exec",
                            "tier": 0,
                            "provenance_class": "ordinary_life",
                            "authority_decision": "permitted",
                            "execution_started": True,
                            "execution_completed": True,
                            "result_status": "success",
                            "duration_ms": 15.0,
                            "returncode": 0,
                            "state_transition": None,
                        }
                    )
                for k, v in tl._attempt_net.state_dict().items():
                    self.assertTrue(v.equal(a_mid[k]), f"attempt_net.{k} mutated by lived_witnessed!")
                # And witnessed_net DID update!
                self.assertTrue(
                    any(not v.equal(w_before[k]) for k, v in tl._witnessed_net.state_dict().items())
                )
            finally:
                tl.close()

            # Deterministic rebuild from DB reproduces exact state for both isolated heads!
            ckpt.unlink()
            rebuilt = TransitionLearner(db_path=db, neural_ckpt_path=ckpt)
            try:
                self.assertEqual(rebuilt.calibration_summary()["lived_witnessed"]["count"], 10)
                self.assertEqual(rebuilt.calibration_summary()["attempt_only"]["count"], 10)
            finally:
                rebuilt.close()


class TestRecallRankerShadowPersistence(unittest.TestCase):
    def test_shadow_telemetry_persists_content_light_and_surfaces_in_presence(self):
        from core.infra.presence import PresencePublisher, read_presence
        from core.plastic import recall_ranker as rr

        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            shadow_log = td / "recall_ranker_shadow.jsonl"
            ranker = rr.ConsequenceRecallRanker(
                db_path=td / "ru.db",
                checkpoint_path=td / "ru.pt",
                shadow_log_path=shadow_log,
            )
            cands = [
                {"id": "m1", "content": "SECRET_PRIVATE_MEMORY_A", "distance": 0.2, "metadata": {"source": "chat"}},
                {"id": "m2", "content": "SECRET_PRIVATE_MEMORY_B", "distance": 0.1, "metadata": {"source": "chat"}},
            ]
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("MAEZ_RECALL_RANKER_LIVE", None)
                out = ranker.rank_candidates(query="SECRET_QUERY_TEXT", candidates=cands)
            self.assertEqual([m["id"] for m in out], ["m1", "m2"])
            self.assertTrue(shadow_log.exists())
            raw = shadow_log.read_text(encoding="utf-8")
            self.assertNotIn("SECRET_PRIVATE_MEMORY", raw)
            self.assertNotIn("SECRET_QUERY_TEXT", raw)
            self.assertNotIn("reward", raw.lower())
            rec = json.loads(raw.splitlines()[-1])
            self.assertEqual(rec["mode"], "shadow")
            self.assertEqual(rec["shadow_calls"], 1)
            self.assertEqual(rec["candidate_count"], 2)

            # Presence integration: count/mode-only when live ranker provides shadow summary.
            with mock.patch.object(rr, "_LIVE_RANKER", ranker):
                ss = rr.recall_shadow_summary()
            self.assertEqual(ss["recall_mode"], "shadow")
            self.assertEqual(ss["recall_shadow_calls"], 1)

            # Minimal legacy stub (no mode/shadow keys) returns None so existing presence tests stay untouched.
            with mock.patch.object(rr, "_LIVE_RANKER", SimpleNamespace(status_summary=lambda: {"total_updates": 21})):
                self.assertIsNone(rr.recall_shadow_summary())

            from core.infra import presence as _pres

            snap_file = td / "presence_snapshot.json"
            with mock.patch.object(_pres, "snapshot_path", return_value=snap_file):
                pub = PresencePublisher()
                pub.publish(
                    cycle_count=1,
                    stage="cycle_sleep",
                    sensory={},
                    regulator={"target_cycle_s": 12.0},
                    jobs=[],
                    learning=dict(
                        attention_updates=1,
                        recall_updates=0,
                        recent_wake_posture="quiet",
                        **ss,
                    ),
                    now=1000.0,
                )
                snap = read_presence(now=1000.0)
                self.assertEqual(snap["learning"]["recall_mode"], "shadow")
                self.assertEqual(snap["learning"]["recall_shadow_calls"], 1)


class TestIntakeShadowFidelityAndReview(unittest.TestCase):
    def test_verbatim_offer_sent_to_judge_while_disk_telemetry_logs_hash_only(self):
        from core.cognition import intake_shadow as sh
        from core.cognition.intake_faculty import FakeIntakeBackend, IntakeRead
        from core.search.search_commitment import OfferReceipt

        offer = OfferReceipt(
            action_type="web_search",
            stakes="low_read",
            offered_query="SUPER_SECRET_VERBATIM_OFFER_QUERY",
            created_ts=1.0,
            ttl_seconds=300.0,
            ttl_turns=3,
            requires_confirmation=True,
            confirmation_mode="clear_yes_ok",
            executor="searxng",
            egress_class="sovereign_local_search",
        )

        class _Ctrl:
            def get_search_offer(self, channel, chat_id):
                return offer

            def has_awaiting_card(self, channel, chat_id):
                return False

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "intake_shadow.jsonl"
            backend = FakeIntakeBackend(
                default=IntakeRead(
                    turn_kind="commitment_response",
                    stance="yes",
                    boundary_signal="none",
                    needs="search",
                    referent_kind="pending_offer",
                    confidence=0.9,
                )
            )
            worker = sh.IntakeShadow(backend, path, maxsize=4, debug=False)
            worker.start()
            self.addCleanup(worker.stop)
            sh.set_shadow_singleton(worker)
            self.addCleanup(sh.reset_shadow_singleton)

            with mock.patch.dict(os.environ, {"MAEZ_INTAKE_FACULTY_SHADOW": "1"}):
                res = sh.observe_owner_turn(
                    "go ahead",
                    surface="telegram_surface",
                    chat_id="c1",
                    controller=_Ctrl(),
                    memory=None,
                )
            self.assertEqual(res, "enqueued")

            deadline = time.time() + 2.0
            while time.time() < deadline and not path.exists():
                time.sleep(0.02)

            # 1. Judge backend received VERBATIM offered_query (Locked Decision #1)!
            self.assertEqual(len(backend.calls), 1)
            seen_offer = backend.calls[0][1]["pending_offer"]
            self.assertEqual(seen_offer["offered_query"], "SUPER_SECRET_VERBATIM_OFFER_QUERY")

            # 2. Disk telemetry logged ONLY offered_query_hash, ZERO raw query text!
            raw = path.read_text(encoding="utf-8")
            self.assertNotIn("SUPER_SECRET_VERBATIM_OFFER_QUERY", raw)
            rec = json.loads(raw.splitlines()[-1])
            self.assertIn("offered_query_hash", rec["pending_offer"])
            self.assertEqual(rec["pending_offer"]["offered_query_hash"], sh._hash("SUPER_SECRET_VERBATIM_OFFER_QUERY"))

    def test_agreement_comparator_handles_commitment_response_no_cleanly(self):
        from core.cognition import intake_shadow as sh
        from core.cognition.intake_faculty import IntakeRead

        read_no = IntakeRead(
            turn_kind="commitment_response",
            stance="no",
            boundary_signal="none",
            needs="none",
            referent_kind="pending_offer",
            confidence=0.9,
        )
        ag_no = sh._agreement(read_no, {"is_clear_yes": "false"})
        self.assertEqual(ag_no["commitment_response"], "agree")

        read_yes = IntakeRead(
            turn_kind="commitment_response",
            stance="yes",
            boundary_signal="none",
            needs="search",
            referent_kind="pending_offer",
            confidence=0.9,
        )
        ag_yes = sh._agreement(read_yes, {"is_clear_yes": "true"})
        self.assertEqual(ag_yes["commitment_response"], "agree")
        ag_yes_dis = sh._agreement(read_yes, {"is_clear_yes": "false"})
        self.assertEqual(ag_yes_dis["commitment_response"], "disagree")

    def test_http_backend_distinguishes_timeout_from_backend_error(self):
        from core.cognition import intake_faculty as inf

        backend = inf.HttpIntakeBackend()
        with mock.patch("core.cognition.intake_faculty._call_judge", side_effect=TimeoutError("timed out")):
            r_to, _ = backend.read("hi", {}, timeout_s=0.05)
        self.assertEqual(r_to.status, "timeout")

        with mock.patch("core.cognition.intake_faculty._call_judge", side_effect=socket.timeout("sock timeout")):
            r_sock, _ = backend.read("hi", {}, timeout_s=0.05)
        self.assertEqual(r_sock.status, "timeout")

        with mock.patch("core.cognition.intake_faculty._call_judge", side_effect=RuntimeError("500")):
            r_err, _ = backend.read("hi", {}, timeout_s=0.05)
        self.assertEqual(r_err.status, "backend_error")

        import urllib.error

        with mock.patch(
            "core.cognition.intake_faculty._call_judge",
            side_effect=urllib.error.URLError(TimeoutError("urlopen timed out")),
        ):
            r_url_to, _ = backend.read("hi", {}, timeout_s=0.05)
        self.assertEqual(r_url_to.status, "timeout")

        with mock.patch(
            "core.cognition.intake_faculty._call_judge",
            side_effect=urllib.error.URLError("connection refused"),
        ):
            r_url_err, _ = backend.read("hi", {}, timeout_s=0.05)
        self.assertEqual(r_url_err.status, "backend_error")

    def test_prompt_anchors_commitment_response_to_pending_offer(self):
        from core.cognition import intake_faculty as inf

        prompt = inf.build_prompt("sounds good", {"pending_offer": None})
        self.assertIn("non-null pending_offer", prompt)
        self.assertIn("explicit unanswered offer", prompt)
        self.assertIn("commitment_response", prompt)

    def test_intake_shadow_review_cli_handles_corrupt_nul_lines_read_only(self):
        from scripts.intake_shadow_review import summarize_intake_shadow

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "intake_shadow.jsonl"
            good1 = json.dumps({
                "status": "ok",
                "faculty_latency_ms": 8000.0,
                "pending_offer": None,
                "faculty_read": {"turn_kind": "ordinary", "stance": "n_a"},
                "agreements": {"boundary": "agree", "continuity": "disagree", "commitment_response": "agree"},
            })
            good2 = json.dumps({
                "status": "ok",
                "faculty_latency_ms": 12000.0,
                "pending_offer": {"action_type": "web_search", "offered_query_hash": "abcd"},
                "faculty_read": {"turn_kind": "commitment_response", "stance": "yes"},
                "agreements": {"boundary": "agree", "continuity": "agree", "commitment_response": "agree"},
            })
            corrupt = "\x00" * 64
            p.write_text(good1 + "\n" + corrupt + "\n" + good2 + "\n", encoding="utf-8")
            before_bytes = p.read_bytes()

            report = summarize_intake_shadow(p)
            self.assertEqual(p.read_bytes(), before_bytes, "review CLI must never mutate telemetry")
            self.assertEqual(report["total_lines"], 3)
            self.assertEqual(report["valid_rows"], 2)
            self.assertEqual(report["corrupt_lines"], 1)
            self.assertEqual(report["statuses"]["ok"], 2)
            self.assertEqual(report["agreements"]["boundary"]["agree"], 2)
            self.assertEqual(report["agreements"]["continuity"]["disagree"], 1)
            self.assertEqual(report["latency_ms"]["p50"], 10000.0)


class TestAdversarialReviewHardening(unittest.TestCase):
    """Regression suite covering every BLOCKER/MODERATE/MINOR finding from adversarial review."""

    def test_v1_historical_timeout_replays_cleanly_and_forged_v1_joins_conflict(self):
        from core.transitions import projection as pj
        from core.transitions import schema as sc
        from core.transitions import witness_inventory as wi

        def _base_env(root_id: str, mono_ns: int) -> dict:
            return {
                "schema_version": sc.SCHEMA_VERSION,
                "producer": sc.PRODUCER,
                "procedure_sha256": "p" * 64,
                "provenance_class": "ordinary_life",
                "execution_root_id": root_id,
                "turn_root_id": "t1",
                "recorded_wall_ns": 1_000_000 + mono_ns,
                "recorded_mono_ns": mono_ns,
                "clock_domain": "mono:node:boot",
                "process_instance": "123:456",
            }

        def _make_frame(root_id: str, action: str, fp: str) -> dict:
            return dict(
                _base_env(root_id, 100),
                kind=sc.KIND_FRAME,
                action=action,
                tier=0,
                execution_fingerprint=fp,
                frame_site=sc.FRAME_SITE,
                semantic_phase=sc.SEMANTIC_PHASE,
                evidence_commitment={
                    "eligibility": sc.ELIGIBILITY,
                    "chain_seq": 0,
                    "chain_head_sha256": "0" * 64,
                    "last_atom_id": None,
                    "ineligible_sources": list(sc.INELIGIBLE_SOURCES),
                },
                predictions=[],
            )

        def _make_outcome(root_id: str, action: str, fp: str, **overrides) -> dict:
            base = dict(
                _base_env(root_id, 200),
                kind=sc.KIND_OUTCOME,
                source_kind=sc.RECEIPT_SCHEMA,
                source_sha256="s" * 64,
                observed_from=sc.OBSERVED_FROM,
                action=action,
                tier=0,
                execution_fingerprint=fp,
                receipt_turn_root_id="t1",
                receipt_provenance_class="ordinary_life",
                authority_decision="permitted",
                execution_started=True,
                execution_completed=False,
                result_status="runtime_error",
                failure_phase="runtime",
                returncode=None,
                returncode_origin="absent",
                state_transition=None,
                output_sha256=None,
                stdout_sha256=None,
                stderr_sha256=None,
                receipt_started_wall="1.0",
                receipt_ended_wall="2.0",
                raised_exception={
                    "class": "subprocess.TimeoutExpired",
                    "cause_class": None,
                    "timeout_family": True,
                    "origin": "in_process_exc_info",
                },
                attempt_class="timed_out",
                execution_boundary="process_timeout",
            )
            base.update(overrides)
            return base

        def _make_join(frame: dict, outcome: dict, *, inv_sha: str, rule: str, jc: str) -> dict:
            return dict(
                _base_env(frame["execution_root_id"], 300),
                kind=sc.KIND_JOIN,
                frame_atom_id=sc.atom_id(frame),
                outcome_atom_id=sc.atom_id(outcome),
                join_class=jc,
                witness_rule=rule,
                witness_inventory_sha256=inv_sha,
                ordering={"frame_mono_ns": 100, "outcome_mono_ns": 200, "basis": "same_process_monotonic"},
                standing=sc.STANDING[jc],
            )

        # 1. Real historical V1 run_shell process_timeout MUST replay cleanly as WITNESSED.
        r1 = "a" * 32
        f1 = _make_frame(r1, "run_shell", "fp1")
        o1 = _make_outcome(r1, "run_shell", "fp1")
        j1 = _make_join(f1, o1, inv_sha=wi.INVENTORY_V1_SHA256, rule=wi.RULE_WI1, jc=sc.JOIN_WITNESSED)
        self.assertEqual(pj.project([f1, o1, j1], None)[r1]["status"], "WITNESSED")

        # 2. Escalation spoof: V2 stray unsealed run_shell timeout (boundary='none') + forged V1 WI1 join -> CONFLICT!
        r2 = "b" * 32
        f2 = _make_frame(r2, "run_shell", "fp2")
        o2 = _make_outcome(r2, "run_shell", "fp2", execution_boundary="none")
        j2 = _make_join(f2, o2, inv_sha=wi.INVENTORY_V1_SHA256, rule=wi.RULE_WI1, jc=sc.JOIN_WITNESSED)
        self.assertEqual(pj.project([f2, o2, j2], None)[r2]["status"], "CONFLICT")

        # 3. Downgrade spoof: V2 workshop_exec (boundary='process_returncode') + forged V1 WA join -> CONFLICT!
        r3 = "c" * 32
        f3 = _make_frame(r3, "workshop_exec", "fp3")
        o3 = _make_outcome(
            r3,
            "workshop_exec",
            "fp3",
            execution_completed=True,
            result_status="success",
            failure_phase="none",
            returncode=0,
            returncode_origin="channel",
            raised_exception=None,
            attempt_class="completed_reported_success",
            execution_boundary="process_returncode",
        )
        j3 = _make_join(f3, o3, inv_sha=wi.INVENTORY_V1_SHA256, rule=wi.RULE_WA, jc=sc.JOIN_ATTEMPT)
        self.assertEqual(pj.project([f3, o3, j3], None)[r3]["status"], "CONFLICT")

        # 4. V2-only marker under V1 join -> CONFLICT!
        r4 = "d" * 32
        f4 = _make_frame(r4, "run_shell", "fp4")
        o4 = _make_outcome(
            r4,
            "run_shell",
            "fp4",
            raised_exception={
                "class": "subprocess.TimeoutExpired",
                "cause_class": None,
                "timeout_family": True,
                "origin": "os_process_channel_timeout",
            },
            execution_boundary="process_timeout",
        )
        j4 = _make_join(f4, o4, inv_sha=wi.INVENTORY_V1_SHA256, rule=wi.RULE_WI1, jc=sc.JOIN_WITNESSED)
        self.assertEqual(pj.project([f4, o4, j4], None)[r4]["status"], "CONFLICT")

    def test_workshop_write_append_mints_sealed_file_witness_and_failed_append_does_not(self):
        from core.actions.os_witness import is_sealed_file_witness
        from core.self_dev import workshop_runtime as wr

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp) / "ws"
            ws.mkdir()

            # Append creating new file: pre_sha256=None, post_sha256=sha256("part1\n")
            r1 = wr.workshop_write(ws, "log.txt", "part1\n", mode="append")
            w1 = getattr(r1, "witness", None)
            self.assertTrue(is_sealed_file_witness(w1))
            self.assertIsNone(w1.pre_sha256)
            self.assertEqual(w1.post_sha256, _sha256("part1\n"))

            # Append to existing file: pre_sha256=sha256("part1\n"), post_sha256=sha256("part1\npart2\n")
            r2 = wr.workshop_write(ws, "log.txt", "part2\n", mode="append")
            w2 = getattr(r2, "witness", None)
            self.assertTrue(is_sealed_file_witness(w2))
            self.assertEqual(w2.pre_sha256, _sha256("part1\n"))
            self.assertEqual(w2.post_sha256, _sha256("part1\npart2\n"))

            # Failed append (quota exceeded) raises WorkshopError without minting witness.
            with self.assertRaises(wr.WorkshopError):
                wr.workshop_write(ws, "log.txt", "x" * 1024, mode="append", quota_bytes=32)

    def test_post_execution_error_and_unwrap_channel_reject_unsealed_plain_dicts(self):
        from core.actions import action_engine as ae
        from core.actions.os_witness import unwrap_channel

        self.assertIsNone(unwrap_channel({"returncode": 0, "stdout": "", "stderr": ""}))
        with self.assertRaises(TypeError):
            ae.PostExecutionError("detector", RuntimeError("boom"), {"returncode": 0, "stdout": "", "stderr": ""})

    def test_classify_receipt_outcome_aligns_with_v2_and_workspace_lease(self):
        from core.plastic.transition_learner import classify_receipt_outcome

        sha_a = _sha256("alpha")
        # 1. workspace_file(operation='read') -> attempt_only, NEVER WITNESSED_CHANGE!
        self.assertEqual(
            classify_receipt_outcome(
                {
                    "authority_decision": "permitted",
                    "execution_started": True,
                    "execution_completed": True,
                    "result_status": "success",
                    "returncode": None,
                    "state_transition": {"operation": "read", "name": "note.txt", "post_sha256": sha_a},
                }
            ),
            ("ATTEMPT_SUCCESS", "attempt_only", None),
        )
        # 2. workspace_lease_create (no target_path/post_sha256) -> attempt_only, NEVER unknown_field!
        self.assertEqual(
            classify_receipt_outcome(
                {
                    "authority_decision": "permitted",
                    "execution_started": True,
                    "execution_completed": True,
                    "result_status": "success",
                    "returncode": None,
                    "state_transition": {"lease_id": "lease-1", "revision": 1, "origin": "LIVE"},
                }
            ),
            ("ATTEMPT_SUCCESS", "attempt_only", None),
        )
        # 3. Missing authority_decision='permitted' -> NEVER lived_witnessed!
        self.assertEqual(
            classify_receipt_outcome(
                {
                    "authority_decision": "unknown",
                    "execution_started": True,
                    "execution_completed": True,
                    "result_status": "success",
                    "returncode": 0,
                    "state_transition": None,
                }
            ),
            ("ATTEMPT_SUCCESS", "attempt_only", None),
        )
        # 4. Non-process timeout (result_status='timeout', process_timed_out=False) -> attempt_only!
        self.assertEqual(
            classify_receipt_outcome(
                {
                    "authority_decision": "permitted",
                    "execution_started": True,
                    "execution_completed": False,
                    "result_status": "timeout",
                    "returncode": None,
                    "state_transition": None,
                },
                process_timed_out=False,
            ),
            ("ATTEMPT_ERROR", "attempt_only", None),
        )

    def test_intake_agreement_and_review_exclude_failed_judge_rows_and_edge_lines(self):
        from core.cognition import intake_shadow as sh
        from core.cognition.intake_faculty import IntakeRead
        from scripts.intake_shadow_review import summarize_intake_shadow

        # Non-ok judge reads MUST yield 'n_a' across all 5 categories, never 'agree'!
        for err_status in ("timeout", "backend_error", "parse_error", "judge_busy"):
            ag = sh._agreement(
                IntakeRead.ambiguous(status=err_status),
                {
                    "is_clear_yes": "false",
                    "hard_want": "false",
                    "continuity": "false",
                    "recall_intent": "false",
                    "search_worthy": "false",
                },
            )
            self.assertEqual(set(ag.values()), {"n_a"}, f"failed status {err_status} poisoned agreement: {ag}")

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "intake_shadow.jsonl"
            ok_row = json.dumps({
                "status": "ok",
                "faculty_latency_ms": 9000.0,
                "pending_offer": None,
                "faculty_read": {"turn_kind": "ordinary", "stance": "n_a"},
                "agreements": {"boundary": "agree"},
            })
            err_row = json.dumps({
                "status": "backend_error",
                "faculty_latency_ms": 50.0,
                "pending_offer": None,
                "faculty_read": {"turn_kind": "ambiguous", "stance": "ambiguous"},
                "agreements": {"boundary": "agree"},
            })
            nan_row = '{"status": "ok", "faculty_latency_ms": NaN, "faculty_read": {"turn_kind": "ordinary"}, "agreements": {}}'
            p.write_text(ok_row + "\n\n   \n" + err_row + "\n" + nan_row + "\n", encoding="utf-8")
            report = summarize_intake_shadow(p)
            self.assertEqual(report["corrupt_lines"], 0, "blank lines must not inflate corrupt_lines")
            self.assertEqual(report["statuses"]["backend_error"], 1)
            self.assertEqual(report["agreements"]["boundary"]["agree"], 1, "error rows must not skew agreements")
            self.assertNotIn("ambiguous", report["turn_kinds"], "error rows must not skew turn_kinds")
            self.assertEqual(report["latency_ms"]["count"], 1, "error rows and NaN must not skew latency_ms")
            self.assertEqual(report["latency_ms"]["p50"], 9000.0)

    def test_recall_ranker_shadow_io_is_nonblocking_and_presence_survives_unhashable_mode(self):
        from core.infra import presence as pres
        from core.plastic import recall_ranker as rr

        # 1. Presence must never crash with TypeError on unhashable recall_mode.
        proj = pres._project(
            state="live",
            heartbeat_ts=1000.0,
            cycle_count=1,
            observed_cycle_s=10.0,
            stage="cycle_sleep",
            sensory={},
            regulator={"target_cycle_s": 12.0},
            jobs=[],
            learning={"attention_updates": 1, "recall_updates": 0, "recent_wake_posture": "quiet", "recall_mode": ["bad"]},
        )
        self.assertNotIn("recall_mode", proj["learning"])

        # 2. If _shadow_io_lock is held, foreground rank_candidates MUST NOT block!
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            shadow_log = td / "recall_ranker_shadow.jsonl"
            ranker = rr.ConsequenceRecallRanker(
                db_path=td / "ru.db",
                checkpoint_path=td / "ru.pt",
                shadow_log_path=shadow_log,
            )
            cands = [{"id": "m1", "content": "hello", "distance": 0.1, "metadata": {"source": "chat"}}]
            with ranker._shadow_io_lock:
                t0 = time.monotonic()
                out = ranker.rank_candidates(query="q", candidates=cands)
                elapsed = time.monotonic() - t0
            self.assertEqual([m["id"] for m in out], ["m1"])
            self.assertLess(elapsed, 0.2)
            self.assertEqual(ranker.status_summary()["shadow_calls"], 1)
            self.assertFalse(shadow_log.exists(), "busy shadow I/O should drop line rather than block")


if __name__ == "__main__":
    unittest.main()
