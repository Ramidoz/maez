"""TEST_ONLY Session authority/native-loop bridge. No daemon, live paths or model.

Ordinary-life receipt labels exercise the actual Session schema with entirely
engineered disposable data; they are NOT real Maez observations.
"""
from contextlib import nullcontext
import ast
import hashlib
import importlib
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import time
import types
import unittest
from unittest.mock import patch

from tests.test_technical_trial import module
from tests import test_technical_experience as fixtures


class SuccessorBindingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.m = module()
        self.experience = fixtures.load_organ()
        # Load before patch.dict snapshots so the in-process witness module is
        # not removed/restored halfway through a fixture's Session callback.
        self.ancestry = importlib.import_module('core.cognition.cognitive_ancestry')
        self.control = self.root / 'fresh-control'
        self.fx = self.root / 'fresh-fixtures'
        self.old = self.root / 'sealed-predecessor.jsonl'
        self.control.mkdir(mode=0o700)
        self.fx.mkdir(mode=0o700)
        with self.experience.TechnicalExperience(self.old, provenance='ordinary_life', actions=('read_file',)) as organ:
            root = 'exec-' + '1'.zfill(32)
            organ.prepare(root, 'read_file')
            receipt = fixtures.TechnicalExperienceTests.receipt(self, root, 12, provenance='ordinary_life')
            self.assertTrue(organ.observe(receipt, persisted=True))
        self.old_bytes = self.old.read_bytes()
        self.patchers = [patch.object(self.m, 'SUCCESSOR_CONTROL', self.control, create=True),
                         patch.object(self.m, 'SUCCESSOR_FIXTURES', self.fx, create=True),
                         patch.object(self.m, 'ALLOWED_PREDECESSOR', self.old, create=True)]
        for p in self.patchers:p.start()

    def tearDown(self):
        for p in reversed(self.patchers):p.stop()
        self.tmp.cleanup()

    def approval(self):
        return {'schema': 'technical_trial_successor.v2', 'nonce': 'a' * 64,
                'issued_at': time.time(), 'not_after': time.time() + 120,
                'issued_mono': time.monotonic(), 'deadline_mono': time.monotonic() + 120,
                'source_pins': {}, 'record_references': True, 'observe_ancestry': True,
                'predecessor': {'path': str(self.old), 'sha256': hashlib.sha256(self.old_bytes).hexdigest()}}

    def session(self, approval=None):
        session = self.m.Session(approval or self.approval(), control=self.control, fixtures=self.fx)
        session.ancestry_enabled = True  # TEST_ONLY verified binding; runtime is separately mocked
        return session

    def test_session_constructs_successor_and_scopes_offer_across_calls(self):
        self.assertTrue(hasattr(self.m.Session, 'reference_offer'), 'native Session proxy missing')
        session = self.session()
        kept = []
        def run(*a, **kw):
            self.assertIs(kw['action_engine'].technical_experience, session)
            for _ in range(2):  # independent planning frames, no model/context retained
                packet = session.planner_packet()
                self.assertIn('12.0', packet)
                offer = session.reference_offer(packet)
                self.assertEqual(offer.label, 'T1')
                self.assertEqual(offer.observe_reply('DONE', ''), 'NO_REFERENCE')
                kept.append(offer)
            self.assertEqual(session.observer.count, 0)
            self.assertEqual(session.token.attempts, 0)
        modules = {'core.learning.technical_experience': self.experience,
                   'core.actions.workspace_lease': types.SimpleNamespace(request_scope=lambda **k: nullcontext()),
                   'core.brain.brain_loop': types.SimpleNamespace(run_brain_loop=run)}
        daemon = types.SimpleNamespace(actions=types.SimpleNamespace(technical_experience=session),
                                       telegram=types.SimpleNamespace(_get_pipeline=lambda: None))
        with patch.dict(sys.modules, modules), patch.object(self.m, 'ancestry_readiness', return_value=True):
            result, code = session.run(daemon, {'technical_trial_nonce': 'a' * 64}, '127.0.0.1', {})
        self.assertEqual(code, 200)
        self.assertEqual(result['status'], 'RETURNED')
        self.assertEqual(result['reference_counts']['NO_REFERENCE'], 2)
        self.assertEqual(result['observations'], 0)
        self.assertEqual(session.planner_packet(), '')
        self.assertIsNone(session.reference_offer('anything'))
        with self.m.scoped(self.m.Token(self.fx, time.monotonic() + 60)):
            self.assertIsNone(session.reference_offer('anything'))
        self.assertEqual(kept[0].observe_reply('EVIDENCE_CITATION: [T1]', ''), 'UNKNOWN')
        self.assertFalse(kept[0].submit('exec-' + '2'.zfill(32), 'read_file'))
        self.assertEqual(self.old.read_bytes(), self.old_bytes)
        self.assertTrue((self.control / 'journal.jsonl').exists())

    def test_invalid_authority_never_opens_predecessor_or_creates_journal(self):
        self.assertTrue(hasattr(self.m.Session, 'reference_offer'), 'native Session proxy missing')
        for changes in ({'record_references': False}, {'record_references': 'true'},
                        {'observe_ancestry': False}, {'observe_ancestry': None},
                        {'predecessor': {'path': str(self.root / 'PRIVATE'), 'sha256': 'a' * 64}},
                        {'predecessor': {'path': str(self.old), 'sha256': ''}},
                        {'schema': 'technical_trial_once.v1'}):
            with self.subTest(changes=changes), patch.object(self.experience.os, 'open', side_effect=AssertionError('no IO')):
                with self.assertRaises(self.m.TrialRefused):self.session(dict(self.approval(), **changes))
        self.assertFalse((self.control / 'journal.jsonl').exists())
        missing = self.approval()
        del missing['observe_ancestry']
        with self.assertRaises(self.m.TrialRefused):self.session(missing)

    def test_future_v2_closed_response_projection_and_legacy_refusal(self):
        spec = importlib.util.spec_from_file_location('TEST_ONLY_v2_operator', fixtures.ROOT / 'scripts/dev/technical_trial_once.py')
        operator = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(operator)
        validate = getattr(operator, 'project_trial_response', None)
        self.assertIsNotNone(validate, 'v2 closed projection missing')
        legacy = {'status': 'RETURNED', 'attempts': 0, 'observations': 0, 'pre_tool_exit': 'DONE_TOKEN_NO_TOOL'}
        v2 = dict(legacy, reference_counts={stage: 0 for stage in ('OFFERED', 'MODEL_REFERENCED', 'NO_REFERENCE',
            'INVALID_REFERENCE', 'UNVERIFIED_REFERENCE', 'ACTION_SUBMITTED', 'ACTION_COMPLETED')}, wire_verified_replies=0)
        self.assertEqual(validate(v2, successor=True)['reference_counts'], v2['reference_counts'])
        connection = types.SimpleNamespace(sock=None, close=lambda: None, request=lambda *a, **k: None,
            getresponse=lambda: types.SimpleNamespace(status=200, read=lambda n: json.dumps(v2).encode()))
        with patch.object(operator.http.client, 'HTTPConnection', return_value=connection):
            self.assertEqual(operator.post_once('TEST_ONLY', time.monotonic()+20, successor=True)['wire_verified_replies'], 0)
        self.assertRaises(RuntimeError, validate, v2)
        for mode in (1, 'v2', None):self.assertRaises(RuntimeError, validate, v2, successor=mode)
        self.assertRaises(RuntimeError, validate, legacy, successor=True)
        self.assertRaises(RuntimeError, validate, dict(v2, private_text='DO_NOT_ECHO'), successor=True)
        for bad in (True, -1, 4, '1'):
            changed = dict(v2, wire_verified_replies=bad)
            self.assertRaises(RuntimeError, validate, changed, successor=True)
        changed = dict(v2, reference_counts=dict(v2['reference_counts'], MODEL_REFERENCED=1))
        self.assertRaises(RuntimeError, validate, changed, successor=True)

    def test_bind_requires_new_pins_and_binds_authority_hash_without_predecessor_read(self):
        self.assertTrue(hasattr(self.m, 'SUCCESSOR_SOURCE_PATHS'), 'new source pin contract missing')
        approval = self.approval()
        canonical = self.root / 'source'
        for name in self.m.SUCCESSOR_SOURCE_PATHS:
            p = canonical / name;p.parent.mkdir(parents=True, exist_ok=True);p.write_text('# TEST_ONLY')
        approval['source_pins'] = {name: hashlib.sha256((canonical/name).read_bytes()).hexdigest()
                                   for name in self.m.SUCCESSOR_SOURCE_PATHS}
        real_open = self.m.os.open
        def guarded_open(path, *a, **kw):
            self.assertNotEqual(Path(path), self.old, 'startup must not open predecessor')
            return real_open(path, *a, **kw)
        for i, ready in enumerate((False, None, True)):
            control = self.control / str(i)
            control.mkdir(mode=0o700)
            self.m.create_record(control / 'APPROVAL.json', approval)
            daemon = types.SimpleNamespace(actions=types.SimpleNamespace())
            with patch.object(self.m, 'CANONICAL', canonical), patch.object(self.m, 'SUCCESSOR_CONTROL', control), \
                    patch.object(self.m.os, 'open', side_effect=guarded_open), \
                    patch.object(self.m, 'ancestry_readiness', return_value=ready):
                self.assertEqual(self.m.bind_if_authorized(daemon), 'ARMED' if ready is True else 'REFUSED')
            bound = json.loads((control / 'BOUND.json').read_bytes())
            self.assertIs(bound['ancestry_enabled'], ready)
            self.assertEqual(bound['ancestry_source_pins'], {name: approval['source_pins'][name]
                                                            for name in self.m.ANCESTRY_SOURCES})
            self.assertEqual(bound['successor_authority_sha256'],
                             hashlib.sha256(json.dumps({'predecessor': approval['predecessor'], 'record_references': True,
                                                      'observe_ancestry': True},
                                                      sort_keys=True, separators=(',', ':')).encode()).hexdigest())
            self.assertEqual(hasattr(daemon, '_technical_trial_session'), ready is True)
            self.assertFalse((control / 'journal.jsonl').exists())
        self.assertEqual(self.old.read_bytes(), self.old_bytes)

    def test_runtime_false_or_unknown_refuses_before_any_predecessor_access(self):
        self.assertTrue(hasattr(self.m, 'ancestry_readiness'), 'trusted in-process predicate missing')
        for ready in (False, None):
            session = self.session()
            session.ancestry_enabled = True  # TEST_ONLY prior successful bind
            with patch.object(self.m, 'ancestry_readiness', return_value=ready), \
                    patch.object(self.m.os, 'open', side_effect=AssertionError('no filesystem access')), \
                    patch.object(self.experience.TechnicalExperience, 'successor', side_effect=AssertionError('must not open predecessor')) as reader:
                result, code = session.run(types.SimpleNamespace(), {'technical_trial_nonce': 'a'*64}, '127.0.0.1', {})
            self.assertEqual((code, result['status']), (409, 'REFUSED_ANCESTRY'))
            reader.assert_not_called()
            self.assertIsNone(session.observer)
            self.assertIsNone(session.token)
        self.assertFalse((self.control/'journal.jsonl').exists())
        self.assertEqual(self.old.read_bytes(), self.old_bytes)

    def test_runtime_predicate_verifies_both_implementation_source_pins(self):
        self.assertTrue(hasattr(self.m, 'ancestry_readiness'), 'trusted in-process predicate missing')
        from core.infra import env_flags
        paths = {'core/cognition/cognitive_ancestry.py': self.ancestry,
                 'core/infra/env_flags.py': env_flags}
        pins = {name: hashlib.sha256((fixtures.ROOT/name).read_bytes()).hexdigest() for name in paths}
        # Exercise the same path and hash checks in an isolated source tree.
        # An identical copy under another root must still be refused.
        for name in paths:
            target = self.root / name
            target.parent.mkdir(exist_ok=True, parents=True)
            target.write_bytes((fixtures.ROOT / name).read_bytes())
        with patch.object(self.ancestry, 'enabled', return_value=True):
            with patch.object(self.m, 'CANONICAL', self.root):
                self.assertIsNone(self.m.ancestry_readiness(pins))
        with patch.object(self.m, 'CANONICAL', fixtures.ROOT):
            with patch.object(self.ancestry, 'enabled', return_value=True):
                self.assertIs(self.m.ancestry_readiness(pins), True)
                for name in paths:
                    self.assertIsNone(self.m.ancestry_readiness({**pins, name: '0' * 64}))
            for value in (False, None, 'true'):
                with patch.object(self.ancestry, 'enabled', return_value=value):
                    self.assertIs(self.m.ancestry_readiness(pins), False if value is False else None)

    def test_session_into_whole_native_function_two_frames_without_forcing_action(self):
        from tests.test_technical_trial_exit import native_function
        ancestry = self.ancestry
        session = self.session()
        daemon = types.SimpleNamespace(actions=types.SimpleNamespace(technical_experience=session),
                                       telegram=types.SimpleNamespace(_get_pipeline=lambda: None))
        source = fixtures.ROOT / 'core/brain/brain_loop.py'
        tree = ast.parse(source.read_text())
        helpers = [n for n in tree.body if isinstance(n, ast.FunctionDef)
                   and n.name in {'_technical_experience_packet', '_technical_reference_offer'}]
        env = {}
        exec(compile(ast.Module(body=helpers, type_ignores=[]), '<native-seams-TEST_ONLY>', 'exec'), env)
        records, replies = [], []
        enabled = [True]
        def chat(**kw):
            reply = 'DONE\nEVIDENCE_CITATION: [T1]'
            replies.append(reply)
            # Real record_pass + declared-artifact verification and real episode;
            # transport, frames/output and append sink are strictly TEST_ONLY.
            rec = ancestry.record_pass(
                purpose='owner_reply', producer_id='brain_loop.tool_planner', priority=10,
                backend='TEST_ONLY', model_requested='TEST_ONLY', model_served='TEST_ONLY',
                messages=kw['messages'], sanitized_messages=kw['messages'], wire_input_sha256='a' * 64,
                input_transformation='TEST_ONLY', body_packet_sha256='', sampling={},
                started_at_wall='TEST_ONLY', ended_at_wall='TEST_ONLY', started_at_mono=1,
                ended_at_mono=2, server_prompt_ms=1, raw_output=reply, postprocessed_output=reply)
            return types.SimpleNamespace(message=types.SimpleNamespace(content=reply), pass_id=rec.pass_id if rec else '')
        overrides = dict(env, _llm_client=types.SimpleNamespace(chat=chat))
        native = native_function(self.m, 'done', overrides=overrides,
                                 imports={'core.cognition.cognitive_ancestry': ancestry})
        failures = []
        def run(*a, **kw):
            try:
                self.assertIsNotNone(ancestry.current_episode(), 'v2 Session must scope its wire witness')
                for enabled[0] in (True, False):native(action_engine=daemon.actions, max_iters=1)
            except Exception as exc:
                failures.append(type(exc).__name__ + ': ' + str(exc))  # TEST_ONLY fake source errors
                raise
        modules = {'core.learning.technical_experience': self.experience,
                   'core.actions.workspace_lease': types.SimpleNamespace(request_scope=lambda **k: nullcontext()),
                   'core.brain.brain_loop': types.SimpleNamespace(run_brain_loop=run)}
        before_episode, before_passes = ancestry.current_episode(), ancestry._EPISODE_PASSES.get()
        with patch.dict(sys.modules, modules), patch.object(self.m, 'ancestry_readiness', return_value=True), \
                patch.object(ancestry, 'enabled', side_effect=lambda: enabled[0]), \
                patch.object(ancestry, '_append', side_effect=records.append), patch.object(ancestry, 'logger'):
            result, code = session.run(daemon, {'technical_trial_nonce': 'a' * 64}, '127.0.0.1', {})
        self.assertIs(ancestry.current_episode(), before_episode)
        self.assertIs(ancestry._EPISODE_PASSES.get(), before_passes)
        self.assertEqual((code, result['status']), (200, 'RETURNED'), failures)
        self.assertEqual(len(records), 1, result)
        self.assertEqual(len(replies), 2)
        self.assertEqual(len(set(replies)), 1)
        self.assertEqual(result['reference_counts']['MODEL_REFERENCED'], 1)
        self.assertEqual(result['reference_counts']['UNVERIFIED_REFERENCE'], 1)
        self.assertEqual(result['reference_counts']['ACTION_SUBMITTED'], 0)
        self.assertEqual(result['wire_verified_replies'], 1)
        self.assertEqual(result['attempts'], 0)
        self.assertEqual(self.old.read_bytes(), self.old_bytes)
