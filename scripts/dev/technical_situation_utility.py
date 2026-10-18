"""Opt-in TEST_ONLY later timing utility; no runtime hook or real journal input.

Both arms use the actual timing organ on newly generated disposable journals.
Retained state is closed/reopened; reset state starts empty. Current context,
future fixtures, update rule and explicit fallback are otherwise identical.
A deterministic fixture rule may select an offered packet or ignore it. This
is not Qwen/model attention, natural Maez experience or a causal-use study.

No file/path/state import options: the tool cannot discover or accept a real
predecessor journal. No daemon import/constructor, HTTP, sensors or models.
"""
import argparse
import ast
from contextlib import ExitStack
import hashlib
import json
import math
import os
from pathlib import Path
import sys
import tempfile
import types
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]


def _validate(training, later, policy, origin, baseline):
    if (origin != 'TEST_ONLY' or policy not in {'use_if_available', 'ignore_all'}
            or type(training) not in (tuple, list) or type(later) not in (tuple, list)
            or not 3 <= len(training) <= 12 or not 1 <= len(later) <= 4
            or len(training)+len(later)+1 > 16
            or any(type(v) not in (int, float) or not math.isfinite(v) or not 1 <= v <= 120
                   for v in (*training, *later))
            or sum(training)+sum(later)+4 > 880
            or type(baseline) not in (int, float) or not math.isfinite(baseline)
            or not 0 <= baseline <= 900):
        raise ValueError('bounded TEST_ONLY numeric fixtures required')


def _prompt_builder():
    """Exact selected native assembler body, fake disabled-focused namespace."""
    tree = ast.parse((ROOT/'daemon/maez_daemon.py').read_text())
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef)
              and n.name == '_build_cycle_focused_prompt')
    fn.returns = None
    env = dict(_cycle_focused_enabled=lambda: False,
               CycleFocusedPromptDecision=lambda **kw: types.SimpleNamespace(**kw))
    exec(compile(ast.Module(body=[fn], type_ignores=[]), '<TEST_ONLY_native_prompt>', 'exec'), env)
    return env[fn.name]


