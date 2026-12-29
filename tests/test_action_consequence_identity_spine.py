# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
"""Action–Consequence Identity Spine V0 — Stage 1 of the developmental
nervous system (docs/superpowers/specs/2026-09-10-…-design.md, 67bbaf0),
under the frozen witness contract docs/provenance/WITNESSED_CONSEQUENCE_V1.md
(37533de).

One question, asked at every seam: when Maez acts, does a durable identity
survive to the point where the environment answers, so the two can be joined
mechanically rather than by clock?

Producer-realistic: the real ActionEngine runs real subprocesses, the real
brain loop parses a real TOOL_CALL, the real egress chokepoint talks to a
fake bot. Nothing here reads a model or changes a prompt.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
ROOT_RE = re.compile(r"^[0-9a-f]{32}$")


def _rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(l) for l in path.read_text().splitlines() if l.strip()]


class _Isolated(unittest.TestCase):
    """Every sink this slice writes is redirected away from the live tree."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="spine-"))
        self.receipts = self.tmp / "execution_receipts.jsonl"
        self.egress = self.tmp / "egress.jsonl"
        self.sent = self.tmp / "egress_sent.jsonl"
        self._env = mock.patch.dict(os.environ, {
            "MAEZ_EXECUTION_RECEIPTS_LOG": str(self.receipts),
            "MAEZ_TELEGRAM_EGRESS_LOG": str(self.egress),
            "MAEZ_TELEGRAM_EGRESS_SENT_LOG": str(self.sent),
        })
        self._env.start()
        from core.actions import action_engine as ae
        from memory.quality_tracker import QualityTracker
        self._patches = [
            mock.patch.object(ae, "PENDING_FILE", self.tmp / "pending.json"),
            mock.patch.object(ae, "_quality_tracker", QualityTracker(str(self.tmp / "quality.db"))),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in self._patches:
            p.stop()
        self._env.stop()


# ---------------------------------------------------------------------------
# 1. action queue: the id minted at QUEUED survives to the terminal result
# ---------------------------------------------------------------------------
class QueueRootSurvives(_Isolated):
    def test_queue_to_execution_to_receipt_share_one_root(self):
        from core.actions.action_engine import ActionEngine

        engine = ActionEngine()
        engine._s7_invocation_gate = lambda *a, **k: None  # authority tested elsewhere
        with self.assertLogs("maez.actions", level="DEBUG") as logs:
            root = engine.queue_action("run_shell", {"cmd": "echo spine-ok"}, "spine test", tier=1)
            self.assertRegex(root, ROOT_RE, "root must be a full 32-hex execution identity")
            results = engine.execute_pending()
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].execution_root_id, root)
        self.assertEqual(results[0].exec_state()["execution_root_id"], root)
        # the terminal log line names the same root the QUEUED line named
        queued = [l for l in logs.output if f"QUEUED ({root})" in l]
        terminal = [l for l in logs.output if "OK:" in l and root in l]
        self.assertEqual(len(queued), 1)
        self.assertEqual(len(terminal), 1, logs.output)
        # the execution receipt is the canonical root record
        rows = [r for r in _rows(self.receipts) if r["execution_root_id"] == root]
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual(r["returncode"], 0)
        self.assertEqual(r["stdout_sha256"], hashlib.sha256(b"spine-ok\n").hexdigest())
        self.assertTrue(r["execution_completed"])
        self.assertEqual(r["result_status"], "success")


