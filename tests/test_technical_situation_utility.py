"""TEST_ONLY later-occasion comparison; no real journal/state/model/runtime access."""
import importlib.util
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def load():
    p = ROOT/'scripts/dev/technical_situation_utility.py'
    if not p.exists():
        return None
    spec = importlib.util.spec_from_file_location('utility_fixture', p)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class LaterUtilityTests(unittest.TestCase):
    def setUp(self):
        self.m = load()
        self.assertIsNotNone(self.m, 'opt-in disposable later-utility comparison missing')

    def compare(self, later=(20.,), policy='use_if_available', **kw):
        return self.m.compare_fixture(training=(20.,)*8, later=later,
                                      policy=policy, origin='TEST_ONLY', enabled=True, **kw)

    def test_default_off_does_not_construct_any_store(self):
        with patch.object(self.m.tempfile, 'TemporaryDirectory', side_effect=AssertionError('no IO')):
            result = self.m.compare_fixture()
        self.assertEqual(result['status'], 'DISABLED')
        self.assertEqual(result['classification'], 'TEST_ONLY')

    def test_retained_numeric_state_can_help_on_a_matching_engineered_later_case(self):
        r = self.compare(later=(20., 20., 20.))
        self.assertEqual(r['classification'], 'TEST_ONLY')
        self.assertEqual(r['checkpoint_sha256'], r['reopened_state_sha256'])
        self.assertTrue(r['reopen_broke_lag_continuity'])
        self.assertEqual(r['reset_initial_updates'], 0)
        self.assertEqual(r['rounds'][0]['without_retention']['native_estimate_seconds'], None)
        self.assertEqual(r['rounds'][0]['without_retention']['choice_seconds'], 30.)
        self.assertLess(r['metrics']['with_retention_mse'], r['metrics']['without_retention_mse'])
        self.assertEqual(r['outcome'], 'RETAINED_LOWER_ERROR_IN_THIS_FIXTURE')
        self.assertLessEqual(r['metrics']['training_mean_mse'], r['metrics']['with_retention_mse'])
        self.assertLessEqual(r['metrics']['persistence_mse'], r['metrics']['with_retention_mse'])
        self.assertTrue(r['simple_comparator_wins_or_ties'])
        for item in r['rounds']:
            self.assertEqual(item['with_retention']['actual_seconds'], item['without_retention']['actual_seconds'])
            self.assertTrue(item['seal_fsynced_before_target'])
            self.assertEqual(item['training_mean_seconds'], 20.)
            self.assertEqual(item['persistence_seconds'], 20.)
            self.assertEqual(item['with_retention']['source_rows'], ['SAMPLE', 'RESOLUTION', 'FORECAST'])

    def test_distribution_shift_can_make_retention_worse_and_is_not_hidden(self):
        r = self.compare(later=(70.,))
        self.assertGreater(r['metrics']['with_retention_mse'], r['metrics']['without_retention_mse'])
        self.assertEqual(r['outcome'], 'RETAINED_HIGHER_ERROR_IN_THIS_FIXTURE')

    def test_packet_available_but_ignored_has_zero_policy_utility_difference(self):
        r = self.compare(policy='ignore_all')
        self.assertTrue(r['rounds'][0]['with_retention']['packet_available'])
        self.assertFalse(r['rounds'][0]['with_retention']['fixture_rule_selected_packet'])
        self.assertEqual(r['metrics']['with_retention_mse'], r['metrics']['without_retention_mse'])
        self.assertEqual(r['outcome'], 'EQUAL_ERROR_IN_THIS_FIXTURE')
        self.assertEqual(r['runtime_model_use'], 'NOT_TESTED')

    def test_future_outcome_is_not_used_in_first_sealed_choice(self):
        a = self.compare(later=(20.,))
        b = self.compare(later=(70.,))
        for arm in ('with_retention', 'without_retention'):
            self.assertEqual(a['rounds'][0][arm]['choice_seconds'], b['rounds'][0][arm]['choice_seconds'])
            self.assertEqual(a['rounds'][0][arm]['prior_state_sha256'], b['rounds'][0][arm]['prior_state_sha256'])

    def test_bad_origin_or_unbounded_fixtures_refuse_before_any_io(self):
        with patch.object(self.m.tempfile, 'TemporaryDirectory', side_effect=AssertionError('no IO')):
            for kwargs in ({'origin': 'REAL_NATIVE'}, {'later': (float('nan'),)},
                           {'training': (20.,)*100}, {'policy': 'force_action'},
                           {'baseline_seconds': float('inf')}):
                args = dict(training=(20.,)*8, later=(20.,), policy='use_if_available',
                            origin='TEST_ONLY', enabled=True)
                args.update(kwargs)
                with self.assertRaises(ValueError):
                    self.m.compare_fixture(**args)

    def test_cli_is_disabled_without_explicit_test_only_option(self):
        r = subprocess.run([sys.executable, '-I', '-S', '-B', str(self.m.__file__)],
                           capture_output=True, text=True, timeout=10)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('DISABLED', r.stdout)
        self.assertNotIn('/home/rohit/maez-technical-situation-', r.stdout)


if __name__ == '__main__':
    unittest.main()