def compare_fixture(*, training=(), later=(), policy='use_if_available', origin=None,
                    enabled=False, baseline_seconds=30.):
    """OFF without exact opt-in. Training and future arrays are public fixtures.

    Utility is squared error of a predeclared numeric fixture rule, not reward,
    a prescribed Maez choice, actual model use or demonstrated real advantage.
    Both arms may learn from earlier completed later rounds. Training mean is
    frozen; persistence uses only the most recently completed admitted interval.
    Neither comparator may use a held-out target before its sealed choice.
    """
    if enabled is not True:
        return dict(status='DISABLED', classification='TEST_ONLY')
    _validate(training, later, policy, origin, baseline_seconds)
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from core.learning import technical_situation as m

    clock = dict(mono=100., wall=1000.)
    builder = _prompt_builder()
    with tempfile.TemporaryDirectory(prefix='maez_TEST_ONLY_utility_') as tmp, ExitStack() as stack:
        stack.enter_context(patch.object(m, '_ordinary_context', return_value=True))
        stack.enter_context(patch.object(m.time, 'time', side_effect=lambda: clock['wall']))
        stack.enter_context(patch.object(m.time, 'monotonic', side_effect=lambda: clock['mono']))
        base = Path(tmp)

        def create(name):
            parent = base/name
            parent.mkdir(mode=0o700)
            config = dict(schema=m.SCHEMA, enabled=True, journal_path=str(parent/'journal.jsonl'),
                          issued_at=1000., not_after=1900., issued_mono=100., deadline_mono=1000.,
                          ttl_seconds=900, max_observations=100)
            authority = parent/'OWNER_CONFIG.json'
            authority.write_bytes(m._bytes(config)+b'\n')
            authority.chmod(0o600)
            return bind(authority), authority

        def bind(authority):
            host = types.SimpleNamespace()
            with patch.object(m, 'AUTHORITY_PATH', authority):
                result = m.bind_if_authorized(host)
            if result not in {'ARMED_NEW', 'ARMED_REOPENED'}:
                raise ValueError('fixture construction refused')
            organ = host._technical_situation
            stack.callback(organ.close)
            return organ

        def emit(arms, interval=None):
            # Advance the fixture environment only AFTER each pre-target seal.
            if interval is None:
                start = clock['mono']+1.
            else:
                start = arms[0].latest['acquired_mono']+interval-.2
            clock['mono'], clock['wall'] = start, 1000.+start-100.
            frames = [o.begin() for o in arms]
            if any(f is None for f in frames):
                raise ValueError('fixture frame refused')
            for f in frames:
                f.sensor('cpu', 'SUCCESS', 20., start, start+.1)
                f.sensor('ram', 'SUCCESS', 40., start+.1, start+.2)
            clock['mono'], clock['wall'] = start+.3, 1000.+start+.3-100.
            roots = [f.finish(True) for f in frames]
            if any(root is None for root in roots):
                raise ValueError('fixture admission refused')
            return roots

        retained, authority = create('retained')
        emit([retained])
        for interval in training:
            emit([retained], interval)
        acquired = json.loads(m._bytes(retained.state))
        checkpoint = m._sha(acquired)
        old_pending = retained.pending['id']
        retained.close()
        retained = bind(authority)  # independent host occasion, no refit/model state
        reopened = m._sha(retained.state)
        broke_lag = retained.latest is None and retained.lag is None and retained.pending is None
        assert checkpoint == reopened and broke_lag
        reset, _ = create('reset')
        reset_initial = reset.state['n']
        roots = emit([retained, reset])  # identical current context, new episode
        arms = dict(with_retention=retained, without_retention=reset)
        root_map = dict(zip(arms, roots, strict=True))
        training_mean = sum(training)/len(training)
        persistence = training[-1]
        policy_body = dict(classification='TEST_ONLY', policy=policy,
                           frozen_fallback_seconds=baseline_seconds,
                           frozen_training_mean_seconds=training_mean,
                           initial_persistence_seconds=persistence,
                           checkpoint_sha256=checkpoint, held_out_targets=len(later))
        seal_path = base/'sealed_choices.jsonl'
        fd = os.open(seal_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        stack.callback(os.close, fd)
        previous = m._sha(policy_body)
        rounds = []
        for index in range(len(later)):
            choices = {}
            for name, organ in arms.items():
                packet = organ.packet(root_map[name])
                prompt = builder(legacy_prompt='TEST_ONLY current technical context', candidates=[],
                                 technical_situation_packet=packet).prompt
                available = bool(packet) and packet in prompt
                selected = available and policy == 'use_if_available'
                choice = baseline_seconds
                if selected:
                    data = json.loads(packet.split('\n', 1)[1])
                    assert data['envelope']['artifact_id'] == organ.pending['id']
                    assert data['envelope']['content_sha256'] == m._sha(data['inference'])
                    assert root_map[name] in data['envelope']['authoritative_root_ids']
                    choice = data['inference']['estimate_seconds']
                choices[name] = dict(choice_seconds=choice,
                    native_estimate_seconds=organ.pending['estimate_seconds'],
                    native_forecast_id=organ.pending['id'], source_root=root_map[name],
                    prior_state_sha256=m._sha(organ.state), packet_available=available,
                    fixture_rule_selected_packet=selected,
                    prompt_sha256=hashlib.sha256(prompt.encode()).hexdigest())
            sealed = dict(index=index, previous=previous, choices=choices,
                          training_mean_seconds=training_mean, persistence_seconds=persistence)
            raw = m._bytes(sealed)+b'\n'
            if os.write(fd, raw) != len(raw):
                raise OSError('fixture short seal')
            os.fsync(fd)
            previous = m._sha(sealed)
            seal_time = clock['mono']
            # The held-out target first enters acquisition here, after fsync.
            roots = emit(list(arms.values()), later[index])
            item = dict(index=index, seal_sha256=previous, seal_fsynced_before_target=True,
                        training_mean_seconds=training_mean, persistence_seconds=persistence)
            for name, root in zip(arms, roots, strict=True):
                organ = arms[name]
                rows = [json.loads(line) for line in organ.path.read_bytes().splitlines()]
                sample, resolution, forecast = rows[-3:]
                assert [r['kind'] for r in (sample, resolution, forecast)] == ['SAMPLE', 'RESOLUTION', 'FORECAST']
                p = resolution['payload']
                assert p['forecast'] == choices[name]['native_forecast_id']
                assert sample['payload']['start_mono'] > seal_time
                actual = p['actual_seconds']
                item[name] = dict(choices[name], actual_seconds=actual,
                    error_seconds=actual-choices[name]['choice_seconds'],
                    source_rows=['SAMPLE', 'RESOLUTION', 'FORECAST'],
                    outcome_row_sha256=resolution['sha256'], target_root=root)
                root_map[name] = root
            assert item['with_retention']['actual_seconds'] == item['without_retention']['actual_seconds']
            persistence = item['with_retention']['actual_seconds']
            rounds.append(item)
        metrics = {}
        for name in arms:
            metrics[name+'_mse'] = sum(r[name]['error_seconds']**2 for r in rounds)/len(rounds)
            metrics[name+'_native_unknown'] = sum(r[name]['native_estimate_seconds'] is None for r in rounds)
            metrics[name+'_fixture_selections'] = sum(r[name]['fixture_rule_selected_packet'] for r in rounds)
        actuals = [r['with_retention']['actual_seconds'] for r in rounds]
        metrics['training_mean_mse'] = sum((v-training_mean)**2 for v in actuals)/len(rounds)
        metrics['persistence_mse'] = sum((r['with_retention']['actual_seconds']-r['persistence_seconds'])**2 for r in rounds)/len(rounds)
        metrics['fixed_fallback_mse'] = sum((v-baseline_seconds)**2 for v in actuals)/len(rounds)
        delta = metrics['with_retention_mse']-metrics['without_retention_mse']
        return dict(status='COMPLETE_TEST_ONLY', classification='TEST_ONLY',
                    protocol=policy_body, training=list(training), later=list(later),
                    checkpoint_sha256=checkpoint, reopened_state_sha256=reopened,
                    reopen_broke_lag_continuity=broke_lag, censored_training_forecast=old_pending,
                    reset_initial_updates=reset_initial, rounds=rounds, metrics=metrics,
                    simple_comparator_wins_or_ties=min(metrics['training_mean_mse'], metrics['persistence_mse']) <= metrics['with_retention_mse'],
                    outcome=('RETAINED_LOWER_ERROR_IN_THIS_FIXTURE' if delta < 0 else
                             'RETAINED_HIGHER_ERROR_IN_THIS_FIXTURE' if delta > 0 else 'EQUAL_ERROR_IN_THIS_FIXTURE'),
                    runtime_model_use='NOT_TESTED', causal_advantage_in_real_maez='NOT_TESTED')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--enable-test-only', action='store_true')
    args = parser.parse_args()
    if not args.enable_test_only:
        print(json.dumps(compare_fixture()))
        return
    cases = [('matched', (20., 20., 20.), 'use_if_available'),
             ('shifted', (70.,), 'use_if_available'),
             ('ignored', (20.,), 'ignore_all')]
    result = {name: compare_fixture(training=(20.,)*8, later=later, policy=policy,
                                   enabled=True, origin='TEST_ONLY') for name, later, policy in cases}
    print(json.dumps(result, sort_keys=True, indent=2, allow_nan=False))


if __name__ == '__main__':
    main()
