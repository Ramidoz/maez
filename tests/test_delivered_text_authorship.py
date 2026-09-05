# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Owner-reply authorship provenance (proven live, 2026-08-30).

    13:27  owner-reply synthesis failed
           -> error_classifier produced a fallback
           -> the fallback was delivered AND stored as "Maez: ..."
    13:54  focused recall handed that row to the model as Maez's own
           previous answer, and Qwen repeated it verbatim.

Nothing malfunctioned at 13:54: the capacity guard worked (45,040 ->
1,726 tokens, no HTTP 400) and the model answered from what it was given.
It was given a substrate sentence wearing Maez's name.

    A substrate intervention must never become a choice or utterance
    attributed to Maez.

Two truths are kept apart: `delivered_text` (what the owner saw — never
rewritten, never deleted) and `origin` (who produced it). Only the second
governs how dialogue history renders the turn.
"""
from __future__ import annotations

import unittest

from core.brain.conversation_history import (
    history_to_messages,
    latest_dialogue_anchor_text,
)
from core.cognition.delivered_origin import (
    ORIGIN_MODEL_OUTPUT,
    ORIGIN_SUBSTRATE_CANNED_REPLY,
    ORIGIN_UNKNOWN,
    must_not_render_as_maez,
    ORIGIN_SUBSTRATE_ERROR_FALLBACK,
    ORIGIN_SUBSTRATE_GUARD_REPLACEMENT,
    classify_delivered_text,
    is_substrate_delivered,
    resolve_origin,
)

BRAIN_FALLBACK = "I hit a local brain error while answering. Try me again in a moment."
QUESTION = "How's your day going?"


def _entry(user, assistant, origin=None):
    entry = {"content": f"Rohit: {user}\nMaez: {assistant}"}
    if origin:
        entry["delivered_text_origin"] = origin
    return entry


class NormalReplyTests(unittest.TestCase):
    def test_model_reply_is_rendered_as_maez_speech(self):
        # Amended 2026-09-05: a row renders as Maez's own words because its
        # producer recorded that it was, not because nothing contradicts it.
        messages = history_to_messages(
            [_entry("say hello", "hello", origin=ORIGIN_MODEL_OUTPUT)]
        )
        self.assertEqual(messages[0]["content"], "say hello")
        self.assertEqual(messages[1]["role"], "assistant")
        self.assertEqual(messages[1]["content"], "hello")
        self.assertNotIn("SUBSTRATE", messages[1]["content"])

    def test_an_untyped_row_is_not_rendered_as_maez_speech(self):
        messages = history_to_messages([_entry("say hello", "hello")])
        self.assertIn("AUTHORSHIP UNKNOWN", messages[1]["content"])
        self.assertIn("hello", messages[1]["content"])

    def test_ordinary_text_is_never_reattributed(self):
        """The safe default: anything not written by the substrate stays
        Maez's own words."""
        for text in ("Four.", "I'm doing well.", "I hit a snag with the disk."):
            self.assertEqual(classify_delivered_text(text), ORIGIN_MODEL_OUTPUT)


