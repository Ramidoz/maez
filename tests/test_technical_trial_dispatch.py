"""TEST_ONLY fresh fixture/GO sequencing; all service and subprocess calls fake."""
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def load(name):
    path = ROOT / 'scripts/dev' / f'{name}.py'
    if not path.exists():
        return None
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class DispatchTests(unittest.TestCase):
    def setUp(self):
        self.d = load('technical_trial_dispatch')
        self.assertIsNotNone(self.d, 'reviewable foreground fixture/GO bootstrap missing')
        self.old = load('technical_trial_once')
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        revision = root / 'revision'
        revision.mkdir(mode=0o700)
        self.m = types.SimpleNamespace(ROOT=root, PINS=revision / 'CANDIDATE_PINS.json',
            CONTROL=root / 'control', FIXTURES=root / 'fixtures', PHASE_B=root / 'phase_b',
            GO_RECORD=revision / 'ORCHESTRATION_GO.json', OPERATOR_ONCE=revision / 'OPERATOR_ONCE.json',
            UNITS=self.old.UNITS, read_bootstrap=self.old.read_bootstrap, validate_go=self.old.validate_go,
            verify_pins=lambda pins: None, validate_baseline=lambda rows, now: None,
            serious_kernel_alert=lambda: False, service=lambda *a: {'MainPID': '11'})
        self.manifest = {'candidate_commit': 'TEST_ONLY', 'source_pins': {}, 'unrelated_source_pins': {},
            'git_status_sha256': hashlib.sha256(b'').hexdigest(),
            'fixture_sha256': {n + '.txt': hashlib.sha256(
                f'Owner-approved engineer-authored technical fixture {n.upper()}.\n'.encode()).hexdigest() for n in 'abc'}}

        def command(argv):
            if 'rev-parse' in argv:
                return 'TEST_ONLY\n'
            if '--show-current' in argv:
                return 'main\n'
            if argv[0] == 'ss':
                return 'LISTEN 0 128 127.0.0.1:11435 0.0.0.0:* users:(("test",pid=11,fd=1))'
            return ''
        self.m.command = command

    def test_fixtures_then_go_then_exactly_one_foreground_child(self):
        def child(argv):
            self.assertEqual(set(p.name for p in self.m.FIXTURES.iterdir()), {'a.txt', 'b.txt', 'c.txt'})
            for name, digest in self.manifest['fixture_sha256'].items():
                self.assertEqual(hashlib.sha256(self.m.read_bootstrap(self.m.FIXTURES / name)).hexdigest(), digest)
            go = json.loads(self.m.read_bootstrap(self.m.GO_RECORD))
            self.assertTrue(go['second_orchestration_go'])
            self.assertEqual(go['candidate_pins_sha256'], 'a' * 64)
            self.assertLessEqual(go['expires_mono'] - go['issued_mono'], 90)
            self.assertIn('--owner-accepts-cooperative-not-server-termination-bound', argv)
            self.assertFalse(self.m.CONTROL.exists())  # only the existing operator creates it
            return 7
        with patch.object(self.d, 'resources_ok', return_value=True), \
                patch.object(self.d.subprocess, 'call', side_effect=child) as run, \
                patch.object(sys, 'stdout', io.StringIO()):
            self.assertEqual(self.d.dispatch(self.m, self.manifest, 'a' * 64, 'b' * 64), 7)
            run.assert_called_once()
            before = self.m.GO_RECORD.read_bytes()
            self.assertRaises(RuntimeError, self.d.dispatch, self.m, self.manifest, 'a' * 64, 'b' * 64)
            self.assertEqual(self.m.GO_RECORD.read_bytes(), before)
            self.assertEqual(run.call_count, 1)

    def test_host_fault_refuses_before_fixture_or_go_creation(self):
        self.m.serious_kernel_alert = lambda: True
        with patch.object(self.d, 'resources_ok', return_value=True), patch.object(self.d.subprocess, 'call') as run:
            self.assertRaises(RuntimeError, self.d.dispatch, self.m, self.manifest, 'a' * 64, 'b' * 64)
        self.assertFalse(self.m.FIXTURES.exists())
        self.assertFalse(self.m.GO_RECORD.exists())
        run.assert_not_called()

    def test_partial_fixture_failure_is_preserved_without_go_or_retry(self):
        original = self.d.write_once
        calls = []
        def write(path, raw):
            calls.append(path)
            if len(calls) == 2:
                raise OSError('TEST_ONLY')
            return original(path, raw)
        with patch.object(self.d, 'resources_ok', return_value=True), \
                patch.object(self.d, 'write_once', side_effect=write), patch.object(self.d.subprocess, 'call') as run:
            self.assertRaises(OSError, self.d.dispatch, self.m, self.manifest, 'a' * 64, 'b' * 64)
            self.assertTrue((self.m.FIXTURES / 'a.txt').exists())
            self.assertFalse(self.m.GO_RECORD.exists())
            self.assertRaises(RuntimeError, self.d.dispatch, self.m, self.manifest, 'a' * 64, 'b' * 64)
            run.assert_not_called()

    def test_no_orchestration_ack_refuses_before_loading_operator(self):
        with patch.object(sys, 'argv', ['technical_trial_dispatch']), \
                patch.object(self.d.importlib.util, 'spec_from_file_location') as load_operator, \
                patch.object(sys, 'stderr', io.StringIO()):
            self.assertRaises(SystemExit, self.d.main)
        load_operator.assert_not_called()


if __name__ == '__main__':
    unittest.main()
