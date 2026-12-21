"""Live continuous body organ: one crash-isolated child that senses, journals, learns.

Leaf module: standard library and numpy at import time. The child loads the sibling
``body_stream.py`` and ``placenta_lifelong_core.py`` by file path, so it never pays
for (or depends on) the heavy organs the ``core.plastic`` package imports.

Three parts, all mechanism and no opinion:

* **Activity register** (parent writes, child reads; shared memory, seqlock). The
  daemon's hooks mark three anonymous slots while a model call, an action, or a
  workshop job is running. A hook costs a handful of memory writes under a lock
  that is held only for those writes, never across the call it brackets, queues
  any re-entrant write without deadlocking, and is nothing at all while no organ
  runs. The child turns the cumulative active time into the fraction of each tick
  a slot was busy, then permutes the slots with a seed fixed at birth, so the
  core is never told which slot is which.
* **Child process** (``LiveContinuousBodyOrgan``). Bound to its parent process's
  lifetime through an inherited lifeline pipe (surviving the thread that spawned
  it, exiting promptly if the parent dies even mid-register-write), runs at the
  lowest priority on the efficiency processors inside whatever processor set it
  inherited (it only ever narrows that set), samples ``BodyStream`` once a tick
  with the real measured ``dt``, validates inputs before appending the tick to
  the journal *before* the core sees it, and publishes the core's own snapshot to
  a second shared-memory board the parent can read without waiting, blocking or
  disk I/O.
* **Biography** (``Biography``). ``birth.json`` is written once and never again.
  Ticks and authenticated regime transitions are framed records (length, CRC32,
  chained SHA-256 rooted in the birth file) in ``seg_NNNNNN.bin``; a full segment
  is sealed as a read-only ``.bin.zlib`` whose bytes are verified equal before
  the uncompressed duplicate is removed. ``checkpoint.bin`` is replaced
  atomically and is only ever an accelerator: restart verifies the entire chain
  from genesis across every sealed segment and the active tail, replays the
  records after the checkpoint, and charges the first new tick the real downtime.
  A changed channel ledger opens an authenticated transition record in the same
  hash chain and never resets anything. Only a genuinely incomplete final frame
  cut short by a kill is set aside as ``.torn``; any complete frame that fails
  CRC or chain checks refuses to start without changing a byte.

What reaches Maez is ``format_continuous_body_facts``: the core's own numbers in a
closed vocabulary, ``unknown`` where the core does not support a number. Nothing
here names a sensor, picks a feature, or compares a measurement with a threshold.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import logging
import math
import mmap
import os
import re
import secrets
import select
import signal
import struct
import subprocess
import sys
import threading
import time
import zlib
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import fcntl
import numpy as np

logger = logging.getLogger("maez.plastic.continuous_body")

SLOT_MODEL, SLOT_ACTION, SLOT_WORKSHOP = 0, 1, 2
N_SLOTS = len((SLOT_MODEL, SLOT_ACTION, SLOT_WORKSHOP))
DEFAULT_TICK_S = 1.0
SEGMENT_RECORDS = 3600
CHECKPOINT_RECORDS = 1800
STOP_PATIENCE_S = 10.0
EXIT_SETUP, EXIT_BIOGRAPHY, EXIT_STORAGE = 2, 3, 4
SCHEMA = "continuous_body.v1"
SEGMENT_MAGIC = b"MAEZCB2\n"
CHECKPOINT_MAGIC = b"MAEZCK2\n"
NVML_SONAME = "libnvidia-ml.so.1"
ENABLE_FLAG = "MAEZ_CONTINUOUS_BODY_ENABLED"
UNTIL_FLAG = "MAEZ_CONTINUOUS_BODY_ENABLED_UNTIL"
CONSENT_FLAG = "MAEZ_CONTINUOUS_BODY_CONSENT_STATE"
PAUSE_FLAG = ENABLE_FLAG
PERSISTENT_CONSENT = "persistent_post_review"
CORE_CLASS = "LifelongBodyCore"

CONSTANT_AUDIT = {
    -1: "structural: index before the first segment exists",
    0: "structural: empty, first index, SLOT_MODEL, _KIND_TICK, clean exit, lower clip of a fraction",
    1: "structural: SLOT_ACTION, _KIND_TRANSITION, one step, seqlock odd bit, upper clip of a "
    "fraction, DEFAULT_TICK_S (one tick a second: the sampler's own duty budget, not this, "
    "decides how often each source is read)",
    2: "structural: SLOT_WORKSHOP, a completed seqlock write, EXIT_SETUP",
    3: "structural: EXIT_BIOGRAPHY (exit status of a refused biography)",
    4: "structural: EXIT_STORAGE (exit status of a refused write); also the number of "
    "times a reader re-tries a seqlock that changed under it before answering "
    "'nothing known' instead of waiting",
    19: "host budget: the lowest scheduling priority Linux offers",
    32: "structural: bits of each birth seed",
    292: "structural: file mode r--r--r-- of the birth file, torn sidecars and sealed segments",
    384: "structural: file mode rw------- of the lock file and working files",
    1800: "durability budget: CHECKPOINT_RECORDS (ticks between journal fsync plus "
    "checkpoint; roughly 30 minutes at 1 Hz to bound replay work and SSD rewrites)",
    3600: "storage budget: SEGMENT_RECORDS (ticks per sealed segment)",
    10.0: "host budget: STOP_PATIENCE_S (seconds a clean stop may take before a kill)",
    4096: "structural: bytes read to peek a segment header or drain a wakeup pipe",
    1_000_000_000: "structural: nanoseconds in a second",
}

_READ_ONLY, _PRIVATE = 0o444, 0o600
_NICE = 19
_SEED_BITS = 32
_READ_TRIES = 4
_PEEK_BYTES = 4096
_NS = 1_000_000_000
_EFFICIENT_CPUS = "/sys/devices/cpu_atom/cpus"
_ON = ("1", "true", "yes", "on")
_STOP_SIGNALS = (signal.SIGTERM, signal.SIGINT)
_SEGMENT_NAME = re.compile(r"^seg_(\d+)\.bin(\.zlib)?$")
_UTC_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]00:00)$")
_DIGEST = hashlib.sha256().digest_size
_DIGEST_HEX = len(hashlib.sha256().hexdigest())
_KIND_TICK, _KIND_TRANSITION = 0, 1
_SEQ = struct.Struct("<Q")
_SLOT = struct.Struct("<QQQ")  # active nanoseconds, in flight, monotonic ns the run began
_SEG = struct.Struct(f"<{len(SEGMENT_MAGIC)}sQQ{_DIGEST}s")  # magic, index, first seq, prior head
_FRAME_HEAD = struct.Struct("<II")  # payload bytes, CRC32 of payload plus chain hash
_FRAME = struct.Struct("<III")  # payload bytes, body CRC32, header CRC32(head + _FRAME_HEAD)
_KIND = struct.Struct("<B")
_RECORD = struct.Struct("<QddIII")  # seq, wall time, dt, regime, slots, channels
_TRANSITION = struct.Struct(f"<QdI{_DIGEST_HEX}sII")  # seq, wall, regime, digest, ch, act
_CKPT = struct.Struct(f"<{len(CHECKPOINT_MAGIC)}sQ{_DIGEST}s{_DIGEST}s{_DIGEST_HEX}sIdQ")
_WHOLE = ("ticks", "regime", "channels", "arrived")
_REAL = (
    "coverage", "coupling", "self_effect", "coupled_excess", "uncoupled_excess",
    "innovation", "uncertainty", "cal_bias",
)  # fmt: skip
_FLAGS = ("coupled_supported", "uncoupled_supported", "alive")
SNAPSHOT_FIELDS = ("published_mono_ns", *_WHOLE, *_REAL, *_FLAGS)
_BOARD = struct.Struct(f"<{len(_WHOLE) + len(('published_mono_ns', 'flags'))}Q{len(_REAL)}d")

_mono_ns = time.monotonic_ns


class BiographyError(ValueError):
    """The biography on disk cannot be continued as it stands. Never start fresh."""


class _DeadlineExpired(Exception):
    """Observation timebox expired before any state mutation could occur."""


# ── shared memory: activity register and snapshot board ─────────────────────


def _shared(name, size):
    fd = os.memfd_create(name)
    try:
        os.ftruncate(fd, size)
    except BaseException:
        os.close(fd)
        raise
    return fd


class ActivityRegister:
    """Per-slot cumulative active time. One process writes, another reads."""

    SIZE = _SEQ.size + N_SLOTS * _SLOT.size

    def __init__(self, fd):
        self.fd = fd
        try:
            self._map = mmap.mmap(fd, self.SIZE)
        except BaseException:
            self.fd = None
            os.close(fd)
            raise

    @classmethod
    def create(cls):
        return cls(_shared("maez-continuous-body-activity", cls.SIZE))

    @classmethod
    def attach(cls, fd):
        return cls(fd)

    def _slot(self, slot):
        return _SLOT.unpack_from(self._map, _SEQ.size + slot * _SLOT.size)

    def _write(self, slot, active, inflight, since):
        (seq,) = _SEQ.unpack_from(self._map, 0)
        _SEQ.pack_into(self._map, 0, seq + 1)
        _SLOT.pack_into(self._map, _SEQ.size + slot * _SLOT.size, active, inflight, since)
        _SEQ.pack_into(self._map, 0, seq + 2)

    def mark(self, slot, step, now_ns):
        """One call began (``step`` > 0) or ended. Caller holds the writers' lock."""
        active, inflight, since = self._slot(slot)
        if step > 0:
            if not inflight:
                since = now_ns
            inflight += 1
        elif inflight:
            inflight -= 1
            if not inflight:
                active += max(now_ns - since, 0)
        self._write(slot, active, inflight, since)

    def gauge(self, slot, count, now_ns):
        """``count`` runs are in flight right now. Caller holds the writers' lock."""
        active, inflight, since = self._slot(slot)
        count = max(int(count), 0)
        if inflight and not count:
            active += max(now_ns - since, 0)
        elif count and not inflight:
            since = now_ns
        self._write(slot, active, count, since)

    def _stable(self, abandon=None):
        for _ in range(_READ_TRIES):
            (before,) = _SEQ.unpack_from(self._map, 0)
            rows = [self._slot(slot) for slot in range(N_SLOTS)]
            (after,) = _SEQ.unpack_from(self._map, 0)
            if before == after and not before & 1:
                return rows
            if abandon is not None and abandon():
                return None
            time.sleep(0)  # a writer is a few memory writes from done
        return None

    def inflight(self, *, abandon=None):
        rows = self._stable(abandon=abandon)
        return None if rows is None else [row[1] for row in rows]

    def cumulative(self, now_ns, *, abandon=None):
        """Nanoseconds each slot has been busy up to ``now_ns`` (exact integers), or None."""
        rows = self._stable(abandon=abandon)
        if rows is None:
            return None
        return np.array(
            [
                active + (max(now_ns - since, 0) if inflight else 0)
                for active, inflight, since in rows
            ],
            dtype=np.int64,
        )

    def close(self):
        if self.fd is not None:
            self._map.close()
            os.close(self.fd)
            self.fd = None