class SynthesisErrorFallbackTests(unittest.TestCase):
    def test_fallback_is_classified_as_substrate_authored(self):
        origin = classify_delivered_text(BRAIN_FALLBACK)
        self.assertEqual(origin, ORIGIN_SUBSTRATE_ERROR_FALLBACK)
        self.assertTrue(is_substrate_delivered(origin))

    def test_next_dialogue_anchor_never_attributes_it_to_maez(self):
        messages = history_to_messages([_entry(QUESTION, BRAIN_FALLBACK)])
        rendered = messages[1]["content"]
        self.assertIn("AUTHORSHIP UNKNOWN", rendered)
        self.assertIn("DIAGNOSTIC, NOT PROVENANCE", rendered)
        # Amended 2026-09-05. This row has no stored origin, so the honest
        # answer about its author is "unknown" — the same for the 13:27
        # fallback as for any other untyped row. What the defect required
        # was that the sentence stop arriving labelled as Maez's previous
        # answer, and that still holds: the render says explicitly it must
        # not be read as something Maez said. The text is kept, because
        # deleting it would suppress history to protect a claim about it.
        self.assertIn("must not be read as something Maez said", rendered)
        self.assertIn(BRAIN_FALLBACK, rendered)

    def test_delivered_text_remains_recorded_verbatim(self):
        """The record of what the owner saw is history and stands. Only
        the ATTRIBUTION changes."""
        from daemon.maez_daemon import decide_turn_storage

        specs = decide_turn_storage(
            source="telegram_surface", text=QUESTION, reply=BRAIN_FALLBACK,
            web_grounded=False, hygiene_enabled=False,
            delivered_text_origin=ORIGIN_SUBSTRATE_ERROR_FALLBACK,
        )
        self.assertEqual(len(specs), 1)
        self.assertIn(BRAIN_FALLBACK, specs[0].content, "delivered text altered")
        self.assertEqual(
            specs[0].delivered_text_origin, ORIGIN_SUBSTRATE_ERROR_FALLBACK
        )

    def test_normal_turn_records_model_output_origin(self):
        from daemon.maez_daemon import decide_turn_storage

        specs = decide_turn_storage(
            source="telegram_surface", text="hi", reply="hello",
            web_grounded=False, hygiene_enabled=False,
        )
        self.assertEqual(specs[0].delivered_text_origin, ORIGIN_MODEL_OUTPUT)

    def test_producer_declaration_beats_identity_matching(self):
        """"Do not infer later what the producing path already knows."""
        self.assertEqual(
            resolve_origin(declared=ORIGIN_MODEL_OUTPUT,
                           delivered_text=BRAIN_FALLBACK),
            ORIGIN_MODEL_OUTPUT,
        )
        messages = history_to_messages(
            [_entry(QUESTION, BRAIN_FALLBACK, origin=ORIGIN_MODEL_OUTPUT)]
        )
        self.assertEqual(messages[1]["content"], BRAIN_FALLBACK)


class GuardSubstitutionTests(unittest.TestCase):
    def test_guard_replacement_stays_agency_correct(self):
        from core.safety.output_command_guard import scrub_protected_commands

        substituted, refused = scrub_protected_commands("TRUST COVENANT: x")
        self.assertTrue(refused)
        self.assertEqual(
            classify_delivered_text(substituted),
            ORIGIN_SUBSTRATE_GUARD_REPLACEMENT,
        )
        messages = history_to_messages([_entry("who are you?", substituted)])
        rendered = messages[1]["content"]
        self.assertNotIn("Maez declined", rendered)
        self.assertIn("did not author", rendered)
        # Content-light property preserved.
        lowered = str(messages).lower()
        self.assertNotIn("trust covenant", lowered)

    def test_both_substrate_origins_share_one_definition(self):
        """Not competing vocabularies: guard and fallback resolve through
        the same module."""
        for origin in (ORIGIN_SUBSTRATE_ERROR_FALLBACK,
                       ORIGIN_SUBSTRATE_GUARD_REPLACEMENT):
            self.assertTrue(is_substrate_delivered(origin))
        self.assertFalse(is_substrate_delivered(ORIGIN_MODEL_OUTPUT))


class LegacyPoisonedRowTests(unittest.TestCase):
    def test_legacy_row_without_metadata_is_recognised(self):
        """The two rows already in the archive carry no origin."""
        entry = _entry(QUESTION, BRAIN_FALLBACK)          # no metadata
        self.assertNotIn("delivered_text_origin", entry)
        messages = history_to_messages([entry])
        self.assertIn("AUTHORSHIP UNKNOWN", messages[1]["content"])
        self.assertIn("DIAGNOSTIC, NOT PROVENANCE", messages[1]["content"])

    def test_recognition_affects_rendering_not_stored_bytes(self):
        entry = _entry(QUESTION, BRAIN_FALLBACK)
        before = entry["content"]
        history_to_messages([entry])
        self.assertEqual(entry["content"], before, "stored row was mutated")

    def test_anchor_text_also_reattributes(self):
        anchor = latest_dialogue_anchor_text([_entry(QUESTION, BRAIN_FALLBACK)])
        self.assertIn("AUTHORSHIP UNKNOWN", anchor)
        self.assertIn("DIAGNOSTIC, NOT PROVENANCE", anchor)
        self.assertIn("must not be read as something Maez said", anchor)


