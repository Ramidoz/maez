"""Reviewed-pin-gated foreground operator; NEVER run before second explicit GO.

Cooperative bound only. No service stop, rollback, unit change or model output.
CLI flags record operator scope; they do not authenticate a human's permission.
"""
import argparse
import hashlib
import http.client
import json
from pathlib import Path
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time

ROOT = Path('/home/rohit/maez')
sys.path.insert(0, str(ROOT))
from core.learning.technical_trial import (
    CONTROL, FIXTURES, SOURCE_PATHS, create_record, fixture_bytes, read_control, secure_directory,
)

PINS = Path('/home/rohit/.paseo/worktrees/03mcjkd9/research-m6-source-lineage-sidecar-20261012/research/m6_experience_to_learning_vertical_dev_v0/native_technical_trial_preparation_001/CANDIDATE_PINS.json')
PHASE_B = Path('/home/rohit/maez-technical-history-authority-001/OWNER_AUTHORIZATION.json')
OPERATOR_ONCE = PINS.parent / 'OPERATOR_ONCE.json'


def command(argv, timeout=5):
    return subprocess.check_output(argv, timeout=timeout, stderr=subprocess.DEVNULL, text=True)


def service():
    raw = command(['systemctl', '--user', 'show', 'maez.service', '-p', 'MainPID',
                   '-p', 'NRestarts', '-p', 'ActiveState', '-p', 'SubState'])
    row = dict(line.split('=', 1) for line in raw.splitlines())
    return {k: row[k] for k in ('MainPID', 'NRestarts', 'ActiveState', 'SubState')}


def serious_kernel_alert():
    raw = command(['journalctl', '-k', '--since', '3 minutes ago', '-n', '200',
                   '--no-pager', '-o', 'cat'], timeout=3)
    if len(raw.encode()) > 65536:
        raise RuntimeError('KERNEL_METADATA_CAP')
    return bool(re.search(r'kernel panic|Oops:|BUG: unable to handle|machine check|hardware error|'
                          r'watchdog:.*lockup|blocked for more than|I/O error, dev|EXT4-fs error|'
                          r'nvme.*(?:fatal|timeout|reset controller)', raw, re.IGNORECASE))


def verify_pins(pins):
    if set(pins) != SOURCE_PATHS:
        raise RuntimeError('PIN_SET')
    for name, expected in pins.items():
        path = ROOT / name
        if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise RuntimeError('SOURCE_DRIFT')


def preflight(pins):
    verify_pins(pins)
    if serious_kernel_alert():
        raise RuntimeError('FRESH_SERIOUS_KERNEL_ALERT')  # PRE refusal, never a service hold-stop
    if CONTROL.exists() or CONTROL.is_symlink() or PHASE_B.exists():
        raise RuntimeError('CONTROL_ALREADY_EXISTS_OR_PHASE_B_AUTHORITY_PRESENT')
    secure_directory(FIXTURES)
    if set(p.name for p in FIXTURES.iterdir()) != {'a.txt', 'b.txt', 'c.txt'}:
        raise RuntimeError('FIXTURE_INVENTORY')
    for name in 'abc':
        if read_control(FIXTURES / f'{name}.txt', 256) != fixture_bytes(name):
            raise RuntimeError('FIXTURE_DRIFT')
    before = service()
    if before['ActiveState'] != 'active' or before['SubState'] != 'running' or int(before['MainPID']) <= 0:
        raise RuntimeError('MAEZ_NOT_RUNNING')
    listener = command(['ss', '-ltnp', 'sport = :11435'])
    if '127.0.0.1:11435' not in listener or f"pid={before['MainPID']}," not in listener:
        raise RuntimeError('SOCKET_OWNERSHIP_UNVERIFIED')
    if Path('/sys/devices/system/cpu/cpu16/online').read_text().strip() != '1':
        raise RuntimeError('CPU16_OFFLINE')
    available = next(int(line.split()[1]) * 1024 for line in Path('/proc/meminfo').read_text().splitlines()
                     if line.startswith('MemAvailable:'))
    if available < 2 * 1024**3 or shutil.disk_usage('/home/rohit').free < 512 * 1024**2:
        raise RuntimeError('RESOURCE_FLOOR')
    return before


