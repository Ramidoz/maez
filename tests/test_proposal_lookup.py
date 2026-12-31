# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""Unit tests for core.proposal_lookup — the SQLite-backed structured
lookup that replaces `grep -r proposal 25 /home/rohit/maez/` with a
direct query against the two proposal stores.

Observed trigger 2026-04-20: Maez received a stale-proposal reminder
for candidate #25, the user asked 'what is proposal #25?', and the
brain_loop grepped the filesystem (hit vocab.json noise). This tool
gives the planner a dedicated lookup path."""
from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch


def _make_evolution_db(path, rows):
    conn = sqlite3.connect(path)
    conn.execute("""
        CREATE TABLE candidates (
            id INTEGER PRIMARY KEY,
            state TEXT,
            weakness_description TEXT,
            target_file TEXT,
            diff_text TEXT,
            justification TEXT,
            cognition_evidence TEXT,
            rejection_reason TEXT,
            rollback_reason TEXT,
            rollback_layer TEXT,
            cooldown_key TEXT,
            pre_patch_hash TEXT,
            post_patch_hash TEXT,
            backup_path TEXT,
            pre_patch_score_avg REAL,
            post_patch_score_avg REAL,
            created_at TEXT,
            validated_at TEXT,
            applied_at TEXT,
            resolved_at TEXT
        )
    """)
    for r in rows:
        cols = ", ".join(r.keys())
        placeholders = ", ".join("?" for _ in r)
        conn.execute(
            f"INSERT INTO candidates ({cols}) VALUES ({placeholders})",
            tuple(r.values()),
        )
    conn.commit()
    conn.close()


def _make_dream_db(path, rows):
    conn = sqlite3.connect(path)
    conn.execute("""
        CREATE TABLE dream_proposals (
            id INTEGER PRIMARY KEY,
            created_at TEXT,
            insight TEXT,
            status TEXT,
            applied_at TEXT,
            reject_reason TEXT,
            proposal_type TEXT,
            target_section TEXT,
            proposed_new_body TEXT,
            unified_diff TEXT
        )
    """)
    for r in rows:
        cols = ", ".join(r.keys())
        placeholders = ", ".join("?" for _ in r)
        conn.execute(
            f"INSERT INTO dream_proposals ({cols}) VALUES ({placeholders})",
            tuple(r.values()),
        )
    conn.commit()
    conn.close()


class LookupReturnsEvolutionCandidate(unittest.TestCase):
    def test_found_in_evolution_track(self):
        with tempfile.TemporaryDirectory() as tmp:
            evo_path = os.path.join(tmp, "evolution_track.db")
            dream_path = os.path.join(tmp, "dream_proposals.db")
            _make_evolution_db(evo_path, [{
                "id": 25,
                "state": "validated",
                "target_file": "core/cognition_quality.py",
                "weakness_description": "topic concentration on browser_usage",
                "diff_text": "--- a/core/cognition_quality.py\n+++ b/core/cognition_quality.py\n@@ -70,7 +70,7 @@\n-POLICY_EXPLORATORY_THRESHOLD = 0.7\n+POLICY_EXPLORATORY_THRESHOLD = 0.6",
                "created_at": "2026-04-19T19:14:30",
            }])
            _make_dream_db(dream_path, [])

            from core import proposal_lookup
            with patch.object(proposal_lookup, "_EVOLUTION_DB", evo_path), \
                 patch.object(proposal_lookup, "_DREAM_DB", dream_path):
                result = proposal_lookup.lookup(25)

            self.assertTrue(result["found"], f"expected found=True; got {result}")
            self.assertIn("evolution_candidates", result["sources"])
            summary = result["summary"]
            self.assertIn("25", summary)
            self.assertIn("validated", summary)
            self.assertIn("core/cognition_quality.py", summary)
            self.assertIn("POLICY_EXPLORATORY_THRESHOLD", summary)


class LookupReturnsDreamProposal(unittest.TestCase):
    def test_found_in_dream_proposals(self):
        with tempfile.TemporaryDirectory() as tmp:
            evo_path = os.path.join(tmp, "evolution_track.db")
            dream_path = os.path.join(tmp, "dream_proposals.db")
            _make_evolution_db(evo_path, [])
            _make_dream_db(dream_path, [{
                "id": 7,
                "created_at": "2026-04-18T09:00:00",
                "insight": "I've been quiet on weekends — consider gentler tone.",
                "status": "pending",
                "proposal_type": "soul_note",
                "target_section": "voice.weekend",
            }])

            from core import proposal_lookup
            with patch.object(proposal_lookup, "_EVOLUTION_DB", evo_path), \
                 patch.object(proposal_lookup, "_DREAM_DB", dream_path):
                result = proposal_lookup.lookup(7)

            self.assertTrue(result["found"])
            self.assertIn("dream_proposals", result["sources"])
            self.assertIn("7", result["summary"])
            self.assertIn("gentler", result["summary"])


class LookupHandlesMissingId(unittest.TestCase):
    def test_id_absent_from_both_dbs(self):
        with tempfile.TemporaryDirectory() as tmp:
            evo_path = os.path.join(tmp, "evolution_track.db")
            dream_path = os.path.join(tmp, "dream_proposals.db")
            _make_evolution_db(evo_path, [])
            _make_dream_db(dream_path, [])

            from core import proposal_lookup
            with patch.object(proposal_lookup, "_EVOLUTION_DB", evo_path), \
                 patch.object(proposal_lookup, "_DREAM_DB", dream_path):
                result = proposal_lookup.lookup(999)

            self.assertFalse(result["found"])
            self.assertEqual(result["sources"], [])
            self.assertIn("not found", result["summary"].lower())


class LookupFailsOpenOnMissingDb(unittest.TestCase):
    def test_missing_db_file_does_not_crash(self):
        with tempfile.TemporaryDirectory() as tmp:
            evo_path = os.path.join(tmp, "nope-evo.db")
            dream_path = os.path.join(tmp, "nope-dream.db")

            from core import proposal_lookup
            with patch.object(proposal_lookup, "_EVOLUTION_DB", evo_path), \
                 patch.object(proposal_lookup, "_DREAM_DB", dream_path):
                result = proposal_lookup.lookup(25)

            self.assertFalse(result["found"])
            self.assertIn("not found", result["summary"].lower())


class LookupFoundInBothDbs(unittest.TestCase):
    def test_id_present_in_both_sources_reports_both(self):
        with tempfile.TemporaryDirectory() as tmp:
            evo_path = os.path.join(tmp, "evolution_track.db")
            dream_path = os.path.join(tmp, "dream_proposals.db")
            _make_evolution_db(evo_path, [{
                "id": 3, "state": "validated",
                "target_file": "core/foo.py",
                "weakness_description": "x",
                "diff_text": "diff",
                "created_at": "2026-04-19T00:00:00",
            }])
            _make_dream_db(dream_path, [{
                "id": 3, "status": "pending",
                "insight": "something",
                "proposal_type": "soul_note",
                "target_section": "voice",
                "created_at": "2026-04-19T00:00:00",
            }])

            from core import proposal_lookup
            with patch.object(proposal_lookup, "_EVOLUTION_DB", evo_path), \
                 patch.object(proposal_lookup, "_DREAM_DB", dream_path):
                result = proposal_lookup.lookup(3)

            self.assertTrue(result["found"])
            self.assertIn("evolution_candidates", result["sources"])
            self.assertIn("dream_proposals", result["sources"])


class LookupValidatesInput(unittest.TestCase):
    def test_non_integer_id_returns_not_found(self):
        from core import proposal_lookup
        result = proposal_lookup.lookup("twenty-five")
        self.assertFalse(result["found"])
        self.assertIn("invalid", result["summary"].lower())


class LookupDoesNotCreateStrayDbFiles(unittest.TestCase):
    """Regression guard: sqlite3.connect() on a nonexistent path
    silently creates an empty file. Fail-open must NOT leave stray
    zero-byte DB files behind, because that makes subsequent runs
    think the DBs exist when they don't (masks a real environment
    problem)."""

    def test_missing_db_paths_stay_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            evo_path = os.path.join(tmp, "nope-evo.db")
            dream_path = os.path.join(tmp, "nope-dream.db")

            from core import proposal_lookup
            with patch.object(proposal_lookup, "_EVOLUTION_DB", evo_path), \
                 patch.object(proposal_lookup, "_DREAM_DB", dream_path):
                result = proposal_lookup.lookup(42)

            self.assertFalse(result["found"])
            self.assertFalse(
                os.path.exists(evo_path),
                f"lookup should not create stray DB at {evo_path}",
            )
            self.assertFalse(
                os.path.exists(dream_path),
                f"lookup should not create stray DB at {dream_path}",
            )


class ToolManifestAdvertisesLookup(unittest.TestCase):
    """Registering in ACTION_TIERS + allowed set isn't enough — the
    planning LLM needs to SEE the tool in its manifest. Without a
    manifest entry, the LLM falls back to grep/find/cat (observed
    2026-04-20: 'what is proposal self edit #25?' still went to
    grep -r on vocab.json, because the LLM didn't know lookup_proposal
    existed)."""

    def test_manifest_mentions_lookup_proposal(self):
        from core.actions.action_engine import ActionEngine
        from core.cognition import capability_discovery as discovery

        # The planner sees the catalogue and can request the actual signature.
        engine = object.__new__(ActionEngine)
        self.assertIn("lookup_proposal=owner_proposal", discovery.bootstrap(engine, mode="owner"))
        detail = json.loads(
            engine._do_capability_discover(operation="detail", name="lookup_proposal")
        )
        self.assertIn("proposal_id", [p["name"] for p in detail["entry"]["interface"]])
        self.assertNotIn("lookup_proposal", discovery.selectable_names(engine, mode="ambient"))


class ActionEngineRegistration(unittest.TestCase):
    """The lookup tool is useless to Maez until the action engine knows
    about it AND the brain_loop is allowed to dispatch it."""

    def test_action_tier_registered(self):
        from core.action_engine import ACTION_TIERS
        self.assertIn("lookup_proposal", ACTION_TIERS,
                      "lookup_proposal missing from ACTION_TIERS")
        self.assertEqual(ACTION_TIERS["lookup_proposal"], 0,
                         "lookup_proposal must be tier 0 (read-only)")

    def test_brain_loop_allows_action(self):
        from core import brain_loop
        from core.actions.action_engine import ActionEngine
        from core.decision_pipeline import PipelineStatus

        # Exercise selection at the real caller. A refused proposal must
        # never fall through to the tier-0 executor or a private store.
        engine = object.__new__(ActionEngine)
        pipeline = Mock()
        pipeline.handle_action.return_value = SimpleNamespace(
            status=PipelineStatus.REFUSED_AUDIT, message="fixture refusal"
        )
        reply = SimpleNamespace(message=SimpleNamespace(
            content='TOOL_CALL: {"action":"lookup_proposal","params":{"proposal_id":25}}'
        ))
        with (
            patch.object(brain_loop._llm_client, "chat", return_value=reply) as chat,
            patch.object(engine, "_execute_action") as execute,
        ):
            result = brain_loop.run_brain_loop(
                "What is proposal #25?", action_engine=engine, get_pipeline=lambda: pipeline,
                user_id="fixture", max_iters=1, return_structured=True,
            )
        prompt = "\n".join(m["content"] for m in chat.call_args.kwargs["messages"])
        self.assertIn("lookup_proposal=owner_proposal", prompt)
        pipeline.handle_action.assert_called_once()
        request = pipeline.handle_action.call_args.kwargs
        self.assertEqual(request["action"], "lookup_proposal")
        self.assertEqual(request["params"], {"proposal_id": 25})
        execute.assert_not_called()
        self.assertEqual(len(result.tool_calls), 1)
        state = result.tool_calls[0]["exec_state"]
        self.assertEqual(state["authority_decision"], "refused")
        self.assertIs(state["execution_started"], False)

    def test_do_method_exists_and_dispatches(self):
        from core.action_engine import ActionEngine
        self.assertTrue(
            hasattr(ActionEngine, "_do_lookup_proposal"),
            "ActionEngine._do_lookup_proposal is missing; "
            "the getattr(_do_<action>) dispatch will fail"
        )
        self.assertTrue(
            hasattr(ActionEngine, "lookup_proposal"),
            "ActionEngine.lookup_proposal public method is missing"
        )


if __name__ == "__main__":
    unittest.main()
