# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Phase 2B-B live wiring — formation only, one candidate, no recovery.

    Maez speaks -> the speech becomes history -> only then may Maez
    recognise something in that already-existing speech.

The eligibility rule for this first lineage is that **what Maez formed,
what Maez said, and what the owner received are the same artifact**. If
the audit rewrote the reply, the turn is ineligible and neither version
is nominated from.
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core.learning import formation_runtime as fr
from core.learning.self_nomination import (
    OUTCOME_CANDIDATE_CREATED,
    OUTCOME_INELIGIBLE_SOURCE,
    OUTCOME_NONE,
)

REPLY = ("Good morning. I kept treating missing output as evidence the "
         "organ was dead, when really I only knew that one surface was "
         "silent.")
SPAN = "I only knew that one surface was silent"


class GateTests(unittest.TestCase):
    def test_the_gate_is_off_by_default(self):
        self.assertFalse(fr.formation_enabled())

    def test_nothing_runs_while_the_gate_is_off(self):
        with mock.patch.object(fr, "formation_enabled", return_value=False):
            self.assertIsNone(fr.run_formation_pass(
                trace_id="t", reply=REPLY, surface="telegram_surface",
                delivered_origin="model_output", audit_changed_output=False,
                role_violation=False))


class EligibilityTests(unittest.TestCase):
    def _reason(self, **kw):
        base = dict(turn_kind="ordinary", delivered_origin="model_output",
                    audit_changed_output=False, role_violation=False,
                    reply=REPLY)
        base.update(kw)
        return fr.eligibility_reason(**base)

    def test_an_ordinary_model_output_turn_is_eligible(self):
        self.assertEqual(self._reason(), "")

    def test_an_audited_rewrite_disqualifies_the_turn(self):
        """What Maez formed and what the owner received diverged, so
        neither version may be nominated from."""
        self.assertEqual(self._reason(audit_changed_output=True),
                         "audit_rewrote_output")

    def test_a_role_violation_disqualifies_the_turn(self):
        self.assertEqual(self._reason(role_violation=True),
                         "synthesis_role_violation")

    def test_every_substrate_origin_is_ineligible(self):
        for origin in ("substrate_error_fallback",
                       "substrate_guard_replacement",
                       "substrate_canned_reply",
                       "substrate_role_violation", "unknown"):
            self.assertEqual(self._reason(delivered_origin=origin),
                             f"origin={origin}")

    def test_a_non_ordinary_turn_is_ineligible(self):
        self.assertEqual(self._reason(turn_kind="dated"), "turn_kind=dated")

    def test_an_empty_reply_is_ineligible(self):
        self.assertEqual(self._reason(reply="   "), "empty_reply")


