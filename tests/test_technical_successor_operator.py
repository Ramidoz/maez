"""TEST_ONLY v2 runner package: temporary fixtures and fake service/HTTP calls.

Never open/stat/hash the protected predecessor; its path and supplied pin are
only authority data in these tests. No real operator/dispatcher main executes.
"""
import io
import json
import sys
import time
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

from tests import test_technical_trial_dispatch as fixtures


class SuccessorOperatorTests(unittest.TestCase):
    def setUp(self):
        self.m = fixtures.load('technical_trial_once')
        self.d = fixtures.load('technical_trial_dispatch')

    def manifest(self):
        return {'schema': 'technical_trial_candidate_pins.v6', 'trial_schema': 'technical_trial_successor.v2',
                'control_path': str(self.m.CONTROL), 'fixtures_path': str(self.m.FIXTURES),
                'predecessor': {'path': str(self.m.PREDECESSOR), 'sha256': self.m.PREDECESSOR_SHA256},
                'record_references': True, 'observe_ancestry': True, 'ancestry_eligibility': 'UNKNOWN',
                'ancestry_readiness_policy': 'DAEMON_BOUND_TRUE_REQUIRED', 'restart_risk_accepted': True}

    def test_explicit_v2_selects_fresh_paths_and_ten_runtime_pins(self):
        select = getattr(self.m, 'select_successor', None)
        self.assertIsNotNone(select, 'fresh v2 selection missing')
        old_control = self.m.CONTROL
        select()
        self.assertNotEqual(self.m.CONTROL, old_control)
        self.assertTrue(str(self.m.CONTROL).endswith('-004'))
        self.assertTrue(str(self.m.FIXTURES).endswith('-004'))
        self.assertEqual(self.m.PINS.parent.name, 'revision_007')
        self.assertIn('core/cognition/cognitive_ancestry.py', self.m.SOURCE_PATHS)
        self.assertEqual(len(self.m.SOURCE_PATHS), 10)

    def test_v2_manifest_requires_explicit_risk_policy_not_claimed_eligibility(self):
        self.assertTrue(hasattr(self.m, 'select_successor'), 'fresh v2 selection missing')
        self.m.select_successor()
        manifest = self.manifest()
        self.m.validate_successor_manifest(manifest)
        for changes in ({'restart_risk_accepted': False}, {'restart_risk_accepted': 'true'},
                        {'ancestry_readiness_policy': 'VERIFIED_ENABLED'},
                        {'record_references': False}, {'observe_ancestry': False},
                        {'predecessor': {'path': '/PRIVATE', 'sha256': '0' * 64}},
                        {'trial_schema': 'technical_trial_once.v1'}):
            with self.subTest(changes=changes):
                self.assertRaises(RuntimeError, self.m.validate_successor_manifest, dict(manifest, **changes))
        self.m.validate_successor_manifest(dict(manifest, ancestry_eligibility='VERIFIED_ENABLED'))

    def test_v2_approval_and_bound_check_use_exact_predecessor_and_consent(self):
        self.assertTrue(hasattr(self.m, 'select_successor'), 'fresh v2 selection missing')
        self.m.select_successor()
        deadline = time.monotonic() + 100
        pins = {'core/cognition/cognitive_ancestry.py':'a'*64, 'core/infra/env_flags.py':'b'*64}
        approval = self.m.trial_approval(pins, 'a' * 64, deadline)
        self.assertEqual(approval['schema'], 'technical_trial_successor.v2')
        self.assertEqual(approval['predecessor'], self.manifest()['predecessor'])
        self.assertIs(approval['record_references'], True)
        self.assertIs(approval['observe_ancestry'], True)
        from core.learning.technical_trial import successor_authority_sha
        bound = {'source_pins': pins, 'successor_authority_sha256': successor_authority_sha(approval),
                 'ancestry_enabled': True, 'ancestry_source_pins': pins}
        self.m.validate_bound(bound, pins, approval)
        self.assertRaises(RuntimeError, self.m.validate_bound, dict(bound, successor_authority_sha256='0'*64), pins, approval)

    def test_legacy_approval_and_bound_remain_without_successor_fields(self):
        self.assertTrue(hasattr(self.m, 'trial_approval'), 'shared approval construction missing')
        value = self.m.trial_approval({}, 'a' * 64, time.monotonic()+100)
        self.assertEqual(value['schema'], 'technical_trial_once.v1')
        self.assertNotIn('predecessor', value)
        self.assertNotIn('observe_ancestry', value)
        self.m.validate_bound({'source_pins': {}}, {}, value)

    def test_manifest_assertion_cannot_replace_receiving_daemon_true_bound(self):
        self.m.select_successor()
        pins = {'core/cognition/cognitive_ancestry.py':'a'*64, 'core/infra/env_flags.py':'b'*64}
        approval = self.m.trial_approval(pins, 'a'*64, time.monotonic()+100)
        from core.learning.technical_trial import successor_authority_sha
        base = {'source_pins': pins, 'successor_authority_sha256': successor_authority_sha(approval),
                'ancestry_source_pins': pins}
        self.m.validate_successor_manifest(self.manifest())  # string alone is not runtime truth
        for value in (False, None, 'true', 1):
            with self.subTest(value=value):
                self.assertRaises(RuntimeError, self.m.validate_bound, dict(base, ancestry_enabled=value), pins, approval)
        self.m.validate_bound(dict(base, ancestry_enabled=True), pins, approval)
        self.assertRaises(RuntimeError, self.m.validate_bound,
                          dict(base, ancestry_enabled=True, ancestry_source_pins={}), pins, approval)

    def test_dispatch_v2_gate_precedes_any_fixture_or_go_and_forwards_once(self):
        self.assertTrue(hasattr(self.m, 'select_successor'), 'fresh v2 selection missing')
        # Reuse the existing fully disposable bootstrap fixture, never its real main.
        fixture = fixtures.DispatchTests('test_fixtures_then_go_then_exactly_one_foreground_child')
        fixture.setUp();self.addCleanup(fixture.doCleanups)
        m, manifest = fixture.m, fixture.manifest
        m.SUCCESSOR = True
        m.validate_successor_manifest = self.m.validate_successor_manifest
        self.m.select_successor()
        authority = self.manifest()
        authority.update(control_path=str(m.CONTROL), fixtures_path=str(m.FIXTURES))
        # Bind the validator to this TEST_ONLY module's disposable path constants.
        self.m.CONTROL, self.m.FIXTURES = m.CONTROL, m.FIXTURES
        manifest.update(authority, restart_risk_accepted=False)
        with patch.object(self.d, 'resources_ok', return_value=True), patch.object(self.d.subprocess, 'call') as child:
            self.assertRaises(RuntimeError, self.d.dispatch, m, manifest, 'a'*64, 'b'*64)
            child.assert_not_called()
        self.assertFalse(m.FIXTURES.exists());self.assertFalse(m.GO_RECORD.exists())
        manifest['restart_risk_accepted'] = True  # synthetic consent only; no readiness claim
        with patch.object(self.d, 'resources_ok', return_value=True), \
                patch.object(self.d.subprocess, 'call', return_value=0) as child, patch.object(sys, 'stdout', io.StringIO()):
            self.assertEqual(self.d.dispatch(m, manifest, 'a'*64, 'b'*64), 0)
        child.assert_called_once()
        self.assertIn('--successor-v2', child.call_args.args[0])
        self.assertTrue(json.loads(m.read_bootstrap(m.GO_RECORD))['second_orchestration_go'])

    def test_successor_post_projection_is_explicit(self):
        import ast
        source = fixtures.ROOT / 'scripts/dev/technical_trial_once.py'
        tree = ast.parse(source.read_text())
        calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                 and n.func.id == 'post_once']
        self.assertTrue(any(any(k.arg == 'successor' and isinstance(k.value, ast.Name)
                               and k.value.id == 'SUCCESSOR' for k in n.keywords) for n in calls),
                        'actual foreground runner does not select v2 projection')

    def test_real_ten_source_pin_and_owner_only_bootstrap_guards(self):
        import hashlib
        self.assertTrue(hasattr(self.m, 'select_successor'), 'fresh v2 selection missing')
        self.m.select_successor()
        with tempfile.TemporaryDirectory() as d, patch.object(self.m, 'ROOT', Path(d)):
            root = Path(d)
            pins = {}
            for name in self.m.SOURCE_PATHS:
                p = root/name;p.parent.mkdir(parents=True, exist_ok=True);p.write_bytes(b'# TEST_ONLY\n')
                pins[name] = hashlib.sha256(p.read_bytes()).hexdigest()
            self.m.verify_pins(pins)
            changed = dict(pins);changed['core/cognition/cognitive_ancestry.py'] = '0'*64
            self.assertRaises(RuntimeError, self.m.verify_pins, changed)
            record = root/'record.json';record.write_bytes(b'{}');record.chmod(0o600)
            self.assertEqual(self.m.read_bootstrap(record), b'{}')
            record.chmod(0o644)
            self.assertRaises(RuntimeError, self.m.read_bootstrap, record)
            record.chmod(0o600)
            link = root/'link.json';link.symlink_to(record)
            self.assertRaises(RuntimeError, self.m.read_bootstrap, link)
