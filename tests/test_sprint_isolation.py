"""Lane 15. Fictional inputs, real candidate and recall readers, explicit local sinks."""

from __future__ import annotations

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from core.cognition.delivery_seam import deliver_nominated
from core.cognition.nominated_snapshot import admit_candidates
from core.learning.evidence_ancestry import SURFACE_CHROMA_RECALL, build_turn_ancestry
from core.learning.formation_runtime import _receipt_row
from core.learning.self_nomination import SourceArtifact, nominate
from core.learning.pre_planner_recognition import PerceptCandidate, nominate_at_percept
from core.learning.recovery_aperture import _read_candidate_store
from memory.memory_manager import MemoryManager
from scripts.dev.sprint_isolation import check_candidate, check_loaded_callers, check_recall

BEFORE = "2030-07-17T11:00:00+00:00"
CUTOFF = "2030-07-17T12:00:00+00:00"
QUESTION = "Which trailhead did we pick for Saturday?"


def candidate(text, when=BEFORE, key=None, trace=None):
    """A fictional model output. Extract its full span using the producer's real serializer."""
    source = SourceArtifact(
        artifact_id=trace or uuid4().hex, text=text, origin="model_output",
        surface="telegram_surface", finalized=True, finalized_at=when,
    )
    return _receipt_row(nominate(
        artifact=source, nominator=lambda body, source_id: body,
        nominator_identity="TEST_ONLY", nominated_at=when,
        candidate_id_factory=lambda: key or "ic-" + uuid4().hex[:12],
    ))


def read_and_deliver(rows, trace):
    """Match daemon/inbound_core.py with a new store and an empty fixture revision set."""
    with TemporaryDirectory() as temp:
        store = Path(temp) / "candidates.jsonl"
        store.write_text("".join(json.dumps(row) + "\n" for row in rows))
        cold, known = _read_candidate_store(store)
        admitted, unresolved = admit_candidates(cold)
        recognition = nominate_at_percept(
            percept_text=QUESTION, percept_trace_id=trace, cutoff=CUTOFF,
            candidates=[PerceptCandidate(s.artifact_id, r["nominated_at"], s.text)
                        for s, r in admitted],
            canonical_rows=cold, population_known=known, unresolved=unresolved,
            enabled=True, sink_path=Path(temp) / "recognition.jsonl",
        )
        delivery = deliver_nominated(
            receipt=recognition, sink_path=Path(temp) / "delivery.jsonl",
            revision_lookup=lambda aid, formed_at: (),
        )
        return recognition, delivery