def exposure(before, after, wall_ns):
    """Fraction of ``wall_ns`` each slot was busy between two cumulative readings."""
    if wall_ns > 0:
        return np.clip((after - before) / float(wall_ns), 0.0, 1.0)
    return np.zeros(len(after))


def slot_order(seed):
    """The birth permutation of the slots: the core never learns which is which."""
    return np.random.default_rng(int(seed)).permutation(N_SLOTS)


_REGISTER_LOCK = threading.RLock()
_DRAINING = False
_PENDING = deque()
_REGISTER = None


def _touch(register, write, slot, amount):
    global _DRAINING
    try:
        _PENDING.append((register, write, slot, amount, _mono_ns()))
        with _REGISTER_LOCK:
            if _DRAINING:
                return  # outer frame on this thread will drain our queued mark
            while _PENDING:
                _DRAINING = True
                try:
                    while _PENDING:
                        reg, fn, sl, amt, ts = _PENDING.popleft()
                        try:
                            fn(reg, sl, amt, ts)
                        except Exception:  # a closed register must never reach the caller
                            pass
                finally:
                    _DRAINING = False
    except Exception:
        pass


class activity_span:
    """``with activity_span(slot):`` marks the slot busy for the body of the block.

    Nothing happens while no organ runs. The lock is taken twice for a few memory
    writes, never across the block, and the block's own exceptions pass through.
    """

    __slots__ = ("_register", "_slot")

    def __init__(self, slot):
        self._slot, self._register = slot, None

    def __enter__(self):
        register = _REGISTER
        if register is not None:
            self._register = register
            _touch(register, ActivityRegister.mark, self._slot, 1)

    def __exit__(self, *exc):
        if self._register is not None:
            _touch(self._register, ActivityRegister.mark, self._slot, 0)
        return False


def set_slot_active_count(slot, count):
    """Gauge form of the hook, for work whose runs are counted rather than bracketed."""
    register = _REGISTER
    if register is not None:
        _touch(register, ActivityRegister.gauge, slot, count)


def _whole(value):
    try:
        return max(int(value), 0)
    except (TypeError, ValueError, OverflowError):
        return 0


def _real(value):
    if isinstance(value, np.ndarray):
        value = value.item() if value.size == 1 else math.nan
    try:
        return float(value)
    except (TypeError, ValueError):
        return math.nan


class SnapshotBoard:
    """The core's latest snapshot as fixed-width numbers. One writer, lock-free readers."""

    SIZE = _SEQ.size + _BOARD.size

    def __init__(self, fd):
        self.fd = fd
        try:
            self._map = mmap.mmap(fd, self.SIZE)
        except BaseException:
            self.fd = None
            os.close(fd)
            raise

    @classmethod
    def create(cls):
        return cls(_shared("maez-continuous-body-snapshot", cls.SIZE))

    @classmethod
    def attach(cls, fd):
        return cls(fd)

    def publish(self, snapshot, now_ns, *, alive):
        flags = dict(snapshot, alive=alive)
        bits = sum(1 << i for i, name in enumerate(_FLAGS) if flags.get(name) is True)
        (seq,) = _SEQ.unpack_from(self._map, 0)
        _SEQ.pack_into(self._map, 0, seq + 1)
        _BOARD.pack_into(
            self._map,
            _SEQ.size,
            _whole(now_ns),
            *(_whole(snapshot.get(name)) for name in _WHOLE),
            bits,
            *(_real(snapshot.get(name)) for name in _REAL),
        )
        _SEQ.pack_into(self._map, 0, seq + 2)

    def read(self):
        """The last published snapshot, or None. Never waits, never raises."""
        try:
            for _ in range(_READ_TRIES):
                (before,) = _SEQ.unpack_from(self._map, 0)
                row = _BOARD.unpack_from(self._map, _SEQ.size)
                (after,) = _SEQ.unpack_from(self._map, 0)
                if before == after and not before & 1:
                    break
            else:
                return None
            if not before:
                return None
        except Exception:
            return None
        whole, bits, real = row[: len(_WHOLE) + 1], row[len(_WHOLE) + 1], row[len(_WHOLE) + 2 :]
        snap = dict(zip(("published_mono_ns", *_WHOLE), whole, strict=True))
        snap.update(zip(_REAL, real, strict=True))
        snap.update((name, bool(bits & (1 << i))) for i, name in enumerate(_FLAGS))
        return snap

    def close(self):
        if self.fd is not None:
            self._map.close()
            os.close(self.fd)
            self.fd = None


# ── durable biography ───────────────────────────────────────────────────────


