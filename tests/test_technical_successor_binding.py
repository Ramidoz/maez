"""TEST_ONLY Session authority/native-loop bridge. No daemon, live paths or model.

Ordinary-life receipt labels exercise the actual Session schema with entirely
engineered disposable data; they are NOT real Maez observations.
"""
from contextlib import nullcontext
import ast
import hashlib
import importlib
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
                'source_pins': {}, 'record_references': True,
                'predecessor': {'path': str(self.old), 'sha256': hashlib.sha256(self.old_bytes).hexdigest()}}

    def session(self, approval=None):
        return self.m.Session(approval or self.approval(), control=self.control, fixtures=self.fx)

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
        with patch.dict(sys.modules, modules):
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
                        {'predecessor': {'path': str(self.root / 'PRIVATE'), 'sha256': 'a' * 64}},
                        {'predecessor': {'path': str(self.old), 'sha256': ''}},
                        {'schema': 'technical_trial_once.v1'}):
            with self.subTest(changes=changes), patch.object(self.experience.os, 'open', side_effect=AssertionError('no IO')):
                with self.assertRaises(self.m.TrialRefused):self.session(dict(self.approval(), **changes))
        self.assertFalse((self.control / 'journal.jsonl').exists())

    def test_bind_requires_new_pins_and_binds_authority_hash_without_predecessor_read(self):
        self.assertTrue(hasattr(self.m, 'SUCCESSOR_SOURCE_PATHS'), 'new source pin contract missing')
        approval = self.approval()
        canonical = self.root / 'source'
        for name in self.m.SUCCESSOR_SOURCE_PATHS:
            p = canonical / name;p.parent.mkdir(parents=True, exist_ok=True);p.write_text('# TEST_ONLY')
        approval['source_pins'] = {name: hashlib.sha256((canonical/name).read_bytes()).hexdigest()
                                   for name in self.m.SUCCESSOR_SOURCE_PATHS}
        self.m.create_record(self.control / 'APPROVAL.json', approval)
        daemon = types.SimpleNamespace(actions=types.SimpleNamespace())
        real_open = self.m.os.open
        def guarded_open(path, *a, **kw):
            self.assertNotEqual(Path(path), self.old, 'startup must not open predecessor')
            return real_open(path, *a, **kw)
        with patch.object(self.m, 'CANONICAL', canonical), patch.object(self.m.os, 'open', side_effect=guarded_open):
            self.assertEqual(self.m.bind_if_authorized(daemon), 'ARMED')
        bound = json.loads((self.control / 'BOUND.json').read_bytes())
        self.assertEqual(bound['successor_authority_sha256'],
                         hashlib.sha256(json.dumps({'predecessor': approval['predecessor'], 'record_references': True},
                                                  sort_keys=True, separators=(',', ':')).encode()).hexdigest())
        self.assertFalse((self.control / 'journal.jsonl').exists())
        self.assertEqual(self.old.read_bytes(), self.old_bytes)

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
        records = []
        def chat(**kw):
            text = kw['messages'][0]['content']
            packet = text[text.index('[TECHNICAL EXPERIENCE:'):]
            pid = 'ip_' + str(len(records) + 1).zfill(16)
            component = types.SimpleNamespace(label='technical_experience', sha256=hashlib.sha256(packet.encode()).hexdigest(),
                                              verified=True, occurrences=1)
            records.append(types.SimpleNamespace(pass_id=pid, declared_coverage=ancestry.DECLARED_COVERAGE_WIRE_FRAME,
                                                  declared_components=(component,)))
            return types.SimpleNamespace(message=types.SimpleNamespace(content='DONE\nEVIDENCE_CITATION: [T1]'), pass_id=pid)
        overrides = dict(env, _llm_client=types.SimpleNamespace(chat=chat))
        native = native_function(self.m, 'done', overrides=overrides)
        failures = []
        def run(*a, **kw):
            try:
                for _ in range(2):native(action_engine=daemon.actions, max_iters=1)
            except Exception as exc:
                failures.append(type(exc).__name__ + ': ' + str(exc))  # TEST_ONLY fake source errors
                raise
        modules = {'core.learning.technical_experience': self.experience,
                   'core.actions.workspace_lease': types.SimpleNamespace(request_scope=lambda **k: nullcontext()),
                   'core.brain.brain_loop': types.SimpleNamespace(run_brain_loop=run)}
        token = ancestry._EPISODE_PASSES.set(records)
        try:
            with patch.dict(sys.modules, modules):
                result, code = session.run(daemon, {'technical_trial_nonce': 'a' * 64}, '127.0.0.1', {})
        finally:
            ancestry._EPISODE_PASSES.reset(token)
        self.assertEqual((code, result['status']), (200, 'RETURNED'), failures)
        self.assertEqual(len(records), 2, result)
        self.assertEqual(result['reference_counts']['MODEL_REFERENCED'], 2)
        self.assertEqual(result['reference_counts']['ACTION_SUBMITTED'], 0)
        self.assertEqual(result['wire_verified_replies'], 2)
        self.assertEqual(result['attempts'], 0)
        self.assertEqual(self.old.read_bytes(), self.old_bytes)