# ---------------------------------------------------------------------------
# 2. tool call: planner → executor → trace under one call_id
# ---------------------------------------------------------------------------
class ToolCallRootSurvives(_Isolated):
    REACHES_PLANNER = "check the disk usage"

    def _drive(self, planner_reply: str, *, live_authority: bool = False):
        import core.brain.brain_loop as bl
        from core.actions.action_engine import ActionEngine

        class _Resp:
            class message:  # noqa: N801
                content = planner_reply

        class _Done:
            class message:  # noqa: N801
                content = "FINAL: done"

        engine = ActionEngine()
        if not live_authority:
            engine._s7_invocation_gate = lambda *a, **k: None
        # run_shell now requires a pipeline. This identity fixture exercises
        # the native engine (including its real S7 refusal) without an audit LLM.
        from core.decision.decision_pipeline import PipelineResult, PipelineStatus

        def dispatch(*, action, params, reason, execution_root_id, **_):
            result = engine._execute_action(action, params, reason, tier=0, action_id=execution_root_id)
            return PipelineResult(
                status=(PipelineStatus.REFUSED_COVENANT if result.authority_decision == "refused"
                        else PipelineStatus.EXECUTED),
                execution_root_id=result.execution_root_id, message=result.error or "",
                execution_output=result.output, execution_success=result.success,
            )

        pipeline = mock.Mock(handle_action=dispatch)
        with mock.patch.object(bl._llm_client, "chat", side_effect=[_Resp(), _Done(), _Done()]) as chat:
            res = bl.run_brain_loop(
                self.REACHES_PLANNER,
                action_engine=engine,
                get_pipeline=lambda: pipeline,
                user_id="rohit", chat_id="1", surface="telegram_surface",
                return_structured=True,
            )
        self.assertGreater(chat.call_count, 0, "planner never ran")
        return res

    def test_call_id_is_minted_and_carried_into_receipt_and_trace(self):
        res = self._drive('TOOL_CALL: {"action":"run_shell","params":{"cmd":"echo tool-spine","reason":"t"}}')
        calls = [c for c in res.tool_calls if c["name"] == "run_shell"]
        self.assertEqual(len(calls), 1)
        call_id = calls[0]["call_id"]
        self.assertRegex(call_id, ROOT_RE)
        self.assertEqual(calls[0]["exec_state"]["execution_root_id"], call_id)
        rows = [r for r in _rows(self.receipts) if r["execution_root_id"] == call_id]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["returncode"], 0)
        self.assertEqual(rows[0]["stdout_excerpt"].strip(), "tool-spine")
        # execution fingerprint (dedup identity) is kept apart from the call root
        self.assertNotEqual(calls[0]["exec_state"].get("execution_fingerprint"), call_id)

    def test_refused_attempt_keeps_identity_and_gains_no_consequence(self):
        # The real S7 invocation gate refuses a direct run_shell with no
        # execution grant. That is the natural refusal this seam must survive.
        attempt = 'TOOL_CALL: {"action":"run_shell","params":{"cmd":"echo x","reason":"t"}}'
        res = self._drive(attempt, live_authority=True)
        calls = [c for c in res.tool_calls if c["name"] == "run_shell"]
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["exec_state"]["result_status"], "authority_refused")
        self.assertFalse(calls[0]["exec_state"]["execution_started"])
        call_id = calls[0]["call_id"]
        self.assertRegex(call_id, ROOT_RE)
        rows = [r for r in _rows(self.receipts) if r["execution_root_id"] == call_id]
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual(r["result_status"], "authority_refused")
        self.assertFalse(r["execution_started"])
        self.assertIsNone(r["returncode"])
        from core.actions.witness import witness_class
        self.assertIsNone(witness_class(acted=r, sensed=r))

    def test_no_model_visible_bytes_carry_the_root(self):
        res = self._drive('TOOL_CALL: {"action":"run_shell","params":{"cmd":"echo visible","reason":"t"}}')
        call_id = [c for c in res.tool_calls if c["name"] == "run_shell"][0]["call_id"]
        self.assertNotIn(call_id, res.transcript)
        self.assertNotIn(call_id, res.tool_calls[0]["output_summary"])


# ---------------------------------------------------------------------------
# 3. WC3: a file write records the exact target with pre/post content hashes
# ---------------------------------------------------------------------------
class StateTransitionIsRecorded(_Isolated):
    def test_write_any_file_records_target_and_pre_post_hashes(self):
        from core.actions.action_engine import ActionEngine

        home_tmp = Path(tempfile.mkdtemp(prefix="spine-", dir=os.path.expanduser("~")))
        try:
            target = home_tmp / "state.txt"
            target.write_text("before")
            engine = ActionEngine()
            engine._s7_invocation_gate = lambda *a, **k: None
            result = engine._execute_action("write_any_file", {"path": str(target), "content": "after"}, "t", tier=0)
            self.assertTrue(result.success)
            rows = [r for r in _rows(self.receipts) if r["execution_root_id"] == result.execution_root_id]
            st = rows[0]["state_transition"]
            self.assertEqual(st["target_path"], str(target.resolve()))
            self.assertEqual(st["pre_sha256"], hashlib.sha256(b"before").hexdigest())
            self.assertEqual(st["post_sha256"], hashlib.sha256(b"after").hexdigest())
        finally:
            import shutil
            shutil.rmtree(home_tmp, ignore_errors=True)
            if (home_tmp.parent / "backups").exists():
                pass


