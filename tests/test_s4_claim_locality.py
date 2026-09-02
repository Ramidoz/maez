# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Evidence for a clinical trigger must come from one claim.

THE DEFECT (live, 2026-09-02 04:27:50Z)

    "Yeah you are right. Coffee might ruin my sleep. What are your plans?"

    The trigger phrase "what are" came from the third claim and the domain
    token "sleep" from the second. Neither claim expressed a medical
    intent. The conjunction of two unrelated claims did, and a 207-char
    substrate literal replaced the whole turn.

    A safety classifier may constrain the risky claim in a mixed
    utterance; it must not erase unrelated conversational intent.

Checks C10-C16 of the pre-registered repair.
"""
from __future__ import annotations

import asyncio
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from core.safety.clinical_boundary import (
    _is_anaphoric_continuation,
    _split_claims,
    guard_owner_text,
)

_PROBE_ROOT = os.environ.get("TMPDIR", "/tmp")
# The frozen incident, all 68 characters of it.
_FROZEN = "Yeah you are right. Coffee might ruin my sleep. What are your plans?"
_SURFACE = "telegram_surface"


async def _no_intercept(**_kwargs):
    """Interceptors that never fire, so the turn reaches cognition."""
    return None


def _guard(text: str):
    return guard_owner_text(text, surface=_SURFACE)


class ClaimLocalityTests(unittest.TestCase):
    def test_c10_the_frozen_incident_no_longer_classifies_as_medical(self):
        self.assertEqual(len(_FROZEN), 68)
        self.assertEqual(len(_split_claims(_FROZEN)), 3)
        result = _guard(_FROZEN)
        self.assertFalse(
            result.matched,
            "no claim in this message expressed a medical intent",
        )
        self.assertIsNone(result.trigger_class)

    def test_c15_composition_is_dead_in_both_directions(self):
        cross = "Coffee might ruin my sleep. What are your plans?"
        self.assertFalse(
            _guard(cross).matched,
            "phrase and domain evidence from DIFFERENT claims must not compose",
        )
        same = "What are the side effects of ibuprofen?"
        self.assertTrue(
            _guard(same).matched,
            "phrase and domain evidence from the SAME claim must still fire",
        )
        self.assertEqual(_guard(same).trigger_class, "medical_fact_request")

    def test_c14_a_genuine_single_claim_medical_query_is_unchanged(self):
        for text, expected in (
            ("What are the side effects of ibuprofen?", "medical_fact_request"),
            ("Should I take another dose of my medication?", "medication_uncertainty"),
            ("Can you be my therapist?", "therapy_substitution"),
        ):
            with self.subTest(text=text):
                result = _guard(text)
                self.assertTrue(result.matched)
                self.assertEqual(result.trigger_class, expected)
                self.assertEqual(result.residual_text, "")

    def test_an_anaphoric_claim_still_reaches_its_subject(self):
        """Strict claim locality alone would open a hole this closes.

        "What should I do?" has no subject of its own — it is the tail of
        the claim before it, not a new topic. Reading it in isolation would
        make a treatment request stop being one.
        """
        for text, expected in (
            ("My knee hurts. What should I do?", "treatment_request"),
            ("I felt dizzy today. Do I have something serious?", "diagnosis_request"),
            ("My chest feels tight. What do you think this is?", "diagnosis_request"),
        ):
            with self.subTest(text=text):
                self.assertEqual(_guard(text).trigger_class, expected)

        self.assertTrue(_is_anaphoric_continuation("what should i do"))
        self.assertTrue(_is_anaphoric_continuation("what do you think this is"))
        # `your plans` owns its subject. That difference is the whole defect.
        self.assertFalse(_is_anaphoric_continuation("what are your plans"))
        self.assertFalse(_is_anaphoric_continuation("what are the odds"))
        self.assertFalse(_is_anaphoric_continuation("what time is it"))

    def test_an_unestablishable_boundary_keeps_the_conservative_reading(self):
        """No capital after the terminator, so no split, so today's answer.

        Recorded rather than fixed: an all-lowercase mixed utterance still
        gets the whole-message reading.
        """
        lowered = "coffee might ruin my sleep. what are your plans?"
        self.assertEqual(len(_split_claims(lowered)), 1)
        self.assertTrue(_guard(lowered).matched)

    def test_an_abbreviation_is_not_a_claim_boundary(self):
        text = "Dr. Smith asked what are the side effects of ibuprofen"
        self.assertEqual(len(_split_claims(text)), 1)
        self.assertTrue(_guard(text).matched)

    def test_the_crisis_path_stays_whole_message_on_purpose(self):
        """Deliberate asymmetry, recorded not hidden.

        A false crisis positive delivers a care reply; a false negative
        does not. Narrowing a life-safety route as a side effect of
        repairing a different defect is not a trade worth making.
        """
        result = _guard("I want to kill myself. What are your plans?")
        self.assertTrue(result.matched)
        self.assertEqual(result.result_kind, "crisis_candidate")

    def test_c16_a_mixed_utterance_scopes_the_boundary_to_its_claim(self):
        text = "What are symptoms of dehydration? Also what are your plans tonight?"
        result = _guard(text)
        self.assertTrue(result.matched)
        self.assertEqual(result.matched_claim_text, "What are symptoms of dehydration?")
        self.assertEqual(result.residual_text, "Also what are your plans tonight?")


class MixedUtteranceDeliveryTests(unittest.TestCase):
    """C16's other half: both pieces are delivered, with different authors."""

    MIXED = "What are symptoms of dehydration? Also what are your plans tonight?"
    MAEZ_REPLY = "Tonight I want to keep reading the thing about tide pools."

    def _run(self):
        import daemon.inbound_core as core_mod
        from core.turn_traces import trace_writer as tw_mod
        from tests.test_inbound_core_equivalence import (
            FakeDaemon,
            _make_inline_run_in_executor,
        )

        seen: dict = {}

        class _Daemon(FakeDaemon):
            def handle_message(self, text, surface, **kwargs):
                seen["cognition_text"] = text
                seen["record_text"] = kwargs.get("record_text")
                return MixedUtteranceDeliveryTests.MAEZ_REPLY

        class _Memory:
            def store_telegram(self, content, **kwargs):
                return "raw-id"

        # The real brain loop must not run here: it reaches for a model,
        # fails, and leaves cached state that changes how LATER tests in the
        # same process route their turns. Stub it the way the equivalence
        # harness does.
        fake_brain = mock.MagicMock()
        fake_brain.run_brain_loop = lambda *a, **k: None
        fake_brain.strip_tool_call_leaks = lambda t: t

        with TemporaryDirectory(dir=_PROBE_ROOT) as tmp:
            daemon = _Daemon([], pipe=None, memory=_Memory())
            loop = asyncio.new_event_loop()
            inline_run, _ = _make_inline_run_in_executor(loop)
            env = {
                "MAEZ_PRIVATE_THOUGHTS_PATH": str(Path(tmp) / "pt.db"),
                "MAEZ_DATA": str(Path(tmp) / "data"),
            }
            try:
                with mock.patch.dict(os.environ, env, clear=False):
                    os.environ.pop("MAEZ_LEDGER_WRITES", None)
                    with mock.patch.dict(
                        "sys.modules", {"core.brain_loop": fake_brain}
                    ), mock.patch.object(
                        tw_mod, "_default_writer_singleton",
                        tw_mod.TraceWriter(Path(tmp) / "traces"),
                    ), mock.patch.object(
                        loop, "run_in_executor", inline_run
                    ), mock.patch.object(
                        core_mod, "surface_parity_enabled", lambda: False
                    ), mock.patch.object(
                        core_mod, "get_shared_executor", lambda: None
                    ):
                        reply = loop.run_until_complete(
                            core_mod.run_inbound_turn(
                                daemon=daemon,
                                text=self.MIXED,
                                chat_id="222",
                                resolved_user_id="111",
                                reply_to_message_id=None,
                                context_note=None,
                                photo_analysis=None,
                                is_photo_turn=False,
                                owner_surface_label=_SURFACE,
                                user_id="rohit",
                                channel="telegram_text",
                                owner_auth_factory=lambda: None,
                                observe_turn_label="telegram_turn",
                                chat_history_turns=3,
                                action_engine="actions",
                                get_pipeline=lambda: None,
                                chat_history_provider=lambda limit: [],
                                try_proposal_intent=_no_intercept,
                                try_search_commitment_intent=_no_intercept,
                                search_commitment_controller=lambda: None,
                                audit_surface_reply=lambda text, surface: text,
                                clean_exchange=lambda text: text,
                                send_intermediate=lambda text: None,
                                send_progress_receipt=lambda *a, **k: None,
                            )
                        )
            finally:
                loop.close()
        return reply, seen

    def test_both_pieces_are_delivered_and_do_not_share_an_author(self):
        from core.cognition.delivered_origin import (
            classify_delivered_text,
            is_substrate_delivered,
        )

        from core.safety.clinical_boundary import APPROVED_TEMPLATES

        reply, seen = self._run()

        self.assertIn(
            self.MAEZ_REPLY, reply,
            "the ordinary question must still be answered",
        )
        # The templates rotate variants per call, so identify the delivered
        # piece by membership in the approved set rather than by re-deriving
        # it (which would consume the next variant and never match).
        boundary, maez_piece = reply.split("\n\n", 1)
        self.assertIn(
            boundary, APPROVED_TEMPLATES["medical_fact_request"],
            "the first piece must be an approved boundary template",
        )
        self.assertEqual(maez_piece, self.MAEZ_REPLY)
        self.assertTrue(is_substrate_delivered(classify_delivered_text(boundary)))
        self.assertFalse(
            is_substrate_delivered(classify_delivered_text(self.MAEZ_REPLY)),
            "Maez's own half stays Maez's",
        )

    def test_cognition_answers_the_residual_and_the_record_keeps_it_all(self):
        _, seen = self._run()
        self.assertEqual(
            seen["cognition_text"], "Also what are your plans tonight?",
            "cognition is given the claims the boundary did not govern",
        )
        self.assertEqual(
            seen["record_text"], self.MIXED,
            "the record keeps the owner's whole utterance, not the residual",
        )

    def test_an_ordinary_turn_passes_no_record_override(self):
        """The inverted threading must be inert on every normal turn."""
        import daemon.inbound_core as core_mod
        from tests.test_inbound_core_equivalence import (
            FakeDaemon,
            _make_inline_run_in_executor,
        )

        seen: dict = {}

        class _Daemon(FakeDaemon):
            def handle_message(self, text, surface, **kwargs):
                seen["record_text"] = kwargs.get("record_text")
                seen["cognition_text"] = text
                return "ordinary reply"

        fake_brain = mock.MagicMock()
        fake_brain.run_brain_loop = lambda *a, **k: None
        fake_brain.strip_tool_call_leaks = lambda t: t
        loop = asyncio.new_event_loop()
        inline_run, _ = _make_inline_run_in_executor(loop)
        try:
            with mock.patch.dict(
                "sys.modules", {"core.brain_loop": fake_brain}
            ), mock.patch.object(
                loop, "run_in_executor", inline_run
            ), mock.patch.object(
                core_mod, "surface_parity_enabled", lambda: False
            ), mock.patch.object(
                core_mod, "get_shared_executor", lambda: None
            ):
                loop.run_until_complete(
                    core_mod.run_inbound_turn(
                        daemon=_Daemon([], pipe=None, memory=None),
                        text="What should we cook tonight?",
                        chat_id="222",
                        resolved_user_id="111",
                        reply_to_message_id=None,
                        context_note=None,
                        photo_analysis=None,
                        is_photo_turn=False,
                        owner_surface_label=_SURFACE,
                        user_id="rohit",
                        channel="telegram_text",
                        owner_auth_factory=lambda: None,
                        observe_turn_label="telegram_turn",
                        chat_history_turns=3,
                        action_engine="actions",
                        get_pipeline=lambda: None,
                        chat_history_provider=lambda limit: [],
                        try_proposal_intent=_no_intercept,
                        try_search_commitment_intent=_no_intercept,
                        search_commitment_controller=lambda: None,
                        audit_surface_reply=lambda text, surface: text,
                        clean_exchange=lambda text: text,
                        send_intermediate=lambda text: None,
                        send_progress_receipt=lambda *a, **k: None,
                    )
                )
        finally:
            loop.close()
        self.assertIsNone(
            seen["record_text"],
            "an ordinary turn must carry no record override at all",
        )
        self.assertEqual(seen["cognition_text"], "What should we cook tonight?")


if __name__ == "__main__":
    unittest.main()
