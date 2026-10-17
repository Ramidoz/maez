"""Reviewed-pin-gated foreground operator; NEVER run before second explicit GO.

Cooperative bound only. No service stop, rollback, unit change or model output.
CLI flags record operator scope; they do not authenticate a human's permission.
"""
import argparse
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import stat
import subprocess
import sys
import threading
import time

ROOT = Path('/home/rohit/maez')
sys.path.insert(0, str(ROOT))
CONTROL = Path('/home/rohit/maez-technical-trial-20261017-003')
FIXTURES = Path('/home/rohit/maez-technical-trial-fixtures-20261017-003')
SOURCE_PATHS = frozenset({'core/learning/technical_trial.py', 'core/learning/technical_experience.py',
                         'core/actions/action_engine.py', 'core/brain/brain_loop.py',
                         'core/routing/brain_gateway.py', 'core/routing/llm_client.py',
                         'core/routing/cancellable_brain_call.py', 'daemon/maez_daemon.py'})
PINS = Path('/home/rohit/.paseo/worktrees/03mcjkd9/research-m6-source-lineage-sidecar-20261012/research/m6_experience_to_learning_vertical_dev_v0/native_technical_trial_preparation_001/revision_004/CANDIDATE_PINS.json')
PHASE_B = Path('/home/rohit/maez-technical-history-authority-001/OWNER_AUTHORIZATION.json')
OPERATOR_ONCE = PINS.parent / 'OPERATOR_ONCE.json'
GO_RECORD = PINS.parent / 'ORCHESTRATION_GO.json'
SUCCESSOR = False
PREDECESSOR = Path('/home/rohit/maez-technical-trial-20261017-003/journal.jsonl')
PREDECESSOR_SHA256 = '4d2c637e76f7535edaafb5a6c834de781310a342a8d23e66518c9bc4e492d63c'
UNITS = ('maez.service', 'maez-web.service', 'maez-watchdog.service',
         'maez-subscription-proxy.service', 'llama-server.service')


def select_successor():
    """Explicit future-v2 selection only; no source/store/service access."""
    global SUCCESSOR, CONTROL, FIXTURES, PINS, OPERATOR_ONCE, GO_RECORD, SOURCE_PATHS
    SUCCESSOR = True
    CONTROL = Path('/home/rohit/maez-technical-trial-20261017-004')
    FIXTURES = Path('/home/rohit/maez-technical-trial-fixtures-20261017-004')
    PINS = PINS.parent.parent / 'revision_007' / 'CANDIDATE_PINS.json'
    OPERATOR_ONCE, GO_RECORD = PINS.parent / 'OPERATOR_ONCE.json', PINS.parent / 'ORCHESTRATION_GO.json'
    SOURCE_PATHS = SOURCE_PATHS | {'core/cognition/cognitive_ancestry.py', 'core/infra/env_flags.py'}


def validate_successor_manifest(manifest):
    """No environment/private probes; explicit permission to risk a restart only.

    No manifest string establishes readiness. The receiving daemon's separately
    source-bound true predicate is mandatory before POST; a restart may be spent.
    """
    if (manifest.get('schema') != 'technical_trial_candidate_pins.v6'
            or manifest.get('trial_schema') != 'technical_trial_successor.v2'
            or manifest.get('control_path') != str(CONTROL) or manifest.get('fixtures_path') != str(FIXTURES)
            or manifest.get('predecessor') != {'path': str(PREDECESSOR), 'sha256': PREDECESSOR_SHA256}
            or manifest.get('record_references') is not True or manifest.get('observe_ancestry') is not True):
        raise RuntimeError('SUCCESSOR_MANIFEST_SCOPE')
    if (manifest.get('ancestry_readiness_policy') != 'DAEMON_BOUND_TRUE_REQUIRED'
            or manifest.get('restart_risk_accepted') is not True):
        raise RuntimeError('RUNTIME_READINESS_RESTART_RISK_NOT_AUTHORIZED')


