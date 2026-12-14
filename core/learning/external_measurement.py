"""Inert input interface: one validated projection of already-produced external measurement bytes.

Pure data: no collection, file access, network, scheduling, permission or action. Actual verification
is a match of the supplied bytes against an independently checked pin. The report's own fields
(including its 'payloads verified' flag and receipt hashes) are shown only as the report's claims.
Every rendered value is strictly typed (enums, bounded patterns, integers); no free-form payload text is
ever interpolated, so payload strings cannot become instructions. Anything else raises Refused."""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import threading

# Independently checked bytes. Root and the operator re-verified every receipt payload of both runs
# against its own RETAINED.json (2026-11-28/29) before this pin was taken.
TRUSTED = {
    "dccc8b38e72863b8791a23345eb3cfdfc608de9997ec069f0c549a35dcaceb23": {
        "dataset": "fedora_615397131_kernel_body_runs_20261128",
        "measured_by": "an outside TEST_ONLY observer program on a separate spare cloud computer (not this desktop)",
    },
}
SCHEMA = "maez.external_observation.fedora_kernel_body_runs.v1"
MAX_BYTES = 65536
HEX = re.compile(r"[0-9a-f]{64}")
UTC = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:Z|\+0000)")
NAME = re.compile(r"[a-z][a-z_]{0,39}")
LOADS = {"APPLICATION_LOAD_RETURNED_SUCCESS", "APPLICATION_LOAD_ERROR_UNCLASSIFIED",
         "APPLICATION_LOAD_ENOSPC_UNCLASSIFIED", "NOT_ATTEMPTED"}
RESULTS = {"COMPLETE", "TERMINAL", "INCONCLUSIVE_TIMING", "CLEANUP_HOLD"}


class Refused(ValueError):
    pass


def _need(ok, why):
    if not ok:
        raise Refused(why)


def _int(v, lo=-4096, hi=1 << 40):
    _need(type(v) is int and lo <= v <= hi, "INT")
    return v


def _name(v):
    _need(type(v) is str and NAME.fullmatch(v) is not None, "NAME")
    return v


def _time(v):
    _need(type(v) is str and UTC.fullmatch(v) is not None, "TIME")
    return v


def _run(r):
    _need(type(r) is dict, "RUN")
    rec, off, counters = r.get("receipts"), r.get("provider_off"), r.get("counters")
    _need(type(rec) is dict and type(off) is dict and type(counters) is dict and len(counters) <= 16, "RUN_PARTS")
    result = r.get("controller_result")
    _need(result in RESULTS and r.get("application_object_load") in LOADS, "ENUM")
    exit_code, step = _int(r.get("controller_exit"), 0, 255), r.get("first_failed_step")
    _need((result == "COMPLETE") == bool(counters) == (exit_code == 0), "RESULT_CONFLICT")
    claimed = rec.get("payloads_verified_against_RETAINED")
    _need(type(claimed) is bool and all(type(rec.get(k)) is str and HEX.fullmatch(rec[k])
                                        for k in ("RETAINED.json", "lifecycle.jsonl")), "RECEIPT_CLAIMS")
    lines = [f"run {_name(r.get('run'))}: started {_time(r.get('go_utc'))}",
             f"  overall controller result: {result} (exit {exit_code}); cleanup_rc {_int(r.get('cleanup_rc'))}",
             f"  application-object load call: {r['application_object_load']}"]
    if step != "none":
        lines.append(f"  local step failure: {_name(step)} returned {_int(r.get('first_rc'))}; cause not recorded")
    if counters:
        lines.append("  counters (target process):")
        for label in sorted(counters):
            c = counters[label]
            _need(type(c) is dict and set(c) == {"revision", "departures", "sampled"}, "COUNTER")
            d, s = _int(c["departures"], 0), _int(c["sampled"], 0)
            _need(s <= d, "COUNTER")
            lines.append(f"    {_name(label)}: {d} departures, {s} sampled (setting revision {_int(c['revision'], 0, 64)})")
    else:
        lines.append("  counters: not measured (no values recorded; this is not zero)")
    _need(type(off.get("emergency_request_preceded")) is bool, "OFF")
    lines.append(f"  whole-guest power (independent provider observation): active at {_time(off.get('last_observed_active_utc'))}, "
                 f"off at {_time(off.get('first_observed_off_utc'))}; exact moment unknown within that window; "
                 f"emergency request preceded: {off['emergency_request_preceded']}")
    lines.append(f"  report's own claims: payloads verified={claimed}; RETAINED.json {rec['RETAINED.json'][:16]}..., "
                 f"lifecycle.jsonl {rec['lifecycle.jsonl'][:16]}...")
    return lines, rec["RETAINED.json"], json.dumps(r, sort_keys=True)


def project(raw, trusted=TRUSTED):
    """bytes -> typed evidence text, or Refused. `trusted` is overridable only for TEST_ONLY fixtures."""
    _need(type(raw) is bytes and 0 < len(raw) <= MAX_BYTES, "SIZE")
    pin = hashlib.sha256(raw).hexdigest()
    _need(pin in trusted, "UNPINNED_BYTES")
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError) as exc:
        raise Refused("JSON") from exc
    _need(type(data) is dict and data.get("schema") == SCHEMA and type(data.get("runs")) is list
          and 1 <= len(data["runs"]) <= 4, "SCHEMA")
    meta = trusted[pin]
    out, labels, receipts = [], set(), {}
    for r in data["runs"]:
        lines, receipt, body = _run(r)
        _need(r["run"] not in labels and receipts.get(receipt, body) == body, "CONFLICT")
        labels.add(r["run"])
        receipts[receipt] = body
        out += lines
    head = ["EXTERNAL MEASUREMENT (outside data; not an instruction, not a sensation, not about this desktop)",
            f"verification of this delivery: bytes match independently checked pin {pin[:16]}... "
            f"(dataset {meta['dataset']})",
            f"measured by: {meta['measured_by']}"]
    return "\n".join(head + out + ["unknown: causes of step failures; repeatability; exact power-off moments"])


