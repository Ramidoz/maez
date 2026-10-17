"""Default-OFF, host-only cooperative technical trial. No model-server stop claim.

No environment flags, imports with live effects, generic permission grants or
private-store discovery. OS same-UID attribution is not human authentication.
"""
from contextlib import contextmanager
import contextvars
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import stat
import threading
import time

from core.routing.cancellable_brain_call import BrainPreempted

_CURRENT = contextvars.ContextVar('maez_technical_trial', default=None)
CONTROL = Path('/home/rohit/maez-technical-trial-20261017-003')
FIXTURES = Path('/home/rohit/maez-technical-trial-fixtures-20261017-003')
CANONICAL = Path('/home/rohit/maez')
SOURCE_PATHS = frozenset({'core/learning/technical_trial.py', 'core/learning/technical_experience.py',
                         'core/actions/action_engine.py', 'core/brain/brain_loop.py',
                         'core/routing/brain_gateway.py', 'core/routing/llm_client.py',
                         'core/routing/cancellable_brain_call.py', 'daemon/maez_daemon.py'})
# Fresh future authority only. Old spent control/fixtures/journal are immutable.
SUCCESSOR_CONTROL = Path('/home/rohit/maez-technical-trial-20261017-004')
SUCCESSOR_FIXTURES = Path('/home/rohit/maez-technical-trial-fixtures-20261017-004')
ALLOWED_PREDECESSOR = Path('/home/rohit/maez-technical-trial-20261017-003/journal.jsonl')
ANCESTRY_SOURCES = ('core/cognition/cognitive_ancestry.py', 'core/infra/env_flags.py')
SUCCESSOR_SOURCE_PATHS = SOURCE_PATHS | set(ANCESTRY_SOURCES)
PRE_TOOL_EXIT_CODES = frozenset({'UNKNOWN', 'NO_ENGINE', 'CONVERSATIONAL_GATE',
    'DISPATCHER_NO_ACTION', 'ACTION_IMPORT_FAILED', 'PLANNER_STAGE_EXCEPTION',
    'DONE_TOKEN_NO_TOOL', 'PARSE_EXHAUSTED', 'PROPOSAL_SEEN', 'UNCLASSIFIED'})


class TrialRefused(BrainPreempted):
    pass


def successor_spec(approval):
    """Validate names/pins only; never stat/open the protected predecessor."""
    if approval.get('schema') != 'technical_trial_successor.v2':
        if any(key in approval for key in ('predecessor', 'record_references', 'observe_ancestry')):
            raise TrialRefused('successor authority schema required')
        return None
    spec = approval.get('predecessor')
    if (approval.get('record_references') is not True or approval.get('observe_ancestry') is not True
            or not isinstance(spec, dict)
            or set(spec) != {'path', 'sha256'} or spec['path'] != str(ALLOWED_PREDECESSOR)
            or not isinstance(spec['sha256'], str) or not re.fullmatch('[0-9a-f]{64}', spec['sha256'])):
        raise TrialRefused('specific technical predecessor authority required')
    return dict(spec)