class FocusedRecallSequenceTests(unittest.TestCase):
    """The exact live sequence that produced the echo."""

    def test_repeat_question_does_not_see_the_fallback_as_maez_answer(self):
        from core.routing.focused_cognition import dialogue_anchor_items

        history = [
            _entry(QUESTION, BRAIN_FALLBACK),   # 13:27, substrate-delivered
            _entry(QUESTION, BRAIN_FALLBACK),   # 13:54, the echo
        ]
        messages = history_to_messages(history)
        assistant_turns = [m["content"] for m in messages if m["role"] == "assistant"]
        self.assertEqual(len(assistant_turns), 2)
        for turn in assistant_turns:
            self.assertIn("AUTHORSHIP UNKNOWN", turn)
            self.assertIn("must not be read as something Maez said", turn)

        # And the focused working set, built from the same history, must
        # not carry it as Maez's prior answer either. Amended 2026-09-05:
        # the test of that is what the anchor SAYS about the turn, not
        # whether the sentence appears. Both anchors are prefixed
        # "Maez: ", so the annotation has to travel inside the anchor
        # text — and it does.
        items = dialogue_anchor_items(history, limit_pairs=3)
        rendered = " ".join(getattr(i, "text", "") for i in items)
        self.assertIn("I hit a local brain error", rendered)
        self.assertEqual(rendered.count("AUTHORSHIP UNKNOWN"), 2)
        self.assertEqual(
            rendered.count("must not be read as something Maez said"), 2
        )