# ---------------------------------------------------------------------------
# 4. Telegram: the API-returned message_id is retained and bound to the send
# ---------------------------------------------------------------------------
class TelegramMessageIdRetained(_Isolated):
    class _Bot:
        async def send_message(self, **kwargs):
            return type("Msg", (), {"message_id": 4242})()

    def _envelope(self):
        from core.egress.telegram_egress import legacy_text_envelope
        return legacy_text_envelope(
            bot_route="owner", audience_class="owner", chat_id="1",
            text="hello", source_ref="test:spine",
        )

    def test_sent_receipt_carries_request_id_and_message_id(self):
        from core.egress.telegram_egress import send_telegram_async
        env = self._envelope()
        result = asyncio.run(send_telegram_async(envelope=env, bot=self._Bot()))
        self.assertEqual(result.message_id, "4242")
        sent = [r for r in _rows(self.sent) if r.get("schema_version") == "telegram-egress-sent-v1"]
        # and the decision file stays one schema per line for its existing readers
        self.assertTrue(all("decision" in r for r in _rows(self.egress)))
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0]["request_id"], env.request_id)
        self.assertEqual(sent[0]["message_id"], "4242")

    def test_turn_root_binds_trace_and_egress(self):
        from core.actions.execution_identity import bind_turn_root, new_root_id
        from core.egress.telegram_egress import send_telegram_async
        from core.turn_traces.trace_schema import Trace
        root = new_root_id()
        with bind_turn_root(root):
            trace = Trace.start(surface="telegram_surface", user_text="hi")
            asyncio.run(send_telegram_async(envelope=self._envelope(), bot=self._Bot()))
        self.assertEqual(trace.trace_id, root)
        self.assertEqual(trace.turn_root_id, root)
        rows = [r for r in _rows(self.egress) + _rows(self.sent) if r.get("turn_root_id") == root]
        self.assertGreaterEqual(len(rows), 2, "decision row and sent row both carry the turn root")

    def test_inbound_update_id_is_not_a_consequence_of_the_reply(self):
        from core.actions.witness import witness_class
        acted = {"execution_root_id": "a" * 32, "kind": "egress", "request_id": "tg-1"}
        sensed = {"percept_trace_id": "update:259480410", "ts": 1.0}
        self.assertIsNone(witness_class(acted=acted, sensed=sensed))


# ---------------------------------------------------------------------------
# 5/6/7. one root; temporal neighbour is never WC2; missing stays unknown
# ---------------------------------------------------------------------------
class OneExperienceOneRoot(unittest.TestCase):
    def test_five_records_collapse_to_one_root(self):
        from core.actions.witness import resolve_root
        root = "b" * 32
        recs = [
            {"schema_version": "execution-receipt-v1", "execution_root_id": root},
            {"table": "audit_log", "request_id": "aud1", "action_root_id": root},
            {"table": "pending_cards", "request_id": "card1", "execution_root_id": root},
            {"trace_id": "t1", "tool_calls": [{"call_id": root}]},
            {"table": "consequence_memory", "extra_json": json.dumps({"execution_root_id": root})},
        ]
        resolved = resolve_root(recs)
        self.assertEqual(resolved.root, root)
        self.assertEqual(resolved.canonical["schema_version"], "execution-receipt-v1")
        self.assertEqual(len(resolved.corroboration), 4)

    def test_two_roots_do_not_merge(self):
        from core.actions.witness import resolve_root
        recs = [{"execution_root_id": "c" * 32}, {"execution_root_id": "d" * 32}]
        with self.assertRaises(ValueError):
            resolve_root(recs)

    def test_missing_id_stays_unknown(self):
        from core.actions.witness import resolve_root, UNKNOWN
        self.assertEqual(resolve_root([{"ts": 1}, {"ts": 2}]).root, UNKNOWN)
        import core.brain.brain_loop as bl
        legacy = bl._transcript_to_tool_call_dict(("run_shell", {"cmd": "x"}, "out", True))
        self.assertEqual(legacy["call_id"], "")


