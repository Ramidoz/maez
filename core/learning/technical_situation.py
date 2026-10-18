"""Default-OFF, prospective ordinary main-cycle timing evidence.

Target: CPU/RAM acquisition-completion to next valid CPU/RAM acquisition-
completion, NOT time remaining from forecast sealing. Both future sensor calls
must start after the prior FORECAST fsync has returned. Invalid intervening
attempts censor that forecast explicitly; restart breaks lag continuity.

No historical discovery, model, action, private snapshot, semantic state label
or renewal. Five bounded numeric features, normalized online least-mean-square
updates; acquired coefficients are restored verbatim, without batch refitting.
Append/fsync-before-apply follows technical_experience's journal contract.
Local hashes attest ordering/integrity, not independent hardware authenticity.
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

AUTHORITY_PATH = Path('/home/rohit/maez-technical-situation-001/OWNER_CONFIG.json')
SCHEMA = 'main_cycle_technical_situation.v1'
PRODUCER = 'core.memory.perception.main_cycle.cpu_ram.v1'
TARGET = 'acquisition_to_acquisition_seconds'
JOURNAL_CAP = 61440  # config <=4096; combined persistence <=64KiB
ROW_CAP = 500
# Conservative bounds for the closed generated schemas. Reserve before SAMPLE
# rather than speculatively learning from an unpersisted observation for sizing.
RESOLUTION_RESERVE = 4096
FORECAST_RESERVE = 1024
STOP_RESERVE = 768
_ID = re.compile('[0-9a-f]{64}\\Z')
_CONFIG_KEYS = {'schema', 'enabled', 'journal_path', 'issued_at', 'not_after',
                'issued_mono', 'deadline_mono', 'ttl_seconds', 'max_observations'}


def _bytes(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def _sha(value):
    return hashlib.sha256(_bytes(value)).hexdigest()


def _finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def _ordinary_context():
    try:
        from core.actions.execution_identity import provenance_class
        from core.learning.technical_trial import current
        return provenance_class() == 'ordinary_life' and current() is None
    except Exception:
        return False


def _read_config():
    p = AUTHORITY_PATH
    if any(q.is_symlink() for q in (p, *p.parents)):
        raise ValueError('symlink')
    s = p.parent.stat()
    if s.st_uid != os.getuid() or stat.S_IMODE(s.st_mode) != 0o700:
        raise ValueError('owner directory')
    fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    try:
        s = os.fstat(fd)
        if (not stat.S_ISREG(s.st_mode) or s.st_uid != os.getuid()
                or stat.S_IMODE(s.st_mode) != 0o600 or s.st_nlink != 1 or s.st_size > 4096):
            raise ValueError('config boundary')
        raw = os.read(fd, 4097)
        if len(raw) > 4096:
            raise ValueError('config cap')
        return json.loads(raw)
    finally:
        os.close(fd)


def _validate_config(c):
    if (not isinstance(c, dict) or set(c) != _CONFIG_KEYS or c['schema'] != SCHEMA
            or type(c['enabled']) is not bool
            or c['journal_path'] != str(AUTHORITY_PATH.parent/'journal.jsonl')
            or type(c['ttl_seconds']) is not int or not 1 <= c['ttl_seconds'] <= 900
            or type(c['max_observations']) is not int or not 1 <= c['max_observations'] <= 100
            or any(not _finite(c[k]) for k in ('issued_at', 'not_after', 'issued_mono', 'deadline_mono'))
            or not 0 < c['not_after'] - c['issued_at'] <= c['ttl_seconds']
            or not 0 < c['deadline_mono'] - c['issued_mono'] <= c['ttl_seconds']):
        raise ValueError('typed bounded scope')


def initial_state():
    return {'weights': [0.] * 5, 'n': 0, 'scored': 0, 'sse': 0.}


def expected_seconds(state, features):
    if not state['n']:
        return None
    return round(min(900., max(0., 60. * sum(a*b for a, b in zip(state['weights'], features, strict=True)))), 9)


def updated_state(state, features, actual_seconds, forecast_seconds):
    """One normalized LMS update, O(5), no chosen semantics or nonzero forcing.

    Features: intercept, CPU/100, RAM/100, preceding known gap/60,
    gap-known bit. Seconds/60 is a unit scaling, not a prior expected cadence.
    Predictions clip to this authority's maximum possible 900-second horizon.
    Error history scores only numerical pre-outcome forecasts, never UNKNOWN.
    """
    estimate = sum(a*b for a, b in zip(state['weights'], features, strict=True))
    gain = (actual_seconds/60. - estimate) / (1. + sum(x*x for x in features))
    return {'weights': [round(w + gain*x, 12) for w, x in zip(state['weights'], features, strict=True)],
            'n': state['n'] + 1, 'scored': state['scored'] + int(forecast_seconds is not None),
            'sse': round(state['sse'] + (0. if forecast_seconds is None
                                       else (actual_seconds-forecast_seconds)**2), 9)}


class TechnicalSituation:
    """One writer, explicit scope only; every retained transition follows fsync."""
    def __init__(self, config):
        _validate_config(config)
        if not config['enabled']:
            raise ValueError('disabled')
        self.config = config
        self.fd = None
        self.closed = self.failed = False
        self.capacity_stopped = False
        self.lock = threading.RLock()
        self.seq = self.size = self.count = self.attempts = 0
        self.previous = '0' * 64
        self.state = initial_state()
        self.pending = self.latest = self.awaiting = self.revision = self.frame = None
        self.lag = None
        self.roots = []
        self.epoch = None
        self.source_seq = 0
        self.sealed_mono = None
        self.path = Path(config['journal_path'])
        if any(q.is_symlink() for q in self.path.parents):
            raise ValueError('symlink ancestor')
        parent = self.path.parent.stat()
        if parent.st_uid != os.getuid() or stat.S_IMODE(parent.st_mode) != 0o700:
            raise ValueError('owner directory')
        create = not os.path.lexists(self.path)
        self.fd = os.open(self.path, os.O_RDWR | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK
                          | os.O_CLOEXEC | (os.O_CREAT | os.O_EXCL if create else 0), 0o600)
        try:
            fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            s = os.fstat(self.fd)
            if (not stat.S_ISREG(s.st_mode) or s.st_uid != os.getuid()
                    or stat.S_IMODE(s.st_mode) != 0o600 or s.st_nlink != 1 or s.st_size > JOURNAL_CAP):
                raise ValueError('journal boundary')
            if create:
                self._append('GENESIS', {'schema': SCHEMA, 'authority_sha256': _sha(config),
                                         'target': TARGET, 'producer': PRODUCER})
            else:
                raw = os.pread(self.fd, JOURNAL_CAP+1, 0)
                if not raw or not raw.endswith(b'\n'):
                    raise ValueError('torn journal')
                for line in raw[:-1].split(b'\n'):
                    row = json.loads(line)
                    if (set(row) != {'seq', 'previous', 'kind', 'payload', 'sha256'}
                            or _bytes(row) != line
                            or row['seq'] != self.seq + 1 or row['previous'] != self.previous
                            or row['sha256'] != _sha({k: v for k, v in row.items() if k != 'sha256'})):
                        raise ValueError('journal chain')
                    self._apply(row['kind'], row['payload'], row['sha256'])
                    self.seq, self.previous = row['seq'], row['sha256']
                    self.size += len(line) + 1
                    if row['kind'] == 'SAMPLE' and (row['payload']['received_mono'] > time.monotonic()
                                                    or row['payload']['received_at'] > time.time()):
                        raise ValueError('future source on reopen')
                self.size = len(raw)
            if not self._active():
                raise ValueError('expired scope')
            self._append('SESSION', {'epoch': secrets.token_hex(32), 'unresolved': self._pending_id()})
        except BaseException:
            self.close()
            raise

    def close(self):
        with self.lock:
            self.closed = True
            if self.fd is not None:
                os.close(self.fd)
                self.fd = None

    def _active(self):
        c = self.config
        return (not self.closed and not self.failed and not self.capacity_stopped and _ordinary_context()
                and c['issued_at'] <= time.time() < c['not_after']
                and c['issued_mono'] <= time.monotonic() < c['deadline_mono'])

    def _pending_id(self):
        return self.pending['id'] if self.pending else None

    def _encoded_row(self, kind, payload):
        row = dict(seq=self.seq+1, previous=self.previous, kind=kind, payload=payload)
        digest = _sha(row)
        raw = _bytes(dict(row, sha256=digest)) + b'\n'
        return digest, raw

    def _append(self, kind, payload):
        if not self._active() or self.seq >= ROW_CAP:
            raise ValueError('row cap')
        digest, raw = self._encoded_row(kind, payload)
        limit = {'RESOLUTION': RESOLUTION_RESERVE, 'FORECAST': FORECAST_RESERVE,
                 'CAPACITY_STOP': STOP_RESERVE}.get(kind, JOURNAL_CAP)
        if len(raw) > limit:
            raise ValueError('closed row bound')
        if self.size + len(raw) > JOURNAL_CAP:
            raise ValueError('byte cap')
        if os.write(self.fd, raw) != len(raw):
            raise OSError('short append')
        os.fsync(self.fd)
        if not self._active():
            raise ValueError('expired during persistence')
        self._apply(kind, payload, digest)
        self.seq += 1
        self.size += len(raw)
        self.previous = digest
        return digest

    def _reserve_frame(self, sample):
        """Refuse before SAMPLE unless the entire bundle and stop headroom fit.

        Only serialization is done here; no learned update is computed. The
        existing single-writer lock excludes interleaving between these rows.
        IO/expiry faults may still leave partial evidence; there is no rollback.
        """
        required_rows = 2 + int(self.pending is not None) + 1  # plus one stop slot
        required_bytes = (len(self._encoded_row('SAMPLE', sample)[1]) + FORECAST_RESERVE
                          + (RESOLUTION_RESERVE if self.pending is not None else 0) + STOP_RESERVE)
        resource = ('ROWS' if self.seq + required_rows > ROW_CAP else
                    'BYTES' if self.size + required_bytes > JOURNAL_CAP else None)
        if resource is None:
            return True
        try:
            self._append('CAPACITY_STOP', dict(resource=resource, unresolved=self._pending_id(),
                         required_rows=required_rows, required_bytes=required_bytes, observations=self.count))
        except Exception:
            self.failed = True  # preserve an old near-full/torn/IO-failed journal unchanged
        finally:
            self.capacity_stopped = True
            self.close()
        return False

    def _features(self):
        s = self.awaiting
        return [1., s['cpu_percent']/100., s['ram_percent']/100.,
                self.lag/60. if self.lag is not None else 0., float(self.lag is not None)]

    def _apply(self, kind, p, digest):
        """Closed content-free replay; only persisted model state is installed."""
        if getattr(self, 'capacity_stopped', False):
            raise ValueError('record after capacity stop')
        if self.seq == 0 and kind != 'GENESIS':
            raise ValueError('missing genesis')
        if kind == 'GENESIS':
            if self.seq or p != {'schema': SCHEMA, 'authority_sha256': _sha(self.config),
                                 'target': TARGET, 'producer': PRODUCER}:
                raise ValueError('scope mismatch')
        elif kind == 'CAPACITY_STOP':
            if (set(p) != {'resource', 'unresolved', 'required_rows', 'required_bytes', 'observations'}
                    or p['resource'] not in {'ROWS', 'BYTES'}
                    or p['unresolved'] != self._pending_id() or p['observations'] != self.count
                    or type(p['required_rows']) is not int
                    or p['required_rows'] != 3 + int(self.pending is not None)
                    or type(p['required_bytes']) is not int
                    or not 1 <= p['required_bytes'] - FORECAST_RESERVE - STOP_RESERVE
                           - (RESOLUTION_RESERVE if self.pending is not None else 0) <= 1024
                    or (p['resource'] == 'ROWS' and self.seq + p['required_rows'] <= ROW_CAP)
                    or (p['resource'] == 'BYTES' and self.size + p['required_bytes'] <= JOURNAL_CAP)):
                raise ValueError('capacity stop binding')
            self.capacity_stopped = True
        elif kind in {'SESSION', 'GAP'}:
            keys = {'epoch', 'unresolved'} if kind == 'SESSION' else {'statuses', 'unresolved'}
            if (set(p) != keys or p['unresolved'] != self._pending_id()
                    or (kind == 'SESSION' and not _ID.fullmatch(p['epoch']))
                    or (kind == 'GAP' and (not isinstance(p['statuses'], list) or len(p['statuses']) != 2
                                          or any(x not in {'SUCCESS', 'ERROR', 'NOT_CALLED', 'INVALID'}
                                                 for x in p['statuses'])))):
                raise ValueError('episode gap')
            if kind == 'SESSION':
                self.epoch, self.source_seq = p['epoch'], 0
            self.pending = self.latest = self.awaiting = None
            self.sealed_mono = self.lag = None
        elif kind == 'SAMPLE':
            keys = {'root', 'epoch', 'ordinal', 'producer', 'provenance', 'cpu_percent', 'ram_percent',
                    'statuses', 'start_mono', 'acquired_mono', 'received_mono', 'received_at'}
            if (set(p) != keys or self.awaiting is not None or p['epoch'] != self.epoch
                    or p['statuses'] != ['SUCCESS', 'SUCCESS']
                    or p['ordinal'] != self.source_seq+1 or p['producer'] != PRODUCER
                    or p['provenance'] != 'ordinary_life'
                    or p['root'] != _sha([self.epoch, p['ordinal'], PRODUCER])
                    or self.count >= self.config['max_observations']
                    or any(not _finite(p[k]) or not 0 <= p[k] <= 100 for k in ('cpu_percent', 'ram_percent'))
                    or any(not _finite(p[k]) for k in ('start_mono', 'acquired_mono', 'received_mono', 'received_at'))
                    or not self.config['issued_mono'] <= p['start_mono'] <= p['acquired_mono'] <= p['received_mono'] < self.config['deadline_mono']
                    or not self.config['issued_at'] <= p['received_at'] < self.config['not_after']
                    or (self.latest and p['start_mono'] <= self.latest['acquired_mono'])):
                raise ValueError('source projection')
            self.awaiting = dict(p)
            self.count += 1
            self.source_seq += 1
            self.roots = (self.roots + [p['root']])[-8:]
        elif kind == 'RESOLUTION':
            keys = {'forecast', 'roots', 'actual_seconds', 'error_seconds', 'sealed_mono',
                    'target_start_mono', 'state', 'revision'}
            old, sample = self.pending, self.awaiting
            if (set(p) != keys or old is None or sample is None or self.latest is None
                    or p['forecast'] != old['id']
                    or p['roots'] != [self.latest['root'], sample['root']]
                    or not _finite(p['sealed_mono']) or p['sealed_mono'] < self.latest['received_mono']
                    or p['target_start_mono'] != sample['start_mono']
                    or p['target_start_mono'] <= p['sealed_mono']
                    or p['actual_seconds'] != sample['acquired_mono'] - self.latest['acquired_mono']
                    or not 0 < p['actual_seconds'] <= 900
                    or p['error_seconds'] != (None if old['estimate_seconds'] is None else
                                             round(p['actual_seconds']-old['estimate_seconds'], 9))):
                raise ValueError('forecast chronology')
            state = p['state']
            if (set(state) != {'weights', 'n', 'scored', 'sse'} or state['n'] != self.state['n']+1
                    or state['scored'] != self.state['scored']+int(old['estimate_seconds'] is not None)
                    or not _finite(state['sse']) or state['sse'] < self.state['sse']
                    or not isinstance(state['weights'], list) or len(state['weights']) != 5
                    or any(not _finite(w) or abs(w) > 10000 for w in state['weights'])
                    or state != updated_state(self.state, old['features'], p['actual_seconds'], old['estimate_seconds'])
                    or p['revision'] != self._revision(old, sample)):
                raise ValueError('numeric revision')
            self.state = json.loads(_bytes(state))  # persisted coefficients, no refit
            self.revision = p['revision']
            self.lag = p['actual_seconds']
            self.pending = None
        elif kind == 'FORECAST':
            if (set(p) != {'source_root', 'features', 'estimate_seconds', 'target'}
                    or self.awaiting is None or self.pending is not None
                    or p['source_root'] != self.awaiting['root'] or p['target'] != TARGET
                    or p['features'] != self._features()
                    or p['estimate_seconds'] != expected_seconds(self.state, p['features'])):
                raise ValueError('prospective forecast')
            self.pending = dict(p, id=digest)
            self.latest, self.awaiting = self.awaiting, None
        else:
            raise ValueError('foreign record')

    def _revision(self, old, sample):
        at = datetime.fromtimestamp(sample['received_at'], timezone.utc).isoformat()
        return build_revision(target_artifact_id=old['id'], target_content_hash=_sha(old),
                              relation_to_target='qualifies', revision_origin='sensor_evidence',
                              basis_artifact_ids=(sample['root'],), basis_content_hashes=(_sha(sample),),
                              actor=PRODUCER, created_at=at,
                              resolver=lambda aid: old if aid == old['id'] else sample if aid == sample['root'] else None).to_dict()

    def begin(self):
        with self.lock:
            if (not self._active() or self.count >= self.config['max_observations']
                    or self.attempts >= 100):
                return None
            try:
                if self.frame is not None:
                    self._gap(['INVALID', 'INVALID'])
                self.attempts += 1
                self.frame = _Frame(self, time.monotonic())
                return self.frame
            except Exception:
                self.failed = True
                return None

    def _gap(self, statuses):
        self._append('GAP', {'statuses': statuses, 'unresolved': self._pending_id()})

    def _finish(self, frame, success):
        with self.lock:
            if frame is not self.frame:
                return None
            self.frame = None
            if not self._active():
                return None
            try:
                now, wall = time.monotonic(), time.time()
                statuses = [frame.values.get(k, ('NOT_CALLED',))[0] for k in ('cpu', 'ram')]
                valid = success is True and statuses == ['SUCCESS', 'SUCCESS'] and not frame.invalid
                if valid:
                    cpu, ram = frame.values['cpu'], frame.values['ram']
                    valid = (frame.began <= cpu[2] <= cpu[3] <= ram[2] <= ram[3] <= now
                             and now-frame.began <= 60
                             and (self.latest is None or cpu[2] > self.latest['acquired_mono'])
                             and (self.pending is None or (self.sealed_mono is not None
                                                          and cpu[2] > self.sealed_mono)))
                if not valid:
                    self._gap(['INVALID' if frame.invalid or x == 'SUCCESS'
                               else x for x in statuses])
                    return None
                sample = dict(root=_sha([self.epoch, self.source_seq+1, PRODUCER]), epoch=self.epoch,
                              ordinal=self.source_seq+1, producer=PRODUCER, provenance='ordinary_life',
                              statuses=['SUCCESS', 'SUCCESS'],
                              cpu_percent=cpu[1], ram_percent=ram[1], start_mono=cpu[2],
                              acquired_mono=ram[3], received_mono=now, received_at=wall)
                if not self._reserve_frame(sample):
                    return None
                # This source receipt is durable before any learned update is computed.
                self._append('SAMPLE', sample)
                if self.pending is not None:
                    old = self.pending
                    actual = sample['acquired_mono'] - self.latest['acquired_mono']
                    self._append('RESOLUTION', dict(
                        forecast=old['id'], roots=[self.latest['root'], sample['root']],
                        actual_seconds=actual,
                        error_seconds=None if old['estimate_seconds'] is None else round(actual-old['estimate_seconds'], 9),
                        sealed_mono=self.sealed_mono, target_start_mono=sample['start_mono'],
                        state=updated_state(self.state, old['features'], actual, old['estimate_seconds']),
                        revision=self._revision(old, sample)))
                features = self._features()
                self._append('FORECAST', dict(source_root=sample['root'], features=features,
                                             estimate_seconds=expected_seconds(self.state, features), target=TARGET))
                # Post-fsync seal time is live-only; a reopen censors the pending
                # forecast. A later resolution preserves this actual seal instant.
                self.sealed_mono = time.monotonic()
                return sample['root']
            except Exception:
                self.failed = True
                return None

    def packet(self, root):
        with self.lock:
            if (not self._active() or not self.latest or not self.pending or not self.state['n']
                    or root != self.latest['root'] or not 0 <= time.monotonic()-self.latest['acquired_mono'] <= 30):
                return ''
            try:
                projection = dict(kind='INFERENCE', target=TARGET, estimate_seconds=self.pending['estimate_seconds'],
                                  current_cpu_percent=self.latest['cpu_percent'], current_ram_percent=self.latest['ram_percent'],
                                  previous_gap_seconds=self.lag, resolved_intervals=self.state['n'],
                                  scored_forecasts=self.state['scored'],
                                  prequential_rmse_seconds=(round(math.sqrt(self.state['sse']/self.state['scored']), 6)
                                                           if self.state['scored'] else None),
                                  applicability='UNKNOWN', uncertainty='UNCALIBRATED',
                                  source_roots=self.roots, roots_omitted=max(0, self.count-len(self.roots)))
                envelope = build_delivered_candidate(
                    artifact_id=self.pending['id'], content_sha256=_sha(projection), original_producer=PRODUCER,
                    provenance_source='technical_inference', source_type='technical_prediction', trust_tier='untrusted',
                    authoritative_root_ids=self.roots, root_coverage='partial' if self.count > 8 else 'scope_only',
                    has_revision_ancestry=self.revision is not None,
                    revision_envelope=[self.revision] if self.revision else [], promotion_status='unadjudicated',
                    context_envelope=build_context_envelope(
                        produced_at=datetime.fromtimestamp(self.latest['received_at'], timezone.utc).isoformat(),
                        producer=PRODUCER, co_present_ids=((root, _sha(self.latest)),)),
                    delivery_reason='optional matching main-cycle timing inference')
                packet = ('INFERENCE: bounded observation-timing estimate; may be ignored. '
                          'Not a remaining-time countdown, instruction or demonstrated advantage.\n'
                          + _bytes({'inference': projection, 'envelope': envelope}).decode())
                return packet if len(packet.encode()) <= 4096 else ''
            except Exception:
                return ''


class _Frame:
    """Opaque live capability minted only around one native snapshot call."""
    def __init__(self, owner, began):
        self.owner, self.began = owner, began
        self.values = {}
        self.invalid = False

    def sensor(self, label, status, value, started, ended):
        if label not in {'cpu', 'ram'} or label in self.values:
            self.invalid = True
            return
        if (status not in {'SUCCESS', 'ERROR'} or not _finite(started) or not _finite(ended)
                or (status == 'SUCCESS' and (not _finite(value) or not 0 <= value <= 100))
                or (status == 'ERROR' and value is not None)):
            self.invalid = True
            self.values[label] = ('INVALID',)
            return
        self.values[label] = (status, value, started, ended)

    def finish(self, success):
        return self.owner._finish(self, success)


def bind_if_authorized(daemon):
    """No config -> no store/read/observer; never replaces an existing organ."""
    if not os.path.lexists(AUTHORITY_PATH):
        return 'OFF'
    organ = None
    try:
        c = _read_config()
        _validate_config(c)
        if not c['enabled']:
            return 'OFF'
        if (not _ordinary_context() or getattr(daemon, '_technical_situation', None) is not None
                or not c['issued_at'] <= time.time() < c['not_after']
                or not c['issued_mono'] <= time.monotonic() < c['deadline_mono']):
            return 'REFUSED'
        create = not os.path.lexists(c['journal_path'])
        organ = TechnicalSituation(c)
        daemon._technical_situation = organ
        return 'ARMED_NEW' if create else 'ARMED_REOPENED'
    except Exception:
        if organ is not None:
            organ.close()
        return 'REFUSED'
