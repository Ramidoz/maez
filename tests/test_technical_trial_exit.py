"""TEST_ONLY: execute the native function AST with explicitly fake dependencies.

Never import the brain/daemon, inspect stores, construct Maez, or contact a model.
All imports inside the extracted function are blocked unless explicitly supplied.
"""
import ast
import builtins
from contextlib import nullcontext
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import time
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
SENTINEL = 'TEST_ONLY_PRIVATE_TEXT'


def trial_module():
    spec = importlib.util.spec_from_file_location('core.learning.technical_trial', ROOT / 'core/learning/technical_trial.py')
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def native_function(trial, case, *, overrides=None, imports=None, events=None):
    """Keep the entire actual run_brain_loop body; fake only its dependencies."""
    tree = ast.parse((ROOT / 'core/brain/brain_loop.py').read_text())
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'run_brain_loop')
    def noop(*args, **kwargs):
        return None
    preempted = trial.TrialRefused.__bases__[0]
    if events is None:
        events = []

    def chat(**kwargs):
        events.append('planner')
        if case == 'planner_exception':
            raise RuntimeError(SENTINEL)
        if case == 'preempted':
            raise preempted(SENTINEL)
        text = 'unparseable ' + SENTINEL if case == 'parse' else 'DONE ' + SENTINEL
        if case == 'recovery':
            text = 'NO_RECOVERY_FOUND: TEST_ONLY fixture'
        return types.SimpleNamespace(message=types.SimpleNamespace(content=text))

    # This trial has no attended session, information-flow book or host authority.
    workbench = types.SimpleNamespace(current=lambda: None, PUBLIC_PUBLISHER_SURFACE='public_publisher_attended',
                                      PublicPublisherTurn=type('PublicPublisherTurn', (), {}))
    flow = types.SimpleNamespace(current_book=lambda: None, note_planner_readiness=noop,
                                 action_result=noop, evidence_label=noop)
    fake = {
        'core.learning': types.SimpleNamespace(attended_workbench_trial=workbench, information_flow=flow),
        'core.routing.llm_client': types.SimpleNamespace(LlamaCppContextRejected=type('Rejected', (Exception,), {})),
        'core.routing.prompt_budget': types.SimpleNamespace(planner_estimate=lambda *a:
            types.SimpleNamespace(exceeded=False, prompt_tokens=100, context_limit=8192)),
        'core.plastic': types.SimpleNamespace(bridge=types.SimpleNamespace(_LIVE_ORGAN=None)),
        'core.health.shared_executor': types.SimpleNamespace(LLM_CALL_TIMEOUT_S=1),
        'core.cognition.waking_thought': types.SimpleNamespace(planner_thinking=lambda *args: False),
        'contextlib': types.SimpleNamespace(nullcontext=nullcontext),
        'core.actions': types.SimpleNamespace(action_engine=types.SimpleNamespace(),
                                              linux_observation=types.SimpleNamespace()),
        'core.learning.technical_trial': trial,
        'core.routing.recall_stack_config': types.SimpleNamespace(resolve_recall_stack=lambda: None),
        'core.model_config': types.SimpleNamespace(PRIMARY_MODEL='TEST_ONLY_MODEL'),
        'core.action_engine': types.SimpleNamespace(ACTION_TIERS={}, FORBIDDEN_ACTION_TYPES=set()),
        'core.actions.workspace_lease': types.SimpleNamespace(current_scope=lambda: None),
        'core': types.SimpleNamespace(consequence_memory=types.SimpleNamespace(SCAR_CLASSES=(), relevant=lambda **k: [])),
        'core.infra.env_flags': types.SimpleNamespace(strict_env_flag=lambda key: False),
        'core.routing.brain_gateway': types.SimpleNamespace(with_purpose=lambda *a, **k: nullcontext()),
        'core.routing.cancellable_brain_call': types.SimpleNamespace(BrainPreempted=preempted),
        'core.cognition.cognitive_ancestry': types.SimpleNamespace(with_declared_artifacts=lambda *a: nullcontext()),
        'core.infra.bounded_text': types.SimpleNamespace(bounded=lambda value, cap: value[:cap]),
    }
    fake.update(imports or {})

    def importer(name, globals=None, locals=None, fromlist=(), level=0):
        if name == 'core.action_engine' and case == 'action_import':
            raise ImportError(SENTINEL)
        if name in fake:
            return fake[name]
        if name == 're':
            return builtins.__import__(name, globals, locals, fromlist, level)
        raise AssertionError('Unapproved TEST_ONLY import: ' + name)

    def dispatcher(**kwargs):
        events.append('dispatcher')
        if case == 'unclassified_exception':
            raise RuntimeError(SENTINEL)
        return types.SimpleNamespace(transcript=SENTINEL if case == 'dispatcher_transcript' else '',
                                     should_run_jarvis=False, recall_items=())

    def dispatch(engine, action, params, *, reasoning, action_id, **kwargs):
        events.append('action')
        if action != 'read_file':
            raise AssertionError('unavailable fixture capability')
        return engine._execute_action(action, dict(params), reasoning, tier=0, action_id=action_id)

    namespace = {
        'PLANNER_RUNAWAY_FUSE': 24,
        '_planner_thermal_state': lambda organ: (None, False),
        '_percept_hash': lambda value: value,
        'tool_window_notice': lambda why: '',
        'time': time,
        'length_feedback': lambda response: '',
        '_source_reading_guidance': lambda: '',
        'discovery': types.SimpleNamespace(
            SkillViews=lambda: types.SimpleNamespace(record=noop),
            PRIVATE_INSPECTIONS=(), INSPECTIONS=(), inspection_keys=lambda *a: (), inspection_error=noop,
            bootstrap=lambda *a, **k: 'TEST_ONLY read_file manifest',
            selectable_names=lambda *a, **k: {'read_file'},
            route=lambda engine, action, **kw: {'route': 'direct' if action == 'read_file' else 'unavailable',
                                                'reason': 'fixture'},
            dispatch_selected=dispatch),
        '__builtins__': dict(vars(builtins), __import__=importer),
        'BrainLoopResult': lambda **kwargs: dict(transcript='', **kwargs) if 'transcript' not in kwargs else kwargs,
        'logger': types.SimpleNamespace(debug=noop, info=noop, warning=noop),
        '_deterministic_fact_candidate': lambda text: False,
        '_dispatcher_enabled': lambda config: case in {'dispatcher', 'dispatcher_transcript',
                                                      'conversation_no_surface', 'unclassified_exception'},
        'sense_enabled': lambda: False,
        'page_read_enabled': lambda: False,
        '_run_dispatcher_pipeline': dispatcher,
        '_json': json,
        'web_containment': types.SimpleNamespace(WEB_TOOLS=(), render_tool_text=lambda action, value, **kw: value),
        '_technical_experience_packet': lambda engine: '',
        '_technical_reference_offer': lambda engine, packet: None,
        '_llm_client': types.SimpleNamespace(chat=chat),
        '_parse_tool_call': lambda text: {'action': 'run_shell', 'params': {}} if case == 'proposal' else None,
        '_transcript_to_tool_call_dict': lambda item: {'name': item[0]},
    }
    namespace.update({k: v for k, v in (overrides or {}).items() if k != '__builtins__'})
    exec(compile(ast.Module(body=[fn], type_ignores=[]), '<native-run-brain-loop-TEST_ONLY>', 'exec'), namespace)
    turn = types.SimpleNamespace(llm_call=noop, tool_call=noop, event=noop, update=noop)

    def run(**kwargs):
        args = {'action_engine': None if case == 'no_engine' else object(),
                'get_pipeline': noop, 'model': 'TEST_ONLY_MODEL', 'surface': 'web',
                'user_id': 'TEST_ONLY', 'turn': turn, 'max_iters': 3}
        if case == 'recovery':
            args['recovery_seed'] = {'error': 'TEST_ONLY fixture'}
        if case == 'conversation_no_surface':
            args['surface'] = None
        args.update(kwargs)
        return namespace['run_brain_loop']('TEST_ONLY technical fixture', **args)
    return run