class IsolatedStoreTests(unittest.TestCase):
    """Candidates must not land anywhere a consumer could find them."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._path = Path(self._tmp.name) / "interpretation_candidates.jsonl"
        self._patch = mock.patch.object(fr, "_log_path",
                                        return_value=self._path)
        self._patch.start()
        self.addCleanup(self._patch.stop)
        self.addCleanup(self._tmp.cleanup)
        # 2026-09-05, F9: the activation epoch is established at startup, not
        # by a pass. Stamping it here mirrors what the daemon does when the
        # gate is on; without it every pass correctly refuses.
        fr.ensure_epoch()

    def _run(self, quote, **kw):
        base = dict(trace_id="t-1", reply=REPLY, surface="telegram_surface",
                    delivered_origin="model_output",
                    audit_changed_output=False, role_violation=False,
                    # F10, 2026-09-05: source-origin time is now required.
                    # Without it formation refuses, which is the point.
                    source_finalized_at="2099-01-01T00:00:00+00:00",
                    nominator=lambda t, i: quote)
        base.update(kw)
        with mock.patch.object(fr, "formation_enabled", return_value=True):
            return fr.run_formation_pass(**base)

    def _rows(self):
        return [json.loads(x) for x in
                self._path.read_text(encoding="utf-8").splitlines() if x.strip()]

    def test_a_valid_span_creates_a_candidate(self):
        row = self._run(SPAN)
        self.assertEqual(row["outcome"], OUTCOME_CANDIDATE_CREATED)
        self.assertEqual(row["candidate"]["text"], SPAN)
        self.assertEqual(row["candidate"]["epistemic_state"], "unadjudicated")
        self.assertEqual(row["candidate"]["identity_state"], "unadopted")
        self.assertEqual(row["candidacy_mechanism"],
                         "posthoc_extractive_self_nomination")

    def test_superseded_the_one_candidate_experiment_stops_after_the_first(self):
        """SUPERSEDED 2026-09-05 — the lifetime cap was retired by owner ruling A1; a prior candidate no longer disables formation."""
        self.assertFalse(hasattr(fr, "a_candidate_already_exists"))

    def test_superseded_the_stop_condition_never_inspects_content(self):
        """SUPERSEDED 2026-09-05 — the stop condition it guarded no longer exists (A1). Cardinality is now bounded per-occurrence by nominate() refusing multiple spans, which is asserted in tests/test_formation_ongoing_patch.py."""
        self.assertFalse(hasattr(fr, "a_candidate_already_exists"))

    def test_abstention_and_ineligibility_still_receipt(self):
        self.assertEqual(self._run(None)["outcome"], OUTCOME_NONE)
        self.assertEqual(
            self._run(SPAN, trace_id="t-3", audit_changed_output=True)["outcome"],
            OUTCOME_INELIGIBLE_SOURCE)
        # 2026-09-05, F9: the store also carries one non-cognitive epoch
        # record, which is not a receipt and is excluded here.
        receipts = [r for r in self._rows()
                    if r.get("record") != fr.FORMATION_EPOCH_KIND]
        self.assertEqual(len(receipts), 2)

    def test_the_store_is_a_dedicated_isolated_log(self):
        self._run(SPAN)
        self.assertTrue(self._path.exists())
        self.assertEqual(self._path.name, "interpretation_candidates.jsonl")

    def test_nothing_writes_to_memory_or_any_shared_store(self):
        import ast
        import inspect

        tree = ast.parse(inspect.getsource(fr))
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                mod = getattr(node, "module", "") or ""
                names = " ".join(a.name for a in node.names)
                blob = f"{mod} {names}"
                for banned in ("memory_manager", "chroma", "sqlite3",
                               "episodes", "dream", "soul", "reflection",
                               "moment_assembly", "m1_"):
                    self.assertNotIn(banned, blob)


class NoRetrocausalityTests(unittest.TestCase):
    """The pass runs after the reply is immutable and cannot touch it."""

    def test_the_wiring_is_downstream_of_audit_and_final_text(self):
        import inspect

        import daemon.maez_daemon as d

        lines = inspect.getsource(d).splitlines()

        def _line(needle, after=0):
            for i, ln in enumerate(lines):
                if i >= after and needle in ln:
                    return i
            raise AssertionError(f"not found after {after}: {needle}")

        audit_at = _line("reply = audit_assistant_text(")
        final_at = _line("_trace.set_final_text(", audit_at)
        formation_at = _line("run_formation_pass(", final_at)
        sent_at = _line("_trace.sent_text_hash = _final_hash", final_at)
        self.assertLess(audit_at, final_at)
        self.assertLess(final_at, formation_at,
                        "formation must follow finalisation")
        self.assertLess(formation_at, sent_at)

    def test_the_pass_cannot_alter_the_reply(self):
        """It returns a receipt; it never returns or rebinds text."""
        import inspect

        import daemon.maez_daemon as d

        source = inspect.getsource(d)
        self.assertIn("_formation = run_formation_pass(", source)
        self.assertNotIn("reply = run_formation_pass", source)

    def test_a_formation_failure_cannot_break_a_finished_turn(self):
        def boom(*a, **k):
            raise RuntimeError("nominator down")

        with mock.patch.object(fr, "formation_enabled", return_value=True), \
             mock.patch.object(fr, "_append", side_effect=boom):
            self.assertIsNone(fr.run_formation_pass(
                trace_id="t", reply=REPLY, surface="s",
                delivered_origin="model_output", audit_changed_output=False,
                role_violation=False, nominator=lambda t, i: SPAN))


class NominatorInputApertureTests(unittest.TestCase):
    def test_the_pass_carries_no_conversational_state(self):
        """Same resident brain, fresh message list: its entire epistemic
        input is the frozen artifact.

        Structural, not textual — the module's own docstring says "no
        history, no recall", which a substring scan would flag."""
        import ast
        import inspect
        import textwrap

        tree = ast.parse(textwrap.dedent(inspect.getsource(fr._build_nominator)))
        message_lists = [
            n for n in ast.walk(tree)
            if isinstance(n, ast.keyword) and n.arg == "messages"
        ]
        self.assertEqual(len(message_lists), 1)
        payload = message_lists[0].value
        self.assertIsInstance(payload, ast.List)
        # Exactly two messages, and the only variable content is the
        # frozen artifact text.
        self.assertEqual(len(payload.elts), 2)
        variables = {
            n.id for n in ast.walk(payload) if isinstance(n, ast.Name)
        }
        # 2026-09-05: the instruction is now a module constant, so it appears
        # as NOMINATION_INSTRUCTION rather than a local named `instruction`.
        self.assertEqual(variables, {"NOMINATION_INSTRUCTION", "artifact_text"})

    def test_the_prompt_does_not_ask_for_a_new_lesson(self):
        import inspect

        source = inspect.getsource(fr._build_nominator) + fr.NOMINATION_INSTRUCTION
        self.assertIn("copied character-for-character", source)
        # 2026-09-05, F3: wording changed when the two authored criteria were
        # removed. The extractive constraint survives; the preference does not.
        self.assertIn("Do not improve, shorten, rephrase", source)
        self.assertIn("NONE", source)
        for banned in ("what did you learn", "summarise", "summarize",
                       "write a lesson", "For example"):
            self.assertNotIn(banned, source)


