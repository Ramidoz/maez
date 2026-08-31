# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Phase 2B-C0 — the search boundary is provable and nothing was exposed.

    exhaustive SEARCH != exhaustive EXPOSURE

C0's whole value is that it can prove the first while structurally
refusing the second.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core.learning import recovery_aperture as ra
from core.learning.interpretation_candidate import (
    APERTURE_SEARCHED_COMPLETE, APERTURE_COVERAGE_UNKNOWN,
    SELECTION_NOT_RUN, DELIVERY_NOT_ATTEMPTED,
)

SECRET = "the exact 93-character span Maez formed and nobody may leak"


def _store(tmp: Path, rows) -> Path:
    p = tmp / "interpretation_candidates.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    return p


def _candidate_row(cid="ic-1", text=SECRET, src="trace-form"):
    return {"outcome": "candidate_created", "source_artifact_id": src,
            "candidate": {"candidate_id": cid, "text": text,
                          "content_digest": "d" * 64,
                          "derived_in_trace_id": src}}


class TheApertureIsProvableAndComplete(unittest.TestCase):
    def test_every_candidate_is_named_with_identity_and_digest(self):
        with tempfile.TemporaryDirectory() as d:
            p = _store(Path(d), [_candidate_row("ic-1"), _candidate_row("ic-2")])
            r = ra.enumerate_aperture(cue_trace_id="cue", cue_text_sha256="h",
                                      store_path=p)
        self.assertTrue(r.coverage_known)
        self.assertEqual(r.candidate_count, 2)
        self.assertEqual({m.candidate_id for m in r.members}, {"ic-1", "ic-2"})
        for m in r.members:
            self.assertEqual(m.aperture_state, APERTURE_SEARCHED_COMPLETE)
            self.assertTrue(m.content_digest)
            self.assertTrue(m.formed_in_trace_id)

    def test_an_empty_store_is_known_complete_not_unknown(self):
        with tempfile.TemporaryDirectory() as d:
            r = ra.enumerate_aperture(cue_trace_id="cue", cue_text_sha256="h",
                                      store_path=Path(d) / "absent.jsonl")
        self.assertTrue(r.coverage_known)
        self.assertEqual(r.candidate_count, 0)

    def test_an_unreadable_row_makes_coverage_unknown_not_empty(self):
        """Negative recovery without coverage is invalid — so say unknown."""
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "interpretation_candidates.jsonl"
            p.write_text(json.dumps(_candidate_row()) + "\n{not json\n",
                         encoding="utf-8")
            r = ra.enumerate_aperture(cue_trace_id="cue", cue_text_sha256="h",
                                      store_path=p)
        self.assertFalse(r.coverage_known)
        for m in r.members:
            self.assertEqual(m.aperture_state, APERTURE_COVERAGE_UNKNOWN)


class NothingWasExposed(unittest.TestCase):
    def test_the_member_type_has_no_text_field_at_all(self):
        """An absence in the type, not a discipline at the call site."""
        names = {f.name for f in dataclasses.fields(ra.ApertureMember)}
        self.assertNotIn("text", names)
        self.assertNotIn("candidate_text", names)

    def test_candidate_text_appears_nowhere_in_the_serialised_receipt(self):
        with tempfile.TemporaryDirectory() as d:
            p = _store(Path(d), [_candidate_row(text=SECRET)])
            r = ra.enumerate_aperture(cue_trace_id="cue", cue_text_sha256="h",
                                      store_path=p)
        blob = json.dumps(r.to_dict())
        self.assertNotIn(SECRET, blob)
        self.assertNotIn(SECRET[:20], blob)

    def test_the_owner_cue_text_is_referenced_by_hash_never_copied(self):
        cue = "an ordinary thing the owner said"
        with tempfile.TemporaryDirectory() as d:
            p = _store(Path(d), [_candidate_row()])
            r = ra.enumerate_aperture(
                cue_trace_id="cue-1",
                cue_text_sha256=hashlib.sha256(cue.encode()).hexdigest(),
                store_path=p)
        blob = json.dumps(r.to_dict())
        self.assertNotIn(cue, blob)
        self.assertIn(hashlib.sha256(cue.encode()).hexdigest(), blob)


