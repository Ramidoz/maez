"""TEST_ONLY request deadline checks; never boot/import the daemon or call a model."""
import ast
import importlib.util
import hashlib
from pathlib import Path
import socket
import sys
import tempfile
import threading
import time
import types
from typing import Optional
import unittest
from unittest.mock import patch
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def module():
    path = ROOT / 'core/learning/technical_trial.py'
    if not path.exists():
        return None
    spec = importlib.util.spec_from_file_location('core.learning.technical_trial', path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


class TrialTests(unittest.TestCase):
    def setUp(self):
        self.m = module()
        self.assertIsNotNone(self.m, 'request-scoped trial guard missing')

    def token(self, seconds=60):
        return self.m.Token(Path('/fixture'), time.monotonic() + seconds)

    def test_default_none_and_context_restoration(self):
        self.assertIsNone(self.m.current())
        token = self.token()
        with self.m.scoped(token):
            self.assertIs(self.m.current(), token)
        self.assertIsNone(self.m.current())

    def test_expired_proposal_and_dispatch_refused(self):
        token = self.token()
        token.proposal('read_file', {'path': '/fixture/a.txt'})
        with patch.object(self.m.time, 'monotonic', return_value=token.deadline - 4):
            self.assertRaises(self.m.TrialRefused, token.before_dispatch, 'read_file', {'path': '/fixture/a.txt'})
            self.assertRaises(self.m.TrialRefused, token.proposal, 'read_file', {'path': '/fixture/a.txt'})

    def test_three_opportunities_including_refusal(self):
        token = self.token()
        for _ in range(3):
            self.assertRaises(self.m.TrialRefused, token.proposal, 'run_shell', {})
        self.assertEqual(token.attempts, 3)
        self.assertRaises(self.m.TrialRefused, token.proposal, 'read_file', {'path': '/fixture/a.txt'})
        self.assertEqual(token.attempts, 3)

    def test_fixture_read_requires_one_dispatch_permit_and_deadline(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / 'a.txt').write_bytes(self.m.fixture_bytes('a'))
            (root / 'a.txt').chmod(0o600)
            token = self.m.Token(root, time.monotonic() + 60)
            self.assertRaises(self.m.TrialRefused, token.read_text, str(root / 'a.txt'))
            params = {'path': str(root / 'a.txt')}
            token.proposal('read_file', params)
            token.before_dispatch('read_file', params)
            self.assertEqual(token.read_text(params['path']), self.m.fixture_bytes('a').decode())
            self.assertRaises(self.m.TrialRefused, token.read_text, params['path'])
            params = {'path': str(root / 'b.txt')}
            token.proposal('read_file', params)
            token.before_dispatch('read_file', params)
            with patch.object(self.m.time, 'monotonic', return_value=token.deadline):
                with patch.object(self.m.os, 'open', side_effect=AssertionError('late open')):
                    self.assertRaises(self.m.TrialRefused, token.read_text, params['path'])

    def test_untrusted_paths_and_scope_expansion_refused(self):
        token = self.token()
        for action, params in [('read_file', {'path': '/elsewhere/a.txt'}),
                               ('read_file', {'path': '/fixture/../a.txt'}),
                               ('read_file', {'path': '/fixture/a.txt', 'unexpected': True})]:
            self.assertRaises(self.m.TrialRefused, token.proposal, action, params)

    def test_proposal_cannot_authorize_second_dispatch_or_fixture_retry(self):
        token = self.token()
        params = {'path': '/fixture/a.txt'}
        token.proposal('read_file', params)
        token.before_dispatch('read_file', params)
        token.permit = False  # a completed read cannot renew dispatch authority
        self.assertRaises(self.m.TrialRefused, token.before_dispatch, 'read_file', params)
        self.assertRaises(self.m.TrialRefused, token.proposal, 'read_file', params)

    def test_real_dispatch_prefix_blocks_late_action_without_constructor(self):
        tree = ast.parse((ROOT / 'core/actions/action_engine.py').read_text())
        cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'ActionEngine')
        fn = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == '_execute_action')
        prefix = ast.Module(body=fn.body[1:3], type_ignores=[])
        token = self.token()
        params = {'path': '/fixture/a.txt'}
        token.proposal('read_file', params)
        with self.m.scoped(token):
            with patch.object(self.m.time, 'monotonic', return_value=token.deadline):
                self.assertRaises(self.m.TrialRefused, exec, compile(prefix, '<native-action-prefix>', 'exec'),
                                  {'action': 'read_file', 'params': params})
        self.assertFalse(token.dispatch_used)

    def test_secure_control_create_once_and_no_follow(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            path = root / 'control.json'
            self.m.create_record(path, {'test': True})
            self.assertEqual(self.m.read_control(path).strip(), b'{"test": true}')
            self.assertRaises(FileExistsError, self.m.create_record, path, {})
            link = root / 'link.json'
            link.symlink_to(path)
            self.assertRaises(OSError, self.m.read_control, link)
            path.chmod(0o644)
            self.assertRaises(self.m.TrialRefused, self.m.read_control, path)

    def test_bind_is_off_without_approval_and_never_creates_journal(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            with patch.object(self.m, 'CONTROL', root):
                self.assertEqual(self.m.bind_if_authorized(object()), 'OFF')
                self.m.create_record(root / 'APPROVAL.json', {'schema': 'WRONG'})
                self.assertEqual(self.m.bind_if_authorized(object()), 'REFUSED')
                self.assertFalse((root / 'journal.jsonl').exists())

    def test_observer_invisible_to_other_requests(self):
        session = self.m.Session({'not_after': time.time() + 100, 'deadline_mono': time.monotonic() + 100})
        session.token = self.token()
        session.observer = types.SimpleNamespace(planner_packet=lambda: 'TECHNICAL_TEST_ONLY')
        self.assertEqual(session.planner_packet(), '')
        with self.m.scoped(session.token):
            self.assertEqual(session.planner_packet(), 'TECHNICAL_TEST_ONLY')
        session.token.closed = True
        with self.m.scoped(session.token):
            self.assertRaises(self.m.TrialRefused, session.planner_packet)

    def test_wall_rollback_cannot_extend_operator_monotonic_deadline(self):
        deadline = time.monotonic() + 100
        approval = {'not_after': time.time() + 100, 'deadline_mono': deadline}
        with patch.object(self.m.time, 'time', return_value=time.time() - 50):
            session = self.m.Session(approval)
        self.assertEqual(session.deadline, deadline)

    def test_only_native_internal_route_contains_nonce_branch(self):
        tree = ast.parse((ROOT / 'daemon/maez_daemon.py').read_text())
        fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == 'internal_brain_loop')
        self.assertIn('technical_trial_nonce', ast.unparse(fn))
        self.assertIn('session.run(self, data, request.remote_addr, request.headers)', ast.unparse(fn))

    def test_failed_binding_receipt_never_attaches_session(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            canonical, fixtures = root / 'source', root / 'fixtures'
            canonical.mkdir(mode=0o700)
            fixtures.mkdir(mode=0o700)
            paths = ('core/learning/technical_trial.py', 'core/learning/technical_experience.py',
                     'core/actions/action_engine.py', 'core/brain/brain_loop.py',
                     'core/routing/brain_gateway.py', 'core/routing/llm_client.py',
                     'core/routing/cancellable_brain_call.py', 'daemon/maez_daemon.py')
            pins = {}
            for path in paths:
                p = canonical / path
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(b'TEST_ONLY_SOURCE')
                pins[path] = hashlib.sha256(p.read_bytes()).hexdigest()
            self.m.create_record(root / 'APPROVAL.json', {
                'schema': 'technical_trial_once.v1', 'nonce': 'a' * 64,
                'issued_at': time.time(), 'not_after': time.time() + 100,
                'issued_mono': time.monotonic(), 'deadline_mono': time.monotonic() + 100,
                'source_pins': pins})
            self.m.create_record(root / 'BOUND.json', {'test': 'preexisting refuses'})
            daemon = types.SimpleNamespace(actions=types.SimpleNamespace(technical_experience=None))
            with patch.object(self.m, 'CONTROL', root), patch.object(self.m, 'FIXTURES', fixtures), patch.object(self.m, 'CANONICAL', canonical):
                self.assertEqual(self.m.bind_if_authorized(daemon), 'REFUSED')
            self.assertIsNone(daemon.actions.technical_experience)
            self.assertFalse(hasattr(daemon, '_technical_trial_session'))

    def test_native_engine_guard_precedes_any_action_work_and_recovery(self):
        tree = ast.parse((ROOT / 'core/actions/action_engine.py').read_text())
        cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'ActionEngine')
        fn = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == '_execute_action')
        self.assertIn('_technical_trial', ast.unparse(fn.body[:4]))
        brain = (ROOT / 'core/brain/brain_loop.py').read_text()
        self.assertIn('_trial.proposal(action, params)', brain)
        self.assertIn('_trial.check()', brain)
        dispatch_try = next(n for n in fn.body if isinstance(n, ast.Try)
                            and any(isinstance(x, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'output'
                                    for t in x.targets) for x in n.body))
        index = next(i for i, n in enumerate(dispatch_try.body) if isinstance(n, ast.Assign)
                     and any(isinstance(t, ast.Name) and t.id == 'execution_started' for t in n.targets))
        self.assertIn('_trial.check()', ast.unparse(dispatch_try.body[index - 1]))

    def test_default_none_transport_keeps_non_os_exception_semantics(self):
        tree = ast.parse((ROOT / 'core/routing/llm_client.py').read_text())
        fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == '_connect_llamacpp_socket')

        class Sock:
            def sendall(self, data):
                raise ValueError('TEST_ONLY')

            def close(self):
                pass

        env = {'urlparse': urlparse, '_socket': types.SimpleNamespace(create_connection=lambda *a, **k: Sock()),
               'BackendError': RuntimeError}
        exec(compile(ast.Module(body=[fn], type_ignores=[]), '<native-connect>', 'exec'), env)
        self.assertRaises(ValueError, env['_connect_llamacpp_socket'], 'http://127.0.0.1:8080', b'')

    def test_trial_refuses_streaming_gateway_bypass_default_stream_unchanged(self):
        tree = ast.parse((ROOT / 'core/routing/llm_client.py').read_text())
        fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'chat')
        calls = []
        env = {'Optional': Optional, 'Any': object, 'BACKEND_LLAMACPP': 'llamacpp',
               'active_backend': lambda: 'fixture_backend', '_ollama_options': lambda value: value,
               '_chat_ollama': lambda **kw: calls.append(True) or 'ordinary-stream'}
        exec(compile(ast.Module(body=[fn], type_ignores=[]), '<native-chat>', 'exec'), env)
        self.assertEqual(env['chat']('fixture_model', [], stream=True), 'ordinary-stream')
        with self.m.scoped(self.token()):
            self.assertRaises(self.m.TrialRefused, env['chat'], 'fixture_model', [], stream=True)
        self.assertEqual(len(calls), 1)

    def test_operator_rejects_missing_go_before_any_preflight(self):
        path = ROOT / 'scripts/dev/technical_trial_once.py'
        spec = importlib.util.spec_from_file_location('trial_operator_test', path)
        runner = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(runner)
        with patch.object(sys, 'argv', ['technical_trial_once']), patch.object(runner, 'preflight') as pre:
            with patch('sys.stderr'):
                self.assertRaises(SystemExit, runner.main)
            pre.assert_not_called()
        self.assertRaises(RuntimeError, runner.verify_pins, {'../../not_source': '0' * 64})

    def test_operator_kernel_preflight_matches_serious_faults_only(self):
        path = ROOT / 'scripts/dev/technical_trial_once.py'
        spec = importlib.util.spec_from_file_location('trial_kernel_preflight_test', path)
        runner = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(runner)
        check = getattr(runner, 'serious_kernel_alert', None)
        self.assertIsNotNone(check)
        with patch.object(runner, 'command', return_value='iwlwifi firmware warning'):
            self.assertFalse(check())
        with patch.object(runner, 'command', return_value='Kernel panic - not syncing'):
            self.assertTrue(check())

    def test_operator_spends_attempt_before_preflight(self):
        source = (ROOT / 'scripts/dev/technical_trial_once.py').read_text()
        self.assertIn('create_record(OPERATOR_ONCE,', source)
        self.assertLess(source.index('create_record(OPERATOR_ONCE,'), source.index('before = preflight(pins)'))

    def test_deadline_cancel_timeout_is_preserved_not_success(self):
        from core.routing.cancellable_brain_call import CancellableBrainCall
        before = set(threading.enumerate())
        entered, release = threading.Event(), threading.Event()

        class Stuck:
            def __iter__(self):
                release.wait(2)
                return iter([])

            def close(self):
                entered.set()
                release.wait(2)

        call = CancellableBrainCall(raw_stream=Stuck(), preempt_timeout_s=0.01)
        token = self.token(5.03)
        result = {}

        def collect():
            try:
                token.collect(call)
            except Exception:
                result['refused'] = True

        worker = threading.Thread(target=collect)
        worker.start()
        try:
            self.assertTrue(entered.wait(1))
            worker.join(0.04)
            self.assertTrue(worker.is_alive(), 'a failed close cannot be called stopped')
        finally:
            release.set()
            for thread in set(threading.enumerate()) - before:
                thread.join(1)
                self.assertFalse(thread.is_alive())
        self.assertTrue(result.get('refused'))
        self.assertTrue(token.cancel_failed)

    def test_gateway_wait_is_finite_for_trial_only(self):
        from core.routing.brain_gateway import BrainGateway, BrainPurpose
        gateway = BrainGateway()
        gateway._in_flight = types.SimpleNamespace(priority=100)
        token = self.token(0.03)
        before = time.monotonic()
        with self.m.scoped(token):
            self.assertRaises(self.m.TrialRefused, gateway.submit,
                              purpose=BrainPurpose.OWNER_REPLY, run_streaming_fn=lambda: iter([]))
        self.assertLess(time.monotonic() - before, 0.5)
        gateway.reset_for_tests()
        self.assertEqual(gateway.submit(purpose=BrainPurpose.OWNER_REPLY,
                                       run_streaming_fn=lambda: iter([{'content': 'ordinary'}])), 'ordinary')

    def test_deadline_closes_socket_and_leaves_no_thread(self):
        from core.routing.cancellable_brain_call import CancellableBrainCall, BrainPreempted
        before = set(threading.enumerate())
        left, right = socket.socketpair()

        class SocketStream:
            def __iter__(self):
                left.recv(1)
                return iter([])

            def close(self):
                left.shutdown(socket.SHUT_RDWR)
                left.close()

        call = CancellableBrainCall(raw_stream=SocketStream(), preempt_timeout_s=0.05)
        token = self.token(5.05)
        try:
            self.assertRaises((self.m.TrialRefused, BrainPreempted), token.collect, call)
        finally:
            right.close()
            left.close()
        self.assertFalse(set(threading.enumerate()) - before)


if __name__ == '__main__':
    unittest.main(verbosity=2)