def trial_approval(pins, nonce, deadline):
    issued, mono = time.time(), time.monotonic()
    approval = {'schema': 'technical_trial_once.v1', 'nonce': nonce,
                'issued_at': issued, 'not_after': issued + max(0, deadline - mono),
                'issued_mono': mono, 'deadline_mono': deadline, 'source_pins': pins}
    if SUCCESSOR:
        approval.update(schema='technical_trial_successor.v2', record_references=True, observe_ancestry=True,
                        predecessor={'path': str(PREDECESSOR), 'sha256': PREDECESSOR_SHA256})
    return approval


def validate_bound(bound, pins, approval):
    if bound.get('source_pins') != pins:
        raise RuntimeError('BINDING_PINS_UNVERIFIED')
    if SUCCESSOR:
        from core.learning.technical_trial import successor_authority_sha
        if bound.get('successor_authority_sha256') != successor_authority_sha(approval):
            raise RuntimeError('BINDING_SUCCESSOR_AUTHORITY_UNVERIFIED')
        names = ('core/cognition/cognitive_ancestry.py', 'core/infra/env_flags.py')
        if (bound.get('ancestry_enabled') is not True
                or any(not isinstance(pins.get(name), str) or not re.fullmatch('[0-9a-f]{64}', pins[name]) for name in names)
                or bound.get('ancestry_source_pins') != {name: pins[name] for name in names}):
            raise RuntimeError('RECEIVING_DAEMON_ANCESTRY_NOT_READY')


def read_bootstrap(path):
    """Stdlib-only verification before any project import; no record creation."""
    if any(p.is_symlink() for p in (path, *path.parents)):
        raise RuntimeError('BOOTSTRAP_SYMLINK')
    parent = path.parent.stat()
    if parent.st_uid != os.getuid() or stat.S_IMODE(parent.st_mode) != 0o700:
        raise RuntimeError('BOOTSTRAP_DIRECTORY')
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    try:
        s = os.fstat(fd)
        if (not stat.S_ISREG(s.st_mode) or s.st_uid != os.getuid()
                or stat.S_IMODE(s.st_mode) != 0o600 or s.st_nlink != 1 or s.st_size > 16384):
            raise RuntimeError('BOOTSTRAP_FILE')
        raw = os.read(fd, 16385)
        if len(raw) > 16384:
            raise RuntimeError('BOOTSTRAP_CAP')
        return raw
    finally:
        os.close(fd)


def validate_go(record, pins_sha, operator_sha, now_wall, now_mono):
    expected = {'schema', 'second_orchestration_go', 'candidate_pins_sha256', 'operator_sha256',
                'issued_at', 'expires_at', 'issued_mono', 'expires_mono', 'cooperative_bound_accepted'}
    if (set(record) != expected or record['schema'] != 'technical_trial_orchestration_go.v1'
            or record['second_orchestration_go'] is not True
            or record['cooperative_bound_accepted'] is not True
            or record['candidate_pins_sha256'] != pins_sha or record['operator_sha256'] != operator_sha
            or any(type(record[k]) not in (int, float) for k in ('issued_at', 'expires_at', 'issued_mono', 'expires_mono'))
            or not record['issued_at'] <= now_wall < record['expires_at']
            or not 0 < record['expires_at'] - record['issued_at'] <= 120
            or not record['issued_mono'] <= now_mono < record['expires_mono']
            or not 0 < record['expires_mono'] - record['issued_mono'] <= 120):
        raise RuntimeError('SECOND_GO_ABSENT_STALE_OR_MISMATCHED')


def command(argv, timeout=5):
    return subprocess.check_output(argv, timeout=timeout, stderr=subprocess.DEVNULL, text=True)


def service(unit='maez.service', timeout=5):
    if unit not in UNITS:
        raise RuntimeError('UNIT_SCOPE')
    fields = ['MainPID', 'NRestarts', 'ActiveState', 'SubState', 'Result']
    if unit == 'maez.service':
        fields += ['Type', 'Restart', 'StartLimitBurst', 'StartLimitIntervalUSec',
                   'TimeoutStopUSec', 'TimeoutStartUSec', 'ExecMainStartTimestampMonotonic']
    raw = command(['systemctl', '--user', 'show', unit] + [x for key in fields for x in ('-p', key)], timeout)
    row = dict(line.split('=', 1) for line in raw.splitlines())
    return {k: row[k] for k in fields}


