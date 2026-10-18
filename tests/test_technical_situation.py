"""TEST_ONLY: disposable timing receipts; no live daemon, sensor, model or store."""
import ast
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]


def load():
    p = ROOT / 'core/learning/technical_situation.py'
    if not p.exists():
        return None
    spec = importlib.util.spec_from_file_location('situation_fixture', p)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def native(name, *, method=False, env=None):
    tree = ast.parse((ROOT/'daemon/maez_daemon.py').read_text())
    nodes = ([n for c in tree.body if isinstance(c, ast.ClassDef) for n in c.body]
             if method else tree.body)
    node = next((n for n in nodes if isinstance(n, ast.FunctionDef) and n.name == name), None)
    if node is None:
        return None
    node.returns = None
    for arg in node.args.args + node.args.kwonlyargs:
        arg.annotation = None
    namespace = dict(env or {})
    exec(compile(ast.Module(body=[node], type_ignores=[]), '<native-source>', 'exec'), namespace)
    return namespace[name]


class SituationTests(unittest.TestCase):
    def setUp(self):
        self.m = load()
        self.assertIsNotNone(self.m, 'default-OFF main-cycle technical situation organ missing')
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.authority = self.root/'OWNER_CONFIG.json'
        self.path = self.root/'journal.jsonl'
        self.mono, self.wall = 100., 1000.
        self.addCleanup(patch.stopall)
        patch.object(self.m, 'AUTHORITY_PATH', self.authority).start()
        patch.object(self.m.time, 'monotonic', side_effect=lambda: self.mono).start()
        patch.object(self.m.time, 'time', side_effect=lambda: self.wall).start()
        patch.object(self.m, '_ordinary_context', return_value=True).start()
        self.daemon = types.SimpleNamespace()

    def config(self, **changes):
        c = dict(schema='main_cycle_technical_situation.v1', enabled=True,
                 journal_path=str(self.path), issued_at=1000., not_after=1900.,
                 issued_mono=100., deadline_mono=1000., ttl_seconds=900, max_observations=100)
        c.update(changes)
        self.authority.write_text(json.dumps(c))
        self.authority.chmod(0o600)
        return c

    def bind(self, **changes):
        self.config(**changes)
        self.assertEqual(self.m.bind_if_authorized(self.daemon), 'ARMED_NEW')
        o = self.daemon._technical_situation
        self.addCleanup(o.close)
        return o

    def sample(self, o, *, dt=30., cpu=20., ram=40., success=True):
        self.mono += dt
        self.wall += dt
        frame = o.begin()
        if frame is None:
            return None
        frame.sensor('cpu', 'SUCCESS', cpu, self.mono, self.mono + .1)
        frame.sensor('ram', 'SUCCESS', ram, self.mono + .1, self.mono + .2)
        self.mono += 1.
        self.wall += 1.
        return frame.finish(success)

    def rows(self):
        return [json.loads(line) for line in self.path.read_text().splitlines()]

    def test_absent_disabled_invalid_and_foreign_authority_stay_off(self):
        self.assertEqual(self.m.bind_if_authorized(self.daemon), 'OFF')
        for changes in ({'enabled': False}, {'schema': 'ordinary_technical_experience.v1'},
                        {'max_observations': 101}, {'ttl_seconds': 901},
                        {'journal_path': '/tmp/foreign'}, {'issued_mono': 101.}):
            self.config(**changes)
            self.assertIn(self.m.bind_if_authorized(self.daemon), {'OFF', 'REFUSED'})
            self.assertFalse(self.path.exists())
            self.assertFalse(hasattr(self.daemon, '_technical_situation'))

    def test_source_persist_then_resolution_then_next_forecast(self):
        o = self.bind()
        first = self.sample(o)
        old = dict(o.pending)
        self.assertIsNone(old['estimate_seconds'])
        second = self.sample(o, dt=39.)
        rows = self.rows()
        kinds = [r['kind'] for r in rows]
        self.assertEqual(kinds, ['GENESIS', 'SESSION', 'SAMPLE', 'FORECAST',
                                 'SAMPLE', 'RESOLUTION', 'FORECAST'])
        self.assertEqual(rows[2]['payload']['statuses'], ['SUCCESS', 'SUCCESS'])
        resolution = rows[-2]['payload']
        self.assertEqual(resolution['actual_seconds'], 40.)
        self.assertIsNone(resolution['error_seconds'])
        self.assertEqual(resolution['forecast'], old['id'])
        self.assertEqual(resolution['roots'], [first, second])
        self.assertGreater(resolution['target_start_mono'], resolution['sealed_mono'])
        self.assertEqual(o.state['n'], 1)
        self.assertIn('revision', resolution)
        self.assertEqual(rows[3]['payload']['estimate_seconds'], None)

    def test_receipt_fsync_failure_cannot_learn(self):
        o = self.bind()
        self.sample(o)
        before = dict(o.state)
        with patch.object(self.m.os, 'fsync', side_effect=OSError('PRIVATE_TEST_TEXT')):
            self.assertIsNone(self.sample(o))
        self.assertEqual(o.state, before)
        self.assertTrue(o.failed)
        self.assertNotIn('PRIVATE_TEST_TEXT', self.path.read_text())

    def test_expiry_during_fsync_cannot_learn_or_seal_another_forecast(self):
        o = self.bind()
        self.sample(o)
        before = dict(o.state)
        real_fsync = self.m.os.fsync
        def expire(fd):
            real_fsync(fd)
            self.wall = 1900.
        with patch.object(self.m.os, 'fsync', side_effect=expire):
            self.assertIsNone(self.sample(o))
        self.assertEqual(o.state, before)
        self.assertNotEqual(self.rows()[-1]['kind'], 'FORECAST')

    def test_direct_constructor_cannot_bypass_typed_scope(self):
        c = self.config(schema='ordinary_technical_experience.v1')
        with self.assertRaises(ValueError):
            self.m.TechnicalSituation(c)
        self.assertFalse(self.path.exists())

    def test_replay_requires_genesis_and_rejects_backwards_clock(self):
        o = self.bind()
        self.sample(o)
        rows = self.rows()
        o.close()
        # This is a disposable deliberately forged foreign journal, never real history.
        body = dict(seq=1, previous='0'*64, kind='SESSION',
                    payload={'epoch': 'a'*64, 'unresolved': None})
        self.path.write_bytes(self.m._bytes(dict(body, sha256=self.m._sha(body)))+b'\n')
        self.assertEqual(self.m.bind_if_authorized(types.SimpleNamespace()), 'REFUSED')
        self.path.write_bytes(b''.join(self.m._bytes(r)+b'\n' for r in rows))
        self.mono = 101.
        self.assertEqual(self.m.bind_if_authorized(types.SimpleNamespace()), 'REFUSED')

    def test_replay_refuses_rehashed_internally_linked_false_numeric_update(self):
        o = self.bind()
        self.sample(o)
        self.sample(o)
        rows = self.rows()
        o.close()
        resolution = next(r for r in rows if r['kind'] == 'RESOLUTION')
        resolution['payload']['state']['weights'][0] += .125
        false_state = resolution['payload']['state']
        # Keep the later forecast and the entire chain internally consistent.
        # Only arithmetic verification of the recorded update should reject it.
        forecast = rows[-1]['payload']
        forecast['estimate_seconds'] = self.m.expected_seconds(false_state, forecast['features'])
        previous = '0'*64
        for row in rows:
            row['previous'] = previous
            row['sha256'] = self.m._sha({k: v for k, v in row.items() if k != 'sha256'})
            previous = row['sha256']
        tampered = b''.join(self.m._bytes(row)+b'\n' for row in rows)
        self.path.write_bytes(tampered)
        self.assertEqual(self.m.bind_if_authorized(types.SimpleNamespace()), 'REFUSED')
        self.assertEqual(self.path.read_bytes(), tampered)  # refusal never repairs history

    def test_replay_refuses_equivalent_noncanonical_serialized_line(self):
        o = self.bind()
        self.sample(o)
        o.close()
        lines = self.path.read_bytes().splitlines()
        row = json.loads(lines[0])
        lines[0] = json.dumps(row, sort_keys=True).encode()  # valid JSON, unchanged semantic SHA
        self.assertEqual(json.loads(lines[0]), row)
        noncanonical = b'\n'.join(lines)+b'\n'
        canonical = b'\n'.join(self.m._bytes(json.loads(line)) for line in lines)+b'\n'
        for contents in (noncanonical, canonical.replace(b'\n', b'\r\n')):
            with self.subTest(serialization=contents[:60]):
                self.path.write_bytes(contents)
                self.assertEqual(self.m.bind_if_authorized(types.SimpleNamespace()), 'REFUSED')
                self.assertEqual(self.path.read_bytes(), contents)

    def test_limits_stop_without_extra_source_calls_or_renewal(self):
        o = self.bind()
        self.sample(o)
        o.size = self.m.JOURNAL_CAP - 1
        self.assertIsNone(self.sample(o))
        self.assertTrue(o.failed)
        self.assertIsNone(o.begin())
        self.assertLessEqual(self.path.stat().st_size, self.m.JOURNAL_CAP)

    def test_capacity_reserves_complete_transaction_before_admitting_sample(self):
        o = self.bind()
        self.sample(o)
        old_state = json.loads(json.dumps(o.state))
        old_pending = o.pending['id']
        prefix_size = self.path.stat().st_size
        # The observed failure shape: room for SAMPLE, not its complete resolution.
        with patch.object(self.m, 'JOURNAL_CAP', prefix_size + 1275):
            self.assertIsNone(self.sample(o))
            self.assertEqual(o.count, 1, 'capacity refusal must precede the new source receipt')
            self.assertEqual(o.state, old_state)
            self.assertEqual(o.pending['id'], old_pending)
            self.assertTrue(o.capacity_stopped)
            self.assertFalse(o.failed)
            rows = self.rows()
            self.assertEqual(rows[-1]['kind'], 'CAPACITY_STOP')
            self.assertEqual(rows[-1]['payload']['resource'], 'BYTES')
            self.assertEqual(rows[-1]['payload']['unresolved'], old_pending)
            self.assertEqual(sum(r['kind'] == 'SAMPLE' for r in rows), 1)
            stopped = self.path.read_bytes()
            self.assertIsNone(o.begin())
            # Replay accepts the stop itself, then refuses reopening collection.
            with self.assertRaisesRegex(ValueError, 'expired scope'):
                self.m.TechnicalSituation(o.config)
            self.assertEqual(self.m.bind_if_authorized(types.SimpleNamespace()), 'REFUSED')
            self.assertEqual(self.path.read_bytes(), stopped)

    def test_row_capacity_also_stops_before_new_source_or_learning(self):
        o = self.bind()
        self.sample(o)
        count, state = o.count, json.loads(json.dumps(o.state))
        with patch.object(self.m, 'ROW_CAP', o.seq + 2, create=True):
            self.assertIsNone(self.sample(o))
            self.assertEqual(o.count, count)
            self.assertEqual(o.state, state)
            self.assertEqual(self.rows()[-1]['kind'], 'CAPACITY_STOP')
            self.assertEqual(self.rows()[-1]['payload']['resource'], 'ROWS')

    def test_replay_refuses_rehashed_prematurely_inflated_byte_stop(self):
        o = self.bind()
        self.sample(o)
        rows = self.rows()
        o.close()
        # The prefix still has ample transaction room. A coherent hash chain
        # cannot make this implausibly inflated reservation a genuine shortage.
        fixed = self.m.FORECAST_RESERVE + self.m.STOP_RESERVE + self.m.RESOLUTION_RESERVE
        self.assertLess(self.path.stat().st_size + fixed + 1024, self.m.JOURNAL_CAP)
        body = dict(seq=rows[-1]['seq']+1, previous=rows[-1]['sha256'],
                    kind='CAPACITY_STOP', payload=dict(resource='BYTES',
                    unresolved=o.pending['id'], required_rows=4,
                    required_bytes=self.m.JOURNAL_CAP, observations=o.count))
        forged = dict(body, sha256=self.m._sha(body))
        contents = self.path.read_bytes() + self.m._bytes(forged) + b'\n'
        self.path.write_bytes(contents)
        with self.assertRaisesRegex(ValueError, 'capacity stop binding'):
            self.m.TechnicalSituation(o.config)
        self.assertEqual(self.path.read_bytes(), contents)

    def test_capacity_preflight_does_not_compute_learning_before_receipt_fsync(self):
        o = self.bind()
        self.sample(o)
        update = self.m.updated_state
        calls = []
        def checked(*args):
            self.assertIn(self.rows()[-1]['kind'], {'SAMPLE', 'RESOLUTION'})
            calls.append(self.rows()[-1]['kind'])
            return update(*args)
        with patch.object(self.m, 'updated_state', side_effect=checked):
            self.assertIsNotNone(self.sample(o))
        self.assertEqual(calls, ['SAMPLE', 'RESOLUTION'])

    def test_invalid_attempt_censors_without_shortening_anchor(self):
        o = self.bind()
        self.sample(o)
        forecast = o.pending['id']
        self.mono += 10
        f = o.begin()
        f.sensor('cpu', 'ERROR', None, self.mono, self.mono)
        self.assertIsNone(f.finish(True))
        self.assertIsNone(o.pending)
        self.assertEqual(self.rows()[-1]['payload']['unresolved'], forecast)
        self.sample(o, dt=20)
        self.assertEqual(o.state['n'], 0)
        self.assertEqual(o.pending['features'][-1], 0.)

    def test_target_must_start_after_durable_seal(self):
        o = self.bind()
        self.sample(o)
        self.mono += 10
        f = o.begin()
        f.sensor('cpu', 'SUCCESS', 10., self.mono - 20, self.mono - 19)
        f.sensor('ram', 'SUCCESS', 20., self.mono - 19, self.mono - 18)
        self.assertIsNone(f.finish(True))
        self.assertEqual(o.state['n'], 0)

    def test_duplicate_future_nonfinite_and_nonordinary_are_not_observations(self):
        o = self.bind()
        self.sample(o)
        n = o.count
        for bad in ('duplicate', 'future', 'nan'):
            self.mono += 1
            f = o.begin()
            start = self.mono + 10 if bad == 'future' else self.mono
            f.sensor('cpu', 'SUCCESS', float('nan') if bad == 'nan' else 20., start, start)
            if bad == 'duplicate':
                f.sensor('cpu', 'SUCCESS', 20., start, start)
            f.sensor('ram', 'SUCCESS', 40., start, start)
            self.assertIsNone(f.finish(True))
        self.assertEqual(o.count, n)
        with patch.object(self.m, '_ordinary_context', return_value=False):
            self.assertIsNone(o.begin())

    def test_expiry_does_not_settle_or_extend(self):
        o = self.bind()
        self.sample(o)
        before = self.path.read_bytes()
        self.wall = 1900.
        self.assertIsNone(o.begin())
        self.assertEqual(before, self.path.read_bytes())
        self.assertEqual(o.state['n'], 0)
        self.assertEqual(o.packet(o.latest['root']), '')

    def test_fresh_packet_has_current_root_revision_and_no_private_fields(self):
        o = self.bind()
        self.sample(o)
        root = self.sample(o)
        packet = o.packet(root)
        self.assertIn('INFERENCE', packet)
        self.assertIn('acquisition_to_acquisition_seconds', packet)
        self.assertIn(root, packet)
        self.assertIn('revision_envelope', packet)
        self.assertLessEqual(len(packet.encode()), 4096)
        for text in ('journal.jsonl', str(self.root), 'process', 'PRIVATE_TEST_TEXT'):
            self.assertNotIn(text, packet)
        self.assertEqual(o.packet('wrong'), '')
        self.mono += 31
        self.assertEqual(o.packet(root), '')

    def test_cold_reopen_preserves_weights_breaks_lag_and_unresolved_forecast(self):
        o = self.bind()
        self.sample(o)
        self.sample(o, dt=50)
        state = json.loads(json.dumps(o.state))
        pending = o.pending['id']
        o.close()
        self.daemon = types.SimpleNamespace()  # a new host, never replace an installed observer
        self.assertEqual(self.m.bind_if_authorized(self.daemon), 'ARMED_REOPENED')
        new = self.daemon._technical_situation
        self.addCleanup(new.close)
        self.assertEqual(new.state, state)
        self.assertEqual(self.rows()[-1]['payload']['unresolved'], pending)
        self.assertIsNone(new.latest)
        self.sample(new, dt=50)
        self.assertEqual(new.state, state)
        self.assertEqual(new.pending['features'][-1], 0.)
        new.close()
        code = '''import json,sys
sys.path.insert(0,sys.argv[1])
from core.learning import technical_situation as m
m.AUTHORITY_PATH=m.Path(sys.argv[2]); m.time.time=lambda:1200.; m.time.monotonic=lambda:300.
m._ordinary_context=lambda:True
class Host: pass
h=Host(); assert m.bind_if_authorized(h)=='ARMED_REOPENED'
print(json.dumps(h._technical_situation.state,sort_keys=True)); h._technical_situation.close()
'''
        result = subprocess.run([sys.executable, '-I', '-S', '-B', '-c', code,
                                 str(ROOT), str(self.authority)], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), state)

    def test_bounded_update_can_depend_on_history_without_forcing_dependence(self):
        state = self.m.initial_state()
        zero = [1., .2, .4, 0., 0.]
        for _ in range(8):
            state = self.m.updated_state(state, zero, 30., None)
        self.assertEqual(state['weights'][3], 0.)
        for _ in range(15):
            state = self.m.updated_state(state, [1., .2, .4, .1, 1.], 50., None)
            state = self.m.updated_state(state, [1., .2, .4, .8, 1.], 10., None)
        a = self.m.expected_seconds(state, [1., .2, .4, .1, 1.])
        b = self.m.expected_seconds(state, [1., .2, .4, .8, 1.])
        self.assertGreater(abs(a-b), 1.)

    def test_native_acquisition_to_real_organ_to_ordinary_prompt(self):
        from core.memory import perception as p
        o = self.bind()
        def cpu():
            self.mono += .2
            return {'percent': 20., 'PRIVATE_TEST_CONTENT': 'not journaled'}
        def ram():
            self.mono += .1
            return {'percent': 40.}
        env = dict(perception_snapshot=p.snapshot)
        collect = native('_main_cycle_snapshot', method=True, env=env)
        packet_for = native('_technical_situation_packet', method=True)
        build = native('_build_cycle_focused_prompt', env=dict(_cycle_focused_enabled=lambda: False,
                       CycleFocusedPromptDecision=lambda **kw: types.SimpleNamespace(**kw)))
        with patch.multiple(p, _collect_cpu=cpu, _collect_ram=ram, _collect_gpu=lambda: None,
                            _collect_disk=lambda: {}, _collect_network=lambda: {},
                            _collect_top_processes=lambda _: [], _persist_cache=lambda _: None):
            first = collect(self.daemon)
            self.assertEqual(packet_for(self.daemon, first), '')
            self.mono += 30.
            self.wall += 30.
            second = collect(self.daemon)
        packet = packet_for(self.daemon, second)
        prompt = build(legacy_prompt='FAKE_CURRENT_TECHNICAL_CONTEXT', candidates=[],
                       technical_situation_packet=packet).prompt
        self.assertEqual(o.count, 2)
        self.assertEqual(o.state['n'], 1)
        self.assertIn('INFERENCE', prompt)
        self.assertNotIn('PRIVATE_TEST_CONTENT', self.path.read_text())
        self.assertEqual(packet_for(self.daemon, first), '')

    def test_experience_dependent_predictions_through_durable_native_frames(self):
        o = self.bind()
        self.sample(o, dt=1.)
        for _ in range(5):
            self.sample(o, dt=9.)
            self.sample(o, dt=49.)
        before = self.sample(o, dt=9.)
        a = o.pending['estimate_seconds']
        after = self.sample(o, dt=49.)
        b = o.pending['estimate_seconds']
        self.assertNotEqual(before, after)
        self.assertEqual(o.latest['cpu_percent'], 20.)
        self.assertGreater(abs(a-b), .1)

    def test_attempt_size_and_count_work_stays_finite(self):
        o = self.bind()
        for _ in range(100):
            self.sample(o, dt=5.)
        self.assertLessEqual(o.count, 100)
        self.assertLessEqual(o.seq, 500)
        self.assertLessEqual(o.size, self.m.JOURNAL_CAP)
        self.assertTrue(o.failed or o.capacity_stopped or o.count == 100)
        if o.capacity_stopped:
            rows = [json.loads(line) for line in self.path.read_bytes().splitlines()]
            self.assertEqual(rows[-1]['kind'], 'CAPACITY_STOP')
            self.assertEqual(rows[-2]['kind'], 'FORECAST')
        self.assertIsNone(o.begin())

    def test_size_count_lock_and_foreign_torn_replay_refusal(self):
        o = self.bind(max_observations=2)
        self.assertEqual(self.m.bind_if_authorized(types.SimpleNamespace()), 'REFUSED')
        self.sample(o)
        self.sample(o)
        self.assertIsNone(o.begin())
        self.assertLessEqual(self.path.stat().st_size + self.authority.stat().st_size, 65536)
        o.close()
        with self.path.open('ab') as handle:
            handle.write(b'PRIVATE_TEST_TORN')
        self.assertEqual(self.m.bind_if_authorized(types.SimpleNamespace()), 'REFUSED')


