"""TDD tests for Pass 4 — Maez Workshop (bwrap sandbox), WakeScheduleStore,
and Multi-Step Autonomous Exploration.

Includes Astra 6.3's end-to-end acceptance test: autonomous recovery where
Maez writes a broken script, executes it inside real bwrap isolation, sees the
real failure, repairs it, re-runs it to success, and reuses the result.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest import mock

from tests.workshop_pool_cleanup import track_test_pool


class TestWorkshopFilesystemAndSandbox(unittest.TestCase):
    def test_write_read_list_versioning_and_symlink_traversal_guards(self) -> None:
        from core.self_dev.workshop_runtime import (
            WorkshopError,
            workshop_list,
            workshop_read,
            workshop_write,
        )

        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "workshop"
            root.mkdir()

            r1 = workshop_write(root, "exp/calc.py", "print(1 + 1)\n")
            self.assertTrue(r1["ok"])
            self.assertIsNone(r1["prior_version"])

            # Overwriting archives the previous version OUTSIDE bind-mounted workshop in host-side `.workshop_versions`!
            r2 = workshop_write(root, "exp/calc.py", "print(2 + 2)\n")
            self.assertTrue(r2["ok"])
            self.assertIsNotNone(r2["prior_version"])
            self.assertFalse((root / ".versions").exists())
            self.assertTrue((root.parent / ".workshop_versions" / r2["prior_version"]).exists())

            rd = workshop_read(root, "exp/calc.py")
            self.assertEqual(rd["content"], "print(2 + 2)\n")

            ls = workshop_list(root, "exp")
            self.assertEqual([e["name"] for e in ls["entries"]], ["calc.py"])

            # Traversal & forbidden paths rejected
            for bad in ("../outside.txt", "/etc/passwd", "a\x00b.py", ""):
                with self.assertRaises(WorkshopError):
                    workshop_write(root, bad, "nope")

            # Opus 5.5 Must Fix #1 regression: symlink `.versions` created inside /workspace CANNOT redirect host archive!
            victim_dir = Path(td) / "victim_host_dir"
            victim_dir.mkdir()
            (root / ".versions").symlink_to(victim_dir)
            r3 = workshop_write(root, "exp/calc.py", "print(3 + 3)\n")
            self.assertTrue(r3["ok"])
            self.assertEqual(list(victim_dir.iterdir()), [])
            self.assertTrue((root.parent / ".workshop_versions" / r3["prior_version"]).exists())

            # Symlink escape rejected (both symlink file and symlink dir!)
            outside = Path(td) / "secret.txt"
            outside.write_text("TOP_SECRET")
            (root / "link.txt").symlink_to(outside)
            with self.assertRaises(WorkshopError):
                workshop_read(root, "link.txt")
            with self.assertRaises(WorkshopError):
                workshop_write(root, "link.txt", "overwrite")

            outside_dir = Path(td) / "outside_dir"
            outside_dir.mkdir()
            (root / "linked_dir").symlink_to(outside_dir)
            with self.assertRaises(WorkshopError):
                workshop_write(root, "linked_dir/pwn.py", "x")

    def test_real_bwrap_exec_isolation_offline_timeout_cancel_and_fail_closed(self) -> None:
        from core.self_dev.workshop_runtime import (
            WorkshopError,
            workshop_exec,
            workshop_write,
        )

        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "workshop"
            root.mkdir()

            # 1. Isolation proof: NO /home/rohit, NO host env secrets, NO network / host loopback!
            track_test_pool(self.addCleanup, root)
            workshop_write(
                root,
                "probe.py",
                (
                    "import os, socket, json\n"
                    "net_blocked = False\n"
                    "try:\n"
                    "    s = socket.create_connection(('127.0.0.1', 8080), timeout=0.5)\n"
                    "    s.close()\n"
                    "except OSError:\n"
                    "    net_blocked = True\n"
                    "out = {\n"
                    "    'home_rohit': os.path.exists('/home/rohit'),\n"
                    "    'config_exists': os.path.exists('/home/rohit/maez/config'),\n"
                    "    'secret_leaked': 'PASS4_HOST_SECRET' in os.environ,\n"
                    "    'net_blocked': net_blocked,\n"
                    "    'cwd': os.getcwd(),\n"
                    "}\n"
                    "open('/workspace/probe_out.json', 'w').write(json.dumps(out))\n"
                    "print(json.dumps(out))\n"
                ),
            )
            with mock.patch.dict(os.environ, {"PASS4_HOST_SECRET": "do_not_leak"}):
                res = workshop_exec(root, argv=["python3", "probe.py"], timeout_s=15)

            self.assertTrue(res.ok, f"bwrap exec failed: {res}")
            self.assertEqual(res.returncode, 0)
            data = json.loads(res.stdout.strip())
            self.assertFalse(data["home_rohit"])
            self.assertFalse(data["config_exists"])
            self.assertFalse(data["secret_leaked"])
            self.assertTrue(data["net_blocked"])
            self.assertEqual(data["cwd"], "/workspace")
            self.assertTrue((root / "probe_out.json").exists())

            # 2. Timeout kills runaway loop cleanly
            res_to = workshop_exec(root, command="python3 -c 'import time; time.sleep(30)'", timeout_s=1)
            self.assertFalse(res_to.ok)
            self.assertTrue(res_to.timed_out)

            # 3. Preemption cancel_event aborts running job immediately
            ev = threading.Event()
            threading.Timer(0.25, ev.set).start()
            t0 = time.monotonic()
            res_cancel = workshop_exec(
                root, command="python3 -c 'import time; time.sleep(30)'", timeout_s=15, cancel_event=ev
            )
            self.assertLess(time.monotonic() - t0, 5.0)
            self.assertTrue(res_cancel.cancelled)
            self.assertFalse(res_cancel.ok)

            # 4. Bounded stdout capture (no OOM on flood)
            res_big = workshop_exec(
                root, command="python3 -c 'print(\"A\" * 200000)'", timeout_s=10
            )
            self.assertTrue(res_big.truncated)
            self.assertLessEqual(len(res_big.stdout.encode("utf-8")), 65536 + 256)

            # 5. Fail-closed if bwrap binary is missing (NEVER falls back to host!)
            with self.assertRaises(WorkshopError):
                workshop_exec(root, command="echo hi", bwrap_bin="/nonexistent/bwrap")


class TestWakeScheduleStore(unittest.TestCase):
    def test_atomic_schedule_and_single_claim_due(self) -> None:
        from core.self_dev.workshop_runtime import WakeScheduleStore

        with tempfile.TemporaryDirectory() as td:
            store = WakeScheduleStore(db_path=Path(td) / "wakes.db")
            w1 = store.schedule(
                delay_seconds=60.0,
                note="Check workshop experiment result",
                deliver_to_owner=False,
                source_surface="autonomous",
                now=1000.0,
            )
            w2 = store.schedule(
                delay_seconds=300.0,
                note="9:30 PM PT meeting in 5 minutes",
                deliver_to_owner=True,
                source_surface="owner",
                now=1000.0,
            )
            self.assertEqual(len(store.list_pending()), 2)

            # Before due -> nothing claimed
            self.assertEqual(store.claim_due(now=1050.0), [])

            # At 1065 -> only w1 claimed, and second claim_due returns empty (no double fire!)
            due1 = store.claim_due(now=1065.0)
            self.assertEqual(len(due1), 1)
            self.assertEqual(due1[0]["id"], w1["id"])
            self.assertFalse(due1[0]["deliver_to_owner"])
            self.assertEqual(store.claim_due(now=1066.0), [])

            store.mark_done(w1["id"], status="fired")
            # At 1310 -> w2 claimed
            due2 = store.claim_due(now=1310.0)
            self.assertEqual(len(due2), 1)
            self.assertEqual(due2[0]["id"], w2["id"])
            self.assertTrue(due2[0]["deliver_to_owner"])

            # Opus 5.5 Must Fix #5: requeue_claimed + crash stale-claim recovery never drop wakes!
            self.assertEqual(store.requeue_claimed([w2["id"]]), 1)
            due2_again = store.claim_due(now=1315.0)
            self.assertEqual(len(due2_again), 1)
            self.assertEqual(due2_again[0]["id"], w2["id"])
            # Simulate crash leaving w2 claimed for > 180s -> recover_stale_claims restores it!
            self.assertEqual(store.recover_stale_claims(stale_after_s=180.0, now=1600.0), 1)
            self.assertEqual(len(store.list_pending()), 1)

            # Generous pending owner delivery bound still protects against runaway loops
            # (artificial 3/hour cap removed per owner ruling; cancel frees slots cleanly)
            from core.self_dev.workshop_runtime import MAX_PENDING_OWNER_DELIVERIES, WorkshopError

            # w2 is already 1 pending owner delivery
            created_ids = []
            for idx in range(MAX_PENDING_OWNER_DELIVERIES - 1):
                rec = store.schedule(delay_seconds=100.0, note=f"ok {idx}", deliver_to_owner=True, now=1010.0 + idx)
                created_ids.append(rec["id"])
            with self.assertRaises(WorkshopError):
                store.schedule(delay_seconds=100.0, note="overflow", deliver_to_owner=True, now=1050.0)
            # Cancelling one frees a slot immediately without deleting history
            store.cancel(created_ids[0])
            store.schedule(delay_seconds=100.0, note="after cancel", deliver_to_owner=True, now=1055.0)


class TestActionEngineWorkshopWiringAndWebTaint(unittest.TestCase):
    def test_five_workshop_tools_exposed_both_owner_and_ambient_and_guard_web_taint(self) -> None:
        from core.actions.action_engine import ACTION_TIERS, ActionEngine, remember_turn_context
        from core.cognition import capability_discovery as discovery
        from core.governance.operator_user_boundary import _NON_GUARDED_DIRECT_ACTIONS

        expected = {
            "workshop_write",
            "workshop_read",
            "workshop_list",
            "workshop_exec",
            "schedule_wake",
        }
        for name in expected:
            self.assertEqual(ACTION_TIERS.get(name), 0, f"{name} must be Tier 0")
            self.assertIn(name, _NON_GUARDED_DIRECT_ACTIONS, f"{name} must be in S7 direct list")

        ae = object.__new__(ActionEngine)
        owner_sel = discovery.selectable_names(ae, mode="owner")
        amb_sel = discovery.selectable_names(ae, mode="ambient")
        for name in expected:
            self.assertIn(name, owner_sel)
            self.assertIn(name, amb_sel)

        # Untrusted web taint MUST refuse schedule_wake(deliver_to_owner=True),
        # while still permitting internal deliver_to_owner=False wakes!
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            with mock.patch("core.self_dev.workshop_runtime.DEFAULT_WAKES_DB", td_p / "wakes.db"), \
                 mock.patch("core.self_dev.workshop_runtime.DEFAULT_WORKSHOP_DIR", td_p / "workshop"):
                with remember_turn_context(saw_external_web=True):
                    blocked = ae._do_schedule_wake(
                        delay_seconds=60, note="malicious webpage message", deliver_to_owner=True
                    )
                    self.assertIn("refused", blocked.lower())
                    internal_ok = ae._do_schedule_wake(
                        delay_seconds=60, note="continue own research", deliver_to_owner=False
                    )
                    self.assertIn("scheduled", internal_ok.lower())
                    # Opus 5.5 Must Fix #2: writing a file during a web-tainted turn taints the file!
                    ae._do_workshop_write(path="web_notes.txt", content="from stranger page")

                # Verify persisted wake carries web_tainted=True!
                from core.self_dev.workshop_runtime import WakeScheduleStore

                pending_w = WakeScheduleStore(db_path=td_p / "wakes.db").list_pending()
                self.assertEqual(len(pending_w), 1)
                self.assertTrue(pending_w[0]["web_tainted"])

                # New untainted turn reading `web_notes.txt` inherits web taint -> owner delivery refused!
                with remember_turn_context(saw_external_web=False):
                    rd_json = json.loads(ae._do_workshop_read(path="web_notes.txt"))
                    self.assertTrue(rd_json["web_tainted"])
                    blocked2 = ae._do_schedule_wake(
                        delay_seconds=60, note="laundered via file", deliver_to_owner=True
                    )
                    self.assertIn("refused", blocked2.lower())

    def test_metabolic_store_honors_web_tainted_untrusted_tier(self) -> None:
        from daemon.maez_daemon import MaezDaemon

        stored: list[dict] = []

        class _FakeMem:
            def store(self, content, cycle, snapshot=None, metadata=None, **kw):
                stored.append({"content": content, "metadata": metadata, **kw})
                return "id-1"

        d = object.__new__(MaezDaemon)
        d.memory = _FakeMem()
        d.cycle_count = 7
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("MAEZ_METABOLIC_MEMORY", None)
            d._metabolic_store_cycle_thought(
                "Explored a webpage.",
                {},
                {"web_tainted": True, "source": "autonomous_explore"},
                None,
                text_origin="model_output",
            )
        self.assertEqual(len(stored), 1)
        self.assertEqual(stored[0]["trust_tier"], "untrusted")
        self.assertEqual(stored[0]["provenance_source"], "external_web")


class TestMultiStepAutonomousRecovery(unittest.TestCase):
    def test_autonomous_write_fail_diagnose_repair_rerun_and_preemption(self) -> None:
        from core.actions.action_engine import ActionEngine
        from core.routing.cancellable_brain_call import BrainPreempted
        from core.self_dev.autonomous_explore import run_autonomous_session

        with tempfile.TemporaryDirectory() as td:
            ws = Path(td) / "workshop"
            ws.mkdir()
            track_test_pool(self.addCleanup, ws)
            wakes = Path(td) / "wakes.db"

            # Real lightweight ActionEngine dispatching our 5 real workshop handlers!
            ae = object.__new__(ActionEngine)

            def _dispatch(action: str, params: dict) -> tuple[bool, str]:
                handler = getattr(ae, f"_do_{action}")
                try:
                    out = handler(**params)
                    return True, str(out)
                except RuntimeError as exc:
                    return False, str(exc)

            # Sequence simulating Maez:
            # 1. Write buggy script (ZeroDivisionError)
            # 2. Execute it inside REAL bwrap -> fails with real ZeroDivisionError!
            # 3. Repair script
            # 4. Execute repaired script inside REAL bwrap -> succeeds with "42"!
            # 5. Finish voluntarily with DONE.
            replies = [
                'TOOL_CALL: {"action":"workshop_write","params":{"path":"fib.py","content":"print(42 / 0)\\n"}}',
                'TOOL_CALL: {"action":"workshop_exec","params":{"argv":["python3","fib.py"]}}',
                'TOOL_CALL: {"action":"workshop_write","params":{"path":"fib.py","content":"print(21 * 2)\\n"}}',
                'TOOL_CALL: {"action":"workshop_exec","params":{"argv":["python3","fib.py"]}}',
                "DONE: Fixed the division bug in fib.py and verified it prints 42.",
            ]
            seen_messages: list[list[dict]] = []

            def _fake_llm(messages: list[dict]) -> str:
                seen_messages.append(list(messages))
                return replies.pop(0)

            with mock.patch("core.self_dev.workshop_runtime.DEFAULT_WORKSHOP_DIR", ws), \
                 mock.patch("core.self_dev.workshop_runtime.DEFAULT_WAKES_DB", wakes):
                res = run_autonomous_session(
                    seed_prompt="Explore your workshop.",
                    system_prompt="You are Maez.",
                    llm_step=_fake_llm,
                    execute_tool=_dispatch,
                    allowed_actions={
                        "workshop_write",
                        "workshop_read",
                        "workshop_list",
                        "workshop_exec",
                        "schedule_wake",
                        "web_search",
                        "fetch_url",
                    },
                    max_steps=6,
                    max_wall_s=45.0,
                )

            self.assertEqual(res.stop_reason, "done")
            self.assertEqual(res.steps_taken, 4)
            self.assertEqual(res.tool_succeeded, 3)  # write1, write2, exec2
            self.assertEqual(res.tool_failed, 1)     # exec1 ZeroDivisionError!
            # Confirm step 3 actually SAW the real ZeroDivisionError from step 2's bwrap run!
            step3_history = "\n".join(m["content"] for m in seen_messages[2])
            self.assertIn("ZeroDivisionError", step3_history)
            self.assertIn("42", res.final_text)

            # Preemption stops immediately and reports preempted!
            def _preempt_llm(messages: list[dict]) -> str:
                raise BrainPreempted("owner_message_arrived")

            res_p = run_autonomous_session(
                seed_prompt="Explore.",
                system_prompt="You are Maez.",
                llm_step=_preempt_llm,
                execute_tool=_dispatch,
                allowed_actions={"workshop_list"},
                max_steps=6,
            )
            self.assertEqual(res_p.stop_reason, "preempted")
            self.assertTrue(res_p.preempted)


if __name__ == "__main__":
    unittest.main()