def services_final(deadline):
    rows = {}
    for unit in UNITS:
        remaining = deadline - time.monotonic() - 1
        if remaining <= 0:
            rows[unit] = {'status': 'UNAVAILABLE_DEADLINE'}
            continue
        try:
            rows[unit] = service(unit, min(3, remaining))
        except Exception as exc:
            rows[unit] = {'status': 'UNAVAILABLE', 'error_type': type(exc).__name__}
    return rows


def duration_seconds(value):
    if not re.fullmatch(r'(?:\d+(?:\.\d+)?(?:us|ms|min|s|h)\s*)+', value):
        raise RuntimeError('UNIT_DURATION_UNKNOWN')
    factors = {'us': 0.000001, 'ms': 0.001, 's': 1, 'min': 60, 'h': 3600}
    return sum(float(number) * factors[unit] for number, unit in re.findall(r'(\d+(?:\.\d+)?)(us|ms|min|s|h)', value))


def validate_baseline(rows, now_mono):
    if set(rows) != set(UNITS):
        raise RuntimeError('FIVE_SERVICE_BASELINE_REQUIRED')
    for row in rows.values():
        if (row['ActiveState'] != 'active' or row['SubState'] != 'running' or int(row['MainPID']) <= 0
                or int(row['NRestarts']) != 0 or row['Result'] != 'success'):
            raise RuntimeError('SERVICE_BASELINE_NOT_ELIGIBLE')
    maez = rows['maez.service']
    interval = duration_seconds(maez['StartLimitIntervalUSec'])
    if (maez['Type'] != 'simple' or maez['Restart'] != 'on-failure' or maez['StartLimitBurst'] != '3'
            or interval != 600 or duration_seconds(maez['TimeoutStopUSec']) != 90
            or duration_seconds(maez['TimeoutStartUSec']) != 90):
        raise RuntimeError('UNIT_POSTURE_DRIFT')
    started = int(maez['ExecMainStartTimestampMonotonic']) / 1000000
    if started <= 0 or now_mono - started < max(600, interval):
        raise RuntimeError('START_LIMIT_HEADROOM_UNPROVEN')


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
    from core.learning.technical_trial import fixture_bytes, read_control, secure_directory
    verify_pins(pins)
    if command(['systemctl', '--user', 'list-jobs', '--no-legend', '--plain']).strip():
        raise RuntimeError('USER_MANAGER_HAS_PENDING_JOBS')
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
    before = {unit: service(unit) for unit in UNITS}
    validate_baseline(before, time.monotonic())
    listener = command(['ss', '-ltnp', 'sport = :11435'])
    if '127.0.0.1:11435' not in listener or f"pid={before['maez.service']['MainPID']}," not in listener:
        raise RuntimeError('SOCKET_OWNERSHIP_UNVERIFIED')
    if Path('/sys/devices/system/cpu/cpu16/online').read_text().strip() != '1':
        raise RuntimeError('CPU16_OFFLINE')
    available = next(int(line.split()[1]) * 1024 for line in Path('/proc/meminfo').read_text().splitlines()
                     if line.startswith('MemAvailable:'))
    if available < 2 * 1024**3 or shutil.disk_usage('/home/rohit').free < 512 * 1024**2:
        raise RuntimeError('RESOURCE_FLOOR')
    return before


def wait_for_bound_route(before_pid, ready_by):
    """BOUND precedes daemon.start(): require owned LISTEN and a payload-free TCP connect.

    This proves TCP readiness only, not HTTP/planner success. Never sends a request.
    """
    while (remaining := ready_by - time.monotonic()) > 0:
        after = service(timeout=min(3, remaining))
        if (after['MainPID'] != before_pid and int(after['MainPID']) > 0
                and after['ActiveState'] == 'active' and after['SubState'] == 'running'
                and (CONTROL / 'BOUND.json').exists()):
            remaining = ready_by - time.monotonic()
            if remaining <= 0:
                break
            listener = command(['ss', '-H', '-ltnp', 'sport = :11435'], timeout=min(1, remaining))
            owned = any(len(fields := line.split()) >= 6 and fields[0] == 'LISTEN'
                        and fields[3] == '127.0.0.1:11435'
                        and re.search(r'\bpid=' + re.escape(after['MainPID']) + r',', ' '.join(fields[5:]))
                        for line in listener.splitlines())
            remaining = ready_by - time.monotonic()
            if remaining <= 0:
                break
            if owned:
                try:
                    with socket.create_connection(('127.0.0.1', 11435), timeout=min(1, remaining)):
                        pass  # no HTTP, nonce, payload or response read
                except OSError:
                    pass  # startup can bind/close transiently; only readiness metadata/probes repeat
                else:
                    if time.monotonic() < ready_by:
                        return after
        remaining = ready_by - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(0.5, remaining))
    raise RuntimeError('BINDING_NOT_READY')