class NativeSituationSeamTests(unittest.TestCase):
    def test_full_snapshot_passes_only_cpu_ram_projection_and_off_is_identical(self):
        from core.memory import perception as p
        sensor_names = ['_collect_cpu', '_collect_ram', '_collect_gpu', '_collect_disk',
                        '_collect_network', '_collect_top_processes']
        seen = []
        with patch.object(p, '_persist_cache') as persist:
            with patch.multiple(p, **{k: Mock(return_value={'percent': 0., 'PRIVATE_TEST_CONTENT': 'x'})
                                      for k in sensor_names}) as _:
                ordinary = p.snapshot()
                witnessed = p.snapshot(witness=lambda *args: seen.append(args))
                self.assertEqual(ordinary, witnessed)
                self.assertEqual([x[0] for x in seen], ['cpu', 'ram'])
                self.assertTrue(all(x[1:3] == ('SUCCESS', 0.) for x in seen))
                self.assertNotIn('PRIVATE_TEST_CONTENT', repr(seen))
                self.assertEqual(persist.call_count, 2)

    def test_safe_witness_pre_fallback_exactly_once_and_error_zero_distinct(self):
        from core.memory import perception as p
        calls = []
        def witness(*args):
            calls.append(args)
            raise RuntimeError('TEST_ONLY_OBSERVER_FAULT')
        collector = Mock(return_value={'percent': 0.})
        self.assertEqual(p._safe(collector, {'percent': -1}, 'cpu', witness=witness), {'percent': 0.})
        self.assertEqual(collector.call_count, 1)
        self.assertEqual(calls[0][1:3], ('SUCCESS', 0.))
        calls.clear()
        collector = Mock(side_effect=OSError('TEST_ONLY'))
        with patch.object(p.logger, 'warning'):
            self.assertEqual(p._safe(collector, {'percent': 0.}, 'cpu', witness=witness), {'percent': 0.})
        self.assertEqual(calls[0][1:3], ('ERROR', None))
        self.assertEqual(collector.call_count, 1)

    def test_actual_main_cycle_helper_preserves_native_fault_and_no_retry(self):
        snap = {'PRIVATE_TEST_CONTENT': True}
        frame = types.SimpleNamespace(sensor=lambda *a: None, finish=Mock(return_value='opaque-root'))
        observer = types.SimpleNamespace(begin=Mock(return_value=frame), packet=Mock(return_value='INFERENCE'))
        fn = Mock(return_value=snap)
        collect = native('_main_cycle_snapshot', method=True, env={'perception_snapshot': fn})
        self.assertIsNotNone(collect, 'native main-cycle acquisition seam missing')
        host = types.SimpleNamespace(_technical_situation=observer)
        self.assertIs(collect(host), snap)
        self.assertEqual(fn.call_count, 1)
        self.assertIs(fn.call_args.kwargs['witness'], frame.sensor)
        packet = native('_technical_situation_packet', method=True)
        self.assertEqual(packet(host, snap), 'INFERENCE')
        self.assertEqual(packet(host, dict(snap)), '')
        observer.begin.side_effect = RuntimeError('TEST_ONLY')
        fn.reset_mock()
        self.assertIs(collect(host), snap)
        self.assertEqual(fn.call_args.kwargs, {})
        observer.begin.side_effect = None
        fn.side_effect = RuntimeError('NATIVE_FAULT')
        with self.assertRaisesRegex(RuntimeError, 'NATIVE_FAULT'):
            collect(host)
        frame.finish.assert_called_with(False)

    def test_real_prompt_seam_default_unchanged_and_optional_inference_bounded(self):
        decision = lambda **kw: types.SimpleNamespace(**kw)
        env = dict(_cycle_focused_enabled=lambda: False, CycleFocusedPromptDecision=decision)
        build = native('_build_cycle_focused_prompt', env=env)
        self.assertEqual(build(legacy_prompt='ORIGINAL', candidates=[]).prompt, 'ORIGINAL')
        result = build(legacy_prompt='ORIGINAL', candidates=[], technical_situation_packet='INFERENCE TEST_ONLY')
        self.assertIn('INFERENCE TEST_ONLY', result.prompt)
        self.assertEqual(build(legacy_prompt='ORIGINAL', candidates=[],
                               technical_situation_packet='X'*4097).prompt, 'ORIGINAL')
        self.assertEqual(build(legacy_prompt='ORIGINAL', candidates=[],
                               technical_situation_packet='\ud800').prompt, 'ORIGINAL')
        tree = ast.parse((ROOT/'daemon/maez_daemon.py').read_text())
        reason = next(n for c in tree.body if isinstance(c, ast.ClassDef)
                      for n in c.body if isinstance(n, ast.FunctionDef) and n.name == '_reason')
        call = next(n for n in ast.walk(reason) if isinstance(n, ast.Call)
                    and isinstance(n.func, ast.Name) and n.func.id == '_build_cycle_focused_prompt')
        self.assertIn('technical_situation_packet', [k.arg for k in call.keywords])

    def test_focused_selected_prompt_and_recovery_preserve_optional_slot(self):
        import logging
        working = types.SimpleNamespace(ordered_evidence_text='TEST_ONLY_EVIDENCE', owner_question='QUESTION')
        packet = types.SimpleNamespace(select_cycle_evidence=lambda *a, **k: [],
                                       build_cycle_packet=lambda *a, **k: working)
        env = dict(_cycle_focused_enabled=lambda: True, logger=logging.getLogger('TEST_ONLY'),
                   CycleFocusedPromptDecision=lambda **kw: types.SimpleNamespace(**kw))
        build = native('_build_cycle_focused_prompt', env=env)
        with patch.dict(sys.modules, {'core.cognition.cycle_packet': packet}):
            import core.cognition
            with patch.object(core.cognition, 'cycle_packet', packet, create=True):
                default = build(legacy_prompt='LEGACY', candidates=[]).prompt
                on = build(legacy_prompt='LEGACY', candidates=[], technical_situation_packet='INFERENCE TEST_ONLY').prompt
                self.assertTrue(on.startswith(default))
                self.assertEqual(on.count('INFERENCE TEST_ONLY'), 1)
                packet.build_cycle_packet = Mock(side_effect=ValueError('TEST_ONLY_FAULT'))
                with patch.object(env['logger'], 'warning'):
                    fallback = build(legacy_prompt='LEGACY', candidates=[], technical_situation_packet='INFERENCE TEST_ONLY')
                self.assertTrue(fallback.prompt.startswith('LEGACY'))
                self.assertIn('INFERENCE TEST_ONLY', fallback.prompt)


if __name__ == '__main__':
    unittest.main()
