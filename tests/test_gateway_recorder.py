"""TEST_ONLY disposable owner scopes; no daemon boot or real provider/files."""

import ast
import importlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading
import tempfile
import time
import types
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]


def wait_for(check):
    end = time.monotonic() + 2.0
    while time.monotonic() < end:
        if check():
            return
        time.sleep(0.002)
    raise AssertionError("TEST_ONLY supervisor guard")


def native_function(path, name, env):
    tree = ast.parse((ROOT / path).read_text())
    functions = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == name]
    if not functions:
        raise AssertionError("native integration seam missing: " + name)
    node = functions[0]
    exec(compile(ast.Module(body=[node], type_ignores=[]), "<TEST_ONLY native seam>", "exec"), env)
    return env[name]


class GatewayRecorderTests(unittest.TestCase):
    def setUp(self):
        try:
            self.host = importlib.import_module("core.learning.gateway_recorder_host")
        except ImportError:
            self.fail("production default-OFF host missing")
        self.tmp = tempfile.TemporaryDirectory(prefix="maez_TEST_ONLY_gateway_canonical_")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.config_path = self.root / "OWNER_CONFIG.json"
        self.guard = patch.object(self.host, "AUTHORITY_PATH", self.config_path)
        self.guard.start()
        self.addCleanup(self.guard.stop)
        self.children = []
        self.addCleanup(self.cleanup)

    def cleanup(self):
        for obj in self.children:
            self.assertEqual(obj.close(timeout=0.1), "STOPPED")
            if obj.process:
                self.assertIsNotNone(obj.process.poll())

    def config(self):
        wall, mono = time.time(), time.monotonic()
        return dict(
            schema="gateway_capability_owner.v1",
            enabled=True,
            journal_path=str(self.root / "journal.jsonl"),
            issued_at=wall,
            not_after=wall + 60,
            issued_mono=mono,
            deadline_mono=mono + 60,
            ttl_seconds=60,
            max_opportunities=32,
            cleanup_policy="BOUNDED_OWNED_SIGTERM_NO_SIGKILL_V1",
            unreaped_orphan_risk_accepted=True,
        )

    def write_config(self, config):
        self.config_path.write_text(json.dumps(config))
        self.config_path.chmod(0o600)

    def recorder(self):
        self.write_config(self.config())
        scope = self.host.read_scope()
        module = importlib.import_module("core.learning.gateway_recorder")
        obj = module.Recorder(scope, "a" * 64)
        self.children.append(obj)
        wait_for(lambda: obj.initialized or obj.failed)
        self.assertFalse(obj.failed, list(obj.losses))
        return obj

    def test_absent_config_does_not_import_or_launch_actor(self):
        daemon = types.SimpleNamespace()
        with patch("builtins.__import__", wraps=__import__) as imports:
            self.assertEqual(self.host.bind_if_authorized(daemon), "OFF")
        self.assertFalse(
            any(
                "gateway_recorder" == call.args[0].split(".")[-1] for call in imports.call_args_list
            )
        )
        self.assertFalse((self.root / "journal.jsonl").exists())
        self.assertFalse(vars(daemon))

    def test_child_entry_audit_guard_is_not_installed_by_parent_import(self):
        # Fresh exec has no test-runner audit hook. Probe audit events before
        # the socket syscall, so no connect/bind or real inherited FD is used.
        script = r"""
import runpy, socket, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import core.learning.gateway_recorder as module
for event in ("socket.connect", "socket.bind"):
    sys.audit(event, None, ("TEST_ONLY", 0))
sys.audit("TEST_ONLY.other_event")
class Finished(Exception):
    pass
def probe(*args, **kwargs):
    assert kwargs == {"fileno": -1}
    for event in ("socket.connect", "socket.bind"):
        try:
            sys.audit(event, None, ("TEST_ONLY", 0))
        except RuntimeError as error:
            assert str(error) == "writer network refused"
        else:
            raise AssertionError("writer entry failed to refuse " + event)
    sys.audit("TEST_ONLY.other_event")
    raise Finished()
socket.socket = probe
sys.argv = [str(Path(module.__file__)), "--writer-fd", "-1"]
try:
    runpy.run_path(module.__file__, run_name="__main__")
except Finished:
    print("CHILD_ONLY_AUDIT_VERIFIED_NO_NETWORK_OR_STORE")
else:
    raise AssertionError("writer entry did not reach guarded socket adapter")
"""
        result = subprocess.run(
            [sys.executable, "-I", "-S", "-B", "-c", script, str(ROOT)],
            capture_output=True,
            text=True,
            timeout=5,
            env={},
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "CHILD_ONLY_AUDIT_VERIFIED_NO_NETWORK_OR_STORE")

    def test_invalid_expired_foreign_scope_and_unknown_generation_refuse(self):
        for field, value in [
            ("schema", "foreign"),
            ("not_after", 0),
            ("journal_path", "/not-authorized/journal.jsonl"),
            ("unreaped_orphan_risk_accepted", False),
        ]:
            config = self.config()
            config[field] = value
            self.write_config(config)
            self.assertEqual(self.host.bind_if_authorized(types.SimpleNamespace()), "REFUSED")
        self.write_config(self.config())
        self.assertEqual(
            self.host.bind_if_authorized(types.SimpleNamespace()), "BLOCKED_GENERATION"
        )
        self.assertFalse((self.root / "journal.jsonl").exists())

    def test_exact_native_call_and_durable_state(self):
        from core.routing.brain_gateway import BrainGateway, with_purpose

        obj = self.recorder()
        self.assertTrue(obj.prepare("first"))
        wait_for(lambda: obj.ticket_available("first"))
        helper = native_function("core/routing/llm_client.py", "_buffered_gateway_submit", {})
        gateway = BrainGateway()
        gateway.technical_recorder = obj
        sentinel = "TEST_ONLY_RETURN"
        with with_purpose("owner_reply", producer="daemon.cycle_reasoning"):
            self.assertIs(
                helper(gateway, "daemon_cycle_generation", lambda: iter([{"content": sentinel}])),
                sentinel,
            )
        wait_for(lambda: obj.state().get("cells", {}).get("first@" + "a" * 64) == [0, 1])
        error = ConnectionError("TEST_ONLY_PRIVATE_ERROR")
        with self.assertRaises(ConnectionError) as caught:
            helper(gateway, "owner_reply", lambda: (_ for _ in ()).throw(error))
        self.assertIs(caught.exception, error)
        self.assertEqual(obj.close(timeout=0.2), "STOPPED")
        raw = (self.root / "journal.jsonl").read_bytes()
        self.assertNotIn(b"TEST_ONLY_RETURN", raw)
        self.assertNotIn(b"PRIVATE_ERROR", raw)
        self.assertNotIn(str(self.root).encode(), raw)
        ledger = importlib.import_module("core.learning.gateway_ledger")
        self.assertEqual(ledger.restore_bytes(raw)["state"]["cells"]["first@" + "a" * 64], [0, 1])

    def test_torn_tail_refused_without_repair_and_forged_update(self):
        obj = self.recorder()
        obj.prepare("first")
        wait_for(lambda: obj.ticket_available("first"))
        from core.routing.brain_gateway import BrainGateway, with_purpose

        with with_purpose("daemon_cycle_generation", producer="daemon.cycle_reasoning"):
            obj.submit(BrainGateway(), lambda: iter([{"content": "TEST_ONLY"}]))
        wait_for(lambda: bool(obj.state().get("cells")))
        obj.close(timeout=0.2)
        raw = (self.root / "journal.jsonl").read_bytes()
        ledger = importlib.import_module("core.learning.gateway_ledger")
        with self.assertRaises(ValueError):
            ledger.restore_bytes(raw[:-1])
        rows = [json.loads(line) for line in raw.splitlines()]
        rows[-1]["payload"]["cells"]["first@" + "a" * 64] = [0, 99]
        forged = b"\n".join(ledger.canonical(row) for row in rows) + b"\n"
        with self.assertRaises(ValueError):
            ledger.restore_bytes(forged)
        self.assertEqual((self.root / "journal.jsonl").read_bytes(), raw)

    def test_malformed_source_payload_is_refused_before_any_persistence(self):
        from core.learning.gateway_ledger import Ledger

        wall, mono = time.time(), time.monotonic_ns()
        ledger = Ledger(
            self.root / "journal.jsonl",
            os.fsync,
            mono,
            mono + int(60e9),
            wall,
            wall + 60,
            lambda: True,
            "a" * 64,
        )
        try:
            before = (self.root / "journal.jsonl").read_bytes()
            with self.assertRaises(ValueError):
                ledger.append("SOURCE_RECEIPT", {"message": "TEST_ONLY_PRIVATE_MUST_NOT_PERSIST"})
            self.assertEqual((self.root / "journal.jsonl").read_bytes(), before)
        finally:
            ledger.journal.close()

    def test_native_service_cleanup_and_optional_prompt_default_unchanged(self):
        service = native_function("daemon/maez_daemon.py", "_gateway_recorder_service", {})
        prompt = native_function("daemon/maez_daemon.py", "_ordinary_technical_packets", {})
        close = native_function("daemon/maez_daemon.py", "_close_gateway_recorder", {})
        daemon = types.SimpleNamespace(_technical_situation_packet=lambda snap: "OLD_PACKET")
        service(daemon)
        close(daemon)
        self.assertEqual(prompt(daemon, object()), "OLD_PACKET")
        seen = []
        daemon._gateway_recorder = types.SimpleNamespace(
            service=lambda: seen.append("tick"),
            close=lambda: seen.append("close"),
            packet=lambda stage: "NEW_PACKET",
        )
        service(daemon)
        close(daemon)
        self.assertEqual(seen, ["tick", "close"])
        self.assertEqual(prompt(daemon, object()), "OLD_PACKET\nNEW_PACKET")

    def test_duplicate_malformed_late_seal_and_full_queue_fail_open(self):
        from core.routing.brain_gateway import BrainGateway, with_purpose

        obj = self.recorder()
        obj.prepare("first")
        wait_for(lambda: obj.ticket_available("first"))
        frame = json.loads(json.dumps(obj.last_frame))
        frame["seq"] += 2
        obj.accept(frame)
        self.assertTrue(obj.failed)
        with with_purpose("daemon_cycle_generation", producer="daemon.cycle_reasoning"):
            self.assertEqual(
                obj.submit(BrainGateway(), lambda: iter([{"content": "NATIVE"}])), "NATIVE"
            )
        self.assertEqual(obj.admitted, 0)
        self.assertIn("IPC_REFUSED_UNKNOWN", obj.losses)

    def test_generation_override_cannot_relabel_existing_scope(self):
        obj = self.recorder()
        self.assertFalse(obj.prepare("first", "b" * 64))
        self.assertTrue(obj.failed)
        self.assertEqual(obj.admitted, 0)

    def test_generation_source_fault_bypasses_without_changing_native_result(self):
        from core.routing.brain_gateway import BrainGateway

        obj = self.recorder()
        gateway = BrainGateway()
        host = self.host.Host(obj, "a" * 64, gateway)
        with patch.object(self.host, "trusted_generation", side_effect=ValueError("TEST_ONLY")):
            self.assertEqual(
                host.submit(gateway, lambda: iter([{"content": "NATIVE"}]), purpose="owner_reply"),
                "NATIVE",
            )
        self.assertEqual(obj.admitted, 0)

    def test_bad_seal_is_unscored_and_forecast_stays_unresolved(self):
        from core.routing.brain_gateway import BrainGateway, with_purpose

        obj = self.recorder()
        obj.prepare("first")
        wait_for(lambda: obj.ticket_available("first"))
        obj.ready["first@" + "a" * 64]["sealed_ns"] = obj.deadline + 1
        with with_purpose("daemon_cycle_generation", producer="daemon.cycle_reasoning"):
            self.assertEqual(
                obj.submit(BrainGateway(), lambda: iter([{"content": "NATIVE"}])), "NATIVE"
            )
        self.assertEqual(obj.admitted, 0)
        self.assertIn("SEAL_CHRONOLOGY", obj.losses)
        obj.close(timeout=0.2)
        from core.learning.gateway_ledger import restore_bytes

        restored = restore_bytes((self.root / "journal.jsonl").read_bytes())
        self.assertEqual(restored["state"]["cells"], {})
        self.assertEqual(len(restored["unresolved"]), 1)

    def test_child_loss_and_existing_journal_never_auto_restart(self):
        from core.routing.brain_gateway import BrainGateway

        obj = self.recorder()
        obj.prepare("first")
        wait_for(lambda: obj.ticket_available("first"))
        obj.process.terminate()
        obj.process.wait(timeout=1.0)  # ONLY owned fixture child
        self.assertEqual(
            obj.submit(
                BrainGateway(), lambda: iter([{"content": "NATIVE"}]), purpose="owner_reply"
            ),
            "NATIVE",
        )
        self.assertTrue(obj.failed)
        self.assertEqual(obj.admitted, 0)
        with patch.object(self.host, "trusted_generation", return_value="a" * 64):
            self.assertEqual(
                self.host.bind_if_authorized(types.SimpleNamespace()), "REFUSED_EXISTING_JOURNAL"
            )

    def test_preparation_full_only_skips_and_duplicate_frame_refuses(self):
        obj = self.recorder()
        os.kill(obj.process.pid, signal.SIGSTOP)  # controllable fixture delay, not kernel stress
        try:
            with obj.gate:
                for _ in range(4):
                    self.assertTrue(obj._put_locked(("PREPARE", "first@" + "a" * 64)))
                self.assertFalse(obj._put_locked(("PREPARE", "retry@" + "a" * 64)))
            self.assertEqual(len(obj.commands), 4)
            self.assertFalse(obj.failed)  # preparation saturation need not disable the organ
            self.assertIn("IPC_QUEUE_FULL_UNKNOWN", obj.losses)
            obj.close(timeout=0.01)
        finally:
            os.kill(obj.process.pid, signal.SIGCONT)
            obj.process.wait(timeout=1.0)
        self.assertEqual(obj.close(timeout=0), "STOPPED")

    def test_duplicate_reply_cannot_publish_twice(self):
        obj = self.recorder()
        obj.prepare("first")
        wait_for(lambda: obj.ticket_available("first"))
        frame = json.loads(json.dumps(obj.last_frame))
        obj.accept(frame)
        self.assertTrue(obj.failed)
        self.assertEqual(obj.admitted, 0)
        self.assertEqual(obj.published.get("cells", {}), {})

    def test_bound_host_mock_source_redundancy_and_expiry(self):
        from core.routing.brain_gateway import GATEWAY

        self.write_config(self.config())
        daemon = types.SimpleNamespace()
        with patch.object(self.host, "trusted_generation", return_value="a" * 64):
            self.assertEqual(self.host.bind_if_authorized(daemon), "STARTING_UNVERIFIED")
            obj = daemon._gateway_recorder.recorder
            self.children.append(obj)
            try:
                wait_for(lambda: obj.initialized or obj.failed)
                self.assertFalse(obj.failed)
                self.assertEqual(self.host.bind_if_authorized(daemon), "REFUSED_EXISTING_OBSERVER")
                obj.deadline = 0
                daemon._gateway_recorder.service()
                self.assertTrue(daemon._gateway_recorder.closed)
                self.assertIsNone(getattr(GATEWAY, "technical_recorder", None))
            finally:
                daemon._gateway_recorder.close()
        self.assertEqual(obj.admitted, 0)

    def test_config_permissions_and_authority_change_refuse_before_launch(self):
        self.write_config(self.config())
        self.config_path.chmod(0o644)
        self.assertEqual(self.host.bind_if_authorized(types.SimpleNamespace()), "REFUSED")
        self.write_config(self.config())
        scope = self.host.read_scope()
        altered = self.config()
        altered["max_opportunities"] = 2
        self.write_config(altered)
        from core.learning.gateway_recorder import Recorder

        with self.assertRaises(ValueError):
            Recorder(scope, "a" * 64)
        self.assertFalse((self.root / "journal.jsonl").exists())

    def test_stopped_owned_child_unreaped_is_honest_then_can_be_reaped(self):
        from core.routing.brain_gateway import BrainGateway, with_purpose

        obj = self.recorder()
        obj.prepare("first")
        wait_for(lambda: obj.ticket_available("first"))
        os.kill(obj.process.pid, signal.SIGSTOP)  # ONLY this disposable owned child
        try:
            start = time.monotonic()
            with with_purpose("daemon_cycle_generation", producer="daemon.cycle_reasoning"):
                self.assertEqual(
                    obj.submit(BrainGateway(), lambda: iter([{"content": "NATIVE"}])), "NATIVE"
                )
            self.assertLess(time.monotonic() - start, 0.25)
            self.assertEqual(obj.close(timeout=0.01), "UNREAPED_UNKNOWN")
            self.assertFalse(obj.shutdown["reaped"])
        finally:
            os.kill(obj.process.pid, signal.SIGCONT)
            obj.process.wait(timeout=1.0)
        self.assertEqual(obj.close(timeout=0.01), "STOPPED")
        self.assertEqual(obj.verifier.model.cells, {})

    def test_production_native_preemption_and_generation_loss(self):
        from core.routing.brain_gateway import BrainGateway, with_purpose
        from core.routing.cancellable_brain_call import BrainPreempted

        obj = self.recorder()
        obj.prepare("first")
        wait_for(lambda: obj.ticket_available("first"))
        entered, release = threading.Event(), threading.Event()
        result = []

        class Stream:
            def __iter__(self):
                entered.set()
                if not release.wait(1.0):
                    raise TimeoutError("TEST_ONLY bounded stream")
                yield {"content": "TEST_ONLY"}

            def close(self):
                release.set()

        gateway = BrainGateway()

        def background():
            try:
                with with_purpose("neutral", producer="daemon.cycle_reasoning"):
                    obj.submit(gateway, lambda: Stream(), purpose="daemon_cycle_generation")
            except BrainPreempted:
                result.append("PREEMPTED")

        thread = threading.Thread(target=background)
        thread.start()
        try:
            self.assertTrue(entered.wait(1.0))
            self.assertEqual(
                obj.submit(gateway, lambda: iter([{"content": "OWNER"}]), purpose="owner_reply"),
                "OWNER",
            )
        finally:
            release.set()
            thread.join(timeout=1.0)
        self.assertFalse(thread.is_alive())
        self.assertEqual(result, ["PREEMPTED"])
        wait_for(lambda: (obj.service(), not obj.claimed)[1])
        self.assertEqual(obj.state()["cells"], {})
        host = self.host.Host(obj, "a" * 64, gateway)
        self.assertEqual(
            host.submit(gateway, lambda: iter([{"content": "NATIVE"}]), purpose="owner_reply"),
            "NATIVE",
        )
        self.assertTrue(obj.failed)  # production generation is still UNKNOWN