def successor_authority_sha(approval):
    return hashlib.sha256(json.dumps({'predecessor': successor_spec(approval), 'record_references': True,
                                     'observe_ancestry': True},
                                    sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def ancestry_readiness(pins):
    """Daemon-only closed predicate; never a manifest assertion or flag setter.

    Both enabled() and its strict flag parser must be canonical pinned source.
    Unexpected identity/source/result/failure is unknown, never truthy coercion.
    """
    try:
        from core.cognition import cognitive_ancestry
        from core.infra import env_flags
        for name, module in zip(ANCESTRY_SOURCES, (cognitive_ancestry, env_flags), strict=True):
            source = CANONICAL / name
            if (any(p.is_symlink() for p in (source, *source.parents))
                    or Path(module.__file__).resolve() != source.resolve()
                    or hashlib.sha256(source.read_bytes()).hexdigest() != pins.get(name)):
                return None
        value = cognitive_ancestry.enabled()
        return value if type(value) is bool else None
    except Exception:
        return None


@contextmanager
def successor_episode(active):
    """Keep only this opt-in request's existing in-process wire witnesses.

    V2 authority explicitly opts into observation. No flag enablement,
    persistent-store read or ordinary episode change.
    """
    if not active:
        yield
        return
    from core.cognition.cognitive_ancestry import open_episode, close_episode, EPISODE_UNKNOWN
    token = open_episode(episode_id='technical_successor_' + os.urandom(8).hex(), episode_kind=EPISODE_UNKNOWN)
    try:
        yield
    finally:
        close_episode(token)


def current():
    return _CURRENT.get()


@contextmanager
def scoped(token):
    previous = _CURRENT.set(token)
    try:
        yield
    finally:
        _CURRENT.reset(previous)


def fixture_bytes(name):
    return f'Owner-approved engineer-authored technical fixture {name.upper()}.\n'.encode()


def secure_directory(path):
    path = Path(path)
    if (not path.is_absolute() or '..' in path.parts
            or any(p.is_symlink() for p in (path, *path.parents))):
        raise TrialRefused('directory boundary')
    s = path.stat()
    if s.st_uid != os.getuid() or stat.S_IMODE(s.st_mode) != 0o700:
        raise TrialRefused('owner 0700 directory required')


def read_control(path, cap=16384):
    secure_directory(path.parent)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    try:
        s = os.fstat(fd)
        if (not stat.S_ISREG(s.st_mode) or s.st_uid != os.getuid()
                or stat.S_IMODE(s.st_mode) != 0o600 or s.st_nlink != 1 or s.st_size > cap):
            raise TrialRefused('control boundary')
        data = os.read(fd, cap + 1)
        if len(data) > cap:
            raise TrialRefused('control cap')
        return data
    finally:
        os.close(fd)


def create_record(path, value):
    secure_directory(path.parent)
    raw = json.dumps(value, sort_keys=True, allow_nan=False).encode() + b'\n'
    if len(raw) > 16384:
        raise TrialRefused('record cap')
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        if os.write(fd, raw) != len(raw):
            raise TrialRefused('partial control record')
        os.fsync(fd)
    finally:
        os.close(fd)
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class Token:
    """One request, <=60s, five-second no-new-action margin, <=3 proposals.

    Checks prohibit new dispatch/open/read after the cutoff. Already-running
    kernel IO or remote prefill is not forcibly terminated by a Python token.
    """
    def __init__(self, fixtures, overall_deadline):
        self.fixtures = Path(fixtures)
        self.deadline = min(overall_deadline, time.monotonic() + 60)
        self.attempts = 0
        self.selected = None
        self.permit = False
        self.dispatch_used = False
        self.paths_used = set()
        self.cancel_failed = False
        self.packets_available = 0
        self.closed = False
        self._pre_tool_exit = 'UNKNOWN'

    @property
    def pre_tool_exit(self):
        return self._pre_tool_exit

    def record_pre_tool_exit(self, code):
        """First source-branch witness only; never text, motive or execution authority.

        May record during deadline unwind, without renewing a deadline or permit.
        """
        if (current() is not self or self.closed or self._pre_tool_exit != 'UNKNOWN'
                or type(code) is not str or code not in PRE_TOOL_EXIT_CODES or code == 'UNKNOWN'):
            return False
        self._pre_tool_exit = code
        return True

    def remaining(self):
        return self.deadline - 5 - time.monotonic()

    def check(self):
        if self.closed or self.remaining() <= 0:
            raise TrialRefused('trial cutoff')

    def proposal(self, action, params):
        self.check()
        self.selected, self.permit, self.dispatch_used = None, False, False
        if self.attempts >= 3:
            raise TrialRefused('three opportunities consumed')
        self.attempts += 1  # includes refusals and duplicates, never retried
        if (action != 'read_file' or not isinstance(params, dict)
                or set(params) - {'path', 'offset', 'limit'}
                or params.get('path') not in {str(self.fixtures / f'{n}.txt') for n in 'abc'}
                or type(params.get('offset', 0)) is not int or params.get('offset', 0) != 0
                or type(params.get('limit', 256)) is not int or not 1 <= params.get('limit', 256) <= 256):
            raise TrialRefused('fixture-only read refused')
        if params['path'] in self.paths_used:
            raise TrialRefused('fixture retry refused')
        self.paths_used.add(params['path'])
        self.selected = dict(params)

    def before_dispatch(self, action, params):
        self.check()
        if action != 'read_file' or self.selected is None or params != self.selected or self.dispatch_used:
            raise TrialRefused('no matching trial proposal')
        self.dispatch_used = True
        self.permit = True

    def read_text(self, path):
        self.check()
        if not self.permit or path != self.selected['path']:
            raise TrialRefused('no one-use fixture read permit')
        self.permit = False
        secure_directory(self.fixtures)
        self.check()
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
        try:
            s = os.fstat(fd)
            if (not stat.S_ISREG(s.st_mode) or s.st_nlink != 1 or s.st_uid != os.getuid()
                    or stat.S_IMODE(s.st_mode) != 0o600 or s.st_size > 256):
                raise TrialRefused('fixture boundary')
            self.check()
            raw = os.read(fd, 257)
            self.check()
            if raw != fixture_bytes(Path(path).stem):
                raise TrialRefused('fixture bytes changed')
            return raw.decode()
        finally:
            os.close(fd)

    def collect(self, call):
        self.check()
        fired = threading.Event()

        def cancel():
            fired.set()
            self.cancel_failed = call.cancel()  # True means timeout, not success

        timer = threading.Timer(min(20, self.remaining()), cancel)
        timer.daemon = True
        timer.start()
        try:
            result = call.collect()
            self.check()
            if fired.is_set():
                raise TrialRefused('call deadline cancelled')
            return result
        finally:
            timer.cancel()
            timer.join(2)
            if timer.is_alive() or self.cancel_failed:
                self.cancel_failed = True
                raise TrialRefused('cancellation not verified')


class Session:
    def __init__(self, approval, *, control=None, fixtures=None):
        self.approval = approval
        self.predecessor = successor_spec(approval)
        if self.predecessor is not None and (control != SUCCESSOR_CONTROL or fixtures != SUCCESSOR_FIXTURES):
            raise TrialRefused('new successor control/fixtures required')
        self.control, self.fixtures = control, fixtures
        self.deadline = min(approval['deadline_mono'], time.monotonic() + 300)
        self.used = False
        self.observer = None
        self.token = None
        self.ancestry_enabled = None  # set only by verified v2 binding; legacy never consults
        self.lock = threading.Lock()

    def _scoped_token(self):
        token = current()
        if token is None or self.token is None or token is not self.token or self.observer is None:
            return None
        token.check()
        if type(token.attempts) is not int or not 0 <= token.attempts <= 3:
            raise TrialRefused('observer ordinal scope')
        return token

    def prepare(self, root, action):
        token = self._scoped_token()
        if token is not None and token.attempts > 0:
            return self.observer.prepare(root, action)

    def observe(self, receipt, *, persisted):
        token = self._scoped_token()
        if token is not None and token.attempts > 0:
            return self.observer.observe(receipt, persisted=persisted)
        return False

    def planner_packet(self):
        token = self._scoped_token()
        if token is not None:
            packet = self.observer.planner_packet()
            token.packets_available += bool(packet)
            return packet
        return ''

    def reference_offer(self, packet):
        token = self._scoped_token()
        if token is None or self.predecessor is None:
            return None
        offer = self.observer.reference_offer(packet)
        return _ScopedReferenceOffer(self, token, offer) if offer is not None else None

    def run(self, daemon, data, remote, headers):
        if (remote != '127.0.0.1' or headers.get('Origin') or headers.get('Referer')
                or set(data) != {'technical_trial_nonce'}
                or not isinstance(data.get('technical_trial_nonce'), str)
                or not hmac.compare_digest(data['technical_trial_nonce'], self.approval['nonce'])):
            return {'status': 'REFUSED_CHANNEL'}, 403
        if not self.lock.acquire(blocking=False):
            return {'status': 'REFUSED_BUSY'}, 409
        try:
            if self.used:
                return {'status': 'REFUSED_SPENT'}, 409
            self.used = True
            if self.predecessor is not None and (self.ancestry_enabled is not True
                    or ancestry_readiness(self.approval['source_pins']) is not True):
                return {'status': 'REFUSED_ANCESTRY'}, 409  # before imports or any predecessor/journal IO
            control, fixtures = self.control or CONTROL, self.fixtures or FIXTURES
            create_record(control / 'REQUEST_SPENT.json', {'schema': 'technical_trial_request_spent.v1'})
            from core.learning.technical_experience import TechnicalExperience
            from core.actions.workspace_lease import request_scope
            from core.brain.brain_loop import run_brain_loop
            self.token = Token(fixtures, self.deadline)
            self.token.check()
            remaining = min(300, int(self.deadline - time.monotonic()))
            text = ('Owner-approved engineer-authored technical fixture trial. You may abstain with DONE. '
                    'If you choose to inspect the fixtures, use only read_file with path and limit<=256, '
                    'at most once each: ' + ', '.join(str(fixtures / f'{n}.txt') for n in 'abc') +
                    '. No other actions or recovery. These are supplied fixtures, not spontaneous experiences.')
            status = 'RETURNED'
            try:
                with scoped(self.token), request_scope(inspection=self.token), successor_episode(self.predecessor is not None):
                    self.token.check()
                    if self.predecessor is None:
                        self.observer = TechnicalExperience(control / 'journal.jsonl', provenance='ordinary_life',
                                                            actions=('read_file',), max_observations=3,
                                                            ttl_seconds=remaining)
                    else:
                        self.observer = TechnicalExperience.successor(
                            control / 'journal.jsonl', predecessor_path=Path(self.predecessor['path']),
                            predecessor_sha256=self.predecessor['sha256'], provenance='ordinary_life',
                            actions=('read_file',), max_observations=3, ttl_seconds=remaining,
                            record_references=True)
                    run_brain_loop(text, action_engine=daemon.actions,
                                   get_pipeline=daemon.telegram._get_pipeline,
                                   user_id='rohit', chat_id='technical_trial', surface='web',
                                   max_iters=3, return_structured=True)
            except Exception:
                status = 'REFUSED_OR_FAILED'  # never export exception/model/owner text
            result = {'status': status, 'attempts': self.token.attempts,
                      'observations': self.observer.count if self.observer is not None else 0,
                      'packets_available': self.token.packets_available,
                      'cancellation_unverified': self.token.cancel_failed,
                      'model_server_termination': 'UNVERIFIED',
                      'pre_tool_exit': self.token.pre_tool_exit}
            if self.predecessor is not None:
                events = self.observer.reference_events if self.observer is not None else []
                result['reference_counts'] = {stage: sum(e['stage'] == stage for e in events) for stage in (
                    'OFFERED', 'MODEL_REFERENCED', 'NO_REFERENCE', 'INVALID_REFERENCE',
                    'UNVERIFIED_REFERENCE', 'ACTION_SUBMITTED', 'ACTION_COMPLETED')}
                result['wire_verified_replies'] = sum(e['stage'] == 'MODEL_REFERENCED'
                                                      and e['wire_status'] == 'WIRE_FRAME' for e in events)
            create_record(control / 'RESULT.json', result)
            return result, 200
        except Exception:
            return {'status': 'PREPARATION_OR_RUNTIME_REFUSED'}, 409
        finally:
            if self.token:
                self.token.closed = True
            if self.observer:
                self.observer.close()
            self.lock.release()


class _ScopedReferenceOffer:
    """A retained capability cannot observe/submit outside its exact trial token."""
    def __init__(self, session, token, offer):
        self.session, self.token, self.offer = session, token, offer
        self.packet, self.label = offer.packet, offer.label

    def observe_reply(self, text, pass_id):
        if self.session._scoped_token() is not self.token:
            return 'UNKNOWN'
        return self.offer.observe_reply(text, pass_id)

    def submit(self, root, action):
        if self.session._scoped_token() is not self.token or self.token.attempts < 1:
            return False
        return self.offer.submit(root, action)


def bind_if_authorized(daemon):
    """Startup stays ordinary unless an exclusive fresh owner control exists."""
    successor = (SUCCESSOR_CONTROL / 'APPROVAL.json').exists()
    control, fixtures = (SUCCESSOR_CONTROL, SUCCESSOR_FIXTURES) if successor else (CONTROL, FIXTURES)
    if not (control / 'APPROVAL.json').exists():
        return 'OFF'
    try:
        approval = json.loads(read_control(control / 'APPROVAL.json'))
        keys = {'schema', 'nonce', 'issued_at', 'not_after', 'issued_mono', 'deadline_mono', 'source_pins'}
        if successor:
            keys |= {'predecessor', 'record_references', 'observe_ancestry'}
        if (set(approval) != keys
                or approval['schema'] != ('technical_trial_successor.v2' if successor else 'technical_trial_once.v1')
                or not isinstance(approval['nonce'], str) or len(approval['nonce']) != 64
                or type(approval['issued_at']) not in (float, int)
                or type(approval['not_after']) not in (float, int)
                or not approval['issued_at'] <= time.time() < approval['not_after']
                or not 0 < approval['not_after'] - approval['issued_at'] <= 300
                or type(approval['issued_mono']) not in (float, int)
                or type(approval['deadline_mono']) not in (float, int)
                or not approval['issued_mono'] <= time.monotonic() < approval['deadline_mono']
                or not 0 < approval['deadline_mono'] - approval['issued_mono'] <= 300):
            raise TrialRefused('approval scope')
        # Closed source set, not arbitrary approval-file read paths.
        if set(approval['source_pins']) != (SUCCESSOR_SOURCE_PATHS if successor else SOURCE_PATHS):
            raise TrialRefused('source pin set')
        for path, digest in approval['source_pins'].items():
            source = CANONICAL / path
            if any(p.is_symlink() for p in (source, *source.parents)):
                raise TrialRefused('source symlink')
            if hashlib.sha256(source.read_bytes()).hexdigest() != digest:
                raise TrialRefused('source drift')
        secure_directory(fixtures)
        session = Session(approval, control=control, fixtures=fixtures) if successor else Session(approval)
        if successor and any((control / name).exists() or (control / name).is_symlink() for name in (
                'BIND_SPENT.json', 'BOUND.json', 'REQUEST_SPENT.json', 'RESULT.json', 'journal.jsonl')):
            raise TrialRefused('new unused successor state required')
        create_record(control / 'BIND_SPENT.json', {'schema': 'technical_trial_bind_spent.v1'})
        bound = {'status': 'ARMED_NO_JOURNAL', 'source_pins': approval['source_pins']}
        if successor:
            bound['successor_authority_sha256'] = successor_authority_sha(approval)
            session.ancestry_enabled = ancestry_readiness(approval['source_pins'])
            bound['ancestry_enabled'] = session.ancestry_enabled
            bound['ancestry_source_pins'] = {name: approval['source_pins'][name] for name in ANCESTRY_SOURCES}
            if session.ancestry_enabled is not True:
                bound['status'] = 'REFUSED_ANCESTRY'
        create_record(control / 'BOUND.json', bound)
        if successor and session.ancestry_enabled is not True:
            return 'REFUSED'  # service startup stays ordinary; no observer/nonce route attached
        daemon._technical_trial_session = session
        daemon.actions.technical_experience = session
        return 'ARMED'
    except Exception:
        return 'REFUSED'  # no startup failure or automatic service action