class ExitWitnessTests(unittest.TestCase):
    def setUp(self):
        self.m = trial_module()

    def test_actual_native_branches_produce_exact_closed_codes(self):
        # eca3a071 removed the two early exits. Even recall-only classification
        # reaches capability discovery and can finish with an ordinary DONE.
        routes = {'conversation': ['planner'], 'conversation_no_surface': ['planner'],
                  'dispatcher': ['dispatcher', 'planner'],
                  'dispatcher_transcript': ['dispatcher', 'planner']}
        cases = {'no_engine': 'NO_ENGINE', 'action_import': 'ACTION_IMPORT_FAILED',
                 **dict.fromkeys(routes, 'DONE_TOKEN_NO_TOOL'),
                 'planner_exception': 'PLANNER_STAGE_EXCEPTION', 'done': 'DONE_TOKEN_NO_TOOL',
                 'parse': 'PARSE_EXHAUSTED', 'proposal': 'PROPOSAL_SEEN'}
        for case, expected in cases.items():
            with self.subTest(case=case):
                events = []
                token = self.m.Token(Path('/TEST_ONLY'), time.monotonic() + 60)
                with self.m.scoped(token):
                    native_function(self.m, case, events=events)()
                if case in routes:
                    self.assertEqual(events, routes[case])
                self.assertEqual(getattr(token, 'pre_tool_exit', None), expected)
                self.assertEqual(token.attempts, int(case == 'proposal'))

    def test_historical_exit_codes_remain_recognized(self):
        for code in ('CONVERSATIONAL_GATE', 'DISPATCHER_NO_ACTION'):
            token = self.m.Token(Path('/TEST_ONLY'), time.monotonic() + 60)
            with self.m.scoped(token):
                token.record_pre_tool_exit(code)
            self.assertEqual(token.pre_tool_exit, code)

    def test_zero_iterations_is_unclassified_not_parse_exhaustion(self):
        token = self.m.Token(Path('/TEST_ONLY'), time.monotonic() + 60)
        with self.m.scoped(token):
            native_function(self.m, 'parse')(max_iters=0)
        self.assertEqual(getattr(token, 'pre_tool_exit', None), 'UNCLASSIFIED')

    def test_closed_first_witness_requires_exact_current_token(self):
        token = self.m.Token(Path('/TEST_ONLY'), time.monotonic() + 60)
        record = getattr(token, 'record_pre_tool_exit', None)
        self.assertIsNotNone(record)
        self.assertEqual(token.pre_tool_exit, 'UNKNOWN')
        record('NO_ENGINE')
        self.assertEqual(token.pre_tool_exit, 'UNKNOWN')
        other = self.m.Token(Path('/TEST_ONLY'), time.monotonic() + 60)
        with self.m.scoped(other):
            record('NO_ENGINE')
        self.assertEqual(token.pre_tool_exit, 'UNKNOWN')
        other.closed = True
        with self.m.scoped(other):
            other.record_pre_tool_exit('NO_ENGINE')
        self.assertEqual(other.pre_tool_exit, 'UNKNOWN')
        with self.m.scoped(token):
            for invalid in (SENTINEL, {}, None, True):
                record(invalid)
            self.assertEqual(token.pre_tool_exit, 'UNKNOWN')
            record('PROPOSAL_SEEN')
            record('DONE_TOKEN_NO_TOOL')
            self.assertEqual(token.pre_tool_exit, 'PROPOSAL_SEEN')
        self.assertNotIn(SENTINEL, json.dumps({'pre_tool_exit': token.pre_tool_exit}))

    def test_unwitnessed_exception_remains_unknown_and_propagates(self):
        token = self.m.Token(Path('/TEST_ONLY'), time.monotonic() + 60)
        with self.m.scoped(token):
            self.assertRaises(RuntimeError, native_function(self.m, 'unclassified_exception'))
        self.assertEqual(getattr(token, 'pre_tool_exit', None), 'UNKNOWN')

    def test_ordinary_outputs_exceptions_and_recovery_remain_unchanged(self):
        self.assertIsNone(self.m.current())
        for case in ('no_engine', 'conversation', 'conversation_no_surface', 'dispatcher',
                     'action_import', 'planner_exception', 'done', 'parse'):
            with self.subTest(case=case):
                self.assertEqual(native_function(self.m, case)(), '')
                self.assertEqual(native_function(self.m, case)(return_structured=True), {'transcript': ''})
        self.assertRaises(self.m.TrialRefused.__bases__[0], native_function(self.m, 'preempted'))
        # Recovery now reaches its explicit terminal transcript.
        recovered = native_function(self.m, 'recovery')()
        self.assertIn('recovery_dead_end', recovered)
        self.assertIn('NO_RECOVERY_FOUND: TEST_ONLY fixture', recovered)
        self.assertIsNone(self.m.current())

    def test_session_persists_only_witness_and_counters_and_closes(self):
        for case, expected in (('done', 'DONE_TOKEN_NO_TOOL'), ('planner_exception', 'PLANNER_STAGE_EXCEPTION'),
                               ('dispatcher_transcript', 'DONE_TOKEN_NO_TOOL'), ('preempted', 'UNKNOWN'),
                               ('unclassified_exception', 'UNKNOWN'), ('uninstrumented', 'UNKNOWN')):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as d:
                close = []
                observer = types.SimpleNamespace(count=0, close=lambda close=close: close.append(True))
                def run(*args, test_case=case, **kwargs):
                    if test_case != 'uninstrumented':
                        native_function(self.m, test_case)()
                modules = {
                    'core.learning.technical_experience': types.SimpleNamespace(TechnicalExperience=lambda *a, value=observer, **k: value),
                    'core.actions.workspace_lease': types.SimpleNamespace(request_scope=lambda **k: nullcontext()),
                    'core.brain.brain_loop': types.SimpleNamespace(run_brain_loop=run),
                }
                session = self.m.Session({'deadline_mono': time.monotonic() + 120, 'nonce': 'a' * 64})
                daemon = types.SimpleNamespace(actions=object(), telegram=types.SimpleNamespace(_get_pipeline=lambda: None))
                with patch.object(self.m, 'CONTROL', Path(d)), patch.dict(sys.modules, modules):
                    result, status = session.run(daemon, {'technical_trial_nonce': 'a' * 64}, '127.0.0.1', {})
                self.assertEqual(status, 200)
                self.assertEqual(result['status'], 'REFUSED_OR_FAILED' if case in {'unclassified_exception', 'preempted'} else 'RETURNED')
                self.assertEqual(result.get('pre_tool_exit'), expected)
                self.assertEqual(json.loads((Path(d) / 'RESULT.json').read_bytes()), result)
                self.assertNotIn(SENTINEL, json.dumps(result))
                self.assertEqual(set(result), {'status', 'attempts', 'observations', 'packets_available',
                                               'cancellation_unverified', 'model_server_termination', 'pre_tool_exit'})
                self.assertEqual(close, [True])
                self.assertTrue(session.token.closed)
                self.assertFalse((Path(d) / 'journal.jsonl').exists())
        inactive = self.m.Session({'deadline_mono': time.monotonic() + 120, 'nonce': 'a' * 64})
        self.assertEqual(inactive.run(None, {}, '127.0.0.1', {}), ({'status': 'REFUSED_CHANNEL'}, 403))

    def test_operator_projects_closed_code_and_missing_legacy_is_unknown(self):
        spec = importlib.util.spec_from_file_location('exit_test_runner', ROOT / 'scripts/dev/technical_trial_once.py')
        runner = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(runner)
        for code in ('DONE_TOKEN_NO_TOOL', None, SENTINEL, [], True):
            with self.subTest(code=code):
                body = {'status': 'RETURNED', 'attempts': 0, 'observations': 0}
                if code is not None:
                    body['pre_tool_exit'] = code
                connection = types.SimpleNamespace(sock=None, request=lambda *a, **k: None, close=lambda: None,
                    getresponse=lambda body=body: types.SimpleNamespace(status=200, read=lambda n: json.dumps(body).encode()))
                with patch.object(runner.http.client, 'HTTPConnection', return_value=connection):
                    if code is None or code == 'DONE_TOKEN_NO_TOOL':
                        try:
                            result = runner.post_once('TEST_ONLY', time.monotonic() + 30)
                        except RuntimeError:
                            result = {}  # RED: predecessor refuses the new valid field
                        self.assertEqual(result.get('pre_tool_exit'), code or 'UNKNOWN')
                    else:
                        self.assertRaises(RuntimeError, runner.post_once, 'TEST_ONLY', time.monotonic() + 30)


if __name__ == '__main__':
    unittest.main()