class NoSelectorAndNoDeliveryExist(unittest.TestCase):
    def test_selection_is_not_run_never_not_selected(self):
        """`not_selected` would assert a process considered and declined."""
        with tempfile.TemporaryDirectory() as d:
            p = _store(Path(d), [_candidate_row()])
            r = ra.enumerate_aperture(cue_trace_id="c", cue_text_sha256="h",
                                      store_path=p)
        for m in r.members:
            self.assertEqual(m.selection_state, SELECTION_NOT_RUN)
            self.assertEqual(m.delivery_state, DELIVERY_NOT_ATTEMPTED)

    def test_the_receipt_states_where_it_ran_relative_to_cognition(self):
        with tempfile.TemporaryDirectory() as d:
            p = _store(Path(d), [_candidate_row()])
            r = ra.enumerate_aperture(cue_trace_id="c", cue_text_sha256="h",
                                      store_path=p)
        self.assertEqual(r.enumerated_at_stage, ra.STAGE_DOWNSTREAM_OF_REPLY)


class GatingAndEligibility(unittest.TestCase):
    def test_the_pass_is_off_by_default(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(ra.APERTURE_FLAG, None)
            self.assertIsNone(ra.run_aperture_pass(cue_trace_id="c",
                                                   cue_text_sha256="h",
                                                   surface="telegram_surface",
                                                   turn_kind="ordinary"))

    def test_eligibility_is_structural_and_ignores_what_the_owner_said(self):
        self.assertTrue(ra.turn_is_eligible_cue(surface="telegram_surface",
                                                turn_kind="ordinary"))
        self.assertFalse(ra.turn_is_eligible_cue(surface="cron_surface",
                                                 turn_kind="ordinary"))

    def test_eligibility_cannot_depend_on_cue_text_by_construction(self):
        """Structural, not a substring hunt.

        Subtlety is an experimental classification, not substrate logic.
        The guarantee is an ABSENCE IN THE SIGNATURE: no function here
        receives the owner's words, so none can branch on them. The cue
        travels as a trace id and a hash and nothing else.
        """
        import inspect

        sig = inspect.signature(ra.turn_is_eligible_cue)
        self.assertEqual(set(sig.parameters), {"surface", "turn_kind"})

        for fn in (ra.enumerate_aperture, ra.run_aperture_pass):
            params = set(inspect.signature(fn).parameters)
            self.assertIn("cue_text_sha256", params)
            for forbidden in ("cue_text", "owner_question", "user_text",
                              "reply", "text"):
                self.assertNotIn(forbidden, params,
                                 f"{fn.__name__} must never receive raw cue text")


class OrdinaryCognitionIsUnchanged(unittest.TestCase):
    """Requirement 10 — C0 changes telemetry and store ancestry only."""

    def test_no_prompt_building_module_imports_the_aperture_organ(self):
        import ast
        for path in ("core/routing/focused_cognition.py",
                     "core/cognition/body_evidence.py",
                     "core/routing/prompt_delivery_receipt.py"):
            tree = ast.parse(Path(path).read_text())
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom):
                    self.assertNotIn("recovery_aperture", node.module or "",
                                     f"{path} must not see the aperture organ")
                elif isinstance(node, ast.Import):
                    for a in node.names:
                        self.assertNotIn("recovery_aperture", a.name)

    def test_running_the_pass_does_not_alter_the_system_prompt_bytes(self):
        from core.routing import focused_cognition as fc

        class _M:
            def __init__(s, c): s.content = c
        class _R:
            def __init__(s, c): s.message = _M(c)

        items = [fc.EvidenceItem(local_label="E1", source_type="dialogue_anchor",
                                 text="User: a\nMaez: a", durable_id="d1")]
        ws = fc.WorkingSet(items=items, ordered_evidence_text="[E1] a",
                           owner_question="q", working_set_chars=10,
                           working_set_tokens_est=2)
        flags = {"MAEZ_LEAN_CONVERSATION_ENABLED": "1",
                 "MAEZ_LEAN_CONVERSATION_SHADOW": "1",
                 "MAEZ_HELD_NOW_ENABLED": "1"}

        def capture():
            seen = {}
            def chat_fn(**kw):
                seen["m"] = kw["messages"]
                return _R("ok")
            with mock.patch.dict(os.environ, flags):
                fc.focused_synthesize(ws, surface="test_surface", chat_fn=chat_fn,
                                      model="m", turn_kind="ordinary")
            return next(x["content"] for x in seen["m"] if x["role"] == "system")

        before = capture()
        with tempfile.TemporaryDirectory() as d:
            p = _store(Path(d), [_candidate_row()])
            with mock.patch.dict(os.environ, {ra.APERTURE_FLAG: "1"}):
                with mock.patch.object(ra, "_append", lambda row: None):
                    ra.run_aperture_pass(cue_trace_id="c", cue_text_sha256="h",
                                         surface="telegram_surface",
                                         turn_kind="ordinary", store_path=p)
        after = capture()
        self.assertEqual(before, after, "C0 must not move one byte of cognition")


if __name__ == "__main__":
    unittest.main()