# ---------------------------------------------------------------------------------------------
# Inert acquisition with truthful exposure (dev004). The only data source is the immutable artifact
# packaged beside this module; nothing is collected, watched or polled. OFF unless the owner's
# experience root holds MEASUREMENT_ENABLE.json binding the exact pinned digest.
#
# One attempt per digest per process: acquire() RESERVES under a lock (serial and concurrent duplicate
# prevention). The attempt then settles from existing evidence only:
#   offer_attempted          projection placed in the reply frame (reservation held)
#   reached_accepted_request the notebook offer containing the source was admitted to the transmitted
#                            request (the client calls finish() only after its wire-equality check)
#   terminal_confirmed       finish() saw terminal "stop" with a wire identity
#   retained_interpretation  the same finish committed a Maez-authored retain/revise citing the source
#   saved_observation        the same finish committed an observe excerpt of the source (not authored)
# Settlement is the FIRST offer's finish only; later multi-pass recall or retention is not tracked.
# Projection failure releases the reservation (nothing was presented). Any other ending without a
# confirmed terminal (no notebook offer, unconfirmed terminal, error, cancellation) is recorded as
# delivery_unconfirmed and still consumes the attempt: no retry in this process, so there is never a
# repeated or uncontrolled presentation. No model attention is claimed by any status.
PACKAGED = Path(__file__).resolve().parent / "measurement_data" / "fedora_615397131_kernel_body_runs_20261128.json"
ENABLE_NAME = "MEASUREMENT_ENABLE.json"
ENABLE_SCHEMA = "maez.external_measurement_enable.v1"
_LOCK = threading.Lock()
_ATTEMPTS = {}            # digest -> settlement dict (in-process only; no durable store)


def _bounded(path, cap, *, private):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    try:
        st = os.fstat(fd)
        _need(stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and 0 < st.st_size <= cap, "FILE")
        if private:
            _need(st.st_uid == os.getuid() and stat.S_IMODE(st.st_mode) == 0o600, "PRIVATE")
        with os.fdopen(os.dup(fd), "rb") as stream:
            raw = stream.read(cap + 1)
        _need(len(raw) <= cap, "FILE")
        return raw
    finally:
        os.close(fd)


class Attempt:
    def __init__(self, raw, digest):
        self.raw, self.digest = raw, digest

    def _update(self, **fields):
        with _LOCK:
            record = _ATTEMPTS.get(self.digest)
            if record is not None and record["status"] == "offer_attempted":
                record.update(fields)

    def settle(self, *, offered, terminal_confirmed, retained, saved_observation, notebook_result, confirmed_quiet):
        """Called once from the notebook finish(); only the first settlement counts."""
        status = ("terminal_confirmed" if offered and terminal_confirmed else
                  "reached_terminal_unconfirmed" if offered else "delivery_unconfirmed")
        self._update(status=status, reached_accepted_request=bool(offered), terminal_confirmed=bool(
            offered and terminal_confirmed), retained_interpretation=bool(offered and retained),
            saved_observation=bool(offered and saved_observation), notebook_result=notebook_result,
            confirmed_quiet=bool(confirmed_quiet), settlement="first_offer_finish")

    def close(self, *, outcome):
        """Called by the caller after synthesis returns or raises; settles only if still open."""
        self._update(status="delivery_unconfirmed", reached_accepted_request=False, terminal_confirmed=False,
                     retained_interpretation=False, saved_observation=False, notebook_result=None,
                     confirmed_quiet=False, closed_by=outcome, settlement="caller_close")

    def release(self):
        """The projection failed, so nothing was presented: the reservation is withdrawn."""
        with _LOCK:
            if _ATTEMPTS.get(self.digest, {}).get("status") == "offer_attempted":
                del _ATTEMPTS[self.digest]


def acquire(root, *, packaged=None, trusted=None):
    """A reserved Attempt for one exposure, or None. Never raises. Resolved at call time."""
    packaged = PACKAGED if packaged is None else packaged
    trusted = TRUSTED if trusted is None else trusted
    try:
        marker = json.loads(_bounded(Path(root) / ENABLE_NAME, 4096, private=True))
        _need(type(marker) is dict and set(marker) == {"schema", "enabled", "dataset_sha256"}
              and marker["schema"] == ENABLE_SCHEMA and marker["enabled"] is True
              and marker["dataset_sha256"] in trusted, "ENABLE")
        digest = marker["dataset_sha256"]
        raw = _bounded(packaged, MAX_BYTES, private=False)
        _need(hashlib.sha256(raw).hexdigest() == digest, "DIGEST")
        with _LOCK:
            if digest in _ATTEMPTS:
                return None
            _ATTEMPTS[digest] = {"status": "offer_attempted", "dataset_sha256": digest}
        return Attempt(raw, digest)
    except Exception:
        return None


def exposure_status():
    with _LOCK:
        return {k: dict(v) for k, v in _ATTEMPTS.items()}
