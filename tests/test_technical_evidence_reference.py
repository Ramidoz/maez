"""TEST_ONLY: canonical parser/receipt seams, disposable journals, no model/daemon."""
import ast
import hashlib
import json
import re
import types
import unittest
from unittest.mock import patch

from tests import test_technical_experience as fixtures

ROOT = fixtures.ROOT


def parser():
    tree = ast.parse((ROOT / 'core/brain/brain_loop.py').read_text())
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef)
             and n.name in {'_parse_tool_call', '_extract_balanced_json'}]
    env = {'_json': json}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), '<native-parser-TEST_ONLY>', 'exec'), env)
    return env['_parse_tool_call']


class EvidenceReferenceTests(unittest.TestCase):
    setUp = fixtures.TechnicalExperienceTests.setUp
    tearDown = fixtures.TechnicalExperienceTests.tearDown
    ready = fixtures.TechnicalExperienceTests.ready
    receipt = fixtures.TechnicalExperienceTests.receipt

    def seed(self, **kwargs):
        organ = self.ready(record_references=True, **kwargs)
        root = 'exec-' + '1'.zfill(32)
        organ.prepare(root, 'read_file')
        self.assertTrue(organ.observe(self.receipt(root, 12), persisted=True))
        return organ

    def offer(self, organ):
        packet = organ.planner_packet()
        offer = organ.reference_offer(packet)
        return offer, 'EVIDENCE_CITATION: [' + offer.label + ']'

    def stages(self, organ):
        return [e['stage'] for e in organ.reference_events]

    def verified_reply(self, offer, text):
        from core.cognition import cognitive_ancestry as ancestry
        pid = 'ip_' + 'c' * 16
        component = types.SimpleNamespace(label='technical_experience', sha256=offer.event['packet_sha256'],
                                          verified=True, occurrences=1)
        record = types.SimpleNamespace(pass_id=pid, declared_coverage=ancestry.DECLARED_COVERAGE_WIRE_FRAME,
                                       declared_components=(component,))
        token = ancestry._EPISODE_PASSES.set([record])
        try:
            return offer.observe_reply(text, pid)
        finally:
            ancestry._EPISODE_PASSES.reset(token)

    def test_short_label_and_wrong_frame_replay_never_claim_reference(self):
        from core.cognition import cognitive_ancestry as ancestry
        organ = self.seed()
        first, citation = self.offer(organ)
        self.assertEqual(first.label, 'T1')
        second, current_citation = self.offer(organ)
        self.assertEqual(current_citation, citation)
        self.assertNotEqual(first.event['packet_sha256'], second.event['packet_sha256'])
        pid = 'ip_' + 'a' * 16
        component = types.SimpleNamespace(label='technical_experience', sha256=first.event['packet_sha256'],
                                          verified=True, occurrences=1)
        record = types.SimpleNamespace(pass_id=pid, declared_coverage=ancestry.DECLARED_COVERAGE_WIRE_FRAME,
                                       declared_components=(component,))
        token = ancestry._EPISODE_PASSES.set([record])
        try:
            self.assertEqual(second.observe_reply(citation, pid), 'UNVERIFIED_REFERENCE')
            self.assertEqual(first.observe_reply(citation, pid), 'UNKNOWN')
        finally:
            ancestry._EPISODE_PASSES.reset(token)
        self.assertNotIn('MODEL_REFERENCED', self.stages(organ))

    def test_separate_reply_citation_never_changes_native_parser_params(self):
        organ = self.seed()
        offer, citation = self.offer(organ)
        text = 'TOOL_CALL: ' + json.dumps({'action': 'read_file', 'params': {'path': 'PRIVATE_SENTINEL'}})
        parse = parser()
        self.assertEqual(parse(text), parse(text + '\n' + citation))
        self.assertEqual(self.verified_reply(offer, text + '\n' + citation), 'MODEL_REFERENCED')
        self.assertEqual(self.stages(organ), ['OFFERED', 'MODEL_REFERENCED'])
        self.assertEqual(organ.reference_events[-1]['wire_status'], 'WIRE_FRAME')
        self.assertNotIn('PRIVATE_SENTINEL', self.path.read_text())

    def test_submitted_is_not_completed_and_native_receipt_is_required(self):
        organ = self.seed()
        offer, ref = self.offer(organ)
        self.assertEqual(self.verified_reply(offer, ref), 'MODEL_REFERENCED')
        root = 'exec-' + '2'.zfill(32)
        self.assertTrue(offer.submit(root, 'read_file'))
        organ.prepare(root, 'read_file')
        self.assertFalse(organ.observe(self.receipt(root, 3), persisted=False))
        self.assertNotIn('ACTION_COMPLETED', self.stages(organ))
        # Execute the unchanged canonical ActionEngine._receipt body, never boot it.
        tree = ast.parse((ROOT / 'core/actions/action_engine.py').read_text())
        cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'ActionEngine')
        node = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == '_receipt')
        env = {**fixtures.action_witness_globals(tree),
               '_build_execution_receipt': lambda **kw: self.receipt(root, 3),
               '_record_execution_receipt': lambda row: True,
               '_transition_hooks': types.SimpleNamespace(outcome_from_receipt=lambda *a, **kw: None),
               'time': types.SimpleNamespace(time=lambda: 1),
               'logger': types.SimpleNamespace(debug=lambda *a, **kw: None)}
        exec(compile(ast.Module(body=[node], type_ignores=[]), '<native-receipt-TEST_ONLY>', 'exec'), env)
        env['_receipt'](types.SimpleNamespace(technical_experience=organ), root, 'read_file', {}, 0, 0)
        self.assertEqual(self.stages(organ), ['OFFERED', 'MODEL_REFERENCED', 'ACTION_SUBMITTED', 'ACTION_COMPLETED'])
        self.assertEqual(organ.reference_events[-1]['execution_root_id'], root)
        self.assertEqual(organ.states['read_file']['inference']['mean_ms'], 7.5)

    def test_no_invalid_or_unobserved_reference_and_refusal_remain_distinct(self):
        organ = self.seed()
        offer, citation = self.offer(organ)
        self.assertEqual(offer.observe_reply('DONE', ''), 'NO_REFERENCE')
        self.assertFalse(offer.submit('exec-' + '2'.zfill(32), 'read_file'))
        bad, _ = self.offer(organ)
        self.assertEqual(bad.observe_reply('EVIDENCE_CITATION: [E999]', ''), 'INVALID_REFERENCE')
        unobserved, _ = self.offer(organ)
        self.assertEqual(unobserved.event['stage'], 'OFFERED')
        self.assertIsNone(organ.reference_offer(organ.planner_packet() + 'PRIVATE_SENTINEL'))
        offer, citation = self.offer(organ)
        self.assertEqual(self.verified_reply(offer, citation), 'MODEL_REFERENCED')
        root = 'exec-' + '2'.zfill(32)
        self.assertFalse(offer.submit(root, 'run_shell'))
        self.assertTrue(offer.submit(root, 'read_file'))
        row = self.receipt(root, 0)
        row.update(authority_decision='refused', execution_started=False, execution_completed=False)
        self.assertFalse(organ.observe(row, persisted=True))
        self.assertNotIn('ACTION_COMPLETED', self.stages(organ))
        self.assertNotIn('PRIVATE_SENTINEL', self.path.read_text())

    def test_expired_closed_superseded_and_duplicate_reference_fail_closed(self):
        organ = self.seed()
        offer, ref = self.offer(organ)
        with patch.object(self.mod.time, 'monotonic', return_value=organ.deadline + 1):
            self.assertNotEqual(self.verified_reply(offer, ref), 'MODEL_REFERENCED')
        root = 'exec-' + '2'.zfill(32)
        organ.prepare(root, 'read_file')
        organ.observe(self.receipt(root, 40), persisted=True)
        self.assertNotEqual(self.verified_reply(offer, ref), 'MODEL_REFERENCED')
        newer, ref = self.offer(organ)
        self.assertEqual(self.verified_reply(newer, ref), 'MODEL_REFERENCED')
        self.assertNotEqual(self.verified_reply(newer, ref), 'MODEL_REFERENCED')
        organ.close()
        self.assertFalse(newer.submit('exec-' + '3'.zfill(32), 'read_file'))

    def test_replay_across_independent_calls_preserves_evidence_and_audit(self):
        organ = self.seed()
        offer, ref = self.offer(organ)
        self.assertEqual(self.verified_reply(offer, ref), 'MODEL_REFERENCED')
        events = list(organ.reference_events)
        organ.close()
        self.organ = self.mod.TechnicalExperience(self.path, provenance='test', actions=('read_file',),
                                                  create=False, record_references=True)
        self.assertEqual(self.organ.reference_events, events)
        later, later_ref = self.offer(self.organ)
        self.assertEqual(later.event['artifact_id'], offer.event['artifact_id'])
        self.assertNotEqual(later.offer_id, offer.offer_id)
        self.assertFalse(offer.submit('exec-' + '2'.zfill(32), 'read_file'))
        self.assertEqual(self.verified_reply(later, later_ref), 'MODEL_REFERENCED')
        self.assertEqual(self.organ.states['read_file']['inference']['support_count'], 1)

    def test_reference_option_off_and_fsync_failure_do_not_change_actions(self):
        organ = self.ready()
        root = 'exec-' + '1'.zfill(32)
        organ.prepare(root, 'read_file')
        organ.observe(self.receipt(root), persisted=True)
        before = self.path.read_bytes()
        self.assertIsNone(organ.reference_offer(organ.planner_packet()))
        self.assertEqual(self.path.read_bytes(), before)
        organ.close()
        self.organ = self.mod.TechnicalExperience(self.path, provenance='test', actions=('read_file',),
                                                  create=False, record_references=True)
        with patch.object(self.mod.os, 'fsync', side_effect=OSError('PRIVATE_SENTINEL')):
            self.assertIsNone(self.organ.reference_offer(self.organ.planner_packet()))
        self.assertEqual(self.organ.reference_events, [])

    def test_successor_read_only_exact_predecessor_lineage_and_new_revision(self):
        organ = self.seed()
        old_id = organ.states['read_file']['id']
        organ.close()
        raw = self.path.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        destination = self.path.parent / 'successor.jsonl'
        with patch.object(self.mod.time, 'time', return_value=organ.expires_at + 5):
            self.organ = self.mod.TechnicalExperience.successor(
                destination, predecessor_path=self.path, predecessor_sha256=digest,
                provenance='test', actions=('read_file',), record_references=True)
            self.assertTrue(self.organ.planner_packet())
            self.assertEqual(self.organ.count, 0)  # inherited support is not a new observation
            state = self.organ.states['read_file']
            self.assertNotEqual(state['id'], old_id)
            self.assertEqual(state['inference']['mean_ms'], 12)
            self.assertEqual(state['inference']['source_ids'], organ.states['read_file']['inference']['source_ids'])
            self.assertEqual(state['revision']['target_artifact_id'], old_id)
            self.assertEqual(state['predecessor_sha256'], digest)
            self.assertIsNone(self.organ.prepare('exec-' + '1'.zfill(32), 'read_file'))
            root = 'exec-' + '2'.zfill(32)
            self.organ.prepare(root, 'read_file')
            self.assertTrue(self.organ.observe(self.receipt(root, 3), persisted=True))
            self.assertEqual(self.organ.states['read_file']['inference']['mean_ms'], 7.5)
        self.assertEqual(self.path.read_bytes(), raw)
        self.organ.close()
        self.organ = self.mod.TechnicalExperience(destination, provenance='test', actions=('read_file',),
                                                 create=False, record_references=True)
        self.assertEqual(self.organ.states['read_file']['inference']['mean_ms'], 7.5)
        # The successor reopens without reading or discovering its predecessor.
        with patch.object(self.mod.os, 'open', wraps=self.mod.os.open) as opened:
            self.organ.close()
            self.organ = self.mod.TechnicalExperience(destination, provenance='test', actions=('read_file',), create=False)
            self.assertEqual([c.args[0] for c in opened.call_args_list], [destination])

    def test_successor_rejects_hash_corruption_wrong_scope_and_symlink(self):
        organ = self.seed()
        organ.close()
        digest = hashlib.sha256(self.path.read_bytes()).hexdigest()
        dest = self.path.parent / 'new.jsonl'
        with self.assertRaises(ValueError):
            self.mod.TechnicalExperience.successor(dest, predecessor_path=self.path,
                predecessor_sha256=digest, provenance='test', actions=('read_file',), create=False)
        self.assertFalse(dest.exists())
        for digest_value, provenance in [('0' * 64, 'test'), (digest, 'ordinary_life')]:
            with self.assertRaises(ValueError):
                self.mod.TechnicalExperience.successor(dest, predecessor_path=self.path,
                    predecessor_sha256=digest_value, provenance=provenance, actions=('read_file',))
            self.assertFalse(dest.exists())
        link = self.path.parent / 'link.jsonl'
        link.symlink_to(self.path)
        with self.assertRaises((ValueError, OSError)):
            self.mod.TechnicalExperience.successor(dest, predecessor_path=link,
                predecessor_sha256=digest, provenance='test', actions=('read_file',))
        with self.path.open('ab') as f:
            f.write(b'torn')
        with self.assertRaises(ValueError):
            self.mod.TechnicalExperience.successor(dest, predecessor_path=self.path,
                predecessor_sha256=hashlib.sha256(self.path.read_bytes()).hexdigest(),
                provenance='test', actions=('read_file',))
        self.assertFalse(dest.exists())

    def test_wire_witness_exact_pass_hash_and_context_reset(self):
        from core.cognition import cognitive_ancestry as ancestry
        organ = self.seed()
        offer, citation = self.offer(organ)
        pass_id = 'ip_' + 'a' * 16
        component = types.SimpleNamespace(label='technical_experience', sha256=offer.event['packet_sha256'],
                                          verified=True, occurrences=1)
        record = types.SimpleNamespace(pass_id=pass_id, declared_coverage=ancestry.DECLARED_COVERAGE_WIRE_FRAME,
                                       declared_components=(component,))
        token = ancestry._EPISODE_PASSES.set([record])
        try:
            self.assertFalse(ancestry.declared_wire_witness(pass_id, 'technical_experience', '0' * 64))
            self.assertFalse(ancestry.declared_wire_witness('ip_' + 'b' * 16, 'technical_experience', component.sha256))
            self.assertEqual(offer.observe_reply(citation, pass_id), 'MODEL_REFERENCED')
            self.assertEqual(organ.reference_events[-1]['wire_status'], 'WIRE_FRAME')
        finally:
            ancestry._EPISODE_PASSES.reset(token)
        self.assertFalse(ancestry.declared_wire_witness(pass_id, 'technical_experience', component.sha256))
        another, _ = self.offer(organ)
        text = 'TOOL_CALL: ' + json.dumps({'action': 'read_file', 'params': {'path': citation}})
        self.assertEqual(another.observe_reply(text, ''), 'NO_REFERENCE')
        self.assertEqual(another.event['wire_status'], 'UNKNOWN')

    def test_full_native_loop_successor_citation_and_receipt_without_model_or_boot(self):
        from tests.test_technical_trial_exit import native_function, trial_module
        from core.actions import action_identity, execution_identity
        organ = self.seed()
        organ.close()
        raw = self.path.read_bytes()
        successor_path = self.path.parent / 'later-occasion.jsonl'
        with patch.object(self.mod.time, 'time', return_value=organ.expires_at + 5):
            self.organ = self.mod.TechnicalExperience.successor(successor_path,
                predecessor_path=self.path, predecessor_sha256=hashlib.sha256(raw).hexdigest(),
                provenance='test', actions=('read_file',), record_references=True)
        later = self.organ
        native_parse = parser()
        tree = ast.parse((ROOT / 'core/brain/brain_loop.py').read_text())
        helpers = [n for n in tree.body if isinstance(n, ast.FunctionDef)
                   and n.name in {'_technical_experience_packet', '_technical_reference_offer'}]
        env = {}
        exec(compile(ast.Module(body=helpers, type_ignores=[]), '<native-seams-TEST_ONLY>', 'exec'), env)
        calls = []
        wire = {}
        def chat(**kw):
            # Fake transport examines ONLY the synthetic fixture frame.
            message = kw['messages'][0]['content']
            wire['sha'] = hashlib.sha256(message[message.index('[TECHNICAL EXPERIENCE:'):].encode()).hexdigest()
            label = re.search(r'EVIDENCE_CITATION: \[(T\d+)\]', message).group(1)
            reply = 'TOOL_CALL: {"action":"read_file","params":{"path":"TEST_ONLY_FIXTURE"}}'
            return types.SimpleNamespace(message=types.SimpleNamespace(content=reply + '\nEVIDENCE_CITATION: [' + label + ']'),
                                         pass_id='ip_' + 'd' * 16)
        def execute(action, params, reason, *, tier, action_id):
            calls.append((action, params))
            later.prepare(action_id, action)
            self.assertTrue(later.observe(self.receipt(action_id, 3), persisted=True))
            return types.SimpleNamespace(success=True, output='TEST_ONLY_OUTPUT', error='', exec_state=lambda: {})
        imports = {'core.actions.action_identity': action_identity, 'core.actions.execution_identity': execution_identity,
                   'core.infra.bounded_text': types.SimpleNamespace(PLANNER_EVIDENCE_BUDGET=1500,
                                                                  bounded=lambda value, cap: value[:cap])}
        overrides = dict(env, _parse_tool_call=native_parse, _llm_client=types.SimpleNamespace(chat=chat))
        run = native_function(trial_module(), 'done', overrides=overrides, imports=imports)
        engine = types.SimpleNamespace(technical_experience=later, _execute_action=execute)
        from core.cognition import cognitive_ancestry as ancestry
        with patch.object(ancestry, 'declared_wire_witness',
                          side_effect=lambda pid, label, digest: pid == 'ip_' + 'd' * 16 and digest == wire['sha']):
            run(action_engine=engine, max_iters=1)
        self.assertEqual(calls, [('read_file', {'path': 'TEST_ONLY_FIXTURE'})])
        self.assertEqual(self.stages(later), ['OFFERED', 'MODEL_REFERENCED', 'ACTION_SUBMITTED', 'ACTION_COMPLETED'])
        self.assertEqual(later.count, 1)
        self.assertEqual(later.states['read_file']['inference']['mean_ms'], 7.5)
        self.assertEqual(self.path.read_bytes(), raw)
        self.assertNotIn('TEST_ONLY_FIXTURE', successor_path.read_text())
