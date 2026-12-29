"""TEST_ONLY request deadline checks; never boot/import the daemon or call a model."""
import ast
import functools
import importlib.util
import hashlib
import json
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

    def runner(self):
        spec = importlib.util.spec_from_file_location('trial_review_operator', ROOT / 'scripts/dev/technical_trial_once.py')
        runner = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(runner)
        return runner

    def test_revision004_uses_fresh_agreed_paths_and_absent_approval_is_off(self):
        runner = self.runner()
        control = Path('/home/rohit/maez-technical-trial-20261017-003')
        fixtures = Path('/home/rohit/maez-technical-trial-fixtures-20261017-003')
        self.assertEqual(self.m.CONTROL, control)
        self.assertEqual(runner.CONTROL, control)
        self.assertEqual(self.m.FIXTURES, fixtures)
        self.assertEqual(runner.FIXTURES, fixtures)
        self.assertEqual(runner.PINS.parent.name, 'revision_004')
        self.assertEqual(runner.GO_RECORD, runner.PINS.parent / 'ORCHESTRATION_GO.json')
        self.assertEqual(runner.OPERATOR_ONCE, runner.PINS.parent / 'OPERATOR_ONCE.json')
        with tempfile.TemporaryDirectory() as d:
            fresh = Path(d) / 'new-control-absent'
            with patch.object(self.m, 'CONTROL', fresh), \
                    patch.object(self.m, 'SUCCESSOR_CONTROL', fresh / 'successor'), \
                    patch.object(self.m, 'read_control', side_effect=AssertionError('must not read old authority')):
                self.assertEqual(self.m.bind_if_authorized(object()), 'OFF')
            self.assertFalse(fresh.exists())

    def test_review_unscoped_none_none_hooks_are_noops(self):
        session = self.m.Session({'deadline_mono': time.monotonic() + 100})
        calls = []
        session.observer = types.SimpleNamespace(
            prepare=lambda *a: calls.append('forecast'), observe=lambda *a, **k: calls.append('observe'),
            planner_packet=lambda: calls.append('packet'))
        self.assertIsNone(self.m.current())
        self.assertIsNone(session.token)
        self.assertIsNone(session.prepare('fixture_root', 'read_file'))
        self.assertFalse(session.observe({}, persisted=True))
        self.assertEqual(session.planner_packet(), '')
        self.assertEqual(calls, [])

    def test_review_observer_ordinal_refuses_before_forecast(self):
        session = self.m.Session({'deadline_mono': time.monotonic() + 100})
        session.token = self.token()
        calls = []
        session.observer = types.SimpleNamespace(prepare=lambda *a: calls.append(True),
                                                 observe=lambda *a, **k: calls.append(True))
        with self.m.scoped(session.token):
            self.assertIsNone(session.prepare('fixture_root', 'read_file'))
            self.assertFalse(session.observe({}, persisted=True))
            session.token.attempts = 4
            self.assertRaises(self.m.TrialRefused, session.prepare, 'fixture_root', 'read_file')
        self.assertEqual(calls, [])

    def test_review_operator_imports_no_project_before_pins(self):
        tree = ast.parse((ROOT / 'scripts/dev/technical_trial_once.py').read_text())
        top = [n.module for n in tree.body if isinstance(n, ast.ImportFrom)]
        self.assertFalse(any(name and name.startswith('core') for name in top))

    def test_review_baseline_requires_five_services_headroom_posture_and_no_restarts(self):
        runner = self.runner()
        validate = getattr(runner, 'validate_baseline', None)
        self.assertIsNotNone(validate)
        rows = {name: {'ActiveState': 'active', 'SubState': 'running', 'MainPID': '123',
                       'NRestarts': '0', 'Result': 'success'} for name in runner.UNITS}
        rows['maez.service'].update(Type='simple', Restart='on-failure', StartLimitBurst='3',
            StartLimitIntervalUSec='10min', TimeoutStopUSec='1min 30s', TimeoutStartUSec='1min 30s',
            ExecMainStartTimestampMonotonic='1000000000')
        validate(rows, 2000)
        self.assertRaises(RuntimeError, validate, rows, 1599)
        for unit, key, value in [('maez-web.service', 'NRestarts', '1'),
                                 ('maez.service', 'TimeoutStopUSec', 'infinity'),
                                 ('maez.service', 'Type', 'notify')]:
            changed = {u: dict(row) for u, row in rows.items()}
            changed[unit][key] = value
            self.assertRaises(RuntimeError, validate, changed, 2000)
        self.assertRaises(RuntimeError, validate, {'maez.service': rows['maez.service']}, 2000)

    def test_review_go_requires_true_fresh_record_bound_to_both_hashes(self):
        runner = self.runner()
        validate = getattr(runner, 'validate_go', None)
        self.assertIsNotNone(validate)
        record = {'schema': 'technical_trial_orchestration_go.v1', 'second_orchestration_go': True,
                  'candidate_pins_sha256': 'a' * 64, 'operator_sha256': 'b' * 64,
                  'issued_at': 1000, 'expires_at': 1120, 'issued_mono': 100, 'expires_mono': 220,
                  'cooperative_bound_accepted': True}
        validate(record, 'a' * 64, 'b' * 64, 1010, 110)
        for changes in ({'second_orchestration_go': False}, {'operator_sha256': 'c' * 64},
                        {'candidate_pins_sha256': 'c' * 64}, {'expires_at': 1001},
                        {'expires_mono': 101}, {'expires_at': 2000}):
            self.assertRaises(RuntimeError, validate, dict(record, **changes), 'a' * 64, 'b' * 64, 1010, 110)

    def test_review_cli_hash_alone_refuses_before_preflight(self):
        runner = self.runner()
        with tempfile.TemporaryDirectory() as d:
            pins = Path(d) / 'pins.json'
            raw = json.dumps({'operator_sha256': hashlib.sha256((ROOT / 'scripts/dev/technical_trial_once.py').read_bytes()).hexdigest(),
                              'source_pins': {}}).encode()
            pins.write_bytes(raw)
            pins.chmod(0o600)
            args = ['technical_trial_once', '--orchestration-go-sha256', hashlib.sha256(raw).hexdigest(),
                    '--owner-accepts-cooperative-not-server-termination-bound']
            with patch.object(runner, 'PINS', pins), patch.object(runner, 'GO_RECORD', Path(d) / 'ABSENT_GO.json', create=True), patch.object(sys, 'argv', args), patch.object(runner, 'preflight') as pre:
                self.assertRaises(SystemExit, runner.main)
                pre.assert_not_called()

    def test_review_restart_is_once_nonblocking_and_final_snapshot_exists(self):
        source = (ROOT / 'scripts/dev/technical_trial_once.py').read_text()
        self.assertIn("'--no-block', 'restart', 'maez.service'", source)
        self.assertIn("result['services_final']", source)

    def test_readiness_bound_waits_for_delayed_owned_listener(self):
        runner = self.runner()
        wait = getattr(runner, 'wait_for_bound_route', None)
        self.assertIsNotNone(wait, 'binding marker is not TCP readiness')
        clock = [100.0]
        after = {'MainPID': '456', 'ActiveState': 'active', 'SubState': 'running'}
        listener = 'LISTEN 0 128 127.0.0.1:11435 0.0.0.0:* users:(("python",pid=456,fd=9))\n'
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / 'BOUND.json').write_text('{}')
            with patch.object(runner, 'CONTROL', Path(d)), \
                    patch.object(runner, 'service', return_value=after), \
                    patch.object(runner, 'command', side_effect=['', listener]) as metadata, \
                    patch.object(runner.socket, 'create_connection') as connect, \
                    patch.object(runner.time, 'monotonic', side_effect=lambda: clock[0]), \
                    patch.object(runner.time, 'sleep', side_effect=lambda seconds: clock.__setitem__(0, clock[0] + seconds)):
                self.assertEqual(wait('123', 102), after)
        self.assertGreater(clock[0], 100)
        self.assertEqual(metadata.call_count, 2)
        connect.assert_called_once_with(('127.0.0.1', 11435), timeout=1)
        connect.return_value.__enter__.return_value.send.assert_not_called()
        connect.return_value.__enter__.return_value.recv.assert_not_called()

    def test_readiness_not_serving_or_wrong_pid_refuses_within_deadline(self):
        runner = self.runner()
        wait = getattr(runner, 'wait_for_bound_route', None)
        self.assertIsNotNone(wait)
        listener = 'LISTEN 0 128 127.0.0.1:11435 0.0.0.0:* users:(("python",pid=456,fd=9))\n'
        for label, pid, raw in [('not_listening', '456', ''),
                                ('foreign_listener', '456', listener.replace('pid=456,', 'pid=999,')),
                                ('old_pid', '123', listener), ('connection_refused', '456', listener)]:
            with self.subTest(label=label), tempfile.TemporaryDirectory() as d:
                clock = [100.0]
                (Path(d) / 'BOUND.json').write_text('{}')
                after = {'MainPID': pid, 'ActiveState': 'active', 'SubState': 'running'}
                with patch.object(runner, 'CONTROL', Path(d)), \
                        patch.object(runner, 'service', return_value=after), \
                        patch.object(runner, 'command', return_value=raw), \
                        patch.object(runner.socket, 'create_connection', side_effect=ConnectionRefusedError) as connect, \
                        patch.object(runner.time, 'monotonic', side_effect=lambda clock=clock: clock[0]), \
                        patch.object(runner.time, 'sleep', side_effect=lambda seconds, clock=clock: clock.__setitem__(0, clock[0] + seconds)):
                    self.assertRaisesRegex(RuntimeError, 'BINDING_NOT_READY', wait, '123', 101)
                self.assertLessEqual(clock[0], 101)
                if label != 'connection_refused':
                    connect.assert_not_called()

    def test_readiness_expiry_prevents_metadata_and_connect(self):
        runner = self.runner()
        wait = getattr(runner, 'wait_for_bound_route', None)
        self.assertIsNotNone(wait)
        with patch.object(runner.time, 'monotonic', return_value=100), \
                patch.object(runner, 'service') as service, \
                patch.object(runner, 'command') as metadata, \
                patch.object(runner.socket, 'create_connection') as connect:
            self.assertRaisesRegex(RuntimeError, 'BINDING_NOT_READY', wait, '123', 100)
        service.assert_not_called()
        metadata.assert_not_called()
        connect.assert_not_called()

    def test_readiness_connection_finishing_after_deadline_is_refused(self):
        runner = self.runner()
        wait = getattr(runner, 'wait_for_bound_route', None)
        self.assertIsNotNone(wait)
        clock = [100.0]
        after = {'MainPID': '456', 'ActiveState': 'active', 'SubState': 'running'}
        listener = 'LISTEN 0 128 127.0.0.1:11435 0.0.0.0:* users:(("python",pid=456,fd=9))\n'
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / 'BOUND.json').write_text('{}')
            with patch.object(runner, 'CONTROL', Path(d)), \
                    patch.object(runner, 'service', return_value=after), \
                    patch.object(runner, 'command', return_value=listener), \
                    patch.object(runner.socket, 'create_connection') as connect, \
                    patch.object(runner.time, 'monotonic', side_effect=lambda: clock[0]):
                connect.return_value.__exit__.side_effect = lambda *args: clock.__setitem__(0, 102)
                self.assertRaisesRegex(RuntimeError, 'BINDING_NOT_READY', wait, '123', 101)

    def test_review_daemon_optional_binding_has_exception_guard(self):
        tree = ast.parse((ROOT / 'daemon/maez_daemon.py').read_text())
        main = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'main')
        protected = [n for n in main.body if isinstance(n, ast.Try)
                     and any(isinstance(x, ast.Call) and isinstance(x.func, ast.Name)
                             and x.func.id == '_bind_trial' for x in ast.walk(n))]
        self.assertTrue(protected)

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
        # Keep the entire ordinary dispatch guard, including the preceding
        # workbench branch. Both controls stop before any action work.
        class RootRequested(Exception):
            pass
        def stop_at_root():
            raise RootRequested
        env = {'ActionResult': object, '_new_root_id': stop_at_root}
        exec(compile(ast.Module(body=[fn], type_ignores=[]), '<native-action>', 'exec'), env)
        params = {'path': '/fixture/a.txt'}
        args = (object(), 'read_file', params, 'TEST_ONLY', 0)
        token = self.token()
        token.proposal('read_file', params)
        with self.m.scoped(token):
            with patch.object(self.m.time, 'monotonic', return_value=token.deadline):
                self.assertRaises(self.m.TrialRefused, env['_execute_action'], *args)
        self.assertFalse(token.dispatch_used)
        fresh = self.token()
        fresh.proposal('read_file', params)
        with self.m.scoped(fresh):
            self.assertRaises(RootRequested, env['_execute_action'], *args)
        self.assertTrue(fresh.dispatch_used)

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
            with patch.object(self.m, 'CONTROL', root), \
                    patch.object(self.m, 'SUCCESSOR_CONTROL', root / 'successor'):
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
        calls = [n for n in ast.walk(fn) if isinstance(n, ast.Call)]
        def first_call(name):
            return min(n.lineno for n in calls if ast.unparse(n.func) == name)
        guard = first_call('_trial.before_dispatch')
        self.assertLess(first_call('_technical_trial'), guard)
        for name in ('_new_root_id', '_quality_tracker.record_proposed', 'observer.prepare',
                     '_transition_hooks.frame_before_action'):
            self.assertLess(guard, first_call(name))
        brain = (ROOT / 'core/brain/brain_loop.py').read_text()
        # The trial sees the exact dispatch arguments, before presentation
        # redaction. Workshop read selection is outside technical trials.
        self.assertIn('_trial.proposal(action, dispatch_params)', brain)
        self.assertIn('_trial.check()', brain)
        dispatch_try, index = next((block, i) for block in fn.body if isinstance(block, ast.Try)
                                   for i, n in enumerate(block.body) if isinstance(n, ast.Assign)
                                   and ast.unparse(n) == 'execution_started = True')
        self.assertGreater(index, 0)
        self.assertIn('_trial.check()', ast.unparse(dispatch_try.body[index - 1]))
        # The primitive now runs inside nested context managers.
        output = next(n for n in ast.walk(dispatch_try) if isinstance(n, ast.Assign)
                      and any(isinstance(t, ast.Name) and t.id == 'output' for t in n.targets)
                      and isinstance(n.value, ast.Call) and ast.unparse(n.value.func) == 'method')
        self.assertEqual(output.lineno, first_call('method'))
        self.assertLess(dispatch_try.body[index].lineno, output.lineno)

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
        functions = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in {'_body_active', 'chat'}]
        calls = []
        env = {'functools': functools, 'sys': types.SimpleNamespace(modules={}),
               'Optional': Optional, 'Any': object, 'BACKEND_LLAMACPP': 'llamacpp',
               'active_backend': lambda: 'fixture_backend', '_ollama_options': lambda value: value,
               '_chat_ollama': lambda **kw: calls.append(True) or 'ordinary-stream'}
        exec(compile(ast.Module(body=functions, type_ignores=[]), '<native-chat>', 'exec'), env)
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
