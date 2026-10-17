"""Explicit owner opt-in for prospective ordinary read_file duration evidence.

No trial runner, private history, environment permission, renewal or migration.
Absent config is OFF. A future owner activation must provision this separate
0700 directory and 0600 config; this module never creates either. The existing
organ bounds one journal to 100 observations/64KiB/900s and retains its original
expiry on reopen. This is a bounded initial seam, not continuous learning.
"""
import json
import math
import os
from pathlib import Path
import stat
import threading
import time

AUTHORITY_PATH = Path('/home/rohit/maez-ordinary-technical-experience-001/OWNER_CONFIG.json')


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
    parent = p.parent.stat()
    if parent.st_uid != os.getuid() or stat.S_IMODE(parent.st_mode) != 0o700:
        raise ValueError('owner directory')
    fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    try:
        s = os.fstat(fd)
        if (not stat.S_ISREG(s.st_mode) or s.st_uid != os.getuid()
                or stat.S_IMODE(s.st_mode) != 0o600 or s.st_nlink != 1 or s.st_size > 4096):
            raise ValueError('owner config')
        raw = os.read(fd, 4097)
        if len(raw) > 4096:
            raise ValueError('config cap')
        return json.loads(raw)
    finally:
        os.close(fd)


class OrdinaryTechnicalExperience:
    """Adapter for the existing ActionEngine/planner injector; no authority role."""
    prepare_after_gates = True

    def __init__(self, organ, config):
        self.organ = organ
        self.not_after = config['not_after']
        self.deadline = min(config['deadline_mono'], organ.deadline)
        self.closed = False
        self.lock = threading.RLock()

    def close(self):
        with self.lock:
            self.closed = True
            self.organ.close()

    def _active(self):
        if self.closed:
            return False
        if time.time() >= self.not_after or time.monotonic() >= self.deadline:
            self.close()
            return False
        return _ordinary_context() and self.organ._active()

    def prepare(self, root, action):
        with self.lock:
            if not self._active() or action != 'read_file':
                return None
            try:
                return self.organ.prepare(root, action)
            except Exception:
                self.close()
                return None  # optional evidence never blocks/retries the action

    def observe(self, row, *, persisted):
        with self.lock:
            if (not self._active() or not isinstance(row, dict)
                    or row.get('execution_root_id') not in self.organ.pending):
                return False
            try:
                admitted = self.organ.observe(row, persisted=persisted)
            except Exception:
                admitted = False
            if not admitted:
                # The sealed forecast remains unanswered. Never erase it or
                # invent an outcome when receipt persistence/authority failed.
                self.close()
            return admitted

    def planner_packet(self):
        with self.lock:
            return self.organ.planner_packet() if self._active() else ''

    def reference_offer(self, packet):
        with self.lock:
            if not self._active():
                return None
            offer = self.organ.reference_offer(packet)
            return _OrdinaryOffer(self, offer) if offer is not None else None


class _OrdinaryOffer:
    """No callback use outside the same active ordinary scope or after expiry."""
    def __init__(self, owner, offer):
        self.owner, self.offer = owner, offer
        self.packet, self.label = offer.packet, offer.label

    def observe_reply(self, text, pass_id):
        with self.owner.lock:
            return self.offer.observe_reply(text, pass_id) if self.owner._active() else 'UNKNOWN'

    def submit(self, root, action):
        with self.owner.lock:
            return self.offer.submit(root, action) if self.owner._active() else False


def bind_if_authorized(daemon):
    """Called by native startup; no config means no journal or observer mutation.

    Existing observers are never replaced. Read only this new technical scope;
    there is no arbitrary journal path, predecessor import or renewal authority.
    Refusal changes neither action permissions nor ordinary service startup.
    """
    if not os.path.lexists(AUTHORITY_PATH):
        return 'OFF'
    organ = None
    try:
        if not _ordinary_context() or getattr(daemon.actions, 'technical_experience', None) is not None:
            return 'REFUSED'
        c = _read_config()
        keys = {'schema', 'enabled', 'journal_path', 'issued_at', 'not_after',
                'issued_mono', 'deadline_mono', 'ttl_seconds', 'max_observations', 'record_references'}
        if (not isinstance(c, dict) or set(c) != keys or c['schema'] != 'ordinary_technical_experience.v1'
                or type(c['enabled']) is not bool):
            raise ValueError('config schema')
        if not c['enabled']:
            return 'OFF'
        if (c['journal_path'] != str(AUTHORITY_PATH.parent / 'journal.jsonl')
                or type(c['ttl_seconds']) is not int or not 1 <= c['ttl_seconds'] <= 900
                or type(c['max_observations']) is not int or not 1 <= c['max_observations'] <= 100
                or type(c['record_references']) is not bool
                or any(type(c[k]) not in (int, float) or not math.isfinite(c[k])
                       for k in ('issued_at', 'not_after', 'issued_mono', 'deadline_mono'))
                or not c['issued_at'] <= time.time() < c['not_after']
                or not 0 < c['not_after'] - c['issued_at'] <= c['ttl_seconds']
                or not c['issued_mono'] <= time.monotonic() < c['deadline_mono']
                or not 0 < c['deadline_mono'] - c['issued_mono'] <= c['ttl_seconds']):
            raise ValueError('bounded technical scope')
        from core.learning.technical_experience import TechnicalExperience
        path = Path(c['journal_path'])
        create = not os.path.lexists(path)
        organ = TechnicalExperience(path, provenance='ordinary_life', actions=('read_file',),
                                    max_observations=c['max_observations'], ttl_seconds=c['ttl_seconds'],
                                    record_references=c['record_references'], create=create)
        observer = OrdinaryTechnicalExperience(organ, c)
        if not observer._active():
            observer.close()
            return 'REFUSED'
        daemon.actions.technical_experience = observer
        return 'ARMED_NEW' if create else 'ARMED_REOPENED'
    except Exception:
        if organ is not None:
            organ.close()
        return 'REFUSED'
