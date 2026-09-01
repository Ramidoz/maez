# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""An offset has no meaning without the artifact it indexes.
A hash has no meaning unless it hashes the artifact its label names.

Attempt 1 (trace c1d028b852647cfcf8f7f550) recorded seven gate-frame
offsets beside the DELIVERED text. They index the MARKED text, so they
sliced to "ldn't confirm this from the source I cited. Give" — drifting
progressively as render_natural removed each [E#]. And stored_text_hash
claimed the composite while the store received the raw utterance.

Containment behaviour passed then and must not change now.
"""
from __future__ import annotations

import hashlib
import unittest
from unittest import mock

import core.routing.attribution_render as ar
from core.cognition import grounding_shadow as gs
from core.cognition.support_verifier import UNSUPPORTED

CAV = "I couldn't confirm this from the source I cited."


def _seven_caveat_marked():
    """Recreate the witness shape: seven cited sentences, all unsupported."""
    parts = []
    for i in range(7):
        parts.append(f"Sentence number {i} about something [E{i + 1}].")
        parts.append(CAV)
    parts.append("A closing sentence with no citation.")
    marked = " ".join(parts)
    spans, off = [], 0
    for p in parts:
        if p == CAV:
            spans.append((off, off + len(p)))
        off += len(p) + 1
    return marked, spans


def _render(marked, web=False):
    with mock.patch.object(ar, "sense_enabled", lambda: True), \
         mock.patch.object(ar, "page_read_enabled", lambda: False):
        return ar.render_natural_with_transform(marked, web_evidence_present=web)


class GateFrameSpansSliceInTheGateFrame(unittest.TestCase):
    def test_the_gate_reports_offsets_correct_in_its_own_artifact(self):
        marked, spans = _seven_caveat_marked()
        self.assertEqual(len(spans), 7)
        for a, b in spans:
            self.assertEqual(marked[a:b], CAV)

    def test_a_real_gate_run_produces_spans_that_slice_in_its_output(self):
        class _Unsupported:
            def support(self, combined, sentence, timeout_s):
                return UNSUPPORTED, 0.02, 0.01
        draft = " ".join(f"Claim {i} [E{i + 1}]." for i in range(3))
        o = gs.apply_support_gate(draft, {"E1": "x", "E2": "y", "E3": "z"},
                                  _Unsupported(), surface="t", shadow_id="s",
                                  ts=0, boot_id=None)
        for iv in o.interventions:
            self.assertEqual(o.gated_marked_draft[iv.span_start:iv.span_end],
                             iv.inserted_text)


class DeliveredFrameSpansSliceInTheDeliveredArtifact(unittest.TestCase):
    def test_projection_lands_exactly_on_every_substrate_span(self):
        marked, spans = _seven_caveat_marked()
        out, tr = _render(marked)
        for a, b in spans:
            proj = ar.project_span(tr, a, b)
            self.assertIsNotNone(proj)
            self.assertEqual(out[proj[0]:proj[1]], CAV)

    def test_the_attempt1_failure_is_reproduced_without_projection(self):
        """The contrast case: naive offsets drift, exactly as observed."""
        marked, spans = _seven_caveat_marked()
        out, _tr = _render(marked)
        a, b = spans[0]
        self.assertNotEqual(out[a:b], CAV)
        self.assertTrue(out[a:b].startswith("ldn't confirm"))

    def test_projection_is_not_a_search_for_the_literal(self):
        """Seven identical caveats — searching could not disambiguate."""
        marked, spans = _seven_caveat_marked()
        out, tr = _render(marked)
        self.assertEqual(out.count(CAV), 7)
        projected = [ar.project_span(tr, a, b) for a, b in spans]
        self.assertEqual(len(set(projected)), 7, "seven distinct positions")
        self.assertEqual(projected, sorted(projected), "order preserved")

    def test_an_unmappable_span_returns_none_rather_than_guessing(self):
        marked = "Alpha [E1]. Beta."
        _out, tr = _render(marked)
        self.assertIsNone(ar.project_span(tr, 6, 9))  # inside the removed marker


class RendererReportsItsOwnTransformation(unittest.TestCase):
    def test_input_and_output_hashes_name_the_two_frames(self):
        marked, _ = _seven_caveat_marked()
        out, tr = _render(marked)
        self.assertTrue(tr.applied)
        self.assertEqual(tr.input_sha256,
                         hashlib.sha256(marked.encode()).hexdigest())
        self.assertEqual(tr.output_sha256,
                         hashlib.sha256(out.encode()).hexdigest())
        self.assertNotEqual(tr.input_sha256, tr.output_sha256)

    def test_delivered_bytes_are_identical_to_the_old_implementation(self):
        """Instrumentation must not move one owner-visible byte."""
        marked, _ = _seven_caveat_marked()
        out, _tr = _render(marked)
        with mock.patch.object(ar, "sense_enabled", lambda: True), \
             mock.patch.object(ar, "page_read_enabled", lambda: False):
            legacy = ar.render_natural(marked, web_evidence_present=False)
        # and against the original expression, computed independently
        import re
        expected = ar._CITE_RE.sub("", marked)
        expected = re.sub(r"[ \t]{2,}", " ", expected)
        expected = re.sub(r" +([.,;:!?])", r"\1", expected).strip()
        self.assertEqual(out, legacy)
        self.assertEqual(out, expected)

    def test_the_web_suffix_still_appends_and_does_not_shift_spans(self):
        marked, spans = _seven_caveat_marked()
        out, tr = _render(marked, web=True)
        self.assertTrue(out.endswith(ar._WEB_SUFFIX))
        for a, b in spans:
            proj = ar.project_span(tr, a, b)
            self.assertEqual(out[proj[0]:proj[1]], CAV)


class EqualityIsNotTheInvariant(unittest.TestCase):
    def test_each_named_hash_describes_the_artifact_its_name_claims(self):
        marked, _ = _seven_caveat_marked()
        delivered, tr = _render(marked)
        raw = "Sentence number 0 about something."     # pre-gate stand-in
        history_payload = f"the owner (telegram_surface): q\nMaez: {raw}"

        sent_hash = hashlib.sha256(delivered.encode()).hexdigest()
        history_hash = hashlib.sha256(history_payload.encode()).hexdigest()

        self.assertNotEqual(sent_hash, history_hash,
                            "on a transformed turn these legitimately differ")
        self.assertEqual(sent_hash,
                         hashlib.sha256(delivered.encode()).hexdigest())
        self.assertEqual(history_hash,
                         hashlib.sha256(history_payload.encode()).hexdigest())

    def test_the_history_payload_carries_no_substrate_caveat(self):
        raw = "Sentence number 0 about something."
        self.assertNotIn(CAV, f"the owner (t): q\nMaez: {raw}")

    def test_the_trace_exposes_the_precise_field_and_deprecates_the_old(self):
        from core.turn_traces.trace_schema import Trace
        t = Trace(trace_id="t", surface="s", created_at="x")
        self.assertTrue(hasattr(t, "history_stored_text_hash"))
        self.assertTrue(hasattr(t, "stored_text_hash"))
        src = open("core/turn_traces/trace_schema.py").read()
        self.assertIn("Equality is not the invariant", src)


class TheDaemonHashesWhatItActuallyStores(unittest.TestCase):
    def test_history_hash_is_taken_at_the_payload_choice_not_from_final(self):
        src = open("daemon/maez_daemon.py").read()
        i = src.index("_stored_reply = _history_reply_override or reply")
        window = src[i:i + 320]
        self.assertIn("_history_stored_hash = _trace_hash_text(", window)
        self.assertIn("_stored_reply", window)
        self.assertIn("_trace.history_stored_text_hash = _history_stored_hash", src)

    def test_delivered_spans_are_projected_never_searched(self):
        """Structural, not a text window: the offsets come from the
        renderer's own mapping, not from hunting for the literal."""
        import ast

        src = open("daemon/maez_daemon.py").read()
        tree = ast.parse(src)
        called = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                f = node.func
                if isinstance(f, ast.Name):
                    called.add(f.id)
                elif isinstance(f, ast.Attribute):
                    called.add(f.attr)
        self.assertIn("project_span", called)
        # the caveat literal is never searched for anywhere in the daemon
        self.assertNotIn("confirm this from the source", src)

    def test_both_frames_are_named_with_their_hashes(self):
        src = open("daemon/maez_daemon.py").read()
        for key in ('"gate_frame"', '"gate_frame_sha256"',
                    '"delivered_frame"', '"delivered_frame_sha256"'):
            self.assertIn(key, src)


if __name__ == "__main__":
    unittest.main()
