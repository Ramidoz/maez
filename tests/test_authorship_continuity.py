# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""Authorship Continuity Pass — origin survives production and reading.

Two axes the codebase kept collapsing:

    delivered on Maez's side of an exchange   (a delivery fact)
    authored by the model                     (an authorship fact)

A historical row can establish the first while the second stays UNKNOWN.
These tests hold the axes apart at every seam the pass touches.
"""
import os
import unittest
from unittest.mock import patch

from core.cognition.delivered_origin import (
    ORIGIN_MODEL_OUTPUT,
    ORIGIN_MODEL_REWRITTEN,
    ORIGIN_SUBSTRATE_ERROR_FALLBACK,
    ORIGIN_SUBSTRATE_GUARD_REPLACEMENT,
    ORIGIN_UNKNOWN,
    compose_origin,
    render_history_reply,
    stored_origin,
)
from core.safety.self_claim_audit import AuditResult, Flag, audit


class AuditTypesItsOwnOutput(unittest.TestCase):
    """The stage that transformed the text says what the text now is."""

    def test_default_is_unknown_not_model_output(self):
        # A construction site nobody typed must fail visible, not silently
        # manufacture authorship.
        self.assertEqual(AuditResult(text="x").text_origin, ORIGIN_UNKNOWN)

    def test_untouched_text_stays_model_output(self):
        with patch.dict(os.environ, {"MAEZ_SEMANTIC_AUDIT": "0"}):
            result = audit("The disk is at 82 percent.", surface="test")
        self.assertFalse(result.rewritten)
        self.assertEqual(result.text_origin, ORIGIN_MODEL_OUTPUT)

    def test_empty_text_is_model_output(self):
        self.assertEqual(audit("", surface="test").text_origin, ORIGIN_MODEL_OUTPUT)

    def test_partial_omission_is_model_rewritten(self):
        text = "I watched him work today. The disk is at 82 percent."
        flags = [Flag(kind="judge", span=(0, 25), text="I watched him work today.")]
        with patch(
            "core.safety.self_claim_audit._find_flags", return_value=(flags, True)
        ):
            result = audit(text, surface="test")
        self.assertTrue(result.rewritten)
        self.assertIn("82 percent", result.text)
        self.assertEqual(result.text_origin, ORIGIN_MODEL_REWRITTEN)

    def test_total_replacement_is_substrate_guard(self):
        text = "I watched him work today."
        flags = [Flag(kind="judge", span=(0, len(text)), text=text)]
        with patch(
            "core.safety.self_claim_audit._find_flags", return_value=(flags, True)
        ):
            result = audit(text, surface="test")
        self.assertNotIn("watched", result.text)
        self.assertEqual(result.text_origin, ORIGIN_SUBSTRATE_GUARD_REPLACEMENT)

    def test_audited_output_publishes_the_origin(self):
        from core.safety.audited_output import audit_assistant_text

        outcome: dict = {}
        with patch.dict(os.environ, {"MAEZ_SEMANTIC_AUDIT": "0"}):
            audit_assistant_text("Plain sentence.", surface="test", outcome=outcome)
        self.assertEqual(outcome["text_origin"], ORIGIN_MODEL_OUTPUT)


class ComposeOrigin(unittest.TestCase):
    """A stage cannot upgrade what reached it."""

    def test_model_input_takes_the_audit_verdict(self):
        self.assertEqual(
            compose_origin(
                input_origin=ORIGIN_MODEL_OUTPUT, stage_origin=ORIGIN_MODEL_REWRITTEN
            ),
            ORIGIN_MODEL_REWRITTEN,
        )

    def test_substrate_input_is_never_promoted_to_model_output(self):
        self.assertEqual(
            compose_origin(
                input_origin=ORIGIN_SUBSTRATE_ERROR_FALLBACK,
                stage_origin=ORIGIN_MODEL_OUTPUT,
            ),
            ORIGIN_SUBSTRATE_ERROR_FALLBACK,
        )

    def test_a_later_guard_still_wins_over_substrate_input(self):
        self.assertEqual(
            compose_origin(
                input_origin=ORIGIN_SUBSTRATE_ERROR_FALLBACK,
                stage_origin=ORIGIN_SUBSTRATE_GUARD_REPLACEMENT,
            ),
            ORIGIN_SUBSTRATE_GUARD_REPLACEMENT,
        )

    def test_unknown_input_stays_unknown(self):
        self.assertEqual(
            compose_origin(
                input_origin=ORIGIN_UNKNOWN, stage_origin=ORIGIN_MODEL_OUTPUT
            ),
            ORIGIN_UNKNOWN,
        )


class UnknownRendersWithoutLosingHistory(unittest.TestCase):
    """Unknown authorship is not a reason to delete what was delivered."""

    def test_unknown_keeps_the_delivered_text(self):
        rendered = render_history_reply("I looked into that for you.", ORIGIN_UNKNOWN)
        self.assertIn("I looked into that for you.", rendered)

    def test_unknown_is_not_a_substrate_authorship_claim(self):
        from core.cognition.delivered_origin import substrate_event_text

        rendered = render_history_reply("whatever", ORIGIN_UNKNOWN)
        self.assertIn("AUTHORSHIP UNKNOWN", rendered)
        # It must not be the substrate's own authorship annotation.
        self.assertNotEqual(
            rendered, substrate_event_text(ORIGIN_SUBSTRATE_GUARD_REPLACEMENT)
        )

    def test_model_rewritten_keeps_content_and_the_distinction(self):
        rendered = render_history_reply("The disk is at 82 percent.", ORIGIN_MODEL_REWRITTEN)
        self.assertIn("82 percent", rendered)
        self.assertNotEqual(rendered, "The disk is at 82 percent.")

    def test_substrate_guard_is_not_rendered_as_maez(self):
        rendered = render_history_reply("some replaced text", ORIGIN_SUBSTRATE_GUARD_REPLACEMENT)
        self.assertNotIn("some replaced text", rendered)

    def test_model_output_is_returned_verbatim(self):
        self.assertEqual(
            render_history_reply("Maez said this.", ORIGIN_MODEL_OUTPUT),
            "Maez said this.",
        )


class StoredOriginReadsBothKeys(unittest.TestCase):
    """Delivered exchanges and private cycle thoughts share one accessor."""

    def test_delivered_key(self):
        self.assertEqual(
            stored_origin({"delivered_text_origin": ORIGIN_MODEL_REWRITTEN}),
            ORIGIN_MODEL_REWRITTEN,
        )

    def test_authorship_key(self):
        self.assertEqual(
            stored_origin({"text_origin": ORIGIN_MODEL_OUTPUT}), ORIGIN_MODEL_OUTPUT
        )

    def test_absent_is_unknown(self):
        self.assertEqual(stored_origin({}), ORIGIN_UNKNOWN)
        self.assertEqual(stored_origin(None), ORIGIN_UNKNOWN)


class SharedRendererStatesAuthorship(unittest.TestCase):
    def test_label_carries_authorship(self):
        from memory.memory_manager import epistemic_label

        self.assertIn(
            f"authorship={ORIGIN_MODEL_REWRITTEN}",
            epistemic_label({"delivered_text_origin": ORIGIN_MODEL_REWRITTEN}),
        )

    def test_missing_authorship_says_unknown(self):
        from memory.memory_manager import epistemic_label

        self.assertIn("authorship=unknown", epistemic_label({}))

    def test_records_keep_their_content(self):
        from memory.memory_manager import render_memory_records

        out = render_memory_records(["a delivered sentence"], [{}])
        self.assertIn("a delivered sentence", out)
        self.assertIn("authorship=unknown", out)


class WebHistoryKeepsOrigin(unittest.TestCase):
    def test_assistant_turn_carries_declared_origin(self):
        from skills.web_interface import _normalize_chat_history_record

        msgs = _normalize_chat_history_record(
            "assistant",
            "the owner asked: hi\nMaez replied: hello",
            "",
            origin=ORIGIN_SUBSTRATE_ERROR_FALLBACK,
        )
        assistant = [m for m in msgs if m["role"] == "assistant"]
        self.assertEqual(assistant[0]["origin"], ORIGIN_SUBSTRATE_ERROR_FALLBACK)

    def test_user_turn_is_not_given_maez_authorship(self):
        from skills.web_interface import _normalize_chat_history_record

        msgs = _normalize_chat_history_record(
            "assistant",
            "the owner asked: hi\nMaez replied: hello",
            "",
            origin=ORIGIN_MODEL_OUTPUT,
        )
        user = [m for m in msgs if m["role"] == "user"]
        self.assertNotIn("origin", user[0])

    def test_absent_origin_is_unknown_not_model_output(self):
        from skills.web_interface import _normalize_chat_history_record

        msgs = _normalize_chat_history_record("assistant", "Maez: hello", "")
        self.assertEqual(msgs[0]["origin"], ORIGIN_UNKNOWN)


class DreamSynthesisFailsClosed(unittest.TestCase):
    """Absence is the safe state, so the test must control the absence.

    Importing daemon/web modules loads the real config into os.environ,
    which is why this cannot be left to whatever the process happens to
    have: the gate would then be graded against ambient state instead of
    against its own contract.
    """

    def test_flag_absent_means_parked(self):
        import core.evolution.dream_state as ds

        saved = os.environ.pop("MAEZ_DREAM_SYNTHESIS_ENABLED", None)
        try:
            self.assertFalse(ds._dream_synthesis_enabled())
        finally:
            if saved is not None:
                os.environ["MAEZ_DREAM_SYNTHESIS_ENABLED"] = saved

    def test_the_flag_present_enables_it(self):
        import core.evolution.dream_state as ds

        with patch.dict(os.environ, {"MAEZ_DREAM_SYNTHESIS_ENABLED": "1"}):
            self.assertTrue(ds._dream_synthesis_enabled())


if __name__ == "__main__":
    unittest.main()


class CycleWriterCarriesOrigin(unittest.TestCase):
    """The autonomous cycle stores a thought nobody was sent.

    Chain: model output -> self-claim audit -> possibly replaced text ->
    `_metabolic_store_cycle_thought`. The audit verdict is known before
    persistence; before this pass it was discarded there.
    """

    def _daemon_stub(self):
        from unittest import mock

        daemon = mock.Mock()
        daemon._glance_buffer = mock.Mock()
        daemon.memory = mock.Mock()
        daemon.cycle_count = 7
        return daemon

    def _store(self, origin, env="0"):
        from unittest import mock
        from core.memory.metabolic import CycleEvents
        from daemon.maez_daemon import MaezDaemon

        daemon = self._daemon_stub()
        with mock.patch.dict(os.environ, {"MAEZ_METABOLIC_MEMORY": env}):
            MaezDaemon._metabolic_store_cycle_thought(
                daemon, "a thought", {"t": 1}, {"m": 1}, CycleEvents(),
                text_origin=origin,
            )
        return daemon

    def test_durable_row_records_the_origin(self):
        daemon = self._store(ORIGIN_MODEL_REWRITTEN)
        meta = daemon.memory.store.call_args.kwargs["metadata"]
        self.assertEqual(meta["text_origin"], ORIGIN_MODEL_REWRITTEN)

    def test_default_is_unknown_not_model_output(self):
        from unittest import mock
        from core.memory.metabolic import CycleEvents
        from daemon.maez_daemon import MaezDaemon

        daemon = self._daemon_stub()
        with mock.patch.dict(os.environ, {"MAEZ_METABOLIC_MEMORY": "0"}):
            MaezDaemon._metabolic_store_cycle_thought(
                daemon, "a thought", {"t": 1}, {"m": 1}, CycleEvents()
            )
        meta = daemon.memory.store.call_args.kwargs["metadata"]
        self.assertEqual(meta["text_origin"], ORIGIN_UNKNOWN)

    def test_the_caller_does_not_mutate_the_metadata_it_was_given(self):
        from unittest import mock
        from core.memory.metabolic import CycleEvents
        from daemon.maez_daemon import MaezDaemon

        daemon = self._daemon_stub()
        supplied = {"m": 1}
        with mock.patch.dict(os.environ, {"MAEZ_METABOLIC_MEMORY": "0"}):
            MaezDaemon._metabolic_store_cycle_thought(
                daemon, "a thought", {"t": 1}, supplied, CycleEvents(),
                text_origin=ORIGIN_MODEL_OUTPUT,
            )
        self.assertEqual(supplied, {"m": 1})

    def test_ephemeral_glance_carries_it_too(self):
        daemon = self._store(ORIGIN_MODEL_OUTPUT, env="1")
        meta = daemon._glance_buffer.append.call_args.kwargs["meta"]
        self.assertEqual(meta["metadata"]["text_origin"], ORIGIN_MODEL_OUTPUT)


class CycleCallsiteIsWired(unittest.TestCase):
    """Structural: the seam is only useful if the cycle actually feeds it."""

    def _cycle_call(self):
        import ast

        tree = ast.parse(open("daemon/maez_daemon.py").read())
        calls = [
            n for n in ast.walk(tree)
            if isinstance(n, ast.Call)
            and getattr(n.func, "attr", "") == "_metabolic_store_cycle_thought"
        ]
        self.assertEqual(len(calls), 1, "expected one production callsite")
        return calls[0]

    def test_production_callsite_passes_an_origin(self):
        self.assertIn("text_origin", {k.arg for k in self._cycle_call().keywords})

    def test_reason_types_both_of_its_outcomes(self):
        import ast

        tree = ast.parse(open("daemon/maez_daemon.py").read())
        fn = next(n for n in ast.walk(tree)
                  if isinstance(n, ast.FunctionDef) and n.name == "_reason")
        assigned = {
            ast.unparse(n.value) for n in ast.walk(fn)
            if isinstance(n, ast.Assign)
            and any(getattr(t, "attr", "") == "_last_reason_text_origin"
                    for t in n.targets)
        }
        self.assertIn("_DELIVERED_MODEL_OUTPUT", assigned)
        self.assertIn("_DELIVERED_SUBSTRATE_FALLBACK", assigned)


class OwnerWebWriterTypesTheFinalBytes(unittest.TestCase):
    """Structural: derive origin after the last transformation."""

    def _src(self):
        return open("skills/web_interface.py").read()

    def test_primary_model_branch_is_typed(self):
        src = self._src()
        idx = src.index('reply = (resp.message.content or "").strip()')
        window = src[idx: idx + 200]
        self.assertIn("_ORIGIN_MODEL_OUTPUT", window)

    def test_origin_is_recomputed_after_the_audit(self):
        src = self._src()
        audit_at = src.index("reply = audit_assistant_text(")
        store_at = src.index("delivered_text_origin=_web_reply_origin")
        between = src[audit_at:store_at]
        self.assertIn("_compose_web_origin(", between)

    def test_the_audit_outcome_is_actually_collected(self):
        self.assertIn("outcome=_web_audit_outcome,", self._src())


class TrainingBlockerStands(unittest.TestCase):
    """A standing blocker is only standing if something checks it stands."""

    PATH = "docs/standing_blockers/authorship_before_training_export.md"

    def test_the_blocker_is_recorded(self):
        import pathlib

        text = pathlib.Path(self.PATH).read_text().lower()
        self.assertIn("substrate", text)
        self.assertIn("unknown", text)

    def test_auto_training_is_still_parked(self):
        from core.infra.env_flags import strict_env_flag

        self.assertFalse(strict_env_flag("MAEZ_AUTO_TRAINING_ENABLED"))


class HeuristicsNeverReachTheModelFrame(unittest.TestCase):
    """Owner ruling 2026-09-05.

    A text-identification heuristic may inform an audit or a cockpit. It
    may not inform the model. An earlier form of the unknown rendering
    kept the resemblance out of the origin FIELD but wrote it into the
    frame, which let it influence interpretation anyway — authorship by
    the back door.
    """

    def _fallback(self):
        from core.learning.error_classifier import (
            ClassifiedError, ErrorClass, owner_visible_message,
        )

        for error_class in ErrorClass:
            message = owner_visible_message(ClassifiedError(error_class=error_class))
            if message:
                return message
        self.skipTest("no substrate fallback literal available")

    def test_a_recognised_substrate_literal_renders_with_no_diagnostic(self):
        text = self._fallback()
        rendered = render_history_reply(text, ORIGIN_UNKNOWN)
        self.assertIn("AUTHORSHIP UNKNOWN", rendered)
        self.assertIn(text, rendered)
        self.assertNotIn("DIAGNOSTIC", rendered)
        self.assertNotIn("byte-identical", rendered)

    def test_it_renders_identically_to_an_unrecognised_row(self):
        # Same verdict, same frame shape: recognition changes nothing the
        # model can see.
        known = render_history_reply(self._fallback(), ORIGIN_UNKNOWN)
        other = render_history_reply("an ordinary untyped reply", ORIGIN_UNKNOWN)
        self.assertEqual(
            known.split("\n")[0], other.split("\n")[0]
        )
        self.assertEqual(len(known.split("\n")), len(other.split("\n")))

    def test_the_heuristic_still_exists_for_audit_use(self):
        from core.cognition.delivered_origin import classify_delivered_text

        self.assertNotEqual(
            classify_delivered_text(self._fallback()), ORIGIN_MODEL_OUTPUT
        )


class GuestPublicOriginChannel(unittest.TestCase):
    """producer -> store -> semantic retrieval -> the existing renderer.

    Preregistered 2026-09-05 before any of it existed; these are the
    checks as written then, not tuned to what the code turned out to do.
    """

    def _store(self):
        """A UserProfileStore whose chroma collections are in-memory fakes.

        The real store constructs a PersistentClient against the live
        public_users database. Building one here would write guest rows
        into it — an instrument that alters the thing it measures.
        """
        from unittest import mock
        import skills.telegram_public as tp

        rows = []

        class _Coll:
            def add(self, ids, documents, metadatas):
                rows.append((documents[0], dict(metadatas)))

            def get(self, **kw):
                return {"documents": [d for d, _ in rows],
                        "metadatas": [m for _, m in rows]}

            def count(self):
                return len(rows)

            def query(self, **kw):
                return {"documents": [[d for d, _ in rows]],
                        "metadatas": [[m for _, m in rows]]}

        store = tp.UserProfileStore.__new__(tp.UserProfileStore)
        store.conversations = _Coll()
        return store, rows

    # ---- producer -> store ----------------------------------------------

    def test_the_field_is_always_present(self):
        store, rows = self._store()
        store.add_conversation_memory(7, "assistant", "hello")
        self.assertIn("delivered_text_origin", rows[0][1])

    def test_absent_caller_value_is_unknown_never_model_output(self):
        store, rows = self._store()
        store.add_conversation_memory(7, "assistant", "hello")
        self.assertEqual(rows[0][1]["delivered_text_origin"], ORIGIN_UNKNOWN)

    def test_a_declared_origin_is_stored_verbatim(self):
        store, rows = self._store()
        store.add_conversation_memory(
            7, "assistant", "hi", delivered_text_origin=ORIGIN_MODEL_OUTPUT
        )
        self.assertEqual(rows[0][1]["delivered_text_origin"], ORIGIN_MODEL_OUTPUT)

    def test_a_guest_turn_records_no_authorship_claim(self):
        store, rows = self._store()
        store.add_conversation_memory(7, "user", "their own words")
        self.assertEqual(rows[0][1]["delivered_text_origin"], ORIGIN_UNKNOWN)

    # ---- store -> semantic retrieval -------------------------------------

    def test_recent_conversation_carries_origin_out(self):
        store, _ = self._store()
        store.add_conversation_memory(
            7, "assistant", "hi",
            delivered_text_origin=ORIGIN_SUBSTRATE_ERROR_FALLBACK,
        )
        turn = store.get_recent_conversation(7)[0]
        self.assertEqual(turn["origin"], ORIGIN_SUBSTRATE_ERROR_FALLBACK)

    def test_a_historical_row_with_no_field_reads_as_unknown(self):
        store, rows = self._store()
        rows.append(("an old public reply", {"role": "assistant",
                                             "timestamp": "2026-01-01"}))
        self.assertEqual(store.get_recent_conversation(7)[0]["origin"],
                         ORIGIN_UNKNOWN)

    def test_relevant_memories_still_carry_metadata(self):
        store, _ = self._store()
        store.add_conversation_memory(
            7, "assistant", "hi", delivered_text_origin=ORIGIN_MODEL_REWRITTEN
        )
        got = store.get_relevant_memories(7, "hi")
        self.assertEqual(stored_origin(got[0]["metadata"]), ORIGIN_MODEL_REWRITTEN)

    # ---- retrieval -> the existing rendering contract ---------------------

    def test_the_render_seam_states_authorship(self):
        from memory.memory_manager import render_memory_records

        store, _ = self._store()
        store.add_conversation_memory(
            7, "assistant", "a public reply",
            delivered_text_origin=ORIGIN_MODEL_REWRITTEN,
        )
        got = store.get_relevant_memories(7, "x")
        out = render_memory_records([m["content"] for m in got],
                                    [m["metadata"] for m in got])
        self.assertIn(f"authorship={ORIGIN_MODEL_REWRITTEN}", out)
        self.assertIn("a public reply", out)

    def test_history_turns_route_through_the_one_contract(self):
        # No parallel vocabulary: the guest path renders with the same
        # function the owner path uses.
        src = open("skills/telegram_public.py").read()
        self.assertIn("render_history_reply", src)
        idx = src.index("prepared = _compress")
        self.assertIn("render_history_reply", src[:idx])

    def test_no_second_renderer_was_introduced(self):
        import core.cognition.delivered_origin as mod

        renderers = [n for n in dir(mod) if n.startswith("render_")]
        self.assertEqual(renderers, ["render_history_reply"])

    # ---- producer branches ----------------------------------------------

    def test_every_public_generation_branch_types_itself(self):
        import ast

        tree = ast.parse(open("skills/telegram_public.py").read())
        assigned = {
            ast.unparse(n.value) for n in ast.walk(tree)
            if isinstance(n, ast.Assign)
            and any(getattr(t, "id", "") == "_public_reply_origin" for t in n.targets)
        }
        for expected in ("_PUB_ORIGIN_MODEL_OUTPUT", "_PUB_ORIGIN_SUBSTRATE_FALLBACK",
                         "_PUB_ORIGIN_CANNED_REPLY", "_PUB_ORIGIN_UNKNOWN"):
            self.assertIn(expected, assigned)

    def test_origin_is_derived_after_the_audit(self):
        src = open("skills/telegram_public.py").read()
        audit_at = src.index("reply = audit_assistant_text(")
        store_at = src.index("delivered_text_origin=_public_reply_origin")
        self.assertIn("_public_compose_origin(", src[audit_at:store_at])

    def test_the_web_guest_branch_stops_discarding_what_it_knows(self):
        src = open("skills/web_interface.py").read()
        idx = src.index('store.add_conversation_memory(\n                user_key, "assistant", reply,')
        self.assertIn("delivered_text_origin=_web_reply_origin",
                      src[idx: idx + 300])
