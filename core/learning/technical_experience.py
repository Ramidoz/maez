"""Prospective execution-duration inference, explicitly host-injected and OFF by default.

No history search, model, permission, opinion or identity update. A receipt says
what the execution channel reported; local hashes do not authenticate hardware.
The append/replay and pre-outcome seal follow the isolated M1/learning-organ
mechanisms; their TEST_ONLY authority and update policies are deliberately absent.
"""
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
import secrets
import stat
import threading
import time

from core.cognition.candidate_delivery import build_context_envelope, build_delivered_candidate
from core.memory.revision_ancestry import build as build_revision

_SCHEMA = 'native_technical_experience.v1'
_TOKEN = re.compile(r'[A-Za-z0-9:_-]{1,128}\Z')
_ROOT = re.compile(r'[A-Za-z0-9:_-]{12,128}\Z')
_PRODUCER = 'core.learning.technical_experience'


def _bytes(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def _sha(value):
    return hashlib.sha256(_bytes(value)).hexdigest()


def project_execution(receipt, *, provenance, actions):
    """Shared native receipt gate. No journal access or change to technical scope."""
    keys = ('schema_version', 'execution_root_id', 'provenance_class', 'action',
            'authority_decision', 'execution_started', 'execution_completed',
            'result_status', 'duration_ms', 'started_at', 'ended_at')
    p = {k: receipt.get(k) for k in keys}
    if (p['schema_version'] != 'execution-receipt-v1'
            or p['provenance_class'] != provenance
            or not isinstance(p['execution_root_id'], str)
            or not _ROOT.fullmatch(p['execution_root_id'])
            or p['action'] not in actions
            or p['authority_decision'] != 'permitted' or p['execution_started'] is not True
            or p['result_status'] not in {'success', 'runtime_error'}
            or type(p['execution_completed']) is not bool
            or p['execution_completed'] != (p['result_status'] == 'success')
            or type(p['duration_ms']) is not int or not 0 <= p['duration_ms'] <= 86400000
            or any(type(p[k]) not in (int, float) or not math.isfinite(p[k])
                   for k in ('started_at', 'ended_at'))
            or p['ended_at'] < p['started_at']
            or p['duration_ms'] != int((p['ended_at'] - p['started_at']) * 1000)):
        raise ValueError('not a scoped completed channel outcome')
    return p

class TechnicalExperience:
    """One explicit portable journal, one writer, finite prospective scope.

    Only the host may construct/attach this object. Constructors never discover
    stores or create parent directories. Reopen accepts only this exact scope;
    there is no backfill, tail truncation, automatic retry or model proposal API.
    """
    def __init__(self, path, *, provenance, actions, max_observations=100,
                 ttl_seconds=300, create=True, record_references=False,
                 read_only=False, expected_sha256=None):
        self.fd = None
        self.failed = False
        self.lock = threading.RLock()
        self.path = Path(path)
        self.states, self.pending, self.seen = {}, {}, set()
        if type(record_references) is not bool:
            raise ValueError('explicit reference option required')
        self.record_references = record_references
        if (type(read_only) is not bool
                or (read_only and (create or not isinstance(expected_sha256, str)
                                   or not re.fullmatch('[0-9a-f]{64}', expected_sha256)))):
            raise ValueError('explicit sealed read scope required')
        self.read_only = read_only
        self.reference_events, self._offers = [], {}
        self._current_offer_id = None
        self.seq, self.size, self.previous, self.count = 0, 0, '0' * 64, 0
        if (provenance not in {'ordinary_life', 'test'} or not actions
                or len(actions) > 8 or any(not _TOKEN.fullmatch(a) for a in actions)
                or not set(actions) <= {'read_file'}  # verified native _receipt path
                or type(max_observations) is not int or not 1 <= max_observations <= 100
                or type(ttl_seconds) is not int or not 1 <= ttl_seconds <= 900):
            raise ValueError('explicit technical scope required')
        self.scope = {'provenance': provenance, 'actions': sorted(set(actions)),
                      'max_observations': max_observations, 'ttl_seconds': ttl_seconds}
        if not self.path.is_absolute():
            raise ValueError('absolute explicit journal path required')
        for parent in self.path.parents:
            if parent.is_symlink():
                raise ValueError('symlink ancestor')
        s = self.path.parent.stat()
        if s.st_uid != os.getuid() or stat.S_IMODE(s.st_mode) != 0o700:
            raise ValueError('explicit owner 0700 directory required')
        flags = (os.O_RDONLY if read_only else os.O_RDWR | os.O_APPEND) | os.O_NOFOLLOW | os.O_NONBLOCK
        self.fd = os.open(self.path, flags | (os.O_CREAT | os.O_EXCL if create else 0), 0o600)
        try:
            fcntl.flock(self.fd, (fcntl.LOCK_SH if read_only else fcntl.LOCK_EX) | fcntl.LOCK_NB)
            s = os.fstat(self.fd)
            if (not stat.S_ISREG(s.st_mode) or s.st_uid != os.getuid()
                    or stat.S_IMODE(s.st_mode) != 0o600 or s.st_nlink != 1 or s.st_size > 65536):
                raise ValueError('journal boundary')
            if create:
                self.expires_at = time.time() + ttl_seconds
                self._append('GENESIS', {'schema': _SCHEMA, 'scope': self.scope,
                                         'expires_at': self.expires_at})
            else:
                raw = os.pread(self.fd, 65537, 0)
                if not raw or not raw.endswith(b'\n'):
                    raise ValueError('missing or torn journal')
                if read_only:
                    after = os.fstat(self.fd)
                    if (hashlib.sha256(raw).hexdigest() != expected_sha256
                            or (s.st_size, s.st_mtime_ns, s.st_ctime_ns)
                            != (after.st_size, after.st_mtime_ns, after.st_ctime_ns)):
                        raise ValueError('sealed predecessor mismatch')
                    scope = json.loads(raw.splitlines()[0])['payload']['scope']
                    if (set(scope) != set(self.scope) or scope['provenance'] != provenance
                            or scope['actions'] != self.scope['actions']
                            or type(scope['max_observations']) is not int
                            or not 1 <= scope['max_observations'] <= 100
                            or type(scope['ttl_seconds']) is not int or not 1 <= scope['ttl_seconds'] <= 900):
                        raise ValueError('predecessor scope')
                    self.scope = scope
                for line in raw.splitlines():
                    row = json.loads(line)
                    base = {k: row[k] for k in ('seq', 'previous', 'kind', 'payload')}
                    if (set(row) != set(base) | {'sha256'} or row['seq'] != self.seq
                            or row['previous'] != self.previous or _sha(base) != row['sha256']
                            or _bytes(row) != line):
                        raise ValueError('journal chain')
                    self._apply(row['kind'], row['payload'])
                    self.seq += 1
                    self.size += len(line) + 1
                    self.previous = row['sha256']
            self.deadline = time.monotonic() + min(ttl_seconds, max(0, self.expires_at - time.time()))
        except BaseException:
            self.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def close(self):
        if self.fd is not None:
            fd, self.fd = self.fd, None
            os.close(fd)

    def _active(self):
        return (not self.read_only and not self.failed and self.fd is not None and time.time() < self.expires_at
                and time.monotonic() < self.deadline)

    def _append(self, kind, payload):
        if self.read_only:
            raise ValueError('read-only predecessor')
        row = {'seq': self.seq, 'previous': self.previous, 'kind': kind, 'payload': payload}
        row['sha256'] = _sha(row)
        raw = _bytes(row) + b'\n'
        if len(raw) > 8192 or self.size + len(raw) > 65536:
            raise ValueError('technical journal cap')
        if os.write(self.fd, raw) != len(raw):
            raise OSError('partial append retained')
        os.fsync(self.fd)  # durable record BEFORE memory advances or action runs
        self._apply(kind, payload)
        self.seq += 1
        self.size += len(raw)
        self.previous = row['sha256']

    def _forecast(self, root, action):
        state = self.states.get(action)
        return {'root': root, 'action': action, 'kind': 'INFERENCE',
                'mean_ms': state['inference']['mean_ms'] if state else None,
                'support_count': state['inference']['support_count'] if state else 0,
                'prior_artifact_id': state['id'] if state else '',
                'target': 'NEXT_EXECUTION_ENVELOPE_DURATION_MS',
                'standing': 'unadjudicated; applicability UNKNOWN'}

    def _project(self, receipt):
        return project_execution(receipt, provenance=self.scope['provenance'], actions=self.scope['actions'])

    def _outcome(self, p, at):
        forecast = self.pending[p['execution_root_id']]
        old = self.states.get(p['action'])
        roots = list(old['inference']['source_ids']) if old else []
        roots.append(p['execution_root_id'])
        total = (old['total_ms'] if old else 0) + p['duration_ms']
        inference = {'kind': 'INFERENCE', 'target': forecast['target'], 'action': p['action'],
                     'mean_ms': total / len(roots), 'support_count': len(roots),
                     'source_ids': roots, 'latest_projection_sha256': _sha(p),
                     'standing': 'unadjudicated', 'applicability': 'UNKNOWN'}
        artifact_id = 'technical-' + _sha(inference)
        revision = None
        if old:
            revision = build_revision(
                target_artifact_id=old['id'], target_content_hash=_sha(old['inference']),
                relation_to_target='qualifies', revision_origin='sensor_evidence',
                basis_artifact_ids=(p['execution_root_id'],), basis_content_hashes=(_sha(p),),
                actor=_PRODUCER, created_at=at,
                resolver=lambda key: old if key == old['id'] else p if key == p['execution_root_id'] else None,
            ).to_dict()
        result = {'projection': p, 'forecast': forecast, 'at': at,
                  'error_ms': None if forecast['mean_ms'] is None else p['duration_ms'] - forecast['mean_ms'],
                  'inference': inference, 'id': artifact_id, 'total_ms': total, 'revision': revision}
        if old and 'predecessor_sha256' in old:
            result['predecessor_sha256'] = old['predecessor_sha256']
            result['revision_history'] = old.get('revision_history', []) + ([old['revision']] if old['revision'] else [])
        return result

    def _apply(self, kind, payload):
        if self.seq == 0:
            if kind != 'GENESIS' or payload['schema'] != _SCHEMA or payload['scope'] != self.scope:
                raise ValueError('journal scope/genesis')
            if type(payload['expires_at']) not in (int, float) or not math.isfinite(payload['expires_at']):
                raise ValueError('expiry')
            self.expires_at = payload['expires_at']
        elif kind == 'FORECAST':
            root, action = payload['root'], payload['action']
            if (root in self.seen or action not in self.scope['actions']
                    or not _ROOT.fullmatch(root) or payload != self._forecast(root, action)
                    or self.count + len(self.pending) >= self.scope['max_observations']):
                raise ValueError('forecast replay')
            self.pending[root] = payload
            self.seen.add(root)
        elif kind == 'OUTCOME':
            p = self._project(payload['projection'])
            if p['execution_root_id'] not in self.pending or self._outcome(p, payload['at']) != payload:
                raise ValueError('outcome replay')
            if self.pending[p['execution_root_id']]['action'] != p['action']:
                raise ValueError('action binding')
            self.states[p['action']] = payload
            del self.pending[p['execution_root_id']]
            self.count += 1
        elif kind == 'EVIDENCE_USE':
            self._apply_reference(payload)
        elif kind == 'SUCCESSOR' and self.seq == 1:
            # The owner-pinned predecessor was verified before construction.
            # Embedded content-light state makes the NEW journal portable;
            # reopening never discovers or reads the predecessor path.
            if (set(payload) != {'predecessor_sha256', 'predecessor_chain_sha256',
                                 'predecessor_expires_at', 'at', 'states'}
                    or not re.fullmatch('[0-9a-f]{64}', payload['predecessor_sha256'])
                    or not re.fullmatch('[0-9a-f]{64}', payload['predecessor_chain_sha256'])
                    or not payload['states'] or set(payload['states']) - set(self.scope['actions'])):
                raise ValueError('successor shape')
            for action, old in payload['states'].items():
                p = self._project(old['projection'])
                inf = old['inference']
                roots = inf['source_ids']
                if (old['id'] != 'technical-' + _sha(inf) or inf['action'] != action
                        or not 1 <= len(roots) <= 100 or len(set(roots)) != len(roots)
                        or any(not _ROOT.fullmatch(root) for root in roots)
                        or p['execution_root_id'] not in roots
                        or inf['support_count'] != len(roots)
                        or type(old['total_ms']) is not int or old['total_ms'] < 0
                        or inf['mean_ms'] != old['total_ms'] / len(roots)
                        or inf['latest_projection_sha256'] != _sha(p)
                        or inf['standing'] != 'unadjudicated' or inf['applicability'] != 'UNKNOWN'):
                    raise ValueError('successor source/root integrity')
                derived = json.loads(_bytes(old))
                derived['inference'].update(predecessor_artifact_id=old['id'],
                                            predecessor_journal_sha256=payload['predecessor_sha256'])
                derived['id'] = 'technical-' + _sha(derived['inference'])
                derived['predecessor_sha256'] = payload['predecessor_sha256']
                derived['revision_history'] = old.get('revision_history', []) + ([old['revision']] if old['revision'] else [])
                derived['at'] = payload['at']
                derived['revision'] = build_revision(
                    target_artifact_id=old['id'], target_content_hash=_sha(inf),
                    relation_to_target='qualifies', revision_origin='other',
                    basis_artifact_ids=(old['id'],), basis_content_hashes=(_sha(inf),),
                    actor=_PRODUCER, created_at=payload['at'],
                    resolver=lambda key, state=old: state if key == state['id'] else None,
                ).to_dict()
                self.states[action] = derived
                self.seen.update(roots)  # inherited roots cannot become new observations
        else:
            raise ValueError('unknown event')

    def prepare(self, root, action):
        with self.lock:
            if (not self._active() or not isinstance(root, str) or not _ROOT.fullmatch(root)
                    or action not in self.scope['actions'] or root in self.seen
                    or len(self.states.get(action, {}).get('inference', {}).get('source_ids', [])) >= 100
                    or self.count + len(self.pending) >= self.scope['max_observations']):
                return None
            forecast = self._forecast(root, action)
            try:
                self._append('FORECAST', forecast)
                return json.loads(_bytes(forecast))
            except Exception:
                self.failed = True
                return None

    def observe(self, receipt, *, persisted):
        with self.lock:
            if not self._active() or persisted is not True:
                return False
            try:
                p = self._project(receipt)
                forecast = self.pending.get(p['execution_root_id'])
                if not forecast or forecast['action'] != p['action']:
                    return False
            except (ValueError, TypeError, AttributeError):
                return False
            try:
                at = datetime.now(timezone.utc).isoformat()
                self._append('OUTCOME', self._outcome(p, at))
                if p['execution_completed']:
                    for event in tuple(self._offers.values()):
                        if (event['stage'] == 'ACTION_SUBMITTED'
                                and event['execution_root_id'] == p['execution_root_id']):
                            self._append('EVIDENCE_USE', dict(event, stage='ACTION_COMPLETED'))
                return True
            except Exception:
                self.failed = True
                return False

    def planner_packet(self):
        with self.lock:
            if not self._active() or not self.states:
                return ''
            items = []
            for action in sorted(self.states):
                state = self.states[action]
                inference = dict(state['inference'])
                roots = inference['source_ids']
                inference['source_ids'] = roots[-8:]
                omitted = len(roots) - len(inference['source_ids'])
                projection = {'inference': inference, 'source_ids_omitted': omitted,
                              'source_artifact_sha256': _sha(state['inference'])}
                envelope = build_delivered_candidate(
                    artifact_id=state['id'], content_sha256=_sha(projection),
                    original_producer=_PRODUCER, provenance_source='technical_inference',
                    source_type='technical_prediction', trust_tier='untrusted',
                    authoritative_root_ids=inference['source_ids'],
                    root_coverage='partial' if omitted else 'scope_only',
                    has_revision_ancestry=state['revision'] is not None,
                    revision_envelope=state.get('revision_history', []) + ([state['revision']] if state['revision'] else []),
                    promotion_status='unadjudicated',
                    context_envelope=build_context_envelope(produced_at=state['at'], producer=_PRODUCER),
                    delivery_reason='prospective_native_action_duration; INFERENCE_NOT_OBSERVATION',
                )
                items.append({'technical_projection': projection, 'envelope': envelope})
            header = '[TECHNICAL EXPERIENCE: INFERENCE; no action preference]'
            text = header + '\n' + _bytes(items).decode()
            return text if len(text.encode()) <= 8192 else '[TECHNICAL EXPERIENCE OMITTED: packet exceeds 8192 bytes]'

    @classmethod
    def successor(cls, path, *, predecessor_path, predecessor_sha256, provenance, actions, **options):
        """Explicit opt-in only: sealed read-only predecessor -> exclusively NEW scope.

        This is mechanical inheritance, not a new observation or an assertion
        of current applicability. The old TTL is retained as lineage metadata;
        only the newly constructed scope receives a new bounded TTL.
        """
        if {'create', 'read_only', 'expected_sha256'} & set(options):
            raise ValueError('successor requires exclusive new destination')
        with cls(predecessor_path, provenance=provenance, actions=actions, create=False,
                 read_only=True, expected_sha256=predecessor_sha256) as old:
            if not old.states or old.pending:
                raise ValueError('predecessor lacks closed evidence')
            payload = {'predecessor_sha256': predecessor_sha256,
                       'predecessor_chain_sha256': old.previous, 'predecessor_expires_at': old.expires_at,
                       'at': datetime.now(timezone.utc).isoformat(), 'states': old.states}
            new = cls(path, provenance=provenance, actions=actions, **options)
            try:
                new._append('SUCCESSOR', payload)
                return new
            except BaseException:
                new.close()  # preserve partial new evidence, never repair/delete/retry
                raise

    def _apply_reference(self, event):
        """Closed audit transitions, replayed independently of inference updates."""
        if (set(event) != {'stage', 'offer_id', 'artifact_id', 'content_sha256', 'execution_root_id',
                          'packet_sha256', 'pass_id', 'wire_status'}
                or not isinstance(event['offer_id'], str)
                or not re.fullmatch('[0-9a-f]{32}', event['offer_id'])
                or not isinstance(event['content_sha256'], str)
                or not re.fullmatch('[0-9a-f]{64}', event['content_sha256'])
                or not re.fullmatch('[0-9a-f]{64}', event['packet_sha256'])
                or not isinstance(event['pass_id'], str)
                or (event['pass_id'] and not re.fullmatch('ip_[0-9a-f]{16}', event['pass_id']))
                or event['wire_status'] not in {'UNKNOWN', 'WIRE_FRAME'}):
            raise ValueError('reference shape')
        previous = self._offers.get(event['offer_id'])
        stage = event['stage']
        if stage == 'OFFERED':
            state = self.states.get('read_file')
            if (previous or len(self._offers) >= 100 or not state
                    or event['artifact_id'] != state['id'] or event['execution_root_id'] != ''
                    or event['pass_id'] or event['wire_status'] != 'UNKNOWN'):
                raise ValueError('reference offer')
            inference = dict(state['inference'])
            roots = inference['source_ids']
            inference['source_ids'] = roots[-8:]
            projection = {'inference': inference, 'source_ids_omitted': max(0, len(roots) - 8),
                          'source_artifact_sha256': _sha(state['inference'])}
            if event['content_sha256'] != _sha(projection):
                raise ValueError('reference content')
        else:
            expected = {'MODEL_REFERENCED': 'OFFERED', 'UNVERIFIED_REFERENCE': 'OFFERED', 'NO_REFERENCE': 'OFFERED',
                        'INVALID_REFERENCE': 'OFFERED', 'ACTION_SUBMITTED': 'MODEL_REFERENCED',
                        'ACTION_COMPLETED': 'ACTION_SUBMITTED'}
            if not previous or previous['stage'] != expected.get(stage):
                raise ValueError('reference order')
            if any(event[k] != previous[k] for k in ('offer_id', 'artifact_id', 'content_sha256', 'packet_sha256')):
                raise ValueError('reference binding')
            if (stage in {'ACTION_SUBMITTED', 'ACTION_COMPLETED'}
                    and any(event[k] != previous[k] for k in ('pass_id', 'wire_status'))):
                raise ValueError('response binding')
            if (stage != 'ACTION_COMPLETED'
                    and self.states['read_file']['id'] != event['artifact_id']):
                raise ValueError('superseded reference')
            root = event['execution_root_id']
            if stage == 'ACTION_SUBMITTED':
                if (not isinstance(root, str) or not _ROOT.fullmatch(root)
                        or any(e['execution_root_id'] == root for e in self._offers.values())):
                    raise ValueError('reference root')
            elif root != previous['execution_root_id']:
                raise ValueError('reference root changed')
            if stage == 'ACTION_COMPLETED':
                p = self.states['read_file']['projection']
                if p['execution_root_id'] != root or p['execution_completed'] is not True:
                    raise ValueError('reference completion')
        self._offers[event['offer_id']] = dict(event)
        if stage == 'OFFERED':
            self._current_offer_id = event['offer_id']
        self.reference_events.append(dict(event))

    def reference_offer(self, packet):
        """Caller-local capability; no discovery, global current offer, or model authority.

        OFFERED means this packet entered the native planner construction seam,
        not independently attested provider delivery or model attention.
        """
        with self.lock:
            if (not self.record_references or not self._active() or not self.states
                    or len(self._offers) >= 100):
                return None
            if not packet or packet != self.planner_packet():
                return None
            try:
                envelope = json.loads(packet.rsplit('\n', 1)[1])[0]['envelope']
                offer_id = secrets.token_hex(16)
                label = 'T1'
                packet = (packet + '\nTechnical frame: ' + offer_id +
                          '\nOptional separate reply line EVIDENCE_CITATION: [' + label +
                          '] refers only to artifact ' + envelope['artifact_id'] +
                          '. Omit freely; citation is not causal influence or endorsement. '
                          'Never put citations in tool parameters.')
                if len(packet.encode()) > 8192:
                    return None
                event = {'stage': 'OFFERED', 'offer_id': offer_id,
                         'artifact_id': envelope['artifact_id'],
                         'content_sha256': envelope['content_sha256'], 'execution_root_id': '',
                         'packet_sha256': hashlib.sha256(packet.encode()).hexdigest(),
                         'pass_id': '', 'wire_status': 'UNKNOWN'}
                self._append('EVIDENCE_USE', event)
                return _ReferenceOffer(self, event, packet, label)
            except Exception:
                self.failed = True
                return None


class _ReferenceOffer:
    """One planning iteration, one optional citation, one submitted read root."""
    def __init__(self, organ, event, packet, label):
        self.organ, self.event = organ, dict(event)
        self.offer_id = event['offer_id']
        self.packet, self.label = packet, label

    def _advance(self, stage, *, root='', pass_id=None, wire_status=None):
        o = self.organ
        if (not o._active() or not o.record_references
                or o._current_offer_id != self.offer_id
                or o.states.get('read_file', {}).get('id') != self.event['artifact_id']):
            return False
        try:
            event = dict(self.event, stage=stage, execution_root_id=root)
            if pass_id is not None:
                event.update(pass_id=pass_id, wire_status=wire_status)
            o._append('EVIDENCE_USE', event)
            self.event = event
            return True
        except Exception:
            o.failed = True
            return False

    def observe_reply(self, text, pass_id):
        """Read only the explicit separate citation line in-process; retain no text."""
        from core.cognition.cognitive_ancestry import declared_wire_witness
        with self.organ.lock:
            if self.event['stage'] != 'OFFERED' or not isinstance(text, str):
                return 'UNKNOWN'
            lines = [line.strip() for line in text.splitlines()
                     if line.strip().startswith('EVIDENCE_CITATION:')]
            valid = ['EVIDENCE_CITATION: [' + self.label + ']']
            pass_id = pass_id if isinstance(pass_id, str) and re.fullmatch('ip_[0-9a-f]{16}', pass_id) else ''
            wire = bool(pass_id) and declared_wire_witness(pass_id, 'technical_experience', self.event['packet_sha256'])
            stage = (('MODEL_REFERENCED' if wire else 'UNVERIFIED_REFERENCE') if lines == valid
                     else 'INVALID_REFERENCE' if lines else 'NO_REFERENCE')
            return stage if self._advance(stage, pass_id=pass_id,
                                         wire_status='WIRE_FRAME' if wire else 'UNKNOWN') else 'UNKNOWN'

    def submit(self, root, action):
        with self.organ.lock:
            if self.event['stage'] != 'MODEL_REFERENCED' or action != 'read_file':
                return False
            return self._advance('ACTION_SUBMITTED', root=root)
