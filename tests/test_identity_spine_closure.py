# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""Identity Spine V0 — closure amendment.

Two invariants the landing left open:

    an action may possess an execution_root_id with no owner turn at all;
    the presence of a root proves an ATTEMPT and nothing more.

turn_root_id is conversational ancestry. execution_root_id is the identity
of an attempt. They are independent axes, and no reader may collapse them
or read execution from identity.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT_RE = re.compile(r"^[0-9a-f]{32}$")


def _rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(l) for l in path.read_text().splitlines() if l.strip()]


class _Sinks(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="spine-close-"))
        self.receipts = self.tmp / "receipts.jsonl"
        self.egress = self.tmp / "egress.jsonl"
        self.sent = self.tmp / "sent.jsonl"
        self._env = mock.patch.dict(os.environ, {
            "MAEZ_EXECUTION_RECEIPTS_LOG": str(self.receipts),
            "MAEZ_TELEGRAM_EGRESS_LOG": str(self.egress),
            "MAEZ_TELEGRAM_EGRESS_SENT_LOG": str(self.sent),
        })
        self._env.start()

    def tearDown(self):
        self._env.stop()


# ---------------------------------------------------------------------------
# 1. a send with no owner turn still has exactly one execution root
# ---------------------------------------------------------------------------
class RootlessSendHasOneRoot(_Sinks):
    class _Bot:
        async def send_message(self, **kwargs):
            return type("Msg", (), {"message_id": 9001})()

    class _DeadBot:
        async def send_message(self, **kwargs):
            raise RuntimeError("Bad Gateway")

    def _envelope(self):
        from core.egress.telegram_egress import legacy_text_envelope
        return legacy_text_envelope(bot_route="owner", audience_class="owner", chat_id="1",
                                    text="proactive", source_ref="daemon:proactive_opinion")

    def test_envelope_mints_a_root_without_any_turn(self):
        from core.actions.execution_identity import current_turn_root
        self.assertEqual(current_turn_root(), "")
        env = self._envelope()
        self.assertRegex(env.execution_root_id, ROOT_RE)
        self.assertNotEqual(env.execution_root_id, env.request_id)

    def test_decision_and_sent_rows_share_the_root_and_carry_no_turn(self):
        from core.egress.telegram_egress import send_telegram_async
        env = self._envelope()
        result = asyncio.run(send_telegram_async(envelope=env, bot=self._Bot()))
        self.assertEqual(result.execution_root_id, env.execution_root_id)
        dec = [r for r in _rows(self.egress) if r["request_id"] == env.request_id]
        sent = [r for r in _rows(self.sent) if r["request_id"] == env.request_id]
        self.assertEqual(len(dec), 1)
        self.assertEqual(len(sent), 1)
        self.assertEqual(dec[0]["execution_root_id"], env.execution_root_id)
        self.assertEqual(sent[0]["execution_root_id"], env.execution_root_id)
        self.assertEqual(dec[0]["turn_root_id"], "")
        self.assertEqual(sent[0]["turn_root_id"], "")
        # the API return is the send channel's own result: WC1 for the send op
        self.assertTrue(sent[0]["execution_completed"])
        self.assertEqual(sent[0]["transport_return"], {"message_id": "9001"})
        from core.actions.witness import witness_class
        self.assertEqual(witness_class(acted=sent[0], sensed=sent[0]), "WC1")

    def test_request_id_is_corroboration_not_a_second_root(self):
        from core.actions.witness import resolve_root
        from core.egress.telegram_egress import send_telegram_async
        env = self._envelope()
        asyncio.run(send_telegram_async(envelope=env, bot=self._Bot()))
        recs = _rows(self.egress) + _rows(self.sent)
        resolved = resolve_root(recs)
        self.assertEqual(resolved.root, env.execution_root_id)

    def test_transport_failure_is_an_attempt_with_no_consequence(self):
        from core.egress.telegram_egress import send_telegram_async
        env = self._envelope()
        with self.assertRaises(RuntimeError):
            asyncio.run(send_telegram_async(envelope=env, bot=self._DeadBot()))
        rows = [r for r in _rows(self.sent) if r["request_id"] == env.request_id]
        self.assertEqual(len(rows), 1)
        self.assertFalse(rows[0]["execution_completed"])
        self.assertEqual(rows[0]["result_status"], "transport_error")
        self.assertNotIn("message_id", rows[0])
        from core.actions.witness import attempt_witnessed, witness_class
        self.assertTrue(attempt_witnessed(rows[0]))
        self.assertIsNone(witness_class(acted=rows[0], sensed=rows[0]))

    def test_no_future_wc2_is_inferred_from_the_message_id(self):
        # A later SENSED record that merely carries the same message_id is
        # NOT joined by this reader: WC2 needs the execution root itself.
        from core.actions.witness import witness_class
        sent = {"execution_root_id": "a" * 32, "execution_completed": True,
                "transport_return": {"message_id": "9001"}}
        later = {"message_id": "9001", "kind": "edited_message"}
        self.assertIsNone(witness_class(acted=sent, sensed=later))


