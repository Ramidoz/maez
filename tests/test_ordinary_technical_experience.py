"""TEST_ONLY ordinary source seams; disposable sinks and fake primitives/model.

No daemon import/boot, real owner files, trial journals, HTTP or live model.
Mocked ordinary provenance is a fixture, never Maez ordinary-life evidence.
"""
import ast
from contextlib import nullcontext
import importlib.util
import inspect
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import types
import unittest
from unittest.mock import patch

from core.actions import execution_identity as identity
from tests.test_technical_evidence_reference import parser
from tests.test_technical_experience import action_witness_globals
from tests.test_technical_trial_exit import native_function, trial_module

ROOT = Path(__file__).resolve().parents[1]
PRIVATE = 'TEST_ONLY_PRIVATE_CONTENT'


def load():
    p = ROOT / 'core/learning/ordinary_technical_experience.py'
    if not p.exists():
        return None
    spec = importlib.util.spec_from_file_location('ordinary_source_fixture', p)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class OrdinaryTechnicalTests(unittest.TestCase):
    def setUp(self):
        self.m = load()
        self.assertIsNotNone(self.m, 'default-OFF ordinary binder missing')
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.authority = self.root / 'OWNER_CONFIG.json'
        self.path = self.root / 'journal.jsonl'
        self.enterContext(patch.dict(os.environ, MAEZ_PLASTIC_BODY_ENABLED='0'))
        self.enterContext(patch.object(self.m, 'AUTHORITY_PATH', self.authority))
        self.enterContext(patch.object(self.m, '_ordinary_context', return_value=True))
        self.daemon = types.SimpleNamespace(actions=types.SimpleNamespace(technical_experience=None))

    def config(self, **changes):
        # Exact whole-second bounds, even across a clock precision change.
        wall, mono = int(time.time()), int(time.monotonic())
        value = dict(schema='ordinary_technical_experience.v1', enabled=True,
                     journal_path=str(self.path), issued_at=wall, not_after=wall+300,
                     issued_mono=mono, deadline_mono=mono+300,
                     ttl_seconds=300, max_observations=10, record_references=False)
        value.update(changes)
        self.authority.write_text(json.dumps(value))
        self.authority.chmod(0o600)
        return value

    def bind(self, **changes):
        self.config(**changes)
        self.assertEqual(self.m.bind_if_authorized(self.daemon), 'ARMED_NEW')
        o = self.daemon.actions.technical_experience
        self.addCleanup(o.close)
        return o

    def engine(self, observer, *, persisted=True, refused=False, forecast=True, handler_refused=False):
        """Full native _execute_action/_receipt bodies; no module import effects."""
        tree = ast.parse((ROOT/'core/actions/action_engine.py').read_text())
        cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'ActionEngine')
        methods = [n for n in cls.body if isinstance(n, ast.FunctionDef)
                   and n.name in {'_execute_action', '_receipt', '_resolve_action_handler'}]
        result = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'ActionResult')
        error = type('ForbiddenActionError', (Exception,), {})
        events = []
        def noop(*a, **k):
            pass
        def persist(row):
            events.append('persist')
            if persisted == 'raise':
                raise OSError(PRIVATE)
            if persisted:
                self.assertEqual(observer.organ.count, 0)
                return identity.record_execution_receipt(row, sink_path=self.root/'native.jsonl')
            return False
        env = dict(action_witness_globals(tree), _line_request=lambda: False, inspect=inspect, time=time, _new_root_id=identity.new_root_id,
                   _body_active=nullcontext, _own_question=lambda action: nullcontext(),
                   _build_execution_receipt=identity.build_execution_receipt,
                   _record_execution_receipt=persist,
                   _quality_tracker=types.SimpleNamespace(record_proposed=noop, record_outcome=noop),
                   _trust_tracker=types.SimpleNamespace(record_outcome=noop),
                   _transition_hooks=types.SimpleNamespace(frame_before_action=noop, outcome_from_receipt=noop),
                   _covenant_log=noop, ForbiddenActionError=error,
                   ShellCommandError=type('ShellCommandError', (Exception,), {}),
                   PostExecutionError=type('PostExecutionError', (Exception,), {}),
                   logger=types.SimpleNamespace(debug=noop))
        for n in tree.body:
            if isinstance(n, ast.Assign):
                for t in n.targets:
                    if isinstance(t, ast.Name) and t.id.startswith(('AUTHORITY_', 'RESULT_', 'PHASE_')):
                        env[t.id] = ast.literal_eval(n.value)
        exec(compile(ast.Module(body=[result, *methods], type_ignores=[]), '<native-actions-TEST_ONLY>', 'exec'), env)
        def gate(*a, **k):
            if refused:
                raise error(PRIVATE)
        def primitive(path):
            events.append('primitive')
            rows = [json.loads(s) for s in self.path.read_bytes().splitlines()]
            self.assertEqual(rows[-1]['kind'], 'FORECAST' if forecast else 'GENESIS')
            if handler_refused:
                raise error(PRIVATE)
            return PRIVATE
        engine = types.SimpleNamespace(technical_experience=observer, _s7_invocation_gate=gate,
                                      _covenant_gate=gate, _log_action=noop, _do_read_file=primitive)
        engine._receipt = types.MethodType(env['_receipt'], engine)
        engine._resolve_action_handler = types.MethodType(env['_resolve_action_handler'], engine)
        return lambda **params: env['_execute_action'](engine, 'read_file', params, PRIVATE, 0), events

    def observe(self, o, root='exec-'+'1'*32, duration=12):
        with patch.dict(os.environ, MAEZ_PROVENANCE_CLASS='ordinary_life'):
            o.prepare(root, 'read_file')
            row = identity.build_execution_receipt(execution_root_id=root, action='read_file',
                params={'path': PRIVATE}, tier=0, authority_decision='permitted',
                execution_started=True, execution_completed=True, result_status='success',
                started_at=0, ended_at=duration/1000, output=PRIVATE)
            self.assertTrue(o.observe(row, persisted=True))

    def test_missing_or_disabled_config_no_store_and_no_observer_override(self):
        with patch.object(self.m.os, 'open', side_effect=AssertionError('no open')):
            self.assertEqual(self.m.bind_if_authorized(self.daemon), 'OFF')
        self.assertFalse(self.path.exists())
        self.config(enabled=False)
        self.assertEqual(self.m.bind_if_authorized(self.daemon), 'OFF')
        self.assertFalse(self.path.exists())
        self.config()
        sentinel = object()
        self.daemon.actions.technical_experience = sentinel
        self.assertEqual(self.m.bind_if_authorized(self.daemon), 'REFUSED')
        self.assertIs(self.daemon.actions.technical_experience, sentinel)
        self.assertFalse(self.path.exists())

    def test_explicit_config_security_scope_and_bounds(self):
        for changes in ({'journal_path': str(self.root/'PRIVATE')}, {'max_observations': 101},
                        {'ttl_seconds': 901}, {'record_references': 'true'},
                        {'issued_at': float('nan')}, {'deadline_mono': time.monotonic()-1}):
            with self.subTest(changes=changes):
                self.config(**changes)
                self.assertEqual(self.m.bind_if_authorized(self.daemon), 'REFUSED')
                self.assertFalse(self.path.exists())
        self.config()
        self.authority.chmod(0o644)
        self.assertEqual(self.m.bind_if_authorized(self.daemon), 'REFUSED')
        self.authority.unlink()
        self.authority.symlink_to(self.root/'unrelated')
        self.assertEqual(self.m.bind_if_authorized(self.daemon), 'REFUSED')

    def test_native_forecast_after_gates_before_action_outcome_after_persistence(self):
        o = self.bind()
        execute, events = self.engine(o)
        with patch.dict(os.environ, MAEZ_PROVENANCE_CLASS='ordinary_life'):
            result = execute(path=PRIVATE)
        self.assertTrue(result.success)
        self.assertEqual(events, ['primitive', 'persist'])
        rows = [json.loads(s) for s in self.path.read_bytes().splitlines()]
        self.assertEqual([r['kind'] for r in rows], ['GENESIS', 'FORECAST', 'OUTCOME'])
        self.assertEqual(o.organ.count, 1)
        self.assertNotIn(PRIVATE, self.path.read_text()+o.planner_packet())
        self.assertIn(result.execution_root_id, o.planner_packet())

    def test_permission_or_argument_refusal_has_no_forecast_or_learning(self):
        o = self.bind()
        initial = self.path.read_bytes()
        for refused, params in ((True, {'path': PRIVATE}), (False, {'unknown_arg': PRIVATE})):
            execute, events = self.engine(o, refused=refused)
            with patch.dict(os.environ, MAEZ_PROVENANCE_CLASS='ordinary_life'):
                result = execute(**params)
            self.assertFalse(result.success)
            self.assertNotIn('primitive', events)
            self.assertEqual(self.path.read_bytes(), initial)
            self.assertEqual(o.planner_packet(), '')

    def test_failed_persistence_retains_only_pre_action_forecast_no_outcome(self):
        for persistence in (False, 'raise'):
            with self.subTest(persistence=persistence):
                o = self.bind()
                execute, _ = self.engine(o, persisted=persistence)
                with patch.dict(os.environ, MAEZ_PROVENANCE_CLASS='ordinary_life'):
                    self.assertTrue(execute(path=PRIVATE).success)
                kinds = [json.loads(s)['kind'] for s in self.path.read_bytes().splitlines()]
                self.assertEqual(kinds, ['GENESIS', 'FORECAST'])
                self.assertEqual(o.organ.count, 0)
                self.assertEqual(o.planner_packet(), '')
                o.close()
                self.daemon.actions.technical_experience = None
                self.path.unlink()  # disposable TEST_ONLY sink, never production repair

    def test_forecast_io_fault_never_blocks_or_retries_native_action(self):
        o = self.bind()
        execute, events = self.engine(o, forecast=False)
        with patch.object(o.organ, 'prepare', side_effect=OSError(PRIVATE)), \
                patch.dict(os.environ, MAEZ_PROVENANCE_CLASS='ordinary_life'):
            self.assertTrue(execute(path=PRIVATE).success)
        self.assertEqual(events, ['primitive', 'persist'])
        self.assertEqual(o.planner_packet(), '')

    def test_handler_refusal_keeps_only_pending_forecast_not_an_observation(self):
        o = self.bind()
        execute, events = self.engine(o, handler_refused=True)
        with patch.dict(os.environ, MAEZ_PROVENANCE_CLASS='ordinary_life'):
            result = execute(path=PRIVATE)
        self.assertFalse(result.success)
        self.assertEqual(events, ['primitive', 'persist'])
        self.assertEqual([json.loads(s)['kind'] for s in self.path.read_bytes().splitlines()],
                         ['GENESIS', 'FORECAST'])
        self.assertEqual(o.organ.count, 0)
        self.assertEqual(o.planner_packet(), '')

    def test_nonordinary_and_trial_context_excluded_before_forecast(self):
        o = self.bind()
        original = self.path.read_bytes()
        # Exercise real provenance/current-token predicate, not the setUp mock.
        real = load()
        for provenance in ('test', 'research', 'canary', 'unknown'):
            with patch.dict(os.environ, MAEZ_PROVENANCE_CLASS=provenance):
                self.assertFalse(real._ordinary_context())
        trial = trial_module()
        with patch.dict(os.environ, MAEZ_PROVENANCE_CLASS='ordinary_life'), \
                trial.scoped(trial.Token(self.root, time.monotonic()+60)):
            self.assertFalse(real._ordinary_context())
        with patch.object(self.m, '_ordinary_context', return_value=False):
            self.assertIsNone(o.prepare('exec-'+'4'*32, 'read_file'))
            self.assertEqual(o.planner_packet(), '')
            self.assertFalse(o.observe({}, persisted=True))
            self.assertIsNone(o.reference_offer('anything'))
        self.assertEqual(self.path.read_bytes(), original)

    def test_reopen_across_calls_and_cold_process_preserves_original_expiry(self):
        o = self.bind()
        self.observe(o)
        packet = o.planner_packet()
        expiry = o.organ.expires_at
        o.close()
        self.daemon.actions.technical_experience = None
        self.assertEqual(self.m.bind_if_authorized(self.daemon), 'ARMED_REOPENED')
        later = self.daemon.actions.technical_experience
        self.addCleanup(later.close)
        self.assertEqual(later.planner_packet(), packet)
        self.assertEqual(later.organ.expires_at, expiry)
        self.assertIsNone(later.prepare('exec-'+'1'*32, 'read_file'))
        later.close()
        code = '''import sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from core.learning.technical_experience import TechnicalExperience
with TechnicalExperience(Path(sys.argv[2]), provenance='ordinary_life', actions=('read_file',), max_observations=10,ttl_seconds=300,create=False) as o:
 print(o.states['read_file']['inference']['mean_ms'])
'''
        r = subprocess.run([sys.executable, '-I', '-S', '-B', '-c', code, str(ROOT), str(self.path)],
                           capture_output=True, text=True, timeout=5)
        self.assertEqual((r.returncode, r.stdout.strip()), (0, '12.0'))

    def test_cap_and_original_authority_expiry_no_renewal(self):
        o = self.bind(max_observations=1)
        self.observe(o)
        self.assertIsNone(o.prepare('exec-'+'2'*32, 'read_file'))
        self.assertLessEqual(self.path.stat().st_size, 65536)
        with patch.object(self.m.time, 'monotonic', return_value=o.deadline+1):
            self.assertEqual(o.planner_packet(), '')
            self.assertIsNone(o.prepare('exec-'+'3'*32, 'read_file'))

    def test_later_native_planner_offers_evidence_or_omits_without_forcing_action(self):
        o = self.bind()
        self.observe(o)
        tree = ast.parse((ROOT/'core/brain/brain_loop.py').read_text())
        helpers = [n for n in tree.body if isinstance(n, ast.FunctionDef)
                   and n.name in {'_technical_experience_packet', '_technical_reference_offer'}]
        env = {}
        exec(compile(ast.Module(body=helpers, type_ignores=[]), '<native-packet-TEST_ONLY>', 'exec'), env)
        captures = []
        def chat(**kwargs):
            captures.append(kwargs['messages'])
            return types.SimpleNamespace(message=types.SimpleNamespace(content='DONE'))
        trial = trial_module()
        run = native_function(trial, 'done', overrides={**env, '_llm_client':types.SimpleNamespace(chat=chat),
                                                      '_parse_tool_call':parser()})
        engine = types.SimpleNamespace(technical_experience=o)
        for _ in range(2):
            run(action_engine=engine)
            self.assertIn('12.0', captures[-1][0]['content'])
            self.assertNotIn('EVIDENCE_CITATION', captures[-1][0]['content'])
        engine.technical_experience = None
        run(action_engine=engine)
        self.assertNotIn('TECHNICAL EXPERIENCE', captures[-1][0]['content'])
        self.assertEqual(o.organ.count, 1)

    def test_optional_citation_is_separate_and_late_callback_fails_closed(self):
        o = self.bind(record_references=True)
        self.observe(o)
        offer = o.reference_offer(o.planner_packet())
        self.assertEqual(offer.label, 'T1')
        text = 'TOOL_CALL: '+json.dumps({'action':'read_file','params':{'path':PRIVATE}})
        self.assertEqual(parser()(text), parser()(text+'\nEVIDENCE_CITATION: [T1]'))
        self.assertEqual(offer.observe_reply('DONE', ''), 'NO_REFERENCE')
        self.assertNotIn(PRIVATE, self.path.read_text())
        later = o.reference_offer(o.planner_packet())
        o.close()
        self.assertEqual(later.observe_reply('EVIDENCE_CITATION: [T1]', ''), 'UNKNOWN')
        self.assertFalse(later.submit('exec-'+'2'*32, 'read_file'))

    def test_daemon_startup_calls_default_off_binder_without_environment_or_trial_run(self):
        tree = ast.parse((ROOT/'daemon/maez_daemon.py').read_text())
        main = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'main')
        imports = [n for n in ast.walk(main) if isinstance(n, ast.ImportFrom)
                   and n.module == 'core.learning.ordinary_technical_experience']
        self.assertEqual(len(imports), 1, 'ordinary default-OFF startup seam missing')
        alias = imports[0].names[0].asname
        self.assertTrue(any(isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                            and n.func.id == alias for n in ast.walk(main)))