class TemporalNeighbourIsNeverWitness(unittest.TestCase):
    def test_adjacent_sensed_without_identity_is_not_wc2(self):
        from core.actions.witness import witness_class
        acted = {"execution_root_id": "e" * 32, "ended_at": 100.0, "execution_completed": True}
        sensed = {"ts": 100.2, "event": "file_changed"}
        self.assertIsNone(witness_class(acted=acted, sensed=sensed))

    def test_carried_identity_is_wc2(self):
        from core.actions.witness import witness_class
        acted = {"execution_root_id": "f" * 32, "execution_completed": True}
        sensed = {"ts": 999.0, "execution_root_id": "f" * 32}
        self.assertEqual(witness_class(acted=acted, sensed=sensed), "WC2")

    def test_execution_channel_result_is_wc1_only_when_completed(self):
        from core.actions.witness import witness_class
        done = {"execution_root_id": "1" * 32, "execution_completed": True, "returncode": 0}
        self.assertEqual(witness_class(acted=done, sensed=done), "WC1")
        refused = {"execution_root_id": "2" * 32, "execution_completed": False, "returncode": None}
        self.assertIsNone(witness_class(acted=refused, sensed=refused))
        # a channel with no exit code still answers through its own output
        read = {"execution_root_id": "4" * 32, "execution_completed": True, "returncode": None,
                "output_sha256": "abc"}
        self.assertEqual(witness_class(acted=read, sensed=read), "WC1")
        started_only = {"execution_root_id": "5" * 32, "execution_completed": False, "output_sha256": "abc"}
        self.assertIsNone(witness_class(acted=started_only, sensed=started_only))

    def test_state_transition_is_wc3(self):
        from core.actions.witness import witness_class
        acted = {"execution_root_id": "3" * 32, "execution_completed": True,
                 "state_transition": {"target_path": "/x", "pre_sha256": "a", "post_sha256": "b"}}
        self.assertEqual(witness_class(acted=acted, sensed=acted), "WC3")


# ---------------------------------------------------------------------------
# 8. provenance isolation: test/research rows cannot masquerade
# ---------------------------------------------------------------------------
_MADE_UP_TEST = '''\
import unittest
from concurrent.futures import ThreadPoolExecutor


def act():
    from core.actions.action_engine import ActionEngine
    engine = ActionEngine()
    engine._s7_invocation_gate = lambda *a, **k: None
    engine._execute_action("run_shell", {"cmd": "echo made-up"}, "t", tier=0)


def act_here_and_on_a_worker():
    act()
    with ThreadPoolExecutor(1) as pool:
        pool.submit(act).result()


class MadeUp(unittest.TestCase):
    def test_act(self):
        act_here_and_on_a_worker()


if __name__ == "__main__":
    unittest.main()
'''


