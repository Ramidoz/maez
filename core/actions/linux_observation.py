# Copyright © 2026 Rohit Ananthan
# Licensed under the GNU Affero General Public License v3.0 or later.
# See LICENSE for full text.
"""Fixed, unprivileged Linux procfs observations for one ordinary planner call."""
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
import errno
import hashlib
import json
import os
import re
import stat
import sys
import time

OPERATION = "linux_system_sample"
SCHEMA = "maez.linux_system_sample.v1"
ORIGIN = "local_daemon_procfs_view"
_BOOT = ("sys", "kernel", "random", "boot_id")
_OWNER_PLANNER = ContextVar("maez_linux_sample_owner_planner", default=False)
_CPU_FIELDS = ("context_switches", "runnable", "blocked")
_MEM_KEYS = {"MemTotal": "total_kib", "MemAvailable": "available_kib",
             "SwapTotal": "swap_total_kib", "SwapFree": "swap_free_kib"}
_PSI_NAMES = ("avg10", "avg60", "avg300")
_TARGETS = {
    "cpu": (("stat",), 65536, ("ticks", *_CPU_FIELDS)),
    "memory": (("meminfo",), 16384, tuple(_MEM_KEYS.values())),
    "cpu_pressure": (("pressure", "cpu"), 4096, ("some",)),
    "memory_pressure": (("pressure", "memory"), 4096, ("some", "full")),
    "io_pressure": (("pressure", "io"), 4096, ("some", "full")),
}
_DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | os.O_NOFOLLOW
_FILE = os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK


@contextmanager
def owner_planner_request():
    """Trusted in-process context, never an argument in model-supplied JSON."""
    token = _OWNER_PLANNER.set(True)
    try:
        yield
    finally:
        _OWNER_PLANNER.reset(token)


def in_owner_planner_request():
    return _OWNER_PLANNER.get()


def _read_proc(parts, cap):
    # Only _BOOT and _TARGETS supply components. Each directory and leaf is
    # anchored and opened no-follow. Different-device overmounts fail closed.
    with ExitStack() as stack:
        root = os.open("/proc", _DIR)
        stack.callback(os.close, root)
        device = os.fstat(root).st_dev
        parent = root
        for name in parts[:-1]:
            parent = os.open(name, _DIR, dir_fd=parent)
            stack.callback(os.close, parent)
            if os.fstat(parent).st_dev != device:
                raise OSError(errno.EXDEV, "procfs boundary")
        leaf = os.open(parts[-1], _FILE, dir_fd=parent)
        stack.callback(os.close, leaf)
        info = os.fstat(leaf)
        if not stat.S_ISREG(info.st_mode) or info.st_dev != device:
            raise OSError(errno.EXDEV, "procfs boundary")
        with os.fdopen(leaf, "rb", closefd=False) as reader:
            return reader.read(cap + 1)


def _uint(raw):
    if re.fullmatch(r"[0-9]{1,20}", raw):
        value = int(raw)
        if value <= (1 << 64) - 1:
            return value
    return None


def _row(lines, key):
    found = [fields[1:] for fields in lines if fields[0] == key]
    return found[0] if len(found) == 1 else []


def _single(fields):
    return _uint(fields[0]) if len(fields) == 1 else None


def _pressure(fields):
    if len(fields) != 4:
        return None
    averages = []
    for name, item in zip(_PSI_NAMES, fields[:3], strict=True):
        key, sep, raw = item.partition("=")
        if key != name or not sep or re.fullmatch(r"[0-9]{1,3}\.[0-9]{2}", raw) is None:
            return None
        value = int(raw.replace(".", ""))
        if value > 10000:
            return None
        averages.append(value)
    if not fields[3].startswith("total="):
        return None
    total = _uint(fields[3][6:])
    return averages + [total] if total is not None else None