def validate_successor_counts(data):
    stages = {'OFFERED', 'MODEL_REFERENCED', 'NO_REFERENCE', 'INVALID_REFERENCE',
              'UNVERIFIED_REFERENCE', 'ACTION_SUBMITTED', 'ACTION_COMPLETED'}
    counts, wire = data.get('reference_counts'), data.get('wire_verified_replies')
    if counts is None and wire is None and data['status'] not in {'RETURNED', 'REFUSED_OR_FAILED'}:
        return None  # early refusal is unknown, never manufactured zero counts
    if (not isinstance(counts, dict) or set(counts) != stages
            or any(type(n) is not int or not 0 <= n <= 3 for n in counts.values())
            or type(wire) is not int or not 0 <= wire <= 3
            or wire != counts['MODEL_REFERENCED']
            or sum(counts[k] for k in ('MODEL_REFERENCED', 'NO_REFERENCE', 'INVALID_REFERENCE',
                                      'UNVERIFIED_REFERENCE')) > counts['OFFERED']
            or counts['ACTION_SUBMITTED'] > counts['MODEL_REFERENCED']
            or counts['ACTION_COMPLETED'] > counts['ACTION_SUBMITTED']
            or counts['ACTION_SUBMITTED'] > (data.get('attempts') or 0)
            or counts['ACTION_COMPLETED'] > (data.get('observations') or 0)):
        raise RuntimeError('REFERENCE_COUNTER_SCOPE')
    return {stage: counts[stage] for stage in sorted(stages)}


def project_trial_response(data, http_status=None, *, successor=False):
    """Closed v1 by default; v2 only when a future pinned caller opts in."""
    if type(successor) is not bool:
        raise RuntimeError('RESPONSE_SCHEMA_SCOPE')
    from core.learning.technical_trial import PRE_TOOL_EXIT_CODES
    allowed = {'status', 'attempts', 'observations', 'packets_available',
               'cancellation_unverified', 'model_server_termination', 'pre_tool_exit'}
    if successor:
        allowed |= {'reference_counts', 'wire_verified_replies'}
    if not isinstance(data, dict) or set(data) - allowed:
        raise RuntimeError('NONTECHNICAL_RESPONSE_REFUSED')
    if data.get('status') not in {'RETURNED', 'REFUSED_OR_FAILED', 'PREPARATION_OR_RUNTIME_REFUSED',
                                'REFUSED_CHANNEL', 'REFUSED_BUSY', 'REFUSED_SPENT', 'TRIAL_OFF', 'TRIAL_REFUSED'} | (
                                    {'REFUSED_ANCESTRY'} if successor else set()):
        raise RuntimeError('UNKNOWN_STATUS')
    for key in ('attempts', 'observations'):
        if key in data and (type(data[key]) is not int or not 0 <= data[key] <= 3):
            raise RuntimeError('COUNTER_SCOPE')
    exit_code = data.get('pre_tool_exit', 'UNKNOWN')
    if type(exit_code) is not str or exit_code not in PRE_TOOL_EXIT_CODES:
        raise RuntimeError('UNKNOWN_PRE_TOOL_EXIT')
    references = validate_successor_counts(data) if successor else None
    # Rebuild the projection rather than echoing strings or arbitrary values.
    result = {'http_status': http_status, 'status': data['status'],
            'attempts': data.get('attempts'), 'observations': data.get('observations'),
            'packets_available': data.get('packets_available') if type(data.get('packets_available')) is int else None,
            'cancellation_unverified': data.get('cancellation_unverified') is not False,
            'model_server_termination': 'UNVERIFIED', 'pre_tool_exit': exit_code}
    if successor:
        result.update(reference_counts=references, wire_verified_replies=data.get('wire_verified_replies'))
    return result


