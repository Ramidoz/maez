from __future__ import annotations

import json
import logging
import os
import tempfile
import types
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest import mock

from core.dispatcher.spec import (
    CompositionHint,
    CompositionSpec,
    ExternalSource,
    InventoryWitness,
    ProvenanceFraming,
    SourceAvailability,
    SubstrateSource,
)


def _live_reddit_spec() -> CompositionSpec:
    return CompositionSpec(
        substrate_sources=[SubstrateSource.REDDIT_SOURCE],
        external_sources=[ExternalSource.LIVE_REDDIT],
        composition_hint=CompositionHint.PARALLEL,
        provenance_framing=ProvenanceFraming.HYBRID_FRESH_VALIDATES_SUBSTRATE_CONTEXTUALIZES,
        inventory_witness=InventoryWitness.MIXED,
        source_availability={
            SubstrateSource.REDDIT_SOURCE: SourceAvailability.EXECUTABLE_PRESENT,
            ExternalSource.LIVE_REDDIT: SourceAvailability.EXECUTABLE_PRESENT,
        },
        availability_limitations=[],
        freshness_window=None,
        trust_scope_union=None,
    )


class RoutingObservationStoreTests(unittest.TestCase):
    def test_test_suite_redirects_routing_observation_default_path(self):
        db_path = os.environ.get("MAEZ_ROUTING_OBSERVATION_DB_PATH", "")

        self.assertIn("maez_test_routing_observation_", db_path)
        self.assertNotIn("/home/rohit/maez/memory/routing_observation.db", db_path)

    def test_default_store_uses_env_db_path(self):
        from core.routing.observation import RoutingObservationStore

        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "routing_observation.db"
            with mock.patch.dict(
                os.environ,
                {"MAEZ_ROUTING_OBSERVATION_DB_PATH": str(db_path)},
                clear=False,
            ):
                store = RoutingObservationStore()

        self.assertEqual(store.db_path, db_path)

    def test_store_closes_sqlite_connections(self):
        from core.routing import observation
        from core.routing.observation import RoutingObservationStore

        connections = []

        class FakeConnection:
            row_factory = None

            def __init__(self):
                self.closed = False
                connections.append(self)

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def close(self):
                self.closed = True

            def execute(self, *_args, **_kwargs):
                return self

            def fetchall(self):
                return []

        with tempfile.TemporaryDirectory() as td:
            with mock.patch.object(observation.sqlite3, "connect", side_effect=lambda _path: FakeConnection()):
                store = RoutingObservationStore(db_path=Path(td) / "routing_observation.db")
                store.table_names()

        self.assertGreaterEqual(len(connections), 2)
        self.assertTrue(all(conn.closed for conn in connections))

    def test_routing_observation_store_creates_schema(self):
        from core.routing.observation import RoutingObservationStore

        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "routing_observation.db"
            store = RoutingObservationStore(db_path=db_path)

            tables = store.table_names()
            indexes = store.index_names()

        self.assertIn("routing_observations", tables)
        self.assertIn("idx_routing_observations_created_at", indexes)
        self.assertIn("idx_routing_observations_path_created", indexes)
        self.assertIn("idx_routing_observations_sources", indexes)
        self.assertIn("idx_routing_observations_quality", indexes)
        self.assertIn("idx_routing_observations_shape", indexes)

    def test_record_dispatcher_observation_uses_closed_vocab(self):
        from core.routing.observation import RoutingObservationStore

        with tempfile.TemporaryDirectory() as td:
            store = RoutingObservationStore(db_path=Path(td) / "routing_observation.db")
            row_id = store.record_dispatcher_observation(
                user_text="Search r/LocalLLaMA right now",
                surface="telegram_surface",
                chat_id="12345",
                spec=_live_reddit_spec(),
                chosen_source=ExternalSource.LIVE_REDDIT,
                chosen_tool="live_reddit",
                execution_status="success",
                evidence_block_count=1,
                spec_match_score=1.0,
                spec_match_reason="matched_requested_source",
                outcome_quality="structured_evidence",
                latency_ms=42.5,
            )
            row = store.get(row_id)

        self.assertEqual(row["composition_hint"], "PARALLEL")
        self.assertEqual(
            row["provenance_framing"],
            "HYBRID_FRESH_VALIDATES_SUBSTRATE_CONTEXTUALIZES",
        )
        self.assertEqual(json.loads(row["external_sources_json"]), ["LIVE_REDDIT"])
        self.assertEqual(row["chosen_source"], "LIVE_REDDIT")
        self.assertEqual(row["utterance_shape"], "contains_subreddit_anchor")
        self.assertNotIn("Search r/LocalLLaMA", json.dumps(dict(row)))

    def test_record_legacy_web_search_observation_has_no_spec(self):
        from core.routing.observation import RoutingObservationStore

        with tempfile.TemporaryDirectory() as td:
            store = RoutingObservationStore(db_path=Path(td) / "routing_observation.db")
            row_id = store.record_legacy_web_search_observation(
                user_text="Search r/LocalLLaMA right now",
                surface="telegram_surface",
                chat_id="12345",
                chosen_tool="web_search",
                execution_status="empty",
                evidence_block_count=1,
                outcome_quality="empty_but_honest",
                latency_ms=12.0,
            )
            row = store.get(row_id)

        self.assertEqual(row["path"], "legacy_daemon_web_search")
        self.assertEqual(row["spec_match_score"], 0.0)
        self.assertEqual(row["spec_match_reason"], "no_spec_available")
        self.assertEqual(row["chosen_tool"], "web_search")
        self.assertEqual(row["source_availability_json"], "{}")

    def test_routing_observation_log_line_is_compact(self):
        from core.routing.observation import RoutingObservationStore

        with tempfile.TemporaryDirectory() as td:
            store = RoutingObservationStore(db_path=Path(td) / "routing_observation.db")
            with self.assertLogs("core.routing.observation", level="INFO") as logs:
                store.record_dispatcher_observation(
                    user_text="Search r/LocalLLaMA right now",
                    surface="telegram_surface",
                    chat_id="12345",
                    spec=_live_reddit_spec(),
                    chosen_source=ExternalSource.LIVE_REDDIT,
                    chosen_tool="live_reddit",
                    execution_status="success",
                    evidence_block_count=1,
                    spec_match_score=1.0,
                    spec_match_reason="matched_requested_source",
                    outcome_quality="structured_evidence",
                    latency_ms=42.5,
                )

        joined = "\n".join(logs.output)
        self.assertIn("routing_observation", joined)
        self.assertIn("path=dispatcher", joined)
        self.assertIn("source=LIVE_REDDIT", joined)
        self.assertIn("status=success", joined)
        self.assertIn("spec_match_score=1.000", joined)
        self.assertIn("outcome_quality=structured_evidence", joined)
        self.assertNotIn("Search r/LocalLLaMA", joined)


