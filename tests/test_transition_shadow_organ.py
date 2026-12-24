# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Stage 1 transition shadow — the organ itself (schema, store, chain, projection, inventory).

Spec: docs/superpowers/specs/2026-09-30-stage1-transition-shadow-design.md (T4–T7, T9, T14, T15).
Every store is a temp file; the live memory/transition_shadow.db is witnessed absent/unchanged.
"""

from __future__ import annotations

import json
import random
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from core.actions.execution_identity import build_execution_receipt  # noqa: E402
from core.transitions import hooks as hk  # noqa: E402
from core.transitions import projection as pj  # noqa: E402
from core.transitions import schema as sc  # noqa: E402
from core.transitions import store as st  # noqa: E402
from core.transitions import witness_inventory as wi  # noqa: E402

_real_frozen = wi.frozen
LIVE = [REPO / "memory" / "transition_shadow.db", REPO / "memory" / "transition_shadow.db-losses.jsonl", REPO / "logs" / "execution_receipts.jsonl"]
PI = "4242:1000"


def _stat(paths):
    return {str(p): ((p.stat().st_size, p.stat().st_mtime_ns) if p.exists() else None) for p in paths}


def root(n: int) -> str:
    return "%032x" % n


def receipt(r: str, **kw) -> dict:
    base = dict(execution_root_id=r, action="run_shell", params={"cmd": "echo hi"}, tier=0,
                authority_decision="permitted", execution_started=True, execution_completed=True,
                result_status="success", output="hi", returncode=0, started_at=100.0, ended_at=101.0)
    base.update(kw)
    return build_execution_receipt(**base)


class _Organ(unittest.TestCase):
    def setUp(self):
        before = _stat(LIVE)
        self.addCleanup(lambda: self.assertEqual(_stat(LIVE), before, "a live store was touched"))
        td = tempfile.TemporaryDirectory(prefix="ts_")
        self.addCleanup(td.cleanup)
        self.db = Path(td.name) / "transition_shadow.db"
        self.mono = iter(range(10**9, 10**12, 1000))
        for p in (mock.patch.dict("os.environ", {hk.FLAG_ENV: "1", "MAEZ_PROVENANCE_CLASS": "test"}),
                  mock.patch.object(st, "_LIVE_SINK", self.db),
                  mock.patch.object(hk, "_process_instance", lambda: self.pi),
                  mock.patch.object(hk.time, "monotonic_ns", lambda: next(self.mono))):
            p.start()
            self.addCleanup(p.stop)
        self.pi = PI
        hk.LOSSES.clear()

    def frame(self, r, action="run_shell", params=None):
        hk.frame_before_action(execution_root_id=r, action=action, tier=0, params=params or {"cmd": "echo hi"})

    def outcome(self, row, persisted=True):
        hk.outcome_from_receipt(row, persisted=persisted)

    def atoms(self):
        return st.read_atoms(self.db)

    def status(self, live=PI):
        return {r: v["status"] for r, v in pj.project(self.atoms(), live).items()}


class ClosedFieldSets(_Organ):
    """T5, T9: frames carry no outcome; outcomes carry no prediction, no text; testimony refused."""

    def test_a_frame_with_an_outcome_field_is_refused(self):
        self.frame(root(1))
        (f,) = self.atoms()
        with self.assertRaises(sc.AtomRefused):
            sc.validate(dict(f, result_status="success"))

    def test_an_outcome_with_a_prediction_or_text_field_is_refused(self):
        self.frame(root(1)); self.outcome(receipt(root(1)))
        o = next(a for a in self.atoms() if a["kind"] == sc.KIND_OUTCOME)
        for extra in ({"predictions": []}, {"reasoning": "x"}, {"feedback": "ok"}, {"summary": "s"}):
            with self.assertRaises(sc.AtomRefused):
                sc.validate(dict(o, **extra))

    def test_testimony_cannot_become_an_outcome(self):
        env = {k: "x" for k in sc.ENVELOPE}
        env["execution_root_id"] = root(1)
        for not_a_receipt in (
            {"feedback": "the command worked", "action": "run_shell"},          # consequence_memory row shape
            {"label": "success", "confidence": 0.9},                             # classifier
            {"text": "owner: yes that fixed it"},                                # owner utterance
            dict(receipt(root(1)), reasoning="I think it worked"),               # receipt + prose
            dict(receipt(root(1)), schema_version="execution-receipt-v2"),
        ):
            with self.assertRaises(sc.AtomRefused):
                sc.outcome_content_from_receipt(not_a_receipt, raised=None, envelope=env)

    def test_a_frame_holds_no_raw_params_and_no_reasoning(self):
        self.frame(root(1), params={"cmd": "cat /home/rohit/secret.txt"})
        raw = sqlite3.connect(self.db).execute("SELECT content FROM atoms").fetchone()[0]
        self.assertNotIn("secret", raw)
        self.assertNotIn("reasoning", raw)

    def test_an_outcome_holds_no_failure_text_or_output_text(self):
        self.frame(root(1))
        self.outcome(receipt(root(1), execution_completed=False, result_status="runtime_error",
                             failure_phase="runtime", failure_reason="stderr: password=hunter2",
                             output="TOKEN=abc", stdout="TOKEN=abc", stderr="hunter2", returncode=1))
        raw = "".join(r[0] for r in sqlite3.connect(self.db).execute("SELECT content FROM atoms"))
        for secret in ("hunter2", "TOKEN", "password"):
            self.assertNotIn(secret, raw)

    def test_a_synthetic_code_cannot_be_called_a_channel_code(self):
        self.frame(root(1)); self.outcome(receipt(root(1), returncode=None))
        o = next(a for a in self.atoms() if a["kind"] == sc.KIND_OUTCOME)
        self.assertEqual((o["returncode"], o["returncode_origin"]), (None, "absent"))
        with self.assertRaises(sc.AtomRefused):
            sc.validate(dict(o, returncode=2, returncode_origin="absent"))
        with self.assertRaises(sc.AtomRefused):
            sc.validate(dict(o, returncode=None, returncode_origin="channel"))


class AppendOnly(_Organ):
    """T5: atoms and chain rows are immutable at the database."""

    def test_update_delete_replace_abort(self):
        self.frame(root(1))
        con = sqlite3.connect(self.db)
        for sql in ("UPDATE atoms SET kind='x'", "DELETE FROM atoms", "UPDATE chain SET head='x'", "DELETE FROM chain",
                    "INSERT OR REPLACE INTO atoms SELECT * FROM atoms",
                    "INSERT OR REPLACE INTO chain SELECT * FROM chain"):
            with self.subTest(sql=sql), self.assertRaises(sqlite3.DatabaseError):
                con.execute(sql)
        self.assertEqual(len(self.atoms()), 1)


class EvidenceCommitment(_Organ):
    """T15 / I13: the frame commits to exactly the atoms that existed before it."""

    def test_the_chain_head_recomputes_and_excludes_the_frame_and_its_outcome(self):
        self.frame(root(1)); self.outcome(receipt(root(1)))
        self.frame(root(2))
        chain = st.read_chain(self.db)
        f2 = next(a for a in self.atoms() if a["kind"] == sc.KIND_FRAME and a["execution_root_id"] == root(2))
        ec = f2["evidence_commitment"]
        prior = [c[1] for c in chain[: ec["chain_seq"]]]
        self.assertEqual(st.recompute_head(prior), ec["chain_head_sha256"])
        self.assertEqual(ec["last_atom_id"], prior[-1])
        self.assertNotIn(sc.atom_id(f2), prior)
        self.assertEqual(ec["chain_seq"], 3)                 # frame1, outcome1, join1
        for aid in prior:
            a = next(x for x in self.atoms() if sc.atom_id(x) == aid)
            self.assertLess(a["recorded_mono_ns"], f2["recorded_mono_ns"], "nothing later than the frame is committed")

    def test_tampering_reordering_or_deleting_a_committed_atom_changes_the_head(self):
        self.frame(root(1)); self.outcome(receipt(root(1))); self.frame(root(2))
        ids = [c[1] for c in st.read_chain(self.db)][:3]
        head = st.recompute_head(ids)
        self.assertNotEqual(st.recompute_head(ids[::-1]), head)
        self.assertNotEqual(st.recompute_head(ids[:2]), head)
        self.assertNotEqual(st.recompute_head(ids[:2] + ["0" * 64]), head)

    def test_a_positional_only_marker_is_refused(self):
        self.frame(root(1))
        (f,) = self.atoms()
        with self.assertRaises(sc.AtomRefused):
            sc.validate(dict(f, evidence_commitment={"row_count": 7}))

    def test_the_first_frame_commits_to_genesis(self):
        self.frame(root(1))
        (f,) = self.atoms()
        self.assertEqual((f["evidence_commitment"]["chain_seq"], f["evidence_commitment"]["chain_head_sha256"]),
                         (0, sc.CHAIN_GENESIS))


class DuplicatesAndConflicts(_Organ):
    """T7: duplicate/replayed receipts create nothing; distinct outcomes are a CONFLICT."""

    def test_the_same_receipt_delivered_twice_creates_one_outcome_and_one_join(self):
        self.frame(root(1))
        row = receipt(root(1))
        self.outcome(row); before = self.atoms()
        self.outcome(dict(row)); self.outcome(json.loads(json.dumps(row)))
        self.assertEqual(self.atoms(), before)
        self.assertEqual(self.status()[root(1)], "WITNESSED")

    def test_a_second_distinct_outcome_for_a_root_is_a_conflict_with_both_kept_and_no_second_join(self):
        self.frame(root(1))
        self.outcome(receipt(root(1)))
        self.outcome(receipt(root(1), execution_completed=False, result_status="runtime_error",
                             failure_phase="runtime", returncode=1))
        kinds = [a["kind"] for a in self.atoms()]
        self.assertEqual(kinds.count(sc.KIND_OUTCOME), 2)
        self.assertEqual(kinds.count(sc.KIND_JOIN), 1)
        p = pj.project(self.atoms(), PI)[root(1)]
        self.assertEqual(p["status"], "CONFLICT")
        self.assertIn("more than one distinct outcome for this root", p["reasons"])

    def test_two_frames_for_one_root_are_a_conflict(self):
        """A crash then re-execution of a queued entry under the same root (spec §5)."""
        self.frame(root(1))
        self.pi = "9999:2000"
        self.frame(root(1)); self.outcome(receipt(root(1)))
        self.assertEqual(self.status(live="9999:2000")[root(1)], "CONFLICT")


class Projection(_Organ):
    """T6, T8: deterministic, pure, every status reachable, missing outcome UNRESOLVED."""

    def _mixed(self):
        self.frame(root(1)); self.outcome(receipt(root(1)))                                   # WITNESSED
        self.frame(root(2)); self.outcome(receipt(root(2), authority_decision="refused", execution_started=False,
                                                  execution_completed=False, result_status="authority_refused",
                                                  failure_phase="authority"))            # ATTEMPT_RESOLVED
        self.frame(root(3))                                                                   # FRAMED/UNRESOLVED
        self.outcome(receipt(root(4)))                                                        # UNFRAMED_OUTCOME
        self.frame(root(5)); self.outcome(receipt(root(5))); self.outcome(receipt(root(5), output="other"))  # CONFLICT

    def test_every_status(self):
        self._mixed()
        self.assertEqual(self.status(), {root(1): "WITNESSED", root(2): "ATTEMPT_RESOLVED", root(3): "FRAMED",
                                         root(4): "UNFRAMED_OUTCOME", root(5): "CONFLICT"})
        self.assertEqual(self.status(live="other:1")[root(3)], "UNRESOLVED")
        self.assertEqual(self.status(live=None)[root(3)], "UNRESOLVED")

    def test_replay_is_order_independent_and_byte_identical(self):
        self._mixed()
        atoms = self.atoms()
        want = pj.projection_sha256(pj.project(atoms, PI))
        rng = random.Random(7)
        for _ in range(50):
            shuffled = atoms[:]
            rng.shuffle(shuffled)
            self.assertEqual(pj.projection_sha256(pj.project(shuffled, PI)), want)

    def test_projection_reads_no_clock_and_does_no_io(self):
        self._mixed()
        atoms = self.atoms()

        def boom(*a, **k):
            raise AssertionError("projection touched the clock or the filesystem")
        with mock.patch.object(time, "time", boom), mock.patch.object(time, "monotonic_ns", boom), \
                mock.patch.object(time, "time_ns", boom), mock.patch("builtins.open", boom), \
                mock.patch.object(Path, "read_bytes", boom), mock.patch.object(Path, "read_text", boom):
            pj.project(atoms, PI)

    def test_a_forged_join_is_not_re_admitted(self):
        self.frame(root(1)); self.outcome(receipt(root(1)))
        atoms = self.atoms()
        j = next(a for a in atoms if a["kind"] == sc.KIND_JOIN)
        forged = [a for a in atoms if a is not j] + [dict(j, witness_rule=wi.RULE_WI2)]
        self.assertEqual(pj.project(forged, PI)[root(1)]["status"], "CONFLICT")
        no_join = [a for a in atoms if a is not j]
        self.assertEqual(pj.project(no_join, PI)[root(1)]["status"], "CONFLICT")


class WitnessDiscipline(_Organ):
    """T2, T3, T4, T14: only the frozen inventory grants standing; classes never mix."""

    def test_started_and_failed_is_witnessed_not_started_is_attempt_only(self):
        self.frame(root(1))
        self.outcome(receipt(root(1), execution_completed=False, result_status="runtime_error",
                             failure_phase="runtime", returncode=3))
        self.frame(root(2))
        self.outcome(receipt(root(2), authority_decision="refused", execution_started=False,
                             execution_completed=False, result_status="authority_refused", failure_phase="authority"))
        w = pj.joins_of_class(self.atoms(), sc.JOIN_WITNESSED)
        a = pj.joins_of_class(self.atoms(), sc.JOIN_ATTEMPT)
        self.assertEqual([(x["execution_root_id"], x["standing"]) for x in w], [(root(1), "lived_witnessed")])
        self.assertEqual([(x["execution_root_id"], x["standing"]) for x in a], [(root(2), "attempt_only")])

    def test_a_state_transition_is_wi2(self):
        self.frame(root(1), action="write_any_file", params={"path": "/home/rohit/x", "content": "c"})
        self.outcome(receipt(root(1), action="write_any_file", params={"path": "/home/rohit/x", "content": "c"},
                             state_transition={"target_path": "/home/rohit/x", "pre_sha256": None, "post_sha256": "a" * 64}))
        (j,) = pj.joins_of_class(self.atoms(), sc.JOIN_WITNESSED)
        self.assertEqual((j["witness_rule"], j["standing"]), (wi.RULE_WI2, "lived_witnessed"))
        o = next(a for a in self.atoms() if a["kind"] == sc.KIND_OUTCOME)
        self.assertNotIn("/home/rohit/x", json.dumps(o), "the target path is hashed, never raw")

    def test_a_different_process_instance_is_never_joined(self):
        self.frame(root(1))
        self.pi = "other:1"
        self.outcome(receipt(root(1)))
        self.assertFalse(pj.joins_of_class(self.atoms(), sc.JOIN_WITNESSED))
        self.assertEqual(self.status(live="other:1")[root(1)], "CONFLICT")

    def test_a_forged_cross_process_join_is_never_witnessed(self):
        """The store never offers a cross-process pair; replay must refuse one forged in."""
        self.frame(root(1))
        self.pi = "other:1"
        self.outcome(receipt(root(1)))
        atoms = self.atoms()
        f = next(a for a in atoms if a["kind"] == sc.KIND_FRAME)
        o = next(a for a in atoms if a["kind"] == sc.KIND_OUTCOME)
        self.assertEqual(wi.admit(f, o), (None, "different process instance or clock domain"))
        env = {k: o[k] for k in sc.ENVELOPE}
        forged = dict(env, kind=sc.KIND_JOIN, frame_atom_id=sc.atom_id(f), outcome_atom_id=sc.atom_id(o),
                      join_class=sc.JOIN_WITNESSED, witness_rule=wi.RULE_WI1, witness_inventory_sha256=wi.INVENTORY_SHA256,
                      ordering={"frame_mono_ns": f["recorded_mono_ns"], "outcome_mono_ns": o["recorded_mono_ns"],
                                "basis": "same_process_monotonic"}, standing="lived_witnessed")
        self.assertEqual(pj.project(atoms + [forged], "other:1")[root(1)]["status"], "CONFLICT")
        o2 = dict(o, clock_domain="mono:x:y", process_instance=f["process_instance"])
        self.assertEqual(wi.admit(f, o2)[0], None, "a different clock domain is never joined")

    def test_an_outcome_that_does_not_follow_its_frame_is_never_joined(self):
        self.frame(root(1))
        self.mono = iter(range(1, 10))                     # an outcome clocked before its frame
        self.outcome(receipt(root(1)))
        self.assertFalse(pj.joins_of_class(self.atoms(), sc.JOIN_WITNESSED))

    def test_a_different_action_or_fingerprint_under_one_root_is_never_joined(self):
        self.frame(root(1), params={"cmd": "echo a"})
        self.outcome(receipt(root(1), params={"cmd": "echo b"}))
        self.assertFalse(pj.joins_of_class(self.atoms(), sc.JOIN_WITNESSED))

    def test_the_class_reader_never_hands_out_a_conflicted_or_forged_join(self):
        self.frame(root(1)); self.outcome(receipt(root(1)))
        self.outcome(receipt(root(1), output="a second, different outcome"))
        self.assertEqual(self.status()[root(1)], "CONFLICT")
        self.assertEqual(pj.joins_of_class(self.atoms(), sc.JOIN_WITNESSED), [])
        self.frame(root(2)); self.outcome(receipt(root(2)))
        atoms = self.atoms()
        j = next(a for a in atoms if a["kind"] == sc.KIND_JOIN and a["execution_root_id"] == root(2))
        forged = [a for a in atoms if a is not j] + [dict(j, witness_rule=wi.RULE_WI2)]
        self.assertEqual(pj.joins_of_class(forged, sc.JOIN_WITNESSED), [])
        self.assertEqual([x["execution_root_id"] for x in pj.joins_of_class(atoms, sc.JOIN_WITNESSED)], [root(2)])

    def test_a_non_engine_action_name_is_stored_only_by_hash(self):
        free_text = "please run the thing that the user mentioned earlier about mom"
        self.frame(root(1), action=free_text)
        (f,) = self.atoms()
        self.assertTrue(f["action"].startswith("sha256:"))
        self.assertNotIn("mom", json.dumps(f))

    def test_attributed_can_never_be_lived_witnessed_or_minted(self):
        self.frame(root(1)); self.outcome(receipt(root(1)))
        j = next(a for a in self.atoms() if a["kind"] == sc.KIND_JOIN)
        for bad in (dict(j, join_class="attributed"), dict(j, join_class="attributed", standing="hypothesis"),
                    dict(j, join_class="attempt_outcome")):
            with self.assertRaises(sc.AtomRefused):
                sc.validate(bad)
        with self.assertRaises(ValueError):
            pj.joins_of_class(self.atoms(), None)

    def test_a_tampered_inventory_admits_nothing(self):
        # frozen() forced true so the pinned-bytes check at mint is tested on its own
        with mock.patch.object(wi, "INVENTORY_SHA256", "0" * 64), mock.patch.object(wi, "frozen", lambda *a: True):
            self.frame(root(1)); self.outcome(receipt(root(1)))
        self.assertFalse([a for a in self.atoms() if a["kind"] == sc.KIND_JOIN])

    def test_a_forged_execution_boundary_is_refused(self):
        self.frame(root(1))
        self.outcome(receipt(root(1), authority_decision="refused", execution_started=True, execution_completed=False,
                             result_status="authority_refused", failure_phase="authority"))
        o = next(a for a in self.atoms() if a["kind"] == sc.KIND_OUTCOME)
        self.assertEqual(o["execution_boundary"], "none")
        with self.assertRaises(sc.AtomRefused):
            sc.validate(dict(o, execution_boundary="process_returncode"))
        self.assertEqual(wi.admit(next(a for a in self.atoms() if a["kind"] == sc.KIND_FRAME),
                                  dict(o, execution_boundary="process_returncode"))[0], wi.RULE_WA,
                         "admission re-derives the boundary; it never trusts the stored field")

    def test_a_refusal_is_attempt_only_even_with_channel_evidence(self):
        """A2: refusal before the primitive's boundary is always attempt_only, whatever else the
        receipt carries (a return code, a state transition, a completed flag)."""
        for i, extra in enumerate(({"returncode": 1},
                                   {"state_transition": {"target_path": "/home/rohit/x", "pre_sha256": None, "post_sha256": "a" * 64}},
                                   {"execution_completed": True}), start=1):
            with self.subTest(extra=sorted(extra)):
                fields = dict(authority_decision="refused", execution_started=True, execution_completed=False,
                              result_status="authority_refused", failure_phase="authority")
                fields.update(extra)
                self.frame(root(i)); self.outcome(receipt(root(i), **fields))
                o = next(a for a in self.atoms() if a["kind"] == sc.KIND_OUTCOME and a["execution_root_id"] == root(i))
                self.assertEqual(o["execution_boundary"], "none")
                self.assertEqual(self.status()[root(i)], "ATTEMPT_RESOLVED")
        self.assertEqual(pj.joins_of_class(self.atoms(), sc.JOIN_WITNESSED), [])

    def test_an_unfrozen_inventory_grants_no_standing(self):
        with mock.patch.object(wi, "frozen", lambda *a: False):        # an unfrozen inventory
            self.frame(root(1)); self.outcome(receipt(root(1)))
        self.assertFalse([a for a in self.atoms() if a["kind"] == sc.KIND_JOIN])
        self.assertEqual(self.status()[root(1)], "CONFLICT", "a frame+outcome with no admissible join is never WITNESSED")

    def test_a_returned_primitive_without_channel_evidence_is_attempt_only(self):
        """A normal return is not boundary evidence (handlers return refusal strings)."""
        self.frame(root(1), action="read_file", params={"path": "/home/rohit/x"})
        self.outcome(receipt(root(1), action="read_file", params={"path": "/home/rohit/x"}, returncode=None,
                             output="File not found: /home/rohit/x"))
        self.assertEqual(self.status()[root(1)], "ATTEMPT_RESOLVED")

    def test_malformed_atoms_never_crash_replay_and_never_get_standing(self):
        self.frame(root(1)); self.outcome(receipt(root(1)))
        atoms = self.atoms()
        j = next(a for a in atoms if a["kind"] == sc.KIND_JOIN)
        for bad in ({k: v for k, v in j.items() if k != "frame_atom_id"},
                    dict(j, kind="mystery_kind"),
                    {"kind": sc.KIND_JOIN, "execution_root_id": root(1)}):
            forged = [a for a in atoms if a is not j] + [bad]
            p = pj.project(forged, PI)
            self.assertEqual(p[root(1)]["status"], "CONFLICT")
            self.assertEqual(pj.joins_of_class(forged, sc.JOIN_WITNESSED), [])

    def test_replay_revalidates_every_atom(self):
        self.frame(root(1)); self.outcome(receipt(root(1)))
        atoms = self.atoms()
        f = next(a for a in atoms if a["kind"] == sc.KIND_FRAME)
        j = next(a for a in atoms if a["kind"] == sc.KIND_JOIN)
        for forged_frame in (dict(f, semantic_phase="decision_time"), {k: v for k, v in f.items() if k != "semantic_phase"}):
            # a consistent forgery: the join is re-pointed at the forged frame's content address
            forged_join = dict(j, frame_atom_id=sc.atom_id(forged_frame))
            forged = [a for a in atoms if a is not f and a is not j] + [forged_frame, forged_join]
            self.assertEqual(pj.project(forged, PI)[root(1)]["status"], "CONFLICT")
            self.assertEqual(pj.joins_of_class(forged, sc.JOIN_WITNESSED), [])

    def test_evidence_counts_only_from_its_own_producer_and_only_once_started(self):
        """Defence in depth: a channel code on a not-started receipt, or a state transition on an
        action that never produces one, is not boundary evidence."""
        cases = [
            (dict(execution_started=False, execution_completed=False, result_status="input_error",
                  failure_phase="dispatch", returncode=0), "run_shell"),
            (dict(returncode=None, state_transition={"target_path": "/home/rohit/x", "pre_sha256": None,
                                                     "post_sha256": "ab"}), "read_file"),
        ]
        for i, (fields, action) in enumerate(cases, start=1):
            with self.subTest(action=action):
                params = {"path": "/home/rohit/x"} if action == "read_file" else {"cmd": "echo hi"}
                self.frame(root(i), action=action, params=params)
                self.outcome(receipt(root(i), action=action, params=params, **fields))
                o = next(a for a in self.atoms() if a["kind"] == sc.KIND_OUTCOME and a["execution_root_id"] == root(i))
                self.assertEqual(o["execution_boundary"], "none")
                self.assertEqual(self.status()[root(i)], "ATTEMPT_RESOLVED")

    def test_the_inventory_is_witness_inventory_v2_frozen_with_v1_supersession(self):
        doc = json.loads(wi.INVENTORY_PATH.read_text())
        self.assertTrue(wi.pinned())
        self.assertTrue(_real_frozen())
        self.assertEqual(doc["schema"], "transition-witness-inventory-v2")
        self.assertEqual(doc["freeze_status"], "frozen")
        self.assertEqual(doc["witnessing_model"], "os_substrate_boundary_no_tool_allowlist")
        self.assertEqual(doc["supersedes_inventory_sha256"], wi.INVENTORY_V1_SHA256)
        self.assertEqual(doc["standing_meaning"]["attempt_only"], sc.STANDING_MEANING["attempt_only"])
        self.assertTrue(doc["v2_limitations"])
        self.assertIn("126/127", doc["execution_boundary_evidence"]["process_returncode"])
        self.assertIn("NOT execution of the requested inner command", doc["execution_boundary_evidence"]["process_returncode"])
        self.assertNotIn("process_channel_actions", doc)
        self.assertNotIn("state_transition_actions", doc)

    def test_pinned_is_not_frozen_without_the_owners_status(self):
        import hashlib
        import tempfile as _tf
        doc = json.loads(wi.INVENTORY_PATH.read_text())
        doc["freeze_status"] = "proposed_not_frozen"
        with _tf.TemporaryDirectory() as d:
            p = Path(d) / "inv.json"
            p.write_text(json.dumps(doc))
            with mock.patch.object(wi, "INVENTORY_SHA256", hashlib.sha256(p.read_bytes()).hexdigest()):
                self.assertTrue(wi.pinned(p))
                self.assertFalse(wi.frozen(p))

    def test_attempt_only_never_claims_the_absence_of_an_effect(self):
        meaning = sc.STANDING_MEANING["attempt_only"]
        self.assertEqual(meaning, "Stage 1 has no admissible mechanical evidence establishing a world consequence. This standing does not assert that no external effect occurred.")
        doc = json.loads(wi.INVENTORY_PATH.read_text())
        self.assertIn(meaning, next(r for r in doc["rules"] if r["join_class"] == "attempt_outcome")["meaning"])
        blobs = [wi.INVENTORY_PATH.read_text()] + [p.read_text() for p in (REPO / "core" / "transitions").glob("*.py")]
        blobs.append((REPO / "docs/superpowers/specs/2026-09-30-stage1-transition-shadow-design.md").read_text())
        for b in blobs:
            flat = " ".join(b.split()).lower()
            for claim in ("never a world consequence", "not world outcome", "proves no effect", "no effect occurred"):
                self.assertNotIn(claim, flat)

    def test_the_inventory_file_is_the_pinned_bytes_and_rule_lists_agree(self):
        self.assertTrue(wi.pinned())
        self.assertEqual(sorted(wi.inventory_rule_ids()), sorted(wi.RULES))
        doc = json.loads(wi.INVENTORY_PATH.read_text())
        self.assertEqual({r["rule_id"]: r["join_class"] for r in doc["rules"]}, wi.RULES)
        self.assertEqual({r["join_class"]: r["standing"] for r in doc["rules"]},
                         {k: v for k, v in sc.STANDING.items() if k != sc.JOIN_ATTRIBUTED})


class NoReceiptNoOutcome(_Organ):
    def test_an_unpersisted_receipt_leaves_the_frame_unresolved(self):
        self.frame(root(1))
        self.outcome(receipt(root(1)), persisted=False)
        self.assertEqual(self.status(live="gone:1")[root(1)], "UNRESOLVED")
        self.assertEqual(hk.LOSSES, {"channel_outcome_receipt_not_persisted": 1})


if __name__ == "__main__":
    unittest.main()
