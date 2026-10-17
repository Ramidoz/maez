"""One foreground fixture/GO bootstrap, ONLY after review and orchestration GO.

CLI acknowledgement is cooperative same-UID attribution, not human authentication.
No project imports, HTTP, service mutation, retry, recovery or background work here.
The pinned existing operator alone owns the restart, nonce POST and 300s trial.
"""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import time

ROOT = Path('/home/rohit/maez')


def write_once(path, raw):
    if any(p.is_symlink() for p in (path, *path.parents)):
        raise RuntimeError('SYMLINK')
    parent = path.parent.stat()
    if parent.st_uid != os.getuid() or stat.S_IMODE(parent.st_mode) != 0o700:
        raise RuntimeError('OWNER_DIRECTORY')
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    with os.fdopen(fd, 'wb') as f:
        f.write(raw)
        f.flush()
        os.fsync(f.fileno())
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def resources_ok():
    available = next(int(s.split()[1]) * 1024 for s in Path('/proc/meminfo').read_text().splitlines()
                     if s.startswith('MemAvailable:'))
    return (Path('/sys/devices/system/cpu/cpu16/online').read_text().strip() == '1'
            and available >= 2 * 1024**3 and shutil.disk_usage('/home/rohit').free >= 512 * 1024**2)


def precheck(m, manifest, *, fixtures_created=False):
    if getattr(m, 'SUCCESSOR', False):
        m.validate_successor_manifest(manifest)  # UNKNOWN blocks before host probes or mutation
    m.verify_pins(manifest['source_pins'])
    if (os.getuid() != 1000 or m.command(['git', '-C', str(m.ROOT), 'rev-parse', 'HEAD']).strip() != manifest['candidate_commit']
            or m.command(['git', '-C', str(m.ROOT), 'branch', '--show-current']).strip() != 'main'
            or hashlib.sha256(m.command(['git', '-C', str(m.ROOT), 'status', '--porcelain=v1']).encode()).hexdigest() != manifest['git_status_sha256']):
        raise RuntimeError('SOURCE_HEAD_OR_INVENTORY_DRIFT')
    for name, digest in manifest['unrelated_source_pins'].items():
        if hashlib.sha256((m.ROOT / name).read_bytes()).hexdigest() != digest:
            raise RuntimeError('UNRELATED_SOURCE_DRIFT')
    absent = [m.CONTROL, m.PHASE_B, m.GO_RECORD, m.OPERATOR_ONCE,
              m.PINS.parent / 'ORCHESTRATION_GO_SPENT.json', m.PINS.parent / 'OPERATOR_RESULT.json']
    if not fixtures_created:
        absent.append(m.FIXTURES)
    if any(os.path.lexists(p) for p in absent) or any(p.is_symlink() for p in (*m.CONTROL.parents, *m.FIXTURES.parents)):
        raise RuntimeError('EXISTING_STATE_OR_SYMLINK')
    if m.command(['systemctl', '--user', 'list-jobs', '--no-legend', '--plain']).strip() or m.serious_kernel_alert():
        raise RuntimeError('HOST_NOT_ELIGIBLE')
    rows = {u: m.service(u) for u in m.UNITS}
    m.validate_baseline(rows, time.monotonic())
    listener = m.command(['ss', '-H', '-ltnp', 'sport = :11435'])
    if ('127.0.0.1:11435' not in listener or f"pid={rows['maez.service']['MainPID']}," not in listener
            or not resources_ok()):
        raise RuntimeError('LISTENER_OR_RESOURCE_FLOOR')


def dispatch(m, manifest, pins_sha, operator_sha):
    precheck(m, manifest)  # read-only refusal before any fresh state
    fixtures = {n + '.txt': f'Owner-approved engineer-authored technical fixture {n.upper()}.\n'.encode() for n in 'abc'}
    if {n: hashlib.sha256(raw).hexdigest() for n, raw in fixtures.items()} != manifest['fixture_sha256']:
        raise RuntimeError('FIXTURE_SPEC_MISMATCH')
    m.FIXTURES.mkdir(mode=0o700)  # exclusive; a partial setup permanently refuses a replay
    for name, raw in fixtures.items():
        write_once(m.FIXTURES / name, raw)
        if m.read_bootstrap(m.FIXTURES / name) != raw:
            raise RuntimeError('FIXTURE_READBACK')
    if set(p.name for p in m.FIXTURES.iterdir()) != set(fixtures):
        raise RuntimeError('FIXTURE_INVENTORY')
    precheck(m, manifest, fixtures_created=True)  # still before GO creation/consumption
    wall, mono = time.time(), time.monotonic()
    go = {'schema': 'technical_trial_orchestration_go.v1', 'second_orchestration_go': True,
          'candidate_pins_sha256': pins_sha, 'operator_sha256': operator_sha,
          'issued_at': wall, 'expires_at': wall + 90, 'issued_mono': mono, 'expires_mono': mono + 90,
          'cooperative_bound_accepted': True}
    m.validate_go(go, pins_sha, operator_sha, time.time(), time.monotonic())
    write_once(m.GO_RECORD, json.dumps(go, sort_keys=True).encode() + b'\n')
    raw = m.read_bootstrap(m.GO_RECORD)
    if json.loads(raw) != go:
        raise RuntimeError('GO_READBACK')
    m.validate_go(json.loads(raw), pins_sha, operator_sha, time.time(), time.monotonic())
    print(json.dumps({'phase': 'FRESH_FIXTURES_GO_VERIFIED', 'go_sha256': hashlib.sha256(raw).hexdigest()}), flush=True)
    # No chat pause, outer kill timeout, service action or retry; one foreground child.
    argv = ['taskset', '-c', '16', str(m.ROOT / '.venv/bin/python'), '-I', '-S', '-B',
                            str(m.ROOT / 'scripts/dev/technical_trial_once.py'),
                            '--orchestration-go-sha256', pins_sha,
                            '--owner-accepts-cooperative-not-server-termination-bound']
    if getattr(m, 'SUCCESSOR', False):
        argv.append('--successor-v2')
    return subprocess.call(argv)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--orchestrator-go', action='store_true', required=True)
    parser.add_argument('--manifest-sha256', required=True)
    parser.add_argument('--operator-sha256', required=True)
    parser.add_argument('--successor-v2', action='store_true')
    args = parser.parse_args()
    try:
        operator = ROOT / 'scripts/dev/technical_trial_once.py'
        if (any(p.is_symlink() for p in (operator, *operator.parents))
                or hashlib.sha256(operator.read_bytes()).hexdigest() != args.operator_sha256):
            raise RuntimeError('OPERATOR_PIN')
        spec = importlib.util.spec_from_file_location('reviewed_trial_operator', operator)
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)  # stdlib only; no main/project import
        if args.successor_v2:
            m.select_successor()
        raw = m.read_bootstrap(m.PINS)
        manifest = json.loads(raw)
        if (hashlib.sha256(raw).hexdigest() != args.manifest_sha256
                or manifest['operator_sha256'] != args.operator_sha256
                or manifest['dispatcher_sha256'] != hashlib.sha256(Path(__file__).read_bytes()).hexdigest()):
            raise RuntimeError('MANIFEST_OR_DISPATCHER_PIN')
        return dispatch(m, manifest, args.manifest_sha256, args.operator_sha256)
    except Exception as exc:
        print(json.dumps({'status': 'NOT_DISPATCHED_OR_FAILED_PRESERVED', 'error_type': type(exc).__name__}), flush=True)
        return 2  # inspect receipts, never relaunch an ambiguous/failed invocation


if __name__ == '__main__':
    raise SystemExit(main())