class RoutingSpecMatchTests(unittest.TestCase):
    def test_spec_match_score_matches_requested_live_reddit(self):
        from core.routing.observation import compute_spec_match

        match = compute_spec_match(
            spec=_live_reddit_spec(),
            chosen_source=ExternalSource.LIVE_REDDIT,
            chosen_tool="live_reddit",
            user_text="Search r/LocalLLaMA right now",
            execution_status="success",
        )

        self.assertEqual(match.score, 1.0)
        self.assertEqual(match.reason, "matched_requested_source")

    def test_spec_match_score_partial_legacy_reddit_web_search(self):
        from core.routing.observation import compute_spec_match

        match = compute_spec_match(
            spec=_live_reddit_spec(),
            chosen_source=None,
            chosen_tool="web_search",
            user_text="Search r/LocalLLaMA right now",
            execution_status="empty",
        )

        self.assertEqual(match.score, 0.5)
        self.assertEqual(match.reason, "partial_legacy_equivalent")


class RoutingObservationHookTests(unittest.TestCase):
    def test_dispatcher_path_records_observation_without_changing_rendered_turn(self):
        from core import brain_loop
        from core.dispatcher.external_sources import ExternalFanoutResult
        from core.dispatcher.layer1 import Layer1FanoutResult

        spec = _live_reddit_spec()

        class FakeLayer0:
            def __init__(self, *, index):
                pass

            def emit_spec(self, user_text, *, surface, inventory):
                return spec

        class FakeLayer1:
            def __init__(self, *, adapters, branch_timeout_s=None, global_deadline_s=None):
                pass

            def run(self, spec, *, utterance, conversation_state, fanout_generation_id=None):
                return Layer1FanoutResult(
                    fanout_generation_id=fanout_generation_id,
                    sealed_at=1.0,
                    accepted_branch_ids=(),
                    branch_results=(),
                    recall_blocks=(),
                    budget_events=(),
                )

        class FakeExternalFanout:
            def run(self, spec, *, utterance, conversation_state, fanout_generation_id):
                return ExternalFanoutResult(
                    fanout_generation_id=fanout_generation_id,
                    sealed_at=1.0,
                    branch_results=(),
                    fresh_blocks=(),
                    availability_limitations=(),
                )

        class FakeFSM:
            def apply_repair(self, **kwargs):
                return kwargs["current_spec"]

            def record_completed_spec(self, **kwargs):
                self.recorded = kwargs

        rendered_turn = types.SimpleNamespace(
            prompt_block="MERGED",
            effective_spec=spec,
            refusal_reason=None,
            audit_envelope={},
        )

        with (
            mock.patch.object(brain_loop, "_dispatcher_index", return_value=object()),
            mock.patch.object(brain_loop, "_dispatcher_repair_fsm", return_value=FakeFSM()),
            mock.patch("core.dispatcher.layer0.Layer0Dispatcher", FakeLayer0),
            mock.patch("core.dispatcher.layer1.Layer1Fanout", FakeLayer1),
            mock.patch("core.dispatcher.external_sources.ExternalFanout", return_value=FakeExternalFanout()),
            mock.patch("core.dispatcher.merge.merge_fanout_results", return_value=rendered_turn),
            mock.patch("core.routing.observation.record_dispatcher_turn_observation") as record,
        ):
            result = brain_loop._run_dispatcher_pipeline(
                user_text="Search r/LocalLLaMA right now",
                surface="telegram_surface",
                bond_id="rohit",
                chat_id="chat-1",
            )

        self.assertEqual(result.transcript, "MERGED")
        self.assertFalse(result.should_run_jarvis)
        record.assert_called_once()
        self.assertEqual(record.call_args.kwargs["user_text"], "Search r/LocalLLaMA right now")
        self.assertIs(record.call_args.kwargs["original_spec"], spec)
        self.assertIs(record.call_args.kwargs["rendered_turn"], rendered_turn)

    def test_daemon_does_not_search_or_record_an_attempt_after_planner_done(self):
        from daemon import maez_daemon

        class FakeMemory:
            def recall_for_telegram(self, _text):
                return {}

            def format_for_prompt_with_receipt(self, _recalled, max_chars=None):
                return "", None

            def store_telegram(self, *_args, **_kwargs):
                return "raw-memory-id"

        class FreshState:
            def with_freshness(self):
                return self

        def fake_chat(**_kwargs):
            return types.SimpleNamespace(
                message=types.SimpleNamespace(content="Goodnight.")
            )

        daemon = object.__new__(maez_daemon.MaezDaemon)
        daemon.system_prompt = "DAEMON SYSTEM"
        daemon.memory = FakeMemory()
        daemon.lived_episodes = types.SimpleNamespace(add=lambda *args, **kwargs: None)
        daemon.lived_graph = object()
        daemon._camera_presence_state = FreshState()
        daemon._last_screen_obs = None
        daemon._last_calendar_snap = None
        daemon.m1_promoter = None
        daemon._get_public_context = lambda: ""
        daemon._trf_apply_fragment_guard = lambda **kwargs: kwargs["reply"]
        daemon._ws_broadcast = lambda _payload: None

        trace = types.SimpleNamespace(audit=types.SimpleNamespace(), lived_recall_ids=[])

        with ExitStack() as stack:
            stack.enter_context(mock.patch.dict(
                os.environ,
                {
                    "MAEZ_LIVED_RECALL": "0",
                    "MAEZ_AMBIENT_BRIEF": "0",
                    "MAEZ_WORKING_SELF": "0",
                    "MAEZ_WONDERING_PURSUIT": "0",
                },
                clear=False,
            ))
            stack.enter_context(mock.patch.object(
                maez_daemon,
                "guard_owner_text",
                return_value=types.SimpleNamespace(matched=False, answer_text=None),
            ))
            stack.enter_context(mock.patch.object(
                maez_daemon,
                "answer_camera_presence_question",
                return_value=None,
            ))
            stack.enter_context(mock.patch.object(
                maez_daemon,
                "perception_snapshot",
                return_value=object(),
            ))
            stack.enter_context(mock.patch.object(
                maez_daemon,
                "format_snapshot",
                return_value="SYSTEM_STATE",
            ))
            stack.enter_context(mock.patch.object(
                maez_daemon,
                "Trace",
                types.SimpleNamespace(start=lambda **_kwargs: trace),
            ))
            stack.enter_context(mock.patch.object(
                maez_daemon,
                "default_writer",
                return_value=types.SimpleNamespace(write=lambda _trace: None),
            ))
            stack.enter_context(mock.patch.object(
                maez_daemon,
                "_trace_hash_text",
                return_value="hash",
            ))
            stack.enter_context(mock.patch.object(
                maez_daemon,
                "_trace_extract_evidence_ids",
                return_value=[],
            ))
            stack.enter_context(mock.patch.object(
                maez_daemon,
                "build_temporal_anchor_recall_brief",
                return_value=types.SimpleNamespace(
                    anchor_detected=False,
                    brief_text="",
                    evidence_ids=[],
                ),
            ))
            envelope = stack.enter_context(mock.patch(
                "core.cognition.envelope_builder.build_envelope",
                return_value=None,
            ))
            stack.enter_context(mock.patch(
                "core.cognition.envelope_builder.render_envelope_for_prompt",
                return_value="",
            ))
            stack.enter_context(mock.patch(
                "core.cognition.envelope_builder.resolve_recall_cap_chars",
                return_value=1000,
            ))
            search = stack.enter_context(mock.patch("skills.web_search.search", return_value={}))
            rss = stack.enter_context(mock.patch("skills.web_search.search_rss", return_value={}))
            stack.enter_context(mock.patch(
                "core.safety.audited_output.audit_assistant_text",
                side_effect=lambda text, **_kwargs: text,
            ))
            stack.enter_context(mock.patch(
                "core.ledger.writer.try_write_turn",
                return_value="turn-1",
            ))
            stack.enter_context(mock.patch(
                "core.ledger.model_reply_persistence.persist_model_reply",
                return_value=None,
            ))
            stack.enter_context(mock.patch(
                "core.llm_client.chat",
                side_effect=fake_chat,
            ))
            record = stack.enter_context(mock.patch(
                "core.routing.observation.record_legacy_web_search_observation"
            ))
            storage = stack.enter_context(mock.patch.object(
                maez_daemon, "decide_turn_storage", wraps=maez_daemon.decide_turn_storage,
            ))
            for text, triad in (
                ("Glad I got to know you. Goodnight.", "1"),
                ("I'm here with you right now.", "0"),
                ("Can I tell you my news today?", "1"),
                ("Search for that later, I'm heading to bed.", "0"),
            ):
                with self.subTest(text=text), mock.patch.dict(
                    os.environ, {"MAEZ_RECALL_TRIAD_ENABLED": triad}
                ):
                    reply = maez_daemon.MaezDaemon.handle_message(
                        daemon, text, source="telegram_surface", chat_id="chat-1",
                        transcript="", tool_calls=[],
                    )
                    search.assert_not_called()
                    rss.assert_not_called()
                    record.assert_not_called()
                    self.assertTrue(reply.strip())
                    self.assertFalse(storage.call_args.kwargs["web_grounded"])

            from core.safety.action_receipts import build_search_tool_result

            self.assertEqual(envelope.call_args.kwargs["tool_results"], [])
            stack.enter_context(mock.patch("core.search.sense_flag.sense_enabled", return_value=True))
            retain = stack.enter_context(mock.patch("core.routing.attribution_render.retain_receipt"))
            receipt = build_search_tool_result(
                query="Linux CPU accounting", source="planner_web_search",
                result={"success": True, "result_count": 1, "source": "searxng"},
            )
            # A native search already completed. Its output is in the tool
            # transcript even when there are no dispatcher evidence markers.
            maez_daemon.MaezDaemon.handle_message(
                daemon, "Can you check the kernel docs?", source="telegram_surface", chat_id="chat-1",
                transcript="✓ web_search(...)\n  → CPU counters",
                tool_calls=[{
                    "name": "web_search", "status": "ok", "call_id": "root-1",
                    "output_summary": "CPU counters\n     Source: https://example.test/stat",
                    "exec_state": {
                        "execution_root_id": "root-1", "authority_decision": "permitted",
                        "execution_started": True, "execution_completed": True,
                        "result_status": "success", "search_receipt": receipt,
                    },
                }],
            )
            search.assert_not_called()
            rss.assert_not_called()
            self.assertTrue(storage.call_args.kwargs["web_grounded"])
            self.assertEqual(envelope.call_args.kwargs["tool_results"], [dict(receipt, tool_call_id="root-1")])
            self.assertEqual(retain.call_args.kwargs["sources"], ["https://example.test/stat"])
            self.assertEqual(retain.call_args.kwargs["observation"]["query"], "Linux CPU accounting")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    unittest.main()