@dataclass(frozen=True)
class Record:
    seq: int
    wall_ts: float
    dt: float
    regime: int
    action_u: np.ndarray
    values: np.ndarray


@dataclass(frozen=True)
class Transition:
    seq: int
    wall_ts: float
    regime: int
    ledger_digest: str
    n_channels: int
    n_actions: int


@dataclass(frozen=True)
class Checkpoint:
    journal_seq: int
    head: bytes
    genesis: bytes
    ledger_digest: str
    regime: int
    last_wall: float
    state: bytes


@dataclass
class _Segment:
    index: int
    first: int
    prior: bytes
    entries: list
    chains: list
    valid: int
    torn: bytes

    @property
    def head(self):
        return self.chains[-1] if self.chains else self.prior


def _check_digest(digest):
    if not isinstance(digest, str) or len(digest) != _DIGEST_HEX or not digest.isascii():
        raise BiographyError("ledger digest must be a 64-character hex string")
    try:
        bytes.fromhex(digest)
    except ValueError as exc:
        raise BiographyError("ledger digest must be valid hex") from exc
    return digest


def _encode(entry):
    if isinstance(entry, Transition):
        digest = _check_digest(entry.ledger_digest).encode("ascii")
        return _KIND.pack(_KIND_TRANSITION) + _TRANSITION.pack(
            entry.seq, entry.wall_ts, entry.regime, digest, entry.n_channels, entry.n_actions
        )
    return (
        _KIND.pack(_KIND_TICK)
        + _RECORD.pack(
            entry.seq, entry.wall_ts, entry.dt, entry.regime,
            len(entry.action_u), len(entry.values),
        )
        + np.asarray(entry.action_u, dtype="<f8").tobytes()
        + np.asarray(entry.values, dtype="<f8").tobytes()
    )  # fmt: skip


def _decode(payload):
    try:
        (kind,) = _KIND.unpack_from(payload, 0)
    except struct.error as exc:
        raise BiographyError("empty journal entry") from exc
    if kind == _KIND_TRANSITION:
        if len(payload) != _KIND.size + _TRANSITION.size:
            raise BiographyError("transition entry has the wrong length")
        seq, wall_ts, regime, digest_raw, n_channels, n_actions = _TRANSITION.unpack_from(
            payload, _KIND.size
        )
        try:
            digest = _check_digest(digest_raw.decode("ascii"))
        except UnicodeDecodeError as exc:
            raise BiographyError("transition digest is not ASCII hex") from exc
        return Transition(seq, wall_ts, regime, digest, n_channels, n_actions)
    if kind == _KIND_TICK:
        try:
            seq, wall_ts, dt, regime, n_actions, n_channels = _RECORD.unpack_from(
                payload, _KIND.size
            )
        except struct.error as exc:
            raise BiographyError("record header is truncated") from exc
        offset = _KIND.size + _RECORD.size
        body_bytes = len(payload) - offset
        float_size = np.dtype("<f8").itemsize
        if body_bytes != (n_actions + n_channels) * float_size:
            raise BiographyError(f"record {seq} has the wrong length")
        body = np.frombuffer(payload, dtype="<f8", offset=offset)
        return Record(seq, wall_ts, dt, regime, body[:n_actions].copy(), body[n_actions:].copy())
    raise BiographyError(f"unknown journal entry kind {kind}")


def _parse_header(data, name):
    try:
        magic, index, first, prior = _SEG.unpack_from(data, 0)
    except struct.error as exc:
        raise BiographyError(f"{name}: no segment header") from exc
    if magic != SEGMENT_MAGIC:
        raise BiographyError(f"{name}: not a segment")
    return index, first, prior


def _parse_segment(data, name, n_channels, n_actions):
    """Walk a segment's frames, verifying header, dimensions, CRC and chain.

    Only an incomplete frame at EOF with a valid authenticated header and expected
    payload size (or shorter than a frame header) is a torn write. Any corrupted
    length, header, CRC, chain hash, decode, or sequence fails closed.
    """
    index, first, prior = _parse_header(data, name)
    frame_sz = _FRAME.size
    digest_sz = _DIGEST
    kind_sz = _KIND.size
    rec_hdr_sz = _RECORD.size
    trans_sz = kind_sz + _TRANSITION.size
    float_sz = np.dtype("<f8").itemsize
    seq_sz = _SEQ.size
    offset, head, entries, chains = _SEG.size, prior, [], []
    cur_ch, cur_act = int(n_channels), int(n_actions)
    total_len = len(data)
    while offset < total_len:
        try:
            size, crc, head_crc = _FRAME.unpack_from(data, offset)
        except struct.error:  # incomplete frame header at EOF
            break
        if zlib.crc32(head + _FRAME_HEAD.pack(size, crc)) != head_crc:
            raise BiographyError(f"{name}: damaged frame header at byte {offset}")
        rec_sz = kind_sz + rec_hdr_sz + (cur_ch + cur_act) * float_sz
        if size not in (rec_sz, trans_sz):
            raise BiographyError(f"{name}: invalid frame length {size} at byte {offset}")
        rem = total_len - offset
        if rem > frame_sz:
            kind = data[offset + frame_sz]
            if kind == _KIND_TICK:
                if size != rec_sz:
                    raise BiographyError(f"{name}: record length mismatch at byte {offset}")
            elif kind == _KIND_TRANSITION:
                if size != trans_sz:
                    raise BiographyError(f"{name}: transition length mismatch at byte {offset}")
            else:
                raise BiographyError(f"{name}: unknown entry kind {kind} at byte {offset}")
        if rem >= frame_sz + kind_sz + seq_sz:
            (entry_seq,) = _SEQ.unpack_from(data, offset + frame_sz + kind_sz)
            if entry_seq != first + len(entries):
                raise BiographyError(f"{name}: entry {entry_seq} is out of order")
        end = offset + frame_sz + size + digest_sz
        if end > total_len:  # authenticated incomplete frame cut short before EOF
            break
        payload = data[offset + frame_sz : end - digest_sz]
        chain = data[end - digest_sz : end]
        if zlib.crc32(payload + chain) != crc:
            raise BiographyError(f"{name}: damaged frame at byte {offset}")
        if hashlib.sha256(head + payload).digest() != chain:
            raise BiographyError(f"{name}: hash chain broken at byte {offset}")
        entry = _decode(payload)
        if entry.seq != first + len(entries):
            raise BiographyError(f"{name}: entry {entry.seq} is out of order")
        if isinstance(entry, Transition):
            if entry.n_channels <= 0 or entry.n_actions <= 0:
                raise BiographyError(f"{name}: transition {entry.seq} shape must be positive")
            cur_ch, cur_act = entry.n_channels, entry.n_actions
        entries.append(entry)
        chains.append(chain)
        head, offset = chain, end
    return _Segment(index, first, prior, entries, chains, offset, data[offset:])


def _write_whole(path, data, mode):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())