class SprintIsolationTests(TestCase):
    def setUp(self):
        check_loaded_callers(Path(__file__).resolve().parents[1])
        self.trace = uuid4().hex
        self.rows = [
            candidate("I remember painting the cupboard."),
            candidate("I recall the eastern trailhead."),
            candidate("The lantern needs a new wick."),
        ]

    def verify(self, recognition, delivery):
        return check_candidate(self.rows, recognition, delivery, question=QUESTION,
                               trace=self.trace, cutoff=CUTOFF)

    def test_utc_positive(self):
        recognition, delivery = read_and_deliver(self.rows, self.trace)
        self.assertGreater(recognition["nominations"][0]["score"], 0)
        self.assertIn(self.rows[1]["candidate"]["text"], self.verify(recognition, delivery))

    def test_later_instant_in_earlier_looking_offset(self):
        self.rows[1] = candidate("I recall the western trailhead.", "2030-07-17T07:30:00-05:00")
        recognition, delivery = read_and_deliver(self.rows, self.trace)
        with self.assertRaisesRegex(ValueError, "outside_cutoff"):
            self.verify(recognition, delivery)

    def test_ambiguous_identity(self):
        self.rows[0] = candidate("I lost the canteen.", key=self.rows[1]["candidate_id"])
        recognition, delivery = read_and_deliver(self.rows, self.trace)
        self.assertGreater(recognition["nominations"][0]["score"], 0)
        with self.assertRaisesRegex(ValueError, "ambiguous_id"):
            self.verify(recognition, delivery)

    def test_contradictory_receipt(self):
        key = uuid4().hex
        raw = [{"id": key, "content": "One lamp."}, {"id": key, "content": "Two lamps." * 500}]
        rendered, receipt = MemoryManager.__new__(MemoryManager).format_for_prompt_with_receipt(
            {"raw": raw}, max_chars=2_000,
        )
        self.assertEqual(receipt["trimmed_ids"], [key])
        self.assertEqual(receipt["delivered_ids"], [key])
        joined = build_turn_ancestry(
            trace_id=uuid4().hex, surface="TEST_ONLY",
            selected={SURFACE_CHROMA_RECALL: [key, key]},
            receipts={SURFACE_CHROMA_RECALL: receipt},
        )
        self.assertIn(key, joined.delivered_ids)
        with self.assertRaisesRegex(ValueError, "ambiguous_id"):
            check_recall(raw, receipt, rendered, max_chars=2_000)

    def test_withheld_or_mixed_up_packet(self):
        recognition, delivery = read_and_deliver(self.rows, self.trace)
        other_recognition, other_delivery = read_and_deliver(self.rows, uuid4().hex)
        for candidate_receipt, packet in (
            (recognition, other_delivery),
            (other_recognition, delivery),
            (recognition, dict(delivery, packet="")),
        ):
            with self.assertRaises(ValueError):
                self.verify(candidate_receipt, packet)

    def test_unscored_source_in_the_future_invalidates_the_whole_pool(self):
        self.rows[2]["candidate"]["source_finalized_at"] = CUTOFF
        with self.assertRaisesRegex(ValueError, "outside_cutoff"):
            self.verify(*read_and_deliver(self.rows, self.trace))

    def test_time_with_no_offset_is_unknown(self):
        self.rows[0]["nominated_at"] = BEFORE[:19]
        with self.assertRaisesRegex(ValueError, "unknown_time"):
            self.verify(*read_and_deliver(self.rows, self.trace))

    def test_receipt_cannot_move_to_a_different_budget_or_display_twin(self):
        key = uuid4().hex
        twin = key[:16] + uuid4().hex[:16]
        raw = [{"id": key, "content": "One lamp."}, {"id": twin, "content": "Two lamps." * 500}]
        render = MemoryManager.__new__(MemoryManager).format_for_prompt_with_receipt
        full, _ = render({"raw": raw})
        block, receipt = render({"raw": raw}, max_chars=2_000)
        self.assertEqual(receipt["delivered_ids"], [key])
        self.assertEqual(receipt["trimmed_ids"], [twin])
        check_recall(raw, receipt, block, max_chars=2_000)
        with self.assertRaisesRegex(ValueError, "artifact_mismatch"):
            check_recall(raw, receipt, full, max_chars=2_000)
        with self.assertRaisesRegex(ValueError, "selection_mismatch"):
            check_recall([dict(raw[0], id=uuid4().hex), raw[1]], receipt, block, max_chars=2_000)
        with self.assertRaisesRegex(ValueError, "different_render"):
            check_recall(raw, receipt, block, max_chars=None)

    def test_full_id_order_alone_cannot_move_the_budget_cut(self):
        first, second = uuid4().hex, uuid4().hex
        raw = [{"id": first, "content": "We talked about the west trail."},
               {"id": second, "content": "An unrelated forecast." * 500}]
        block, receipt = MemoryManager.__new__(MemoryManager).format_for_prompt_with_receipt(
            {"raw": raw}, max_chars=2_000,
        )
        self.assertEqual(receipt["trimmed_ids"], [second])
        self.assertNotIn(raw[1]["content"], block)
        moved = dict(receipt, delivered_ids=[first, second], trimmed_ids=[])
        with self.assertRaisesRegex(ValueError, "different_render"):
            check_recall(raw, moved, block, max_chars=2_000)

    def test_a_consistent_packet_does_not_prove_the_recorded_score(self):
        recognition, _ = read_and_deliver(self.rows, self.trace)
        recognition["nominations"][0]["score"] += 1
        with TemporaryDirectory() as td:
            forwarded = deliver_nominated(
                receipt=recognition, sink_path=Path(td) / "forwarded.jsonl",
                revision_lookup=lambda aid, formed_at: (),
            )
        self.assertEqual(forwarded["receipt"]["outcome"], "delivered")
        with self.assertRaisesRegex(ValueError, "different_ranking"):
            self.verify(recognition, forwarded)

    def test_source_follows_the_cutoff_even_when_nomination_predates_it(self):
        self.rows[0]["candidate"]["derived_at"] = "2030-07-17T12:00:01Z"
        with self.assertRaisesRegex(ValueError, "outside_cutoff"):
            self.verify(*read_and_deliver(self.rows, self.trace))

    def test_input_digest_and_snapshot_cannot_be_reused_across_candidates(self):
        recognition, delivery = read_and_deliver(self.rows, self.trace)
        recognition["input_witness"][1]["recognition_input_sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "different_pool"):
            self.verify(recognition, delivery)
        recognition, delivery = read_and_deliver(self.rows, self.trace)
        recognition["_selected_snapshot"]["trust_tier"] = "untrusted"
        with self.assertRaisesRegex(ValueError, "snapshot_mismatch"):
            self.verify(recognition, delivery)

    def test_same_turn_wrong_packet_and_reused_winner_binding(self):
        recognition, delivery = read_and_deliver(self.rows, self.trace)
        other = [self.rows[0], candidate("The trailhead is on the ridge."), self.rows[2]]
        other_recognition, other_delivery = read_and_deliver(other, self.trace)
        with self.assertRaisesRegex(ValueError, "packet_mismatch"):
            self.verify(recognition, other_delivery)
        recognition["selection_binding"] = other_recognition["selection_binding"]
        with self.assertRaisesRegex(ValueError, "snapshot_mismatch"):
            self.verify(recognition, delivery)

    def test_foreign_cached_module_is_not_local_even_after_path_change(self):
        import sys
        from types import ModuleType


        root = Path(__file__).resolve().parents[1]
        caller = "core.learning.pre_planner_recognition"
        with TemporaryDirectory() as td:
            foreign = ModuleType(caller)
            foreign.__file__ = str(Path(td) / "core/learning/pre_planner_recognition.py")
            with patch.dict(sys.modules, {caller: foreign}):
                with self.assertRaisesRegex(ValueError, "foreign_caller"):
                    check_loaded_callers(root)
        check_loaded_callers(root)

    def blind_planner(self, packet="", technical=None, malformed=False):
        """Run planner assembly and local sanitation. No transport, model or live stores."""
        from core import consequence_memory
        from core.brain import brain_loop
        from core.cognition.cognitive_ancestry import _verify_declared
        from core.routing.llm_client import _sanitize_messages_for_llamacpp

        frames = []

        def endpoint(*, messages, **kwargs):
            frame = _sanitize_messages_for_llamacpp(messages)
            frames.append((frame, _verify_declared(frame)))
            if malformed:
                return SimpleNamespace()
            return SimpleNamespace(message=SimpleNamespace(content="DONE"))

        engine = SimpleNamespace(_capability_registry=lambda: {}, technical_experience=technical)
        with (
            patch.object(brain_loop._llm_client, "chat", side_effect=endpoint),
            patch.object(consequence_memory, "relevant", return_value=[]),
            patch.object(brain_loop, "_parse_tool_call", wraps=brain_loop._parse_tool_call) as parse,
            patch.dict(os.environ, MAEZ_PROVENANCE_CLASS="test", MAEZ_PLASTIC_BODY_ENABLED="0",
                       MAEZ_TRANSITION_LEARNER_ENABLED="0"),
        ):
            result = brain_loop.run_brain_loop(
                QUESTION, action_engine=engine, get_pipeline=None,
                user_id="TEST_ONLY", model="TEST_ONLY", max_iters=1,
                delivery_packet=packet, return_structured=True,
            )
        self.assertEqual(len(frames), 1)
        if not parse.called:
            raise ValueError("no_observed_choice")
        parse.assert_called_once_with("DONE")
        self.assertEqual(result.tool_calls, [])
        self.assertEqual(result.transcript, "")
        self.assertEqual(_verify_declared(frames[0][0]), ())
        return frames[0]

    def test_planner_exposure_survives_while_the_blind_choice_does_not_change(self):
        frames = []
        # Make the tie breaker in the unrelated arm deterministic, without
        # changing any identifier or source between arms.
        keys = sorted(row["candidate_id"] for row in self.rows)
        self.rows[0] = candidate("I remember painting the cupboard.", key=keys[1])
        self.rows[2] = candidate("The lantern needs a new wick.", key=keys[2])
        same_id = keys[0]
        source = self.rows[1]["source_artifact_id"]
        for text in ("I recall the eastern trailhead.", "I recall the western trailhead.",
                     "I finished making the map."):
            self.rows[1] = candidate(text, key=same_id, trace=source)
            recognition, delivery = read_and_deliver(self.rows, self.trace)
            first = recognition["nominations"][0]
            self.assertEqual(first["artifact_id"], same_id)
            self.assertEqual(first["score"] > 0, len(frames) < 2)
            packet = self.verify(recognition, delivery)
            self.assertFalse(delivery["receipt"]["is_independently_grounded_evidence"])
            self.assertEqual(delivery["receipt"]["still_current"], "unknown")
            frame, components = self.blind_planner(packet)
            component, = components
            self.assertTrue(component.verified)
            self.assertEqual(component.message_role, "system")
            self.assertEqual(component.sha256, delivery["receipt"]["packet_sha256"])
            self.assertEqual(frame[0]["content"][component.start:component.end], packet)
            frames.append(frame)
        withheld, components = self.blind_planner()
        self.assertEqual(components, ())
        self.assertEqual(len({f[0]["content"] for f in [*frames, withheld]}), 4)
        self.assertTrue(all(f[1:] == withheld[1:] for f in frames))

    def test_packet_may_not_survive_the_real_sanitizer(self):
        self.rows[1] = candidate("I remember the <|endoftext|> trailhead.")
        packet = self.verify(*read_and_deliver(self.rows, self.trace))
        frame, components = self.blind_planner(packet)
        self.assertNotIn(packet, frame[0]["content"])
        component, = components
        self.assertFalse(component.verified)
        self.assertEqual(component.reason, "absent")

    def test_tool_duration_changes_the_next_projection_without_giving_recall_credit(self):
        from core.actions import execution_identity as execution
        from core.actions.witness import executed_transitions, witness_class
        from core.learning.effect_frontier import settle_effects
        from core.learning.technical_experience import TechnicalExperience

        options = dict(provenance="test", actions=("read_file",))
        # Same later question, unrelated recall and successful fictional tool channel.
        packet = self.verify(*read_and_deliver(self.rows, self.trace))
        for duration, mode, expected in (
            (125, "matched", 125), (375, "matched", 375),
            (125, "other_root", None), (125, "unpersisted", None),
        ):
            with self.subTest(mode=mode, duration=duration), TemporaryDirectory() as temp:
                journal = Path(temp) / "technical.jsonl"
                root = execution.new_root_id()
                with TechnicalExperience(journal, **options) as history:
                    self.assertIsNone(history.prepare(root, "read_file")["mean_ms"])
                    with patch.dict(os.environ, MAEZ_PROVENANCE_CLASS="test"), execution.bind_turn_root(self.trace):
                        receipt = execution.build_execution_receipt(
                            execution_root_id=execution.new_root_id() if mode == "other_root" else root,
                            action="read_file", params={"path": "TEST_ONLY"}, tier=0,
                            authority_decision="permitted", execution_started=True,
                            execution_completed=True, result_status="success",
                            output="TEST_ONLY", started_at=1.0, ended_at=1.0 + duration / 1000,
                        )
                    self.assertEqual(witness_class(acted=receipt, sensed=receipt), "WC1")
                    self.assertEqual(executed_transitions([receipt]), [])
                    self.assertEqual(settle_effects([{"exec_state": receipt}])["standing"],
                                     "primitive_returns_reported")
                    persisted = mode != "unpersisted" and execution.record_execution_receipt(
                        receipt, sink_path=Path(temp) / "receipts.jsonl",
                    )
                    self.assertEqual(history.observe(receipt, persisted=persisted), expected is not None)

                with TechnicalExperience(journal, create=False, **options) as restored:
                    forecast = restored.prepare(execution.new_root_id(), "read_file")
                    self.assertEqual(forecast["mean_ms"], expected)
                    frame, components = self.blind_planner(packet, technical=restored)
                    exposed = {c.label for c in components if c.verified}
                    self.assertIn("candidate_delivery", exposed)
                    self.assertEqual("technical_experience" in exposed, expected is not None)
                    if expected is not None:
                        self.assertIn(restored.planner_packet(), frame[0]["content"])
                    self.assertNotIn(self.rows[1]["candidate"]["text"], journal.read_text())

    def test_provenance_reaches_the_egress_gate_without_sending(self):
        from core.egress.gate import EgressRequest, decide_egress, decision_to_telemetry

        renderer = MemoryManager.__new__(MemoryManager)
        secret = uuid4().hex
        prefix = uuid4().hex[:16]
        public = {"id": prefix + "a", "content": "Fictional almanac.",
                  "metadata": {"egress_origin_class": "public_fact"}}
        private = {"id": prefix + "b", "content": secret,
                   "metadata": {"egress_origin_class": "owner_account_context"}}
        for rows, expected in (([public], "allow"), ([public, private], "block"),
                               ([private, public], "block")):
            provenance = renderer.format_for_prompt_provenanced({"raw": rows})
            decision = decide_egress(EgressRequest(
                call_class="cloud_model_inference", destination="TEST_ONLY",
                segments=provenance.to_egress_segments(), caller="TEST_ONLY", request_id=self.trace,
            ))
            self.assertEqual(decision.decision, expected)
            if expected == "block":
                self.assertIn(secret, provenance.text)
                self.assertEqual(decision.sanitized_segments, [])
                self.assertIn("owner_account_context_blocked_default", decision.reason_codes)
                self.assertNotIn(secret, json.dumps(decision_to_telemetry(decision, key=b"test")))

    def test_same_content_in_a_different_source_or_time_is_not_the_same_packet(self):
        recognition, delivery = read_and_deliver(self.rows, self.trace)
        for change in ({"source_artifact_id": uuid4().hex}, {"candidate": dict(
            self.rows[1]["candidate"], derived_at="2030-07-17T11:15:00Z",
        )}):
            swapped = list(self.rows)
            swapped[1] = dict(swapped[1], **change)
            _, other_delivery = read_and_deliver(swapped, self.trace)
            self.assertNotEqual(delivery["packet"], other_delivery["packet"])
            with self.assertRaisesRegex(ValueError, "packet_mismatch"):
                self.verify(recognition, other_delivery)

    def test_missing_reply_must_not_be_counted_as_quiet(self):
        with self.assertRaisesRegex(ValueError, "no_observed_choice"):
            self.blind_planner(malformed=True)

    def test_nested_producer_fields_cannot_smuggle_a_future_or_other_source(self):
        for field, value, reason in (
            ("nominated_at", CUTOFF, "outside_cutoff"),
            ("candidate_created_at", CUTOFF, "outside_cutoff"),
            ("derived_in_trace_id", uuid4().hex, "different_source"),
        ):
            with self.subTest(field=field):
                self.rows[0] = candidate("A painted chair.")
                self.rows[0]["candidate"][field] = value
                with self.assertRaisesRegex(ValueError, reason):
                    self.verify(*read_and_deliver(self.rows, self.trace))

    def test_fictional_model_output_preserves_unknown_source_standing(self):
        recognition, delivery = read_and_deliver(self.rows, self.trace)
        self.verify(recognition, delivery)
        self.assertEqual(delivery["receipt"]["trust_tier"], "unknown")
        self.assertEqual(delivery["receipt"]["provenance_source"], "unknown")
        self.assertFalse(delivery["receipt"]["is_independently_grounded_evidence"])
