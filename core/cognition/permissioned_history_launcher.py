"""Owner-supervised one-shot activation seam for the optional technical-history organ. Inert by default.

Called once from daemon main() after MaezDaemon() is constructed. It does nothing unless the owner has
created AUTHORITY_DIR (an owner-only 0700 directory) holding a fresh OWNER_AUTHORIZATION.json (0600) that
was issued within the last 120 s, pins the exact installed bytes of the eleven organ files, and names the
snapshot scope and a 0700 state directory. Nothing here reads an environment flag, model output, or any
file outside AUTHORITY_DIR and the installed code it pins. Each authorization file is consumed exactly once
(an O_EXCL spent marker is written before binding), so a later restart never re-binds. The owner revokes
durably by creating REVOKED.json in AUTHORITY_DIR or in the state directory.

Same-UID operator attribution is NOT human authentication. This is the explicit trusted-issuer boundary
the owner exercises by creating the file and performing the supervised restart; no other issuer exists.
Research source (owner-approved 2026-10-17); not installed, not executed by any service.
rev004 successor: non-blocking open before type validation (pending reviewer confirmation).
"""
from __future__ import annotations
import atexit, hashlib, json, math, os, stat, time
from pathlib import Path

AUTHORITY_DIR = Path('/home/rohit/maez-technical-history-authority-001')
SCHEMA = 'recorded_ram_activation_once.v1'
CLASSIFICATION = 'OWNER_SUPERVISED_ACTIVATION_ONCE'
TRANSPORT = 'http://127.0.0.1:8080'
INSTALLED = (
    'core/actions/action_engine.py', 'core/cognition/capability_manifest.py', 'core/cognition/capability_nomination.py',
    'core/cognition/capability_router.py', 'core/cognition/cycle_packet.py', 'core/cognition/permissioned_history.py',
    'core/cognition/permissioned_history_host.py', 'core/cognition/permissioned_history_launcher.py',
    'core/governance/operator_user_boundary.py', 'core/routing/llm_client.py', 'daemon/maez_daemon.py',
)
ISSUE_WINDOW_SECONDS = 120
MAX_TTL_SECONDS = 900
AUTHORIZATION_CAP = 16384
REQUIRED = {'schema', 'classification', 'approved_once', 'owner_reference', 'issued_at', 'expires_at', 'max_activations',
            'transport_base_url', 'installed_pins', 'descriptor', 'state_directory'}


class Refused(ValueError):
    """Content-free status code only; never a path or owner text."""


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _open_authority_dir(path):
    """No-follow traversal to the owner-only directory; returns a directory fd or raises."""
    path = Path(path)
    if not path.is_absolute() or '..' in path.parts:
        raise Refused('REFUSED_AUTHORITY_DIR_IDENTITY')
    fd = os.open('/', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in Path(path).parts[1:]:
            new = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd); os.close(fd); fd = new
        st = os.fstat(fd)
        if st.st_uid != os.getuid() or st.st_gid != os.getgid() or stat.S_IMODE(st.st_mode) != 0o700:
            raise Refused('REFUSED_AUTHORITY_DIR_IDENTITY')
        return fd
    except BaseException:
        os.close(fd); raise


def _read_object(dir_fd, name, cap=AUTHORIZATION_CAP):
    """rev007 pattern: owner-only regular 0600 file, single link, bounded size, no symlink.

    O_NONBLOCK: a FIFO or device at this name must never block main(); the type is checked with fstat
    before any read, and reads of a regular file are unaffected by O_NONBLOCK.
    """
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=dir_fd)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise Refused('REFUSED_AUTHORIZATION_UNREADABLE')
        if (st.st_nlink != 1 or st.st_uid != os.getuid()
                or stat.S_IMODE(st.st_mode) != 0o600 or st.st_size > cap):
            raise Refused('REFUSED_AUTHORIZATION_UNREADABLE')
        raw = os.read(fd, cap + 1)
    finally:
        os.close(fd)
    if len(raw) > cap or len(raw) != st.st_size:
        raise Refused('REFUSED_AUTHORIZATION_UNREADABLE')
    return json.loads(raw), raw


def _exists(dir_fd, name):
    try:
        os.stat(name, dir_fd=dir_fd, follow_symlinks=False); return True
    except FileNotFoundError:
        return False


def _put_excl(dir_fd, name, data):
    fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=dir_fd)
    try:
        view = memoryview(data)
        while view:
            n = os.write(fd, view); view = view[n:]
        os.fsync(fd)
    finally:
        os.close(fd)
    os.fsync(dir_fd)


def installed_pins(home):
    home = Path(home)
    return {rel: _digest((home / rel).read_bytes()) for rel in INSTALLED}