def _sync_dir(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _genesis(birth_bytes):
    return hashlib.sha256(SCHEMA.encode() + birth_bytes).digest()


def _parse_birth(birth_bytes):
    try:
        birth = json.loads(birth_bytes)
        digest = _check_digest(birth["ledger_digest"])
        n_channels = int(birth["n_channels"])
        n_actions = int(birth["n_actions"])
        if n_channels <= 0 or n_actions <= 0:
            raise ValueError("shape must be positive")
    except (ValueError, KeyError, TypeError) as exc:
        raise BiographyError(f"birth.json: {exc}") from exc
    return birth, digest, n_channels, n_actions


def _listing(root):
    """index -> {sealed: bool -> path} for every segment file, which must be 0..n-1."""
    found = {}
    if root.is_dir():
        for path in root.iterdir():
            match = _SEGMENT_NAME.match(path.name)
            if match:
                found.setdefault(int(match.group(1)), {})[bool(match.group(2))] = path
    if sorted(found) != list(range(len(found))):
        raise BiographyError(f"segments are not contiguous: {sorted(found)}")
    for index in range(len(found) - 1):
        if True not in found[index]:
            raise BiographyError(f"segment {index} was never sealed but is not the last")
    return found


def _load_segment(entry, *, tail, n_channels, n_actions):
    """Parsed segment. A sealed copy wins over (and must equal) a leftover raw one."""
    if True in entry:
        path = entry[True]
        try:
            data = zlib.decompress(path.read_bytes())
        except zlib.error as exc:
            raise BiographyError(f"{path.name}: sealed segment does not decompress") from exc
        if False in entry and entry[False].read_bytes() != data:
            raise BiographyError(f"{path.name}: sealed and raw copies differ")
        segment = _parse_segment(data, path.name, n_channels, n_actions)
        if segment.torn:
            raise BiographyError(f"{path.name}: sealed segment has trailing bytes")
        return segment
    segment = _parse_segment(entry[False].read_bytes(), entry[False].name, n_channels, n_actions)
    if segment.torn and not tail:
        raise BiographyError(f"{entry[False].name}: torn but not the last segment")
    return segment


def _walk_verified(root):
    """Yield every segment from genesis (index 0), checking chain, regimes and shapes."""
    root = Path(root)
    found = _listing(root)
    birth_path = root / "birth.json"
    if not birth_path.is_file():
        raise BiographyError("journal without a birth file" if found else "never born")
    birth_bytes = birth_path.read_bytes()
    _, _, n_channels, n_actions = _parse_birth(birth_bytes)
    genesis = _genesis(birth_bytes)
    regime, previous = 0, None
    for index in range(len(found)):
        segment = _load_segment(
            found[index],
            tail=index == len(found) - 1,
            n_channels=n_channels,
            n_actions=n_actions,
        )
        if segment.index != index:
            raise BiographyError(f"segment file {index} holds segment {segment.index}")
        if previous is not None:
            if segment.prior != previous.head or segment.first != previous.first + len(
                previous.entries
            ):
                raise BiographyError(f"segment {index} does not continue segment {index - 1}")
        elif segment.first or segment.prior != genesis:
            raise BiographyError("first segment is not rooted in this birth file")
        for item in segment.entries:
            if isinstance(item, Transition):
                if item.regime != regime + 1 or item.n_channels <= 0 or item.n_actions <= 0:
                    raise BiographyError(f"transition {item.seq} is out of sequence")
                regime = item.regime
                n_channels, n_actions = item.n_channels, item.n_actions
            else:
                if item.regime != regime:
                    raise BiographyError(f"record {item.seq} does not match regime {regime}")
                if len(item.values) != n_channels or len(item.action_u) != n_actions:
                    raise BiographyError(f"record {item.seq} shape does not match regime {regime}")
        previous = segment
        yield segment


def read_biography(state_dir):
    """Every entry (Record and Transition) from the first, verified as read. Read-only."""
    for segment in _walk_verified(state_dir):
        yield from segment.entries


def verify_biography(state_dir):
    """Offline full-chain check from the birth file to the last entry. Read-only."""
    root = Path(state_dir)
    records = regimes = entries = segments = torn = 0
    head = None
    for segment in _walk_verified(root):
        segments += 1
        entries += len(segment.entries)
        for item in segment.entries:
            if isinstance(item, Transition):
                regimes += 1
            else:
                records += 1
        torn += len(segment.torn)
        head = segment.head
    if head is None:
        birth_bytes = (root / "birth.json").read_bytes()
        _parse_birth(birth_bytes)
        head = _genesis(birth_bytes)
    return dict(
        records=records, regimes=regimes, entries=entries, segments=segments,
        head=head.hex(), torn_bytes=torn,
    )  # fmt: skip


class Biography:
    """Append-only journal, atomic checkpoint, and birth file of one continuing life."""

    def __init__(self, state_dir, *, segment_records=SEGMENT_RECORDS):
        self.dir = Path(state_dir)
        self.segment_records = int(segment_records)
        self.seq, self.head = 0, None
        self.regime, self.ledger_digest = 0, ""
        self.n_channels, self.n_actions = 0, 0
        self.last_wall = math.nan
        self._lock = self._file = None
        self._index, self._count = -1, 0
        self._replay_start = 0
        self._replay_shape = (0, 0)

    def _segment(self, index):
        return self.dir / f"seg_{index:06d}.bin"

    def lock(self):
        self.dir.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.dir / ".lock", os.O_RDWR | os.O_CREAT, _PRIVATE)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            os.close(fd)
            raise BiographyError("another organ is already writing this biography") from exc
        self._lock = fd

    def born(self):
        try:
            birth_bytes = (self.dir / "birth.json").read_bytes()
        except FileNotFoundError:
            return None
        birth, _, _, _ = _parse_birth(birth_bytes)
        return birth

    def give_birth(self, ledger_digest, n_channels, n_actions):
        """Write the birth file once. Refused if anything of a life is already here."""
        ledger_digest = _check_digest(ledger_digest)
        leftovers = sorted(
            p.name for p in self.dir.iterdir()
            if _SEGMENT_NAME.match(p.name) or p.name in ("checkpoint.bin", "regimes.jsonl")
        )  # fmt: skip
        if leftovers:
            raise BiographyError(f"journal without a birth file: {leftovers}")
        birth = dict(
            schema=SCHEMA,
            birth_utc=datetime.now(timezone.utc).isoformat(),
            slot_shuffle_seed=secrets.randbits(_SEED_BITS),
            core_seed=secrets.randbits(_SEED_BITS),
            ledger_digest=ledger_digest,
            n_channels=int(n_channels),
            n_actions=int(n_actions),
        )
        fd = os.open(self.dir / "birth.json", os.O_WRONLY | os.O_CREAT | os.O_EXCL, _READ_ONLY)
        with os.fdopen(fd, "wb") as handle:
            handle.write(json.dumps(birth, indent=1).encode() + b"\n")
            handle.flush()
            os.fsync(handle.fileno())
        _sync_dir(self.dir)
        return birth

    def _checkpoint(self):
        try:
            blob = (self.dir / "checkpoint.bin").read_bytes()
        except FileNotFoundError:
            return None
        body, seal = blob[:-_DIGEST], blob[-_DIGEST:]
        try:
            if hashlib.sha256(body).digest() != seal:
                raise struct.error("seal does not match")
            magic, seq, head, genesis, digest_raw, regime, last_wall, size = _CKPT.unpack_from(
                body, 0
            )
        except struct.error as exc:
            raise BiographyError(f"checkpoint.bin is damaged: {exc}") from exc
        if magic != CHECKPOINT_MAGIC or len(body) != _CKPT.size + size:
            raise BiographyError("checkpoint.bin is not a checkpoint of this format")
        try:
            digest = _check_digest(digest_raw.decode("ascii"))
        except UnicodeDecodeError as exc:
            raise BiographyError("checkpoint.bin digest is not ASCII hex") from exc
        return Checkpoint(seq, head, genesis, digest, regime, last_wall, body[_CKPT.size :])

    def recover(self):
        """Verify the entire journal from genesis and position at its end.

        Returns the checkpoint (or None). Raises ``BiographyError`` without changing
        a byte unless every historical segment and the active tail verified; only
        then is an incomplete tail set aside.
        """
        birth_bytes = (self.dir / "birth.json").read_bytes()
        _, birth_digest, birth_ch, birth_act = _parse_birth(birth_bytes)
        genesis = _genesis(birth_bytes)
        found = _listing(self.dir)
        checkpoint = self._checkpoint()
        need = checkpoint.journal_seq if checkpoint else 0
        if checkpoint and checkpoint.genesis != genesis:
            raise BiographyError("checkpoint belongs to a different birth file")
        total, head = 0, genesis
        regime, digest, n_channels, n_actions = 0, birth_digest, birth_ch, birth_act
        last_wall = math.nan
        at_need = (genesis, 0, birth_digest) if not need else None
        replay_start, replay_shape = 0, (birth_ch, birth_act)
        last = None
        for segment in _walk_verified(self.dir):
            last = segment
            if segment.first <= need:
                replay_start = segment.index
                replay_shape = (n_channels, n_actions)
            for idx, item in enumerate(segment.entries):
                if isinstance(item, Transition):
                    regime = item.regime
                    digest, n_channels, n_actions = (
                        item.ledger_digest, item.n_channels, item.n_actions,
                    )  # fmt: skip
                else:
                    last_wall = item.wall_ts
                after_seq = segment.first + idx + 1
                if after_seq == need:
                    at_need = (segment.chains[idx], regime, digest)
            total, head = segment.first + len(segment.entries), segment.head
        if checkpoint and (
            need > total
            or at_need is None
            or at_need != (checkpoint.head, checkpoint.regime, checkpoint.ledger_digest)
        ):
            raise BiographyError(
                f"checkpoint at entry {need} does not match the journal ({total} entries)"
            )
        self.seq, self.head = total, head
        self.regime, self.ledger_digest = regime, digest
        self.n_channels, self.n_actions = n_channels, n_actions
        self.last_wall = last_wall
        self._replay_start = replay_start
        self._replay_shape = replay_shape
        self._index = len(found) - 1
        if last is not None and False in found[self._index]:
            raw = found[self._index][False]
            if True in found[self._index]:
                raw.unlink()  # byte-identical duplicate of a segment already sealed and verified
            else:
                if last.torn:
                    aside = raw.with_name(f"{raw.name}.torn.{total}.{time.time_ns()}")
                    _write_whole(aside, last.torn, _READ_ONLY)
                    os.truncate(raw, last.valid)
                    logger.warning("continuous body: torn journal tail set aside as %s", aside.name)
                self._file = open(raw, "ab")
                self._count = len(last.entries)
                os.fsync(self._file.fileno())
            _sync_dir(self.dir)
        return checkpoint

    def tail(self, from_seq):
        """Verified entries with ``seq >= from_seq``, read lazily from ``_replay_start``."""
        found = _listing(self.dir)
        n_channels, n_actions = self._replay_shape
        for index in range(self._replay_start, len(found)):
            segment = _load_segment(
                found[index],
                tail=index == len(found) - 1,
                n_channels=n_channels,
                n_actions=n_actions,
            )
            for item in segment.entries:
                if isinstance(item, Transition):
                    n_channels, n_actions = item.n_channels, item.n_actions
                if item.seq >= from_seq:
                    yield item

    def _seal(self):
        raw = self._segment(self._index)
        self.sync()
        self._file.close()
        self._file = None
        data = raw.read_bytes()
        sealed = raw.with_name(raw.name + ".zlib")
        scratch = sealed.with_name(sealed.name + ".tmp")
        _write_whole(scratch, zlib.compress(data), _PRIVATE)
        os.replace(scratch, sealed)
        if zlib.decompress(sealed.read_bytes()) != data:
            raise BiographyError(f"{sealed.name}: sealed copy does not equal the segment")
        os.chmod(sealed, _READ_ONLY)
        _sync_dir(self.dir)
        raw.unlink()  # the same bytes now live, verified, in the sealed copy
        _sync_dir(self.dir)

    def _roll(self):
        if self._file is not None:
            self._seal()
        self._index += 1
        self._count = 0
        path = self._segment(self._index)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_APPEND, _PRIVATE)
        self._file = os.fdopen(fd, "ab")
        self._file.write(_SEG.pack(SEGMENT_MAGIC, self._index, self.seq, self.head))
        self.sync()
        _sync_dir(self.dir)

    def _append_entry(self, entry):
        if self._file is None or self._count >= self.segment_records:
            self._roll()
        payload = _encode(entry)
        chain = hashlib.sha256(self.head + payload).digest()
        size = len(payload)
        body_crc = zlib.crc32(payload + chain)
        head_crc = zlib.crc32(self.head + _FRAME_HEAD.pack(size, body_crc))
        self._file.write(_FRAME.pack(size, body_crc, head_crc) + payload + chain)
        self._file.flush()
        self.head = chain
        self.seq += 1
        self._count += 1
        return self.seq - 1

    def append(self, wall_ts, dt, regime, action_u, values):
        """Append one tick and hand it to the kernel. Returns its sequence number."""
        seq = self._append_entry(
            Record(self.seq, float(wall_ts), float(dt), int(regime), action_u, values)
        )
        self.last_wall = float(wall_ts)
        return seq

    def append_transition(self, wall_ts, regime, ledger_digest, n_channels, n_actions):
        """Append an authenticated regime transition into the same hash chain."""
        digest = _check_digest(ledger_digest)
        seq = self._append_entry(
            Transition(
                self.seq, float(wall_ts), int(regime), digest, int(n_channels), int(n_actions)
            )
        )
        self.regime, self.ledger_digest = int(regime), digest
        self.n_channels, self.n_actions = int(n_channels), int(n_actions)
        return seq

    def sync(self):
        if self._file is not None:
            self._file.flush()
            os.fsync(self._file.fileno())

    def checkpoint(self, state, ledger_digest, regime, last_wall):
        """Make the journal durable, then atomically replace the checkpoint."""
        self.sync()
        digest = _check_digest(ledger_digest).encode("ascii")
        genesis = _genesis((self.dir / "birth.json").read_bytes())
        body = _CKPT.pack(
            CHECKPOINT_MAGIC, self.seq, self.head, genesis, digest,
            int(regime), float(last_wall), len(state),
        ) + bytes(state)  # fmt: skip
        scratch = self.dir / "checkpoint.bin.tmp"
        _write_whole(scratch, body + hashlib.sha256(body).digest(), _PRIVATE)
        os.replace(scratch, self.dir / "checkpoint.bin")
        _sync_dir(self.dir)

    def close(self):
        if self._file is not None:
            self._file.close()
            self._file = None
        if self._lock is not None:
            os.close(self._lock)
            self._lock = None