def _values(target, raw, fields):
    # Discard the unterminated final line, including a capped partial row.
    lines = [parts for line in raw.split(b"\n")[:-1]
             if (parts := line.decode("ascii", errors="replace").split())]
    if target == "cpu":
        # Include the first eight aggregate time columns, excluding guest fields
        # that overlap user/nice. Do not compute a rate or imply monotone iowait.
        columns = _row(lines, "cpu")
        ticks = [_uint(value) for value in columns[:8]]
        return {"ticks": ticks if len(ticks) == 8 and None not in ticks else None,
                **dict(zip(_CPU_FIELDS, (_single(_row(lines, key))
                     for key in ("ctxt", "procs_running", "procs_blocked")), strict=True))}
    if target == "memory":
        result = {}
        for key, name in _MEM_KEYS.items():
            pair = _row(lines, key + ":")
            result[name] = _uint(pair[0]) if len(pair) == 2 and pair[1] == "kB" else None
        return result
    return {key: _pressure(_row(lines, key)) for key in fields}


def _boot():
    try:
        raw = _read_proc(_BOOT, 37)
    except OSError:
        return None
    if re.fullmatch(rb"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\n", raw):
        return hashlib.sha256(raw).hexdigest()
    return None


def encode(row):
    result = json.dumps(row, sort_keys=True, separators=(",", ":"), allow_nan=False, ensure_ascii=True)
    if len(result) > 800:
        raise RuntimeError("linux observation exceeds the existing transcript aperture")
    return result


def sample(target):
    if not in_owner_planner_request():
        raise PermissionError("Linux sample requires the ordinary owner planner")
    if type(target) is not str or target not in _TARGETS:
        raise ValueError("Choose a fixed aggregate Linux sample target")
    parts, cap, fields = _TARGETS[target]
    start = time.monotonic_ns()
    boot = _boot() if sys.platform == "linux" else None
    values = dict.fromkeys(fields)
    coverage = "not_linux"
    if sys.platform == "linux":
        try:
            raw = _read_proc(parts, cap)
        except OSError as error:
            coverage = {errno.EACCES: "permission_denied", errno.EPERM: "permission_denied",
                        errno.ENOENT: "file_unavailable", errno.ENOTDIR: "file_unavailable",
                        errno.EXDEV: "source_boundary", errno.ELOOP: "source_boundary"}.get(
                            error.errno, "read_unavailable")
        else:
            values = _values(target, raw[:cap], fields)
            if len(raw) > cap:
                coverage = "byte_cap_reached"
            elif None in values.values():
                coverage = "missing_or_invalid_fields"
            else:
                coverage = "selected_fields"
    stop = time.monotonic_ns()
    captured = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
    status = "unavailable"
    if any(value is not None for value in values.values()):
        status = "observed" if coverage == "selected_fields" and boot is not None else "partial"
    row = {"schema": SCHEMA, "origin": ORIGIN, "target": target, "standing": "local_sample_at_capture",
           "path": "/proc/" + "/".join(parts), "boot_sha256": boot, "utc_end": captured,
           "monotonic_ns": [start, stop], "status": status, "coverage": coverage, "values": values}
    if target == "cpu":
        row["tick_order"] = ["user", "nice", "system", "idle", "iowait", "irq", "softirq", "steal"]
    if target.endswith("_pressure"):
        row["row_order"] = ["avg10_centi_pct", "avg60_centi_pct", "avg300_centi_pct", "total_us"]
    return encode(row)


def delivered_observation(tool_result):
    """Admit native successful result bytes as an optional current-frame source."""
    action, params, delivered, success, state = tool_result
    if (action != "runtime_observe" or not isinstance(params, dict) or params.get("operation") != OPERATION
            or success is not True or not isinstance(state, dict) or state.get("authority_decision") != "permitted"
            or state.get("execution_started") is not True or state.get("execution_completed") is not True
            or state.get("result_status") != "success" or not isinstance(delivered, str) or len(delivered) > 800):
        return False
    root = state.get("execution_root_id")
    if type(root) is not str or re.fullmatch(r"[0-9a-f]{32}", root) is None:
        return False
    try:
        row = json.loads(delivered)
        return (type(row) is dict and row.get("schema") == SCHEMA and row.get("origin") == ORIGIN
                and row.get("target") == params.get("target") and row.get("standing") == "local_sample_at_capture"
                and row.get("status") in ("observed", "partial") and encode(row) == delivered)
    except (TypeError, ValueError, RuntimeError):
        return False