class ProvenanceIsolation(_Isolated):
    LOG = "home/logs/execution_receipts.jsonl"  # stands in for the ordinary-life log, in a scratch home
    DISCOVER = ("-m", "unittest", "discover", "-s", ".", "-p", "test_made_up.py")
    LOADED_ONLY = ("-c", "import unittest.mock, test_made_up; test_made_up.MadeUp('test_act'); "
                         "test_made_up.act_here_and_on_a_worker()")

    def _receipts_by_file(self, argv, **env_extra):
        """Let a separate program take two real actions. Which file got which receipts?"""
        with tempfile.TemporaryDirectory(dir=self.tmp) as d:
            top = Path(d)
            for folder in ("tmp", "home/logs"):
                (top / folder).mkdir(parents=True)
            (top / "link").symlink_to(top / "home" / "logs")
            (top / "test_made_up.py").write_text(_MADE_UP_TEST)
            env = {k: v for k, v in os.environ.items()
                   if k not in ("PYTEST_CURRENT_TEST", "MAEZ_PROVENANCE_CLASS", "MAEZ_EXECUTION_RECEIPTS_LOG")}
            env.update(MAEZ_HOME=str(top / "home"), TMPDIR=str(top / "tmp"),
                       PYTHONPATH=os.pathsep.join([str(REPO), *filter(None, sys.path)]))
            env.update({k: v.format(top=top) for k, v in env_extra.items()})
            done = subprocess.run([sys.executable, "-S", "-B", *argv], cwd=top, env=env, timeout=120,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            self.assertEqual(done.returncode, 0, done.stdout[-2000:])
            found = {}
            for path in top.rglob("*.jsonl"):
                where = "test sink" if "maez-test-sinks" in path.parts else path.relative_to(top).as_posix()
                classes = [r["provenance_class"] for r in _rows(path) if r.get("schema_version") == "execution-receipt-v1"]
                if classes:
                    found[where] = classes
            return found

    def test_a_unittest_run_is_a_test_however_it_is_started(self):
        started = {
            "the command AGENTS.md names": self.DISCOVER,
            "the file itself": ("test_made_up.py",),
            "a runner of its own, as scripts/repo_green_receipt.py": (
                "-c", "import unittest; unittest.TextTestRunner().run(unittest.defaultTestLoader.discover('.'))"),
        }
        for how, argv in started.items():
            with self.subTest(how):
                self.assertEqual(self._receipts_by_file(argv), {"test sink": ["test", "test"]})

    def test_unittest_loaded_but_not_running_stays_ordinary_life(self):
        # What the daemon looks like: torch loads unittest there, and nothing runs it.
        ordinary = {self.LOG: ["ordinary_life", "ordinary_life"]}
        for how, env in {
            "no marker": {},
            "marked": {"MAEZ_PROVENANCE_CLASS": "ordinary_life"},
            "its own log named outright": {"MAEZ_EXECUTION_RECEIPTS_LOG": "{top}/" + self.LOG},
        }.items():
            with self.subTest(how):
                self.assertEqual(self._receipts_by_file(self.LOADED_ONLY, **env), ordinary)

    def test_an_inherited_marker_does_not_open_the_ordinary_log_to_a_test(self):
        marker = {"MAEZ_PROVENANCE_CLASS": "ordinary_life"}
        for how, env in {
            "marker alone": marker,
            "and a redirect that names the log itself": {**marker, "MAEZ_EXECUTION_RECEIPTS_LOG": "{top}/" + self.LOG},
            "and a redirect that reaches it by a link": {
                **marker, "MAEZ_EXECUTION_RECEIPTS_LOG": "{top}/link/execution_receipts.jsonl"},
        }.items():
            with self.subTest(how):
                self.assertEqual(self._receipts_by_file(self.DISCOVER, **env),
                                 {"test sink": ["ordinary_life", "ordinary_life"]})
        # A fixture that plays ordinary life on purpose names a file of its own, and keeps it.
        self.assertEqual(
            self._receipts_by_file(self.DISCOVER, **marker, MAEZ_EXECUTION_RECEIPTS_LOG="{top}/fixture.jsonl"),
            {"fixture.jsonl": ["ordinary_life", "ordinary_life"]})

    def test_a_running_test_cannot_name_the_ordinary_log_of_a_home_it_knows(self):
        from core.actions import execution_identity as ei
        from core.infra import paths
        installed = self.tmp / "installed"  # stands in for the owner's home, seen from another checkout
        with mock.patch.object(paths, "_LEGACY_DEFAULT_HOME", str(installed)):
            for home, logs in {"installed": installed / "logs", "this checkout": REPO / "logs",
                               "current": Path(paths.logs_dir())}.items():
                log = str(logs / "execution_receipts.jsonl")  # asked for, never opened
                with self.subTest(home), mock.patch.dict(os.environ, {"MAEZ_EXECUTION_RECEIPTS_LOG": log}):
                    self.assertIn("maez-test-sinks", ei.receipts_path().parts)
            row = ei.build_execution_receipt(execution_root_id="a" * 32, action="x", params={}, tier=0,
                                             authority_decision="permitted", execution_started=True,
                                             execution_completed=True, result_status="success")
            self.assertTrue(ei.record_execution_receipt(row, sink_path=installed / "logs" / "execution_receipts.jsonl"))
        self.assertFalse(installed.exists())

    def test_a_log_that_leads_nowhere_costs_the_receipt_and_never_the_action(self):
        from core.actions import execution_identity as ei
        self.addCleanup(os.chdir, os.getcwd())
        with tempfile.TemporaryDirectory(dir=self.tmp) as gone:
            os.chdir(gone)
        for running in (True, False):
            with self.subTest(a_test_is_running=running), \
                    mock.patch.object(ei, "_a_test_is_running", return_value=running):
                self.assertFalse(ei.record_execution_receipt({"made": "up"}, sink_path="receipts.jsonl"))

    def test_under_pytest_receipts_are_test_class(self):
        from core.actions.action_engine import ActionEngine
        from core.actions.execution_identity import provenance_class
        self.assertEqual(provenance_class(), "test")
        engine = ActionEngine()
        engine._s7_invocation_gate = lambda *a, **k: None
        r = engine._execute_action("run_shell", {"cmd": "echo prov"}, "t", tier=0)
        row = [x for x in _rows(self.receipts) if x["execution_root_id"] == r.execution_root_id][0]
        self.assertEqual(row["provenance_class"], "test")

    def test_explicit_research_marker_wins(self):
        from core.actions.execution_identity import provenance_class
        with mock.patch.dict(os.environ, {"MAEZ_PROVENANCE_CLASS": "research"}):
            self.assertEqual(provenance_class(), "research")

    def test_unrecognised_marker_is_unknown_not_ordinary(self):
        from core.actions.execution_identity import provenance_class
        with mock.patch.dict(os.environ, {"MAEZ_PROVENANCE_CLASS": "production"}):
            self.assertEqual(provenance_class(), "unknown")

    def test_ordinary_life_requires_no_marker_and_no_pytest(self):
        from core.actions.execution_identity import provenance_class
        env = {k: v for k, v in os.environ.items() if k not in ("PYTEST_CURRENT_TEST", "MAEZ_PROVENANCE_CLASS")}
        self.assertEqual(provenance_class(env), "ordinary_life")

    def test_egress_rows_carry_provenance_class(self):
        from core.egress.telegram_egress import legacy_text_envelope, send_telegram_async
        env = legacy_text_envelope(bot_route="owner", audience_class="owner", chat_id="1",
                                   text="hi", source_ref="test:spine")
        asyncio.run(send_telegram_async(envelope=env, bot=TelegramMessageIdRetained._Bot()))
        for r in _rows(self.egress) + _rows(self.sent):
            self.assertEqual(r["provenance_class"], "test")

    def test_a_test_process_without_override_never_reaches_the_live_sinks(self):
        from core.actions.execution_identity import provenance_class, receipts_path
        from core.egress.telegram_egress import _diagnostic_path, _sent_receipt_path
        from core.infra import paths as _paths

        live = str(_paths.logs_dir())
        env = {k: v for k, v in os.environ.items()
               if k not in ("MAEZ_EXECUTION_RECEIPTS_LOG", "MAEZ_TELEGRAM_EGRESS_LOG", "MAEZ_TELEGRAM_EGRESS_SENT_LOG")}
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(provenance_class(), "test")
            for p in (receipts_path(), _diagnostic_path(), _sent_receipt_path()):
                self.assertFalse(str(p).startswith(live), f"test process would write into live sink {p}")

    def test_ordinary_life_filter_rejects_test_rows(self):
        from core.actions.witness import is_ordinary_life
        self.assertFalse(is_ordinary_life({"provenance_class": "test"}))
        self.assertFalse(is_ordinary_life({}))  # absent is unknown, never ordinary
        self.assertTrue(is_ordinary_life({"provenance_class": "ordinary_life"}))


# ---------------------------------------------------------------------------
# 9. pipeline: audit row and card corroborate the same root the executor uses
# ---------------------------------------------------------------------------
class PipelineCorroboratesOneRoot(_Isolated):
    def test_audit_and_card_carry_the_execution_root(self):
        from core.audit_log import AuditLog
        from core.decision.decision_pipeline import DecisionPipeline
        from core.decision.pending_cards import PendingCardStore
        from core.decision.decision_pipeline import AuditVerdict, Decision
        from core.actions.action_engine import ActionEngine

        store = PendingCardStore(self.tmp / "cards.db")
        audit = AuditLog(self.tmp / "audit.db")
        pipe = DecisionPipeline(action_engine=ActionEngine(), card_store=store, audit_log=audit)
        verdict = AuditVerdict(decision=Decision.APPROVE_WITH_CARD, confidence=0.9, reasoning="t",
                               concerns=[], mitigations=[], summary="s", answers={}, nonce="n", latency_ms=1)
        with (mock.patch("core.decision.decision_pipeline.audit_action", return_value=verdict),
              mock.patch("core.safety.owner_trust._apt_package_exists", return_value=True)):
            res = pipe.handle_action(action="run_shell", params={"cmd": "sudo apt-get install -y cowsay"},
                                     reason="t", user_id="rohit", chat_id="1")
        self.assertIsNotNone(res.card, (res.status, res.message))
        root = res.execution_root_id
        self.assertRegex(root, ROOT_RE)
        self.assertEqual(res.card.execution_root_id, root)
        import sqlite3
        c = sqlite3.connect(self.tmp / "audit.db")
        self.assertEqual(c.execute("SELECT action_root_id FROM audit_log WHERE request_id=?",
                                   (res.audit_request_id,)).fetchone()[0], root)
        c.close()


if __name__ == "__main__":
    unittest.main()