class ContinuousLife:
    """One continuing life: stream -> journal -> core -> board. Runs inside the child."""

    def __init__(
        self,
        state_dir,
        core_cls,
        stream,
        *,
        register=None,
        board=None,
        segment_records=SEGMENT_RECORDS,
        checkpoint_records=CHECKPOINT_RECORDS,
        wall=time.time,
        abandon=None,
        started_ns=None,
        deadline_wall=None,
    ):
        self.stream, self.register, self.board, self.wall = stream, register, board, wall
        self._abandon = abandon
        self._deadline_wall = None if deadline_wall is None else float(deadline_wall)
        self.checkpoint_records = int(checkpoint_records)
        self.digest = _check_digest(stream.ledger_digest())
        self.bio = Biography(state_dir, segment_records=segment_records)
        self.bio.lock()
        try:
            if self._deadline_wall is not None and float(self.wall()) >= self._deadline_wall:
                raise _DeadlineExpired("observation timebox expired before startup")
            birth = self.bio.born()
            if birth is None:
                if self._deadline_wall is not None and float(self.wall()) >= self._deadline_wall:
                    raise _DeadlineExpired("observation timebox expired before birth")
                birth = self.bio.give_birth(self.digest, stream.n, N_SLOTS)
            checkpoint = self.bio.recover()
            if checkpoint is None:
                self.core = core_cls(
                    n_channels=birth["n_channels"],
                    n_actions=birth["n_actions"],
                    seed=birth["core_seed"],
                )
                self.core_regime, self._last_wall, replay_from = 0, math.nan, 0
            else:
                try:
                    self.core = core_cls.from_state_bytes(checkpoint.state)
                except ValueError as exc:
                    raise BiographyError(f"the core refused its checkpointed state: {exc}") from exc
                self.core_regime, self._last_wall = checkpoint.regime, checkpoint.last_wall
                replay_from = checkpoint.journal_seq
            for entry in self.bio.tail(replay_from):
                if isinstance(entry, Transition):
                    try:
                        self.core.begin_new_regime(
                            n_channels=entry.n_channels, n_actions=entry.n_actions
                        )
                    except Exception as exc:
                        raise BiographyError(
                            f"the core refused regime transition {entry.seq}: {exc}"
                        ) from exc
                    self.core_regime = entry.regime
                else:
                    try:
                        self.core.observe(entry.action_u, entry.dt, entry.values)
                    except Exception as exc:
                        raise BiographyError(
                            f"the core refused journal record {entry.seq}: {exc}"
                        ) from exc
                    self._last_wall = entry.wall_ts
            snap_regime = self.core.snapshot().get("regime")
            if snap_regime != self.bio.regime or self.core_regime != self.bio.regime:
                raise BiographyError(
                    f"core regime ({snap_regime}) disagrees with journal ({self.bio.regime})"
                )
            self.regime = self.bio.regime
            if (self.digest, int(stream.n), N_SLOTS) != (
                self.bio.ledger_digest,
                self.bio.n_channels,
                self.bio.n_actions,
            ):
                now_wall = float(self.wall())
                if self._deadline_wall is not None and now_wall >= self._deadline_wall:
                    raise _DeadlineExpired("observation timebox expired before regime transition")
                next_regime = self.regime + 1
                self.bio.append_transition(
                    now_wall, next_regime, self.digest, int(stream.n), N_SLOTS
                )
                self.core.begin_new_regime(n_channels=int(stream.n), n_actions=N_SLOTS)
                self.regime = self.core_regime = next_regime
            self.order = slot_order(birth["slot_shuffle_seed"])
        except BaseException:
            self.bio.close()
            raise
        self._resumed = math.isfinite(self._last_wall)
        self._startup = started_ns is not None
        self._since_checkpoint = 0
        if started_ns is not None:
            self._seen_ns = int(started_ns)
            self._seen = np.zeros(N_SLOTS, dtype=np.int64)
        else:
            self._seen_ns = _mono_ns()
            self._seen = self._cumulative(self._seen_ns)
        if self._resumed:  # publish resumed snapshot only at its honest age, never "just now"
            away_s = float(self.wall()) - self._last_wall
            if math.isfinite(away_s) and away_s >= 0:
                backdated = _mono_ns() - int(round(away_s * _NS))
                if backdated >= 0:
                    self.publish(backdated)

    def _cumulative(self, now_ns):
        if self.register is None:
            return np.zeros(N_SLOTS, dtype=np.int64)
        return self.register.cumulative(now_ns, abandon=self._abandon)

    def tick(self):
        """One sample: validated and journalled first, then lived, then published.

        Returns ``True`` if a tick was lived, ``False`` if the register was unreadable
        or an input would have been refused by the core (nothing is written).
        """
        now_ns = _mono_ns()
        seen = self._cumulative(now_ns)
        if seen is None:
            return False
        values, dt = self.stream.sample()
        wall = float(self.wall())
        dt = float(dt)
        span_ns = now_ns - self._seen_ns
        if (self._resumed or self._startup) and math.isfinite(dt) and dt > 0:
            if self._resumed and math.isfinite(wall):
                away = wall - self._last_wall
                if math.isfinite(away) and away > dt:
                    dt = away
            if self._startup:
                span_s = span_ns / _NS
                if math.isfinite(span_s) and span_s > dt:
                    dt = span_s
            wall_ns = max(span_ns, int(round(dt * _NS)))
        else:
            wall_ns = span_ns
        prior = seen if self._seen is None else self._seen
        raw_u = np.asarray(exposure(prior, seen, wall_ns), dtype=np.float64)
        values = np.asarray(values, dtype=np.float64)
        if (
            not math.isfinite(wall)
            or (self._deadline_wall is not None and wall >= self._deadline_wall)
            or not math.isfinite(dt)
            or dt <= 0
            or raw_u.ndim != 1
            or len(raw_u) != N_SLOTS
            or not bool(np.all(np.isfinite(raw_u)))
            or not bool(np.all((raw_u >= 0) & (raw_u <= 1)))
            or values.ndim != 1
            or len(values) != self.stream.n
        ):
            return False
        action_u = raw_u[self.order]
        self._seen, self._seen_ns = seen, now_ns
        self._resumed = self._startup = False
        self.bio.append(wall, dt, self.regime, action_u, values)
        self._last_wall = wall
        self.core.observe(action_u, dt, values)
        self._since_checkpoint += 1
        if self._since_checkpoint >= self.checkpoint_records:
            self.checkpoint()
        self.publish(now_ns)
        return True

    def checkpoint(self):
        self.bio.checkpoint(
            self.core.state_bytes(), self.bio.ledger_digest, self.core_regime, self._last_wall
        )
        self._since_checkpoint = 0

    def publish(self, now_ns=None, *, alive=True):
        if self.board is not None:
            self.board.publish(
                dict(self.core.snapshot()), _mono_ns() if now_ns is None else now_ns, alive=alive
            )

    def close(self, *, checkpoint=True):
        try:
            if checkpoint:
                self.checkpoint()
            self.publish(alive=False)
        finally:
            self.bio.close()
            self.stream.close()