def validate(auth, *, now, home):
    if not isinstance(auth, dict) or set(auth) != REQUIRED:
        raise Refused('REFUSED_SCHEMA')
    if auth['schema'] != SCHEMA or auth['classification'] != CLASSIFICATION or auth['approved_once'] is not True:
        raise Refused('REFUSED_SCHEMA')
    if auth['max_activations'] != 1 or auth['transport_base_url'] != TRANSPORT:
        raise Refused('REFUSED_LIMITS')
    ref = auth['owner_reference']
    if not isinstance(ref, str) or not 8 <= len(ref) <= 2048:
        raise Refused('REFUSED_OWNER_REFERENCE')
    issued, expires = auth['issued_at'], auth['expires_at']
    if (type(issued) not in (int, float) or type(expires) not in (int, float) or not math.isfinite(issued) or not math.isfinite(expires)
            or not 0 <= now - issued <= ISSUE_WINDOW_SECONDS or not now < expires <= issued + MAX_TTL_SECONDS):
        raise Refused('REFUSED_NOT_FRESH')
    try:
        current = installed_pins(home)
    except OSError:
        raise Refused('REFUSED_INSTALLED_PINS') from None
    if auth['installed_pins'] != current:
        raise Refused('REFUSED_INSTALLED_PINS')
    desc = auth['descriptor']
    if (not isinstance(desc, dict) or desc.get('issued_at') != issued or desc.get('expires_at') != expires
            or desc.get('owner_reference') != ref):
        raise Refused('REFUSED_DESCRIPTOR_BINDING')
    state = Path(str(auth['state_directory']))
    if not state.is_absolute() or '..' in state.parts:
        raise Refused('REFUSED_STATE_PATH')


def bind_if_owner_authorized(daemon, *, now=time.time, home=None):
    """Returns a content-free status dict. Never raises for ordinary inactivity."""
    if home is None:
        from core.paths import home as _home
        home = _home()
    try:
        dir_fd = _open_authority_dir(AUTHORITY_DIR)
    except FileNotFoundError:
        return {'status': 'INACTIVE_NO_AUTHORITY'}
    except Refused as exc:
        return {'status': str(exc)}
    bound = False
    try:
        try:
            auth, raw = _read_object(dir_fd, 'OWNER_AUTHORIZATION.json')
        except FileNotFoundError:
            return {'status': 'INACTIVE_NO_AUTHORIZATION'}
        except (Refused, ValueError, OSError) as exc:
            return {'status': str(exc) if isinstance(exc, Refused) else 'REFUSED_AUTHORIZATION_UNREADABLE'}
        scope_sha = _digest(_canonical(auth)); tag = scope_sha[:16]
        if _exists(dir_fd, 'REVOKED.json'):
            return {'status': 'REFUSED_REVOKED', 'scope_sha256': scope_sha}
        moment = float(now())
        try:
            validate(auth, now=moment, home=home)
        except Refused as exc:
            return {'status': str(exc), 'scope_sha256': scope_sha}
        try:
            _put_excl(dir_fd, f'SPENT_{tag}.json', _canonical({'schema': 'recorded_ram_activation_spent.v1', 'scope_sha256': scope_sha,
                                                               'utc_unix': moment, 'consumed_before_bind': True}))
        except FileExistsError:
            return {'status': 'REFUSED_SPENT', 'scope_sha256': scope_sha}
        from core.cognition.permissioned_history_host import SnapshotSession

        class OwnerAuthorizedSession(SnapshotSession):
            """Every later check re-reads the owner file: unchanged bytes, unexpired, not revoked."""
            def verify(self, grant, token):
                if not super().verify(grant, token):
                    return False
                try:
                    if _exists(dir_fd, 'REVOKED.json'):
                        return False
                    again, raw_again = _read_object(dir_fd, 'OWNER_AUTHORIZATION.json')
                    return raw_again == raw and time.time() < again['expires_at']
                except Exception:
                    return False

        result = {'status': 'BOUND', 'scope_sha256': scope_sha}
        try:
            session = OwnerAuthorizedSession(descriptor=auth['descriptor'], state_directory=auth['state_directory'])
            try:
                session.bind()
            except BaseException:
                session.close(); raise
        except BaseException as exc:
            result = {'status': 'REFUSED_SESSION', 'error_type': type(exc).__name__, 'scope_sha256': scope_sha, 'spent': True}
        else:
            bound = True
            daemon._permissioned_history_session = session
            atexit.register(session.close)
            result.update(generation=session.grant.generation, expires_in_seconds=int(auth['expires_at'] - moment))
        try:
            _put_excl(dir_fd, f'RESULT_{tag}.json', _canonical({'schema': 'recorded_ram_activation_result.v1', **result, 'utc_unix': time.time()}))
        except FileExistsError:
            pass
        return result
    finally:
        # While bound, the authority fd stays open for rechecks; otherwise release it.
        if not bound:
            os.close(dir_fd)