def post_once(nonce, deadline, *, successor=False):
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
        return project_trial_response(data, response.status, successor=successor)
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
    parser.add_argument('--successor-v2', action='store_true')
    args = parser.parse_args()
    if args.successor_v2:
        select_successor()
    try:
        raw = read_bootstrap(PINS)
        manifest = json.loads(raw)
        pins_sha = hashlib.sha256(raw).hexdigest()
        operator_sha = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
        if (pins_sha != args.orchestration_go_sha256 or operator_sha != manifest['operator_sha256']
                or not args.owner_accepts_cooperative_not_server_termination_bound):
            raise RuntimeError('PIN_OR_SCOPE_MISMATCH')
        go_raw = read_bootstrap(GO_RECORD)  # absent record refuses; a public CLI hash grants nothing
        go = json.loads(go_raw)
        validate_go(go, pins_sha, operator_sha, time.time(), time.monotonic())
        pins = manifest['source_pins']
        verify_pins(pins)  # no project source is imported until all pins and GO are verified
        if SUCCESSOR:
            validate_successor_manifest(manifest)
    except Exception:
        raise SystemExit('NOT_DISPATCHED: fresh matching second-GO record and verified sources required') from None
    from core.learning.technical_trial import create_record, read_control
    create_record(PINS.parent / 'ORCHESTRATION_GO_SPENT.json',
                  {'schema': 'technical_trial_go_spent.v1', 'go_sha256': hashlib.sha256(go_raw).hexdigest(),
                   'candidate_pins_sha256': pins_sha, 'operator_sha256': operator_sha})
    start = time.monotonic()
    deadline = start + 300
    create_record(OPERATOR_ONCE, {'schema': 'technical_trial_operator_attempt.v1',
                                  'reviewed_pins_sha256': hashlib.sha256(raw).hexdigest()})
    result = {'status': 'FAILED_PRESERVED', 'restart_commands': 0, 'post_commands': 0}
    try:
        before = preflight(pins)  # PRE exactly once; no service effect on refusal
        result['services_before'] = before
        print(json.dumps({'phase': 'PRE_GREEN', 'services': before}), flush=True)
        validate_go(go, pins_sha, operator_sha, time.time(), time.monotonic())
        CONTROL.mkdir(mode=0o700)
        create_record(CONTROL / 'OPERATOR_SPENT.json', {'scope': 'ONE_RESTART_ONE_POST',
                                                       'model_server_termination': 'UNVERIFIED'})
        nonce = secrets.token_hex(32)
        approval = trial_approval(pins, nonce, deadline)
        create_record(CONTROL / 'APPROVAL.json', approval)
        result['restart_commands'] = 1
        subprocess.run(['systemctl', '--user', '--no-block', 'restart', 'maez.service'],
                       timeout=min(5, deadline - time.monotonic() - 10), check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        ready_by = deadline - 75  # leaves stop90s + startup90s room without a blocking CLI timeout
        after = wait_for_bound_route(before['maez.service']['MainPID'], ready_by)
        if int(after['NRestarts']) != 0:
            raise RuntimeError('AUTOMATIC_RESTART_OBSERVED')
        verify_pins(pins)
        validate_bound(json.loads(read_control(CONTROL / 'BOUND.json')), pins, approval)
        result['service_after_binding'] = after
        result['post_commands'] = 1
        result['technical_response'] = post_once(nonce, deadline, successor=SUCCESSOR)
        result['status'] = 'RETURNED_TECHNICAL_RESPONSE_NOT_LEARNING_PROOF'
    except Exception as exc:
        result['failure_type'] = type(exc).__name__  # no exception/backend/model text
    finally:
        result['services_final'] = services_final(deadline)  # allowlisted metadata; unknown stays unknown
        result['elapsed_seconds'] = round(time.monotonic() - start, 3)
        result['model_server_termination'] = 'UNVERIFIED'
        create_record(PINS.parent / 'OPERATOR_RESULT.json', result)
        print(json.dumps(result, sort_keys=True), flush=True)
    # No stop, second restart, rollback, retry, scheduled cleanup or service policy change.


if __name__ == '__main__':
    main()