class RecoveryIsNotBuiltTests(unittest.TestCase):
    def test_recovery_does_not_exist(self):
        self.assertTrue(fr.RECOVERY_IS_NOT_BUILT)
        import inspect

        source = inspect.getsource(fr)
        for banned in ("def recall", "def retrieve", "def recover",
                       "def expose", "prompt_snippet"):
            self.assertNotIn(banned, source)

    def test_no_prompt_assembly_reads_the_candidate_log(self):
        """Count literal references in this checkout, including the read-only cockpit."""
        root = Path(__file__).resolve().parents[1]
        hits = {}

        def unreadable(error):
            raise error

        for name in ("core", "daemon", "skills", "memory"):
            scanned = 0
            for directory, _, files in (root / name).walk(on_error=unreadable):
                for filename in files:
                    if filename.endswith(".py"):
                        path = directory / filename
                        count = path.read_text(encoding="utf-8").count("interpretation_candidates.jsonl")
                        if count:
                            hits[path.relative_to(root).as_posix()] = count
                        scanned += 1
            self.assertGreater(scanned, 0, name)
        self.assertEqual(hits, {
            "core/learning/formation_runtime.py": 1,
            "core/learning/recovery_aperture.py": 1,
            "core/cockpit/life.py": 1,
        })

    def test_both_readers_leave_the_store_intact_and_keep_candidate_text_private(self):
        from datetime import datetime, timezone
        from zoneinfo import ZoneInfo

        from core.cockpit.life import CockpitLifePaths, build_life
        from core.learning.recovery_aperture import enumerate_aperture

        now = datetime(2041, 2, 9, tzinfo=timezone.utc)
        secret = "TEST_ONLY_PRIVATE_CANDIDATE"
        with tempfile.TemporaryDirectory() as td:
            paths = CockpitLifePaths(logs_dir=Path(td) / "logs", memory_dir=Path(td) / "memory")
            with mock.patch("core.infra.paths.logs_dir", return_value=paths.logs_dir):
                fr._append({
                    "outcome": "candidate_created", "nominated_at": now.isoformat(),
                    "candidate_id": "c1", "candidate": {"candidate_id": "c1", "text": secret},
                })
                log = fr._log_path()
                before = log.read_bytes()
                self.assertIn(secret.encode(), before)
                receipt = enumerate_aperture(cue_trace_id="test", cue_text_sha256="digest")
                self.assertEqual([m.candidate_id for m in receipt.members], ["c1"])
                self.assertNotIn(secret, json.dumps(receipt.to_dict()))
                self.assertEqual(log.read_bytes(), before)
                life = build_life(paths=paths, now=now, tz=ZoneInfo("UTC"))
                events = [e for e in life["events"] if e["kind"] == "formation"]
                self.assertEqual([e["record_ref"]["candidate_id"] for e in events], ["c1"])
                self.assertNotIn(secret, json.dumps(life))
                self.assertEqual(log.read_bytes(), before)

    def test_the_c0_reader_cannot_carry_candidate_text_out(self):
        """The reason the reader above is safe: an absence in the type."""
        import dataclasses

        from core.learning.recovery_aperture import ApertureMember, ApertureReceipt

        member_fields = {f.name for f in dataclasses.fields(ApertureMember)}
        self.assertNotIn("text", member_fields)
        receipt_fields = {f.name for f in dataclasses.fields(ApertureReceipt)}
        self.assertNotIn("text", receipt_fields)
        # and the cue arrives hashed, never as the owner's words
        self.assertIn("cue_text_sha256", receipt_fields)
        self.assertNotIn("cue_text", receipt_fields)


if __name__ == "__main__":
    unittest.main()