# ── the child process ───────────────────────────────────────────────────────

_BOOT = (
    "import importlib.util, sys\n"
    "spec = importlib.util.spec_from_file_location('placenta_live_body', sys.argv[1])\n"
    "module = importlib.util.module_from_spec(spec)\n"
    "sys.modules[spec.name] = module\n"
    "spec.loader.exec_module(module)\n"
    "raise SystemExit(module._child_main(sys.argv[2]))\n"
)


def _cpu_list(text):
    cpus = set()
    for part in text.strip().split(","):
        if part:
            low, _, high = part.partition("-")
            cpus.update(range(int(low), int(high or low) + 1))
    return cpus


def _load_leaf(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _settle(cpus):
    """Narrow the inherited processor set (never widen it) and yield to everything."""
    allowed = os.sched_getaffinity(0)
    if cpus is None:
        try:
            cpus = _cpu_list(Path(_EFFICIENT_CPUS).read_text())
        except (OSError, ValueError):
            cpus = set()
    chosen = allowed & set(cpus)
    if chosen:
        os.sched_setaffinity(0, chosen)
    os.setpriority(os.PRIO_PROCESS, 0, _NICE)


def _say(message):
    sys.stderr.write(f"continuous body: {message}\n")
    sys.stderr.flush()


def _child_main(raw):
    config = json.loads(raw)
    lifeline_fd = config["lifeline_fd"]
    sig_r = sig_w = None
    register = board = stream = None
    try:
        parent = config["parent"]
        if os.getppid() != parent:
            raise OSError("the parent was gone before this process started")
        _settle(config["cpus"])
        sig_r, sig_w = os.pipe()
        os.set_blocking(sig_r, False)
        os.set_blocking(sig_w, False)
        stop_requested = [False]

        def _on_stop(*_):
            stop_requested[0] = True

        for sig in _STOP_SIGNALS:
            signal.signal(sig, _on_stop)
        signal.set_wakeup_fd(sig_w, warn_on_full_buffer=False)
        register = ActivityRegister.attach(config["register_fd"])
        board = SnapshotBoard.attach(config["board_fd"])
        raw_until = config.get("enabled_until")
        if raw_until is None:
            deadline_dt = None
        else:
            deadline_dt, _ = _parse_utc(raw_until)
            if deadline_dt is None:
                raise ValueError("invalid enabled_until deadline")
        if deadline_dt is not None and datetime.now(timezone.utc) >= deadline_dt:
            raise _DeadlineExpired("observation timebox expired before startup")
        core_cls = getattr(_load_leaf("placenta_lifelong_core", config["core_path"]), CORE_CLASS)
        stream_mod = _load_leaf("body_stream", config["stream_path"])
        if deadline_dt is not None and datetime.now(timezone.utc) >= deadline_dt:
            raise _DeadlineExpired("observation timebox expired before sensor discovery")
        stream = stream_mod.BodyStream(
            sys_root=config["sys_root"],
            proc_root=config["proc_root"],
            include_nvml=config["include_nvml"],
            nvml_library=NVML_SONAME if config["include_nvml"] else None,
        )
    except _DeadlineExpired:
        for fd in (lifeline_fd, sig_r, sig_w):
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
        for shared in (register, board, stream):
            if shared is not None:
                try:
                    shared.close()
                except Exception:
                    pass
        return 0
    except Exception as exc:
        _say(f"setup failed, not started: {exc!r}")
        for fd in (lifeline_fd, sig_r, sig_w):
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
        for shared in (register, board, stream):
            if shared is not None:
                try:
                    shared.close()
                except Exception:
                    pass
        return EXIT_SETUP

    def _should_stop():
        if stop_requested[0] or os.getppid() != parent:
            return True
        if deadline_dt is not None and datetime.now(timezone.utc) >= deadline_dt:
            return True
        ready, _, _ = select.select((lifeline_fd, sig_r), (), (), 0)
        return bool(ready)

    if _should_stop():
        stream.close()
        return 0
    try:
        life = ContinuousLife(
            config["state_dir"],
            core_cls,
            stream,
            register=register,
            board=board,
            segment_records=config["segment_records"],
            checkpoint_records=config["checkpoint_records"],
            abandon=_should_stop,
            started_ns=config.get("register_born_ns"),
            deadline_wall=None if deadline_dt is None else deadline_dt.timestamp(),
        )
    except _DeadlineExpired:
        stream.close()
        return 0
    except BiographyError as exc:
        _say(f"fail closed: the biography cannot be continued and was left untouched: {exc}")
        stream.close()
        return EXIT_BIOGRAPHY
    except OSError as exc:
        _say(f"fail closed: storage refused: {exc!r}")
        stream.close()
        return EXIT_STORAGE
    tick_s = float(config["tick_s"])
    lived = False
    try:
        due = time.monotonic()
        while not _should_stop():
            due += tick_s
            wait = due - time.monotonic()
            if wait <= 0:  # late: never bank missed ticks into a burst
                wait, due = 0, time.monotonic()
            if deadline_dt is not None:
                left = (deadline_dt - datetime.now(timezone.utc)).total_seconds()
                if left <= 0:
                    break
                wait = min(wait, left)
            ready, _, _ = select.select((lifeline_fd, sig_r), (), (), wait)
            if ready or _should_stop():
                break
            if life.tick():
                lived = True
        life.close(
            checkpoint=lived or deadline_dt is None or datetime.now(timezone.utc) < deadline_dt
        )
        return 0
    except BiographyError as exc:
        _say(f"fail closed: the biography cannot be continued: {exc}")
        code = EXIT_BIOGRAPHY
    except OSError as exc:
        _say(f"fail closed: storage refused, this tick was not lived: {exc!r}")
        code = EXIT_STORAGE
    try:
        life.close(checkpoint=False)
    except Exception:
        pass
    return code


class LiveContinuousBodyOrgan:
    """Parent-side handle of the child: spawn, read its board, stop and reap it."""

    def __init__(
        self,
        state_dir,
        *,
        tick_s=DEFAULT_TICK_S,
        sys_root="/sys",
        proc_root="/proc",
        include_nvml=True,
        core_path=None,
        stream_path=None,
        segment_records=SEGMENT_RECORDS,
        checkpoint_records=CHECKPOINT_RECORDS,
        cpus=None,
        stderr_path=None,
        enabled_until=None,
    ):
        here = Path(__file__).resolve()
        self.state_dir = Path(state_dir)
        self._stderr_path = stderr_path
        self._config = dict(
            state_dir=str(self.state_dir),
            tick_s=float(tick_s),
            sys_root=str(sys_root),
            proc_root=str(proc_root),
            include_nvml=bool(include_nvml),
            core_path=str(core_path or here.with_name("placenta_lifelong_core.py")),
            stream_path=str(stream_path or here.with_name("body_stream.py")),
            segment_records=int(segment_records),
            checkpoint_records=int(checkpoint_records),
            cpus=None if cpus is None else sorted(int(c) for c in cpus),
            enabled_until=enabled_until,
        )
        self.register = self._board = self._lifeline = self._proc = None

    def start(self):
        if self._proc is not None:
            return self
        life_r = life_w = stderr = None
        register = board = None
        try:
            register = ActivityRegister.create()
            register_born_ns = _mono_ns()
            board = SnapshotBoard.create()
            life_r, life_w = os.pipe()
            config = dict(
                self._config,
                parent=os.getpid(),
                register_fd=register.fd,
                register_born_ns=register_born_ns,
                board_fd=board.fd,
                lifeline_fd=life_r,
            )
            env = dict(
                os.environ,
                OMP_NUM_THREADS="1",
                OPENBLAS_NUM_THREADS="1",
                MKL_NUM_THREADS="1",
                CUDA_VISIBLE_DEVICES="",
            )
            if self._stderr_path is not None:
                stderr = open(self._stderr_path, "ab")
            proc = subprocess.Popen(
                [
                    sys.executable,
                    "-I",
                    "-B",
                    "-c",
                    _BOOT,
                    str(Path(__file__).resolve()),
                    json.dumps(config),
                ],
                pass_fds=(register.fd, board.fd, life_r),
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=stderr,
            )
        except BaseException:
            if stderr is not None:
                stderr.close()
            for fd in (life_r, life_w):
                if fd is not None:
                    os.close(fd)
            for shared in (register, board):
                if shared is not None:
                    shared.close()
            self.register = self._board = self._lifeline = self._proc = None
            raise
        if stderr is not None:
            stderr.close()
        os.close(life_r)  # child owns the read end; parent holds write end until exit/stop
        self.register, self._board, self._lifeline, self._proc = register, board, life_w, proc
        return self

    def _release(self):
        if self._lifeline is not None:
            os.close(self._lifeline)
            self._lifeline = None
        for shared in (self.register, self._board):
            if shared is not None:
                shared.close()
        self.register = self._board = None

    @property
    def pid(self):
        return None if self._proc is None else self._proc.pid

    def alive(self):
        return self._proc is not None and self._proc.poll() is None

    def peek(self):
        """Latest snapshot or None. A few memory reads and one non-blocking wait call."""
        board = self._board
        snap = board.read() if board is not None else None
        if snap is not None:
            snap["alive"] = snap["alive"] and self.alive()
        return snap

    def status(self):
        proc = self._proc
        return dict(
            running=self.alive(),
            pid=self.pid,
            returncode=None if proc is None else proc.returncode,
            state_dir=str(self.state_dir),
        )

    def stop(self, timeout=STOP_PATIENCE_S):
        """Ask the child to checkpoint and exit; kill it if it will not. Always reaps."""
        proc = self._proc
        if proc is None:
            return None
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        self._release()
        return proc.returncode


# ── ADR 0029 activation posture, singleton, manifest, and fact block ────────

_LIVE_LOCK = threading.Lock()
_ORGAN = None


def _plastic_active():
    from core.plastic.bridge import live_plastic_active

    return bool(live_plastic_active())


def _parse_utc(raw):
    if not raw or not isinstance(raw, str):
        return None, None
    text = raw.strip()
    if not text or not _UTC_ISO.match(text):
        return None, None
    try:
        instant = datetime.fromisoformat(text)
    except ValueError:
        return None, None
    if instant.tzinfo is None or instant.utcoffset() != timedelta(0):
        return None, None
    utc = instant.astimezone(timezone.utc)
    return utc, utc.isoformat()


def continuous_body_posture(*, now=None):
    """ADR 0029 posture: default-off unless enabled plus a live timebox or recorded review."""
    enabled = os.environ.get(ENABLE_FLAG, "").strip().lower() in _ON
    until_dt, shown_until = _parse_utc(os.environ.get(UNTIL_FLAG))
    raw_consent = os.environ.get(CONSENT_FLAG, "").strip()
    now_utc = datetime.now(timezone.utc) if now is None else now.astimezone(timezone.utc)
    persistent = raw_consent == PERSISTENT_CONSENT
    in_window = until_dt is not None and now_utc < until_dt
    permitted = enabled and (persistent or in_window)
    consent_state = (raw_consent or "timeboxed") if permitted else "unapproved"
    return dict(permitted=permitted, consent_state=consent_state, enabled_until=shown_until)


def live_continuous_body_active(*, now=None):
    """Default-off: runs only when ADR 0029 posture permits AND the plastic body is active."""
    if not continuous_body_posture(now=now)["permitted"]:
        return False
    return bool(_plastic_active())


def default_state_dir():
    from core.infra import paths

    return paths.memory_dir() / "plastic" / "continuous_body"


def start_live_continuous_body(**options):
    """Start the one live organ if permitted and not yet started; stop if timebox expired.

    Idempotent. An organ that has died is returned as it is, never respawned behind
    the owner's back: a child that refused a damaged biography must stay refused.
    """
    global _ORGAN, _REGISTER
    try:
        posture = continuous_body_posture()
        if not posture["permitted"] or not _plastic_active():
            if _ORGAN is not None:
                stop_live_continuous_body()
            return None
        with _LIVE_LOCK:
            if _ORGAN is None:
                options.setdefault("state_dir", default_state_dir())
                if posture["consent_state"] != PERSISTENT_CONSENT:
                    authorized = posture["enabled_until"]
                    req_dt, req_iso = _parse_utc(options.get("enabled_until"))
                    auth_dt, _ = _parse_utc(authorized)
                    if req_dt is not None and auth_dt is not None and req_dt < auth_dt:
                        options["enabled_until"] = req_iso
                    else:
                        options["enabled_until"] = authorized
                organ = LiveContinuousBodyOrgan(**options).start()
                _ORGAN, _REGISTER = organ, organ.register
            return _ORGAN
    except Exception:
        logger.exception("continuous body: could not start")
        return None


def stop_live_continuous_body(timeout=STOP_PATIENCE_S):
    global _ORGAN, _REGISTER
    with _LIVE_LOCK:
        organ, _ORGAN, _REGISTER = _ORGAN, None, None
    if organ is None:
        return None
    with _REGISTER_LOCK:  # let a hook that is mid-write finish before the memory goes
        pass
    return organ.stop(timeout)


def peek_live_continuous_body():
    """The live organ's latest snapshot, or None. No lock, no disk, no waiting."""
    organ = _ORGAN
    if organ is None:
        return None
    try:
        if not continuous_body_posture()["permitted"]:
            return None
        return organ.peek()
    except Exception:
        return None


def get_live_continuous_body_status():
    organ = _ORGAN
    return {"running": False} if organ is None else organ.status()


def build_continuous_body_manifest(*, state_dir=None, status=None, now=None):
    """``body.v1`` manifest of this organ: one sensor-class capability, in quarantine."""
    from core.body import contract

    status = get_live_continuous_body_status() if status is None else status
    posture = continuous_body_posture(now=now)
    try:
        live_path = bool(posture["permitted"] and _plastic_active())
    except Exception:
        live_path = False
    running = bool(status.get("running"))
    at = contract.now_iso(now)
    sink = str(state_dir if state_dir is not None else status.get("state_dir") or "")
    body_id = "continuous_body"
    return contract.make_manifest(
        body_id=body_id,
        instance_id=None if status.get("pid") is None else str(status["pid"]),
        adapter="core.plastic.placenta_live_body",
        adapter_kind="host",
        connection={
            "state": "connected" if running else "disconnected",
            "transport": "in_process",
            "auth": "none",
        },
        capabilities=[
            contract.make_capability(
                capability_id=f"{body_id}.stream",
                cls="sensor",
                effect_class=contract.EFFECT_READ,
                wired_locally=running,
                probed_at=at,
                probe="placenta_live_body.get_live_continuous_body_status",
                authority={"lane": 0, "requires": "none", "s7": False},
                returns=SCHEMA,
                constraints="read_only no_egress no_actuation",
                live_path=live_path,
            )
        ],
        sensors=[
            contract.make_sensor(
                sensor_id=body_id,
                event_kinds=["sensor_state.changed"],
                state="available" if running else "unavailable",
                sink=sink or None,
            )
        ],
        proprioception={"observed_at": at, "facts": {k: status.get(k) for k in ("running", "pid")}},
        actions=[],
        results={"sink": sink or None, "fields": list(SNAPSHOT_FIELDS)},
        availability={"state": "connected" if running else "unavailable"},
        quarantine={
            "consent_state": posture["consent_state"],
            "auditable_by": "owner",
            "dyadic_only": True,
            "pause_path": (
                f"set {ENABLE_FLAG}=0 or unset {ENABLE_FLAG} in the daemon environment "
                "(or let the observation timebox expire), then restart maez.service"
            ),
            "rollback_path": "pause, then move the state directory aside; no other store is written",
            "enabled_until": posture["enabled_until"],
        },
        provenance={
            "manifest_built_by": "core.plastic.placenta_live_body",
            "built_at": at,
            "sources": ["get_live_continuous_body_status"],
            "attestation": "host_verified" if running else "unknown",
        },
    )


def _num(value):
    value = float(value)
    return f"{value:.5g}" if math.isfinite(value) else "unknown"


def format_continuous_body_facts(snap, *, max_chars=None, now_ns=None):
    """The closed-vocabulary block Maez is shown, or ``""``.

    Only the core's own numbers, formatted. A number the core marks unsupported, or
    that is not finite, is ``unknown``. A dead or absent organ says nothing.
    """
    try:
        if not snap or snap.get("alive") is not True:
            return ""
        now_ns = _mono_ns() if now_ns is None else now_ns
        shown = {name: _num(snap[name]) for name in _REAL}
        if snap["coupled_supported"] is not True:
            shown["self_effect"] = shown["coupled_excess"] = "unknown"
        if snap["uncoupled_supported"] is not True:
            shown["uncoupled_excess"] = "unknown"
        shown.update((name, str(int(snap[name]))) for name in _WHOLE)
        shown["elapsed_since_last_s"] = _num((now_ns - int(snap["published_mono_ns"])) / _NS)
        text = "\n".join(
            " ".join(f"{name}={shown[name]}" for name in names)
            for names in (
                ("ticks", "regime", "elapsed_since_last_s"),
                ("channels", "arrived", "coverage"),
                ("coupling", "self_effect", "coupled_excess", "uncoupled_excess"),
                ("innovation", "uncertainty", "cal_bias"),
            )
        ).replace("\n", "\n ")
        text = f"CONTINUOUS BODY {text}"
    except Exception:
        return ""
    if max_chars is not None and len(text) > max_chars:
        return ""
    return text


__all__ = [
    "CHECKPOINT_RECORDS",
    "CONSTANT_AUDIT",
    "DEFAULT_TICK_S",
    "ENABLE_FLAG",
    "N_SLOTS",
    "NVML_SONAME",
    "SEGMENT_RECORDS",
    "SLOT_ACTION",
    "SLOT_MODEL",
    "SLOT_WORKSHOP",
    "SNAPSHOT_FIELDS",
    "ActivityRegister",
    "Biography",
    "BiographyError",
    "ContinuousLife",
    "LiveContinuousBodyOrgan",
    "Record",
    "SnapshotBoard",
    "Transition",
    "activity_span",
    "build_continuous_body_manifest",
    "continuous_body_posture",
    "exposure",
    "format_continuous_body_facts",
    "get_live_continuous_body_status",
    "live_continuous_body_active",
    "peek_live_continuous_body",
    "read_biography",
    "set_slot_active_count",
    "slot_order",
    "start_live_continuous_body",
    "stop_live_continuous_body",
    "verify_biography",
]
