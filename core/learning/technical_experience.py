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


class TechnicalExperience:
    """One explicit portable journal, one writer, finite prospective scope.

    Only the host may construct/attach this object. Constructors never discover
    stores or create parent directories. Reopen accepts only this exact scope;
    there is no backfill, tail truncation, automatic retry or model proposal API.
    """
    def __init__(self, path, *, provenance, actions, max_observations=100,
                 ttl_seconds=300, create=True):
        self.fd = None
        self.failed = False
        self.lock = threading.RLock()
        self.path = Path(path)
        self.states, self.pending, self.seen = {}, {}, set()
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
        flags = os.O_RDWR | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK
        self.fd = os.open(self.path, flags | (os.O_CREAT | os.O_EXCL if create else 0), 0o600)
        try:
            fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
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
        return (not self.failed and self.fd is not None and time.time() < self.expires_at
                and time.monotonic() < self.deadline)

    def _append(self, kind, payload):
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
        keys = ('schema_version', 'execution_root_id', 'provenance_class', 'action',
                'authority_decision', 'execution_started', 'execution_completed',
                'result_status', 'duration_ms', 'started_at', 'ended_at')
        p = {k: receipt.get(k) for k in keys}
        if (p['schema_version'] != 'execution-receipt-v1'
                or p['provenance_class'] != self.scope['provenance']
                or not isinstance(p['execution_root_id'], str)
                or not _ROOT.fullmatch(p['execution_root_id'])
                or p['action'] not in self.scope['actions']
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
        return {'projection': p, 'forecast': forecast, 'at': at,
                'error_ms': None if forecast['mean_ms'] is None else p['duration_ms'] - forecast['mean_ms'],
                'inference': inference, 'id': artifact_id, 'total_ms': total, 'revision': revision}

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
        else:
            raise ValueError('unknown event')

    def prepare(self, root, action):
        with self.lock:
            if (not self._active() or not isinstance(root, str) or not _ROOT.fullmatch(root)
                    or action not in self.scope['actions'] or root in self.seen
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
                    revision_envelope=[state['revision']] if state['revision'] else [],
                    promotion_status='unadjudicated',
                    context_envelope=build_context_envelope(produced_at=state['at'], producer=_PRODUCER),
                    delivery_reason='prospective_native_action_duration; INFERENCE_NOT_OBSERVATION',
                )
                items.append({'technical_projection': projection, 'envelope': envelope})
            text = '[TECHNICAL EXPERIENCE: INFERENCE; no action preference]\n' + _bytes(items).decode()
            return text if len(text.encode()) <= 8192 else '[TECHNICAL EXPERIENCE OMITTED: packet exceeds 8192 bytes]'
