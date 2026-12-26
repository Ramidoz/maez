"""TEST_ONLY technical source tests; no live constructor, stores or model."""
import ast
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def action_witness_globals(tree):
    """Load the native witness helpers and action maps without booting ActionEngine."""
    env = {}
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module in {
            'core.actions.os_witness', 'core.transitions.hooks',
        }:
            exec(compile(ast.Module(body=[node], type_ignores=[]), '<native-witness-TEST_ONLY>', 'exec'), env)
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id in {'SCOPED_ACTIONS', 'SPECIAL_ACTION_HANDLERS'}:
                    env[target.id] = ast.literal_eval(node.value)
    return env


def load_organ():
    path = ROOT / 'core/learning/technical_experience.py'
    if not path.exists():
        return None
    spec = importlib.util.spec_from_file_location('technical_source_test', path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TechnicalExperienceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / 'technical.jsonl'
        self.mod = load_organ()
        self.organ = None

    def tearDown(self):
        if self.organ:
            self.organ.close()
        self.tmp.cleanup()

    def ready(self, **kw):
        self.assertIsNotNone(self.mod, 'native technical-experience organ missing')
        self.organ = self.mod.TechnicalExperience(
            self.path, provenance='test', actions=('read_file',), **kw)
        return self.organ

    def receipt(self, root='exec-00000000000000000000000000000001', duration=20, status='success', provenance='test'):
        from core.actions.execution_identity import build_execution_receipt
        with patch.dict(os.environ, MAEZ_PROVENANCE_CLASS=provenance):
            row = build_execution_receipt(
                execution_root_id=root, action='read_file', params={'path': 'PRIVATE_SENTINEL'},
                tier=0, authority_decision='permitted', execution_started=True,
                execution_completed=status == 'success', result_status=status,
                started_at=0, ended_at=duration / 1000, output='PRIVATE_SENTINEL', stderr='PRIVATE_SENTINEL')
        row['duration_ms'] = duration
        return row

    def test_missing_organ_is_red(self):
        self.ready()

    def test_forecast_revision_restore_and_next_planner_candidate(self):
        organ = self.ready()
        self.assertIsNone(organ.prepare('exec-00000000000000000000000000000001', 'read_file')['mean_ms'])
        self.assertTrue(organ.observe(self.receipt(), persisted=True))
        self.assertEqual(organ.prepare('exec-00000000000000000000000000000002', 'read_file')['mean_ms'], 20)
        self.assertTrue(organ.observe(self.receipt('exec-00000000000000000000000000000002', 40, 'runtime_error'), persisted=True))
        rows = [json.loads(x) for x in self.path.read_bytes().splitlines()]
        latest = rows[-1]['payload']
        self.assertEqual(latest['error_ms'], 20)
        self.assertEqual(latest['inference']['mean_ms'], 30)
        self.assertTrue(latest['revision']['target_artifact_id'])
        packet = organ.planner_packet()
        self.assertIn('INFERENCE', packet)
        self.assertIn('30.0', packet)
        self.assertIn('unknown', packet)
        self.assertNotIn('PRIVATE_SENTINEL', self.path.read_text() + packet)
        self.assertNotIn('schema_version": "interpretation', packet)
        organ.close()
        self.organ = self.mod.TechnicalExperience(
            self.path, provenance='test', actions=('read_file',), create=False)
        self.assertEqual(self.organ.prepare('exec-00000000000000000000000000000003', 'read_file')['mean_ms'], 30)
        self.assertEqual(self.organ.planner_packet(), packet)

    def test_successful_zero_admitted_but_unstarted_and_foreign_refused(self):
        organ = self.ready()
        organ.prepare('exec-00000000000000000000000000000001', 'read_file')
        row = self.receipt(duration=0)
        for changes in ({'provenance_class': 'ordinary_life'}, {'result_status': 'unknown'},
                        {'authority_decision': 'refused'}, {'execution_started': False},
                        {'duration_ms': True}):
            self.assertFalse(organ.observe(dict(row, **changes), persisted=True))
        self.assertFalse(organ.observe(row, persisted=False))
        self.assertTrue(organ.observe(row, persisted=True))
        self.assertEqual(organ.prepare('exec-00000000000000000000000000000002', 'read_file')['mean_ms'], 0)
        self.assertFalse(organ.observe(row, persisted=True))
        self.assertIsNone(organ.prepare('exec-00000000000000000000000000000001', 'read_file'))

    def test_scope_source_missing_forecast_and_duplicates(self):
        organ = self.ready()
        self.assertIsNone(organ.prepare('exec-00000000000000000000000000000001', 'run_shell'))
        self.assertFalse(organ.observe(self.receipt(), persisted=True))
        organ.prepare('exec-00000000000000000000000000000001', 'read_file')
        self.assertIsNone(organ.prepare('exec-00000000000000000000000000000001', 'read_file'))
        self.assertTrue(organ.observe(self.receipt(), persisted=True))
        self.assertFalse(organ.observe(self.receipt(), persisted=True))

    def test_one_writer_and_capacity_and_expiry(self):
        organ = self.ready(max_observations=1)
        self.assertRaises((OSError, ValueError), self.mod.TechnicalExperience,
                          self.path, provenance='test', actions=('read_file',), create=False)
        organ.prepare('exec-00000000000000000000000000000001', 'read_file')
        organ.observe(self.receipt(), persisted=True)
        self.assertIsNone(organ.prepare('exec-00000000000000000000000000000002', 'read_file'))
        self.assertLessEqual(self.path.stat().st_size, 65536)
        with patch.object(self.mod.time, 'time', return_value=organ.expires_at + 1):
            self.assertEqual(organ.planner_packet(), '')

    def test_corruption_forecast_fsync_failure_and_scope_reopen(self):
        organ = self.ready()
        with patch.object(self.mod.os, 'fsync', side_effect=OSError('TEST_ONLY')):
            self.assertIsNone(organ.prepare('exec-00000000000000000000000000000001', 'read_file'))
        self.assertEqual(organ.planner_packet(), '')
        organ.close()
        with self.path.open('ab') as f:
            f.write(b'torn')
        self.assertRaises(ValueError, self.mod.TechnicalExperience, self.path,
                          provenance='test', actions=('read_file',), create=False)

    def test_cold_process_reads_only_own_portable_journal(self):
        organ = self.ready()
        organ.prepare('exec-00000000000000000000000000000001', 'read_file')
        organ.observe(self.receipt(), persisted=True)
        organ.close()
        code = """import sys
sys.path.insert(0,sys.argv[1])
from core.learning.technical_experience import TechnicalExperience
with TechnicalExperience(sys.argv[2],provenance='test',actions=('read_file',),create=False) as o:
 print(o.prepare('exec-00000000000000000000000000000002','read_file')['mean_ms'])
"""
        r = subprocess.run([sys.executable, '-I', '-S', '-B', '-c', code,
                            str(ROOT), str(self.path)], capture_output=True, text=True, timeout=5)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), '20.0')

    def test_native_receipt_hook_and_planner_hook_default_off(self):
        self.assertIsNotNone(self.mod)
        for name in ['core/actions/action_engine.py', 'core/brain/brain_loop.py']:
            self.assertIn('technical_experience', (ROOT / name).read_text())
        p = ROOT / 'core/actions/action_engine.py'
        tree = ast.parse(p.read_text())
        cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'ActionEngine')
        node = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == '_receipt')
        from core.actions.execution_identity import build_execution_receipt, record_execution_receipt
        source_sink = Path(self.tmp.name) / 'native_receipt.jsonl'
        env = {**action_witness_globals(tree),
               '_build_execution_receipt': build_execution_receipt,
               '_record_execution_receipt': lambda row: record_execution_receipt(row, sink_path=source_sink),
               '_transition_hooks': types.SimpleNamespace(outcome_from_receipt=lambda *a, **kw: None),
               'time': types.SimpleNamespace(time=lambda: 1.0),
               'logger': types.SimpleNamespace(debug=lambda *a, **kw: None)}
        ast_node = ast.Module(body=[node], type_ignores=[])
        exec(compile(ast_node, str(p), 'exec'), env)
        engine = types.SimpleNamespace(technical_experience=None)
        with patch.dict(os.environ, MAEZ_PROVENANCE_CLASS='test'):
            env['_receipt'](engine, 'exec-00000000000000000000000000000001', 'read_file', {}, 0, 1.0,
                            authority_decision='permitted', execution_started=True,
                            execution_completed=True, result_status='success')
        self.assertTrue(source_sink.exists())
        # The very same canonical seam feeds the opt-in organ, not a model instance.
        organ = self.ready()
        engine.technical_experience = organ
        organ.prepare('exec-00000000000000000000000000000002', 'read_file')
        with patch.dict(os.environ, MAEZ_PROVENANCE_CLASS='test'):
            env['_receipt'](engine, 'exec-00000000000000000000000000000002', 'read_file', {}, 0, 1.0,
                            authority_decision='permitted', execution_started=True,
                            execution_completed=True, result_status='success')
        self.assertIn('exec-00000000000000000000000000000002', organ.planner_packet())

    def test_next_native_planner_refresh_and_default_off_bytes(self):
        p = ROOT / 'core/brain/brain_loop.py'
        tree = ast.parse(p.read_text())
        helper = next(n for n in tree.body if isinstance(n, ast.FunctionDef)
                      and n.name == '_technical_experience_packet')
        reference_helper = next(n for n in tree.body if isinstance(n, ast.FunctionDef)
                                and n.name == '_technical_reference_offer')
        fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'run_brain_loop')
        loop = next(n for n in fn.body if isinstance(n, ast.For) and isinstance(n.target, ast.Name)
                    and n.target.id == 'step')
        calls = [n for n in ast.walk(loop) if isinstance(n, ast.Call)
                 and isinstance(n.func, ast.Name) and n.func.id == '_technical_experience_packet']
        self.assertEqual(len(calls), 1, 'packet must refresh inside each real planner iteration')
        builder_end = next(i for i, n in enumerate(loop.body) if isinstance(n, ast.Assign)
                           and any(isinstance(t, ast.Name) and t.id == '_planner_messages' for t in n.targets))
        prefix = ast.fix_missing_locations(ast.For(
            target=ast.Name(id='_fixture_once', ctx=ast.Store()),
            iter=ast.Tuple(elts=[ast.Constant(value=0)], ctx=ast.Load()),
            body=loop.body[:builder_end + 1], orelse=[]))
        env = {'action_engine': types.SimpleNamespace(technical_experience=None),
               '_trial': None, 'experience_owner': False,
               'transcript': types.SimpleNamespace(_current_step=[0]), 'step': 0,
               'history': ['ordinary input'], '_planner_system': 'native system',
               'temporal_packet': '', 'delivery_packet': ''}
        exec(compile(ast.Module(body=[helper, reference_helper, prefix], type_ignores=[]), str(p), 'exec'), env)
        self.assertEqual(env['_planner_messages'], [{'role': 'system', 'content': 'native system'},
                                                   {'role': 'user', 'content': 'ordinary input'}])
        organ = self.ready()
        env['action_engine'].technical_experience = organ
        root = 'exec-' + '1'.zfill(32)
        organ.prepare(root, 'read_file')
        organ.observe(self.receipt(root, 20), persisted=True)
        exec(compile(ast.Module(body=[prefix], type_ignores=[]), str(p), 'exec'), env)
        self.assertIn('20.0', env['_planner_messages'][0]['content'])
        root = 'exec-' + '2'.zfill(32)
        organ.prepare(root, 'read_file')
        organ.observe(self.receipt(root, 40), persisted=True)
        exec(compile(ast.Module(body=[prefix], type_ignores=[]), str(p), 'exec'), env)
        self.assertIn('30.0', env['_planner_messages'][0]['content'])
        env['action_engine'].technical_experience = types.SimpleNamespace(planner_packet=lambda: 1/0)
        self.assertEqual(env['_technical_experience_packet'](env['action_engine']), '')

    def test_clock_failure_is_not_a_successful_zero(self):
        organ = self.ready()
        root = 'exec-' + '1'.zfill(32)
        organ.prepare(root, 'read_file')
        row = self.receipt(root, 0)
        row['started_at'], row['ended_at'] = 2.0, 1.0
        self.assertFalse(organ.observe(row, persisted=True))
        self.assertEqual(organ.planner_packet(), '')

    def test_monotonic_deadline_cannot_be_extended_by_wall_rollback(self):
        organ = self.ready()
        root = 'exec-' + '1'.zfill(32)
        with patch.object(self.mod.time, 'time', return_value=organ.expires_at - 10000):
            with patch.object(self.mod.time, 'monotonic', return_value=organ.deadline + 1):
                self.assertIsNone(organ.prepare(root, 'read_file'))

    def test_unverified_dispatch_scope_refused(self):
        self.assertIsNotNone(self.mod)
        self.assertRaises(ValueError, self.mod.TechnicalExperience, self.path,
                          provenance='test', actions=('workspace_file',))

    def test_root_display_is_bounded_and_explicitly_partial(self):
        organ = self.ready()
        root = 'exec-' + '1'.zfill(32)
        organ.prepare(root, 'read_file')
        organ.observe(self.receipt(root, 20), persisted=True)
        raw = self.path.read_bytes()
        # Rendering pressure only; not admitted observations or a live experiment.
        state = organ.states['read_file']
        state['inference']['source_ids'] = ['exec-' + str(i).zfill(32) for i in range(100)]
        state['inference']['support_count'] = 100
        packet = organ.planner_packet()
        items = json.loads(packet.split('\n', 1)[1])
        projection = items[0]['technical_projection']
        self.assertLessEqual(len(projection['inference']['source_ids']), 8)
        self.assertEqual(projection['source_ids_omitted'], 92)
        self.assertEqual(items[0]['envelope']['root_coverage'], 'partial')
        self.assertLessEqual(len(packet), 8192)
        self.assertEqual(self.path.read_bytes(), raw)


if __name__ == '__main__':
    unittest.main(verbosity=2)