# ---------------------------------------------------------------------------
# 2. root presence is not execution
# ---------------------------------------------------------------------------
class RootIsNotExecution(_Sinks):
    def test_authority_refused_root_never_enters_an_executed_population(self):
        from core.actions.action_engine import ActionEngine
        from core.actions.witness import (
            attempt_witnessed, executed_transitions, witness_class,
        )
        engine = ActionEngine()  # live S7 gate: direct run_shell is refused
        result = engine._execute_action("run_shell", {"cmd": "echo never"}, "t", tier=0)
        self.assertRegex(result.execution_root_id, ROOT_RE)
        rows = [r for r in _rows(self.receipts) if r["execution_root_id"] == result.execution_root_id]
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertTrue(attempt_witnessed(r))
        self.assertEqual(r["result_status"], "authority_refused")
        self.assertFalse(r["execution_started"])
        self.assertFalse(r["execution_completed"])
        self.assertIsNone(r["returncode"])
        self.assertIsNone(witness_class(acted=r, sensed=r))
        self.assertEqual(executed_transitions([r]), [])

    def test_a_root_alone_proves_nothing_about_execution(self):
        from core.actions.witness import attempt_witnessed, executed_transitions, witness_class
        bare = {"execution_root_id": "b" * 32}
        self.assertTrue(attempt_witnessed(bare))
        self.assertIsNone(witness_class(acted=bare, sensed=bare))
        self.assertEqual(executed_transitions([bare]), [])

    def test_executed_population_needs_terminal_evidence_and_a_class(self):
        from core.actions.witness import executed_transitions
        done = {"execution_root_id": "c" * 32, "execution_completed": True, "returncode": 0,
                "provenance_class": "ordinary_life"}
        started_only = {"execution_root_id": "d" * 32, "execution_started": True,
                        "execution_completed": False, "provenance_class": "ordinary_life"}
        test_row = {"execution_root_id": "e" * 32, "execution_completed": True, "returncode": 0,
                    "provenance_class": "test"}
        pop = executed_transitions([done, started_only, test_row])
        self.assertEqual([p["execution_root_id"] for p in pop], ["c" * 32])


# ---------------------------------------------------------------------------
# 3. autonomous chokepoints outside the engine mint their own root
# ---------------------------------------------------------------------------
class AutonomousChokepoints(_Sinks):
    def test_wondering_probe_records_root_and_receipt(self):
        from daemon.wondering_cycle import run_probe_with_identity
        stdout, stderr, rc, root = run_probe_with_identity("echo probe-spine", timeout=10)
        self.assertEqual(rc, 0)
        self.assertRegex(root, ROOT_RE)
        rows = [r for r in _rows(self.receipts) if r["execution_root_id"] == root]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["action"], "wondering_probe")
        self.assertEqual(rows[0]["returncode"], 0)
        self.assertEqual(rows[0]["turn_root_id"], "")

    def test_wondering_store_keeps_the_root(self):
        from core.evolution.wonderings import Wonderings
        store = Wonderings(self.tmp / "w.db")
        wid = store.add("why?", source="test")
        pid = store.record_probe(wid, cmd="echo x", stdout="x", stderr="", rc=0,
                                 learning="", evidence_tied=False,
                                 execution_root_id="f" * 32)
        c = sqlite3.connect(self.tmp / "w.db")
        self.assertEqual(c.execute("SELECT execution_root_id FROM wondering_probes WHERE id=?", (pid,)).fetchone()[0], "f" * 32)

    def test_capability_refusal_keeps_an_attempt_root(self):
        from core.cognition.capability_router import record_refusal
        row = record_refusal(producer_pass_id="p1", reason="not in manifest",
                             sink_path=self.tmp / "cap.jsonl")
        self.assertRegex(row["execution_root_id"], ROOT_RE)
        self.assertFalse(row["executed"])

    def test_capability_execution_uses_the_engine_root(self):
        from core.cognition.capability_router import route_nomination
        from types import SimpleNamespace

        class _Engine:
            def web_search(self, query, reason, *, subject_kind):
                return SimpleNamespace(execution_completed=True, success=True, output="r",
                                       authority_decision="permitted", failure_reason="",
                                       execution_root_id="9" * 32)
        nom = SimpleNamespace(capability="web_search", params={"query": "q", "subject_kind": "public_topic"}, producer_pass_id="p2")
        receipt = route_nomination(nomination=nom, engine=_Engine(), manifest_capabilities=("web_search",))
        self.assertEqual(receipt.execution_root_id, "9" * 32)

    def test_subscription_proxy_row_carries_a_root(self):
        from core.subscription_proxy import server as srv
        with mock.patch.object(srv, "DB_PATH", self.tmp / "proxy.db"):
            srv._record(adapter="claude", caller="t", model="m", model_used="m", prompt="p",
                        reply="r", input_toks=1, output_toks=1, duration_s=0.1, status="ok",
                        execution_root_id="7" * 32)
            c = sqlite3.connect(self.tmp / "proxy.db")
            self.assertEqual(c.execute("SELECT execution_root_id FROM calls").fetchone()[0], "7" * 32)


# ---------------------------------------------------------------------------
# 4. the coverage census: no reachable family may silently vanish
# ---------------------------------------------------------------------------
class CoverageCensus(unittest.TestCase):
    def test_every_family_is_explicit(self):
        from core.actions.coverage_census import FAMILIES
        for fam in FAMILIES:
            with self.subTest(family=fam["family"]):
                for k in ("family", "reachable", "root_minted_at", "terminal_receipt", "wc_possible", "missing_reason"):
                    self.assertIn(k, fam)
                if fam["reachable"]:
                    self.assertTrue(fam["root_minted_at"] or fam["missing_reason"],
                                    "a reachable family needs a root boundary or a mechanical missing reason")

    def test_every_production_chokepoint_maps_to_a_family(self):
        from core.actions.coverage_census import FAMILIES, chokepoint_scan
        known = {fam["family"] for fam in FAMILIES}
        for hit in chokepoint_scan():
            with self.subTest(hit=hit["site"]):
                self.assertIn(hit["family"], known, f"unmapped chokepoint {hit['site']}")

    def test_the_committed_census_matches_the_code(self):
        from core.actions.coverage_census import census_json
        committed = Path("docs/provenance/action_family_coverage_v0.json").read_text()
        self.assertEqual(json.loads(committed), json.loads(census_json()))


if __name__ == "__main__":
    unittest.main()