def post_once(nonce, deadline):
    remaining = deadline - time.monotonic() - 2
    if remaining <= 10:
        raise RuntimeError('INSUFFICIENT_WINDOW')
    connection = http.client.HTTPConnection('127.0.0.1', 11435, timeout=min(70, remaining))

    def close():
        sock = connection.sock
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        connection.close()

    timer = threading.Timer(remaining, close)
    timer.daemon = True
    timer.start()
    try:
        connection.request('POST', '/internal/brain_loop',
                           body=json.dumps({'technical_trial_nonce': nonce}),
                           headers={'Content-Type': 'application/json'})
        response = connection.getresponse()
        # The trial route returns a closed content-free schema. Never log raw bytes.
        raw = response.read(4097)
        if len(raw) > 4096:
            raise RuntimeError('RESPONSE_CAP')
        data = json.loads(raw)
        allowed = {'status', 'attempts', 'observations', 'packets_available',
                   'cancellation_unverified', 'model_server_termination'}
        if not isinstance(data, dict) or set(data) - allowed:
            raise RuntimeError('NONTECHNICAL_RESPONSE_REFUSED')
        if data.get('status') not in {'RETURNED', 'REFUSED_OR_FAILED', 'PREPARATION_OR_RUNTIME_REFUSED',
                                    'REFUSED_CHANNEL', 'REFUSED_BUSY', 'REFUSED_SPENT', 'TRIAL_OFF', 'TRIAL_REFUSED'}:
            raise RuntimeError('UNKNOWN_STATUS')
        for key in ('attempts', 'observations'):
            if key in data and (type(data[key]) is not int or not 0 <= data[key] <= 3):
                raise RuntimeError('COUNTER_SCOPE')
        # Rebuild the projection rather than echoing strings or arbitrary values.
        return {'http_status': response.status, 'status': data['status'],
                'attempts': data.get('attempts'), 'observations': data.get('observations'),
                'packets_available': data.get('packets_available') if type(data.get('packets_available')) is int else None,
                'cancellation_unverified': data.get('cancellation_unverified') is not False,
                'model_server_termination': 'UNVERIFIED'}
    finally:
        timer.cancel()
        close()
        timer.join(2)
        if timer.is_alive():
            raise RuntimeError('CLIENT_TIMER_NOT_JOINED')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--orchestration-go-sha256', required=True)
    parser.add_argument('--owner-accepts-cooperative-not-server-termination-bound', action='store_true')
    args = parser.parse_args()
    raw = read_control(PINS)
    if (hashlib.sha256(raw).hexdigest() != args.orchestration_go_sha256
            or not args.owner_accepts_cooperative_not_server_termination_bound):
        raise SystemExit('NOT_DISPATCHED: reviewed pins and explicit cooperative scope required')
    manifest = json.loads(raw)
    if hashlib.sha256(Path(__file__).read_bytes()).hexdigest() != manifest['operator_sha256']:
        raise SystemExit('NOT_DISPATCHED: operator source drift')
    pins = manifest['source_pins']
    start = time.monotonic()
    deadline = start + 300
    create_record(OPERATOR_ONCE, {'schema': 'technical_trial_operator_attempt.v1',
                                  'reviewed_pins_sha256': hashlib.sha256(raw).hexdigest()})
    before = preflight(pins)  # PRE exactly once; no service effect on refusal
    print(json.dumps({'phase': 'PRE_GREEN', 'service': before}), flush=True)
    CONTROL.mkdir(mode=0o700)
    create_record(CONTROL / 'OPERATOR_SPENT.json', {'scope': 'ONE_RESTART_ONE_POST',
                                                   'model_server_termination': 'UNVERIFIED'})
    nonce = secrets.token_hex(32)
    issued = time.time()
    create_record(CONTROL / 'APPROVAL.json', {'schema': 'technical_trial_once.v1', 'nonce': nonce,
                  'issued_at': issued, 'not_after': issued + max(0, deadline - time.monotonic()),
                  'issued_mono': time.monotonic(), 'deadline_mono': deadline,
                  'source_pins': pins})
    result = {'status': 'FAILED_PRESERVED', 'restart_commands': 1, 'post_commands': 0}
    try:
        subprocess.run(['systemctl', '--user', 'restart', 'maez.service'],
                       timeout=min(60, deadline - time.monotonic() - 10), check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        ready_by = min(deadline - 75, time.monotonic() + 90)
        after = service()
        while time.monotonic() < ready_by:
            if (after['MainPID'] != before['MainPID'] and after['ActiveState'] == 'active'
                    and after['SubState'] == 'running' and (CONTROL / 'BOUND.json').exists()):
                break
            time.sleep(0.5)
            after = service()
        else:
            raise RuntimeError('BINDING_NOT_READY')
        if int(after['NRestarts']) != 0:
            raise RuntimeError('AUTOMATIC_RESTART_OBSERVED')
        verify_pins(pins)
        if json.loads(read_control(CONTROL / 'BOUND.json')).get('source_pins') != pins:
            raise RuntimeError('BINDING_PINS_UNVERIFIED')
        result['service_before'], result['service_after'] = before, after
        result['post_commands'] = 1
        result['technical_response'] = post_once(nonce, deadline)
        result['status'] = 'RETURNED_TECHNICAL_RESPONSE_NOT_LEARNING_PROOF'
    except Exception as exc:
        result['failure_type'] = type(exc).__name__  # no exception/backend/model text
    finally:
        result['elapsed_seconds'] = round(time.monotonic() - start, 3)
        result['model_server_termination'] = 'UNVERIFIED'
        create_record(CONTROL / 'OPERATOR_RESULT.json', result)
        print(json.dumps(result, sort_keys=True), flush=True)
    # No stop, second restart, rollback, retry, scheduled cleanup or service policy change.


if __name__ == '__main__':
    main()