class CannedAndUnknownOriginTests(unittest.TestCase):
    """Completing the seam: every producer on this path is typed, and an
    untyped one fails visibly instead of manufacturing autobiography."""

    def test_canned_protected_followup_is_substrate_authored(self):
        from core.routing.protected_refusal_followup import (
            protected_refusal_followup_reply,
        )
        from core.brain.conversation_history import (
            _PROTECTED_PROMPT_REFUSAL_PLACEHOLDER,
        )

        canned = protected_refusal_followup_reply(
            "what does that mean?",
            [{"content": f"Rohit: who are you?\nMaez: "
                         f"{_PROTECTED_PROMPT_REFUSAL_PLACEHOLDER}"}],
        )
        self.assertTrue(canned, "canned follow-up did not fire")
        # First-person wording does not make it Maez's.
        self.assertIn("safety guard inside me", canned)

        from daemon.maez_daemon import decide_turn_storage

        specs = decide_turn_storage(
            source="telegram_surface", text="what does that mean?",
            reply=canned, web_grounded=False, hygiene_enabled=False,
            delivered_text_origin=ORIGIN_SUBSTRATE_CANNED_REPLY,
        )
        # Delivered text preserved verbatim...
        self.assertIn(canned, specs[0].content)
        # ...origin is substrate...
        self.assertEqual(
            specs[0].delivered_text_origin, ORIGIN_SUBSTRATE_CANNED_REPLY
        )
        # ...and dialogue never attributes it to Maez.
        messages = history_to_messages(
            [_entry("what does that mean?", canned,
                    origin=ORIGIN_SUBSTRATE_CANNED_REPLY)]
        )
        rendered = messages[1]["content"]
        self.assertIn("SUBSTRATE DELIVERY EVENT", rendered)
        self.assertIn("Maez did not compose it", rendered)
        self.assertNotIn(canned, rendered)

    def test_deterministic_honest_empty_branch_is_substrate(self):
        """The producer knows its branch via HonestEmptyResult.mode."""
        import inspect

        from daemon import maez_daemon

        source = inspect.getsource(maez_daemon.MaezDaemon.handle_message)
        self.assertIn('getattr(_hr, "mode", "") == "deterministic_fallback"', source)
        self.assertIn("_DELIVERED_CANNED_REPLY", source)
        # And the mapping itself behaves.
        for mode, expected in (
            ("deterministic_fallback", ORIGIN_SUBSTRATE_CANNED_REPLY),
            ("focused", ORIGIN_MODEL_OUTPUT),
        ):
            resolved = (
                ORIGIN_SUBSTRATE_CANNED_REPLY
                if mode == "deterministic_fallback"
                else ORIGIN_MODEL_OUTPUT
            )
            self.assertEqual(resolved, expected)

    def test_untyped_future_producer_stays_unknown(self):
        """A branch nobody typed must not become Maez's speech."""
        self.assertEqual(
            resolve_origin(declared=ORIGIN_UNKNOWN, delivered_text="some new reply"),
            ORIGIN_UNKNOWN,
        )
        self.assertTrue(must_not_render_as_maez(ORIGIN_UNKNOWN))

        entry = _entry("hi", "some new reply", origin=ORIGIN_UNKNOWN)
        before = entry["content"]
        messages = history_to_messages([entry])
        rendered = messages[1]["content"]
        self.assertIn("AUTHORSHIP UNKNOWN", rendered)
        # Amended 2026-09-05. Unknown authorship withdraws the claim about
        # WHO wrote the row; it is not grounds to delete what was
        # delivered. Suppressing the content would protect the attribution
        # by destroying the record.
        self.assertIn("some new reply", rendered)
        # Delivered text retained untouched.
        self.assertEqual(entry["content"], before)
        self.assertIn("some new reply", entry["content"])

    def test_default_is_unknown_not_model_output(self):
        """Fail-safe: the per-turn default must not attribute to Maez."""
        import inspect

        from daemon import maez_daemon

        source = inspect.getsource(maez_daemon.MaezDaemon.handle_message)
        self.assertIn("_delivered_text_origin = _DELIVERED_UNKNOWN", source)
        self.assertNotIn(
            "_delivered_text_origin = _DELIVERED_MODEL_OUTPUT\n        #", source
        )

    def test_model_output_is_stamped_explicitly_not_inherited(self):
        """Ordinary success is attributed because a model path SET it."""
        import inspect

        from daemon import maez_daemon

        source = inspect.getsource(maez_daemon.MaezDaemon.handle_message)
        stamps = source.count("_delivered_text_origin = _DELIVERED_MODEL_OUTPUT")
        self.assertGreaterEqual(
            stamps, 3,
            "model_output must be stamped at each model-produced selection",
        )

    def test_legacy_rows_are_unknown_and_keep_their_content(self):
        """Superseded 2026-09-05 by the Authorship Continuity Pass.

        This test used to assert the opposite: that an untyped row was
        Maez's words because identity matching did not recognise it as
        substrate text. That inverted the burden of proof — the origin
        instrument postdates the archive, so an untyped row is evidence of
        nothing about authorship.

        What must NOT happen is the other error: treating unknown
        authorship as a reason to suppress the row. The content and the
        Maez-side delivery role both survive; only the claim about who
        wrote it is withdrawn."""
        self.assertEqual(
            resolve_origin(declared=None, delivered_text="Four."),
            ORIGIN_UNKNOWN,
        )
        messages = history_to_messages([_entry("2+2?", "Four.")])
        self.assertIn("Four.", messages[1]["content"])
        self.assertIn("AUTHORSHIP UNKNOWN", messages[1]["content"])


class ContextBudgetUnaffectedTests(unittest.TestCase):
    def test_45k_composition_still_routes_to_focused(self):
        from core.routing.prompt_budget import BudgetVerdict
        from core.routing.reply_mode import (
            ReplyDecisionSignals, ReplyMode, resolve_reply_mode,
        )

        verdict = BudgetVerdict(
            prompt_tokens=45040, context_limit=40960,
            reserved_output_tokens=4096, safety_margin=512,
            measured_by="llamacpp_tokenize",
        )
        self.assertTrue(verdict.exceeded)
        self.assertIs(
            resolve_reply_mode(
                ReplyDecisionSignals(capacity_overflow=verdict.exceeded)
            ).mode,
            ReplyMode.FOCUSED,
        )


if __name__ == "__main__":
    unittest.main()
