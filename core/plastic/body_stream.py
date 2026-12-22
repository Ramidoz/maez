"""Zero-label Linux body sampler for Unified Living Tissue v3.

Leaf module: standard library and numpy only. It never imports the tissue.

What it reads (the whole sampling decision, structural, never by meaning):

* sysfs: every hwmon attribute whose name ends in ``_input``. In the kernel's
  hwmon sysfs ABI that suffix is the measured value of a sensor; the siblings
  (``_label``, ``_max``, ``_crit`` ...) are descriptions or limits, not
  measurements. GPU hwmon devices under ``class/drm`` are the same kernel
  objects and are de-duplicated by real path. No GPU driver call is made
  unless the caller opts in (next point).
* opt-in (``include_nvml=True`` plus a driver library handed in by the caller;
  default off, and this module never names the library itself): for every
  device the library counts, every integer field id for which the library's one
  generic call, ``nvmlDeviceGetFieldValues``, reports success. Ids are swept in
  blocks of ``NVML_BLOCK`` from zero until ``NVML_QUIET_BLOCKS`` blocks in a row
  hold no supported id, so a gap in the numbering cannot end the search early.
  No field is ever requested by name, and no unit or scaling is applied: the
  number is passed on as the library's own value kind decodes it. The library
  leaves entries it does not support untouched, so every entry of every call
  (sweep and live) is first set to a sentinel status and kind; anything that
  does not come back as success with a decodable kind is ``NaN``. A field that
  answers with an error is absent for that tick and nothing more; a call that
  is refused or raises is that object's failed read, counted like a file that
  could not be opened. The library is shut down again if anything after its
  initialisation fails. Each device is one object: one water-fill share and one
  scheduled read, exactly like a proc file.
* procfs: every numeric token of six whole files: ``stat``, ``loadavg``,
  ``meminfo``, ``vmstat``, ``diskstats``, ``net/dev``. A row is keyed by its
  first non-numeric token; a channel is ``(file, row, n-th number in row)``.

Values are passed on exactly as the kernel prints them: no units, no scaling,
no differencing of cumulative counters, no smoothing.

Two budgets, both about the sampler's own cost and never about what matters:

* ``CHANNEL_BUDGET`` caps the channel count, because the tissue's weights grow
  with its square. It is water-filled: every kernel object (a hwmon device
  directory, or a proc file) gets an equal share; objects smaller than their
  share keep everything and pass the rest on. Inside an object larger than its
  share, channels are taken in order of the SHA-256 of their key, which is a
  uniform pseudo-random draw independent of what the channel means.
* ``SAMPLER_DUTY`` caps the fraction of wall time spent inside reads. Each file
  gets an equal share ``SAMPLER_DUTY / files`` of the stream's lived time, and
  is scheduled against its actual cumulative budget: a file whose reads have
  cost ``B`` seconds in total since the stream was born is next due at
  ``born + B * files / SAMPLER_DUTY``. So no read ever starts while its file is
  over budget, a sudden rise in read cost is paid for at once (it cannot hide
  behind a lagging average), and a file pays only for its own reads, so an
  expensive file can never starve a cheap one. A file that was held back by the
  tick rate rather than by its budget carries its unspent share, which lets
  one outlier read (a scheduling hiccup) pass without an artificial absence;
  the same saving also lets a lasting rise in that file's cost run above its
  share until the saving is spent (its lifetime total still never exceeds it).
  The only excess possible at any instant is the single read already in flight
  per file, whose cost cannot be known before it happens. On this host some
  hwmon reads go through firmware and freeze every core for several
  milliseconds; this bound is what keeps the sampler from perturbing other
  processes. A file that has never been read has unknown cost, so at most one
  such file is read per tick.

A channel that was not read this tick, could not be read, vanished, or did not
parse to a finite number is ``NaN`` (nothing arrived). Nothing is forward-filled.
``dt`` is the real difference between successive ``sample()`` calls on the
monotonic clock.

The ``ledger`` (index -> kernel path, row, column) exists for the experimenter
only. It is never needed to use the values.
"""

from __future__ import annotations

import ctypes
import hashlib
import math
import os
import re
import time
from collections import Counter
from dataclasses import asdict, dataclass, replace
from pathlib import Path

import numpy as np

CHANNEL_BUDGET = 256  # compute budget: most channels one tissue is handed
SAMPLER_DUTY = 0.02  # host budget: most wall-time fraction spent inside kernel reads
PROC_FILES = ("stat", "loadavg", "meminfo", "vmstat", "diskstats", "net/dev")
SYSFS_GLOBS = ("class/hwmon/hwmon*/*_input", "class/drm/card*/device/hwmon/hwmon*/*_input")
NVML_BLOCK = 64  # field ids asked for per sweep call
NVML_QUIET_BLOCKS = 4  # empty blocks in a row that end the sweep

CONSTANT_AUDIT = {
    0: "structural: empty, index, zero elapsed, first column",
    1: "structural: one value per sysfs file, at most one unknown-cost file per tick, "
    "remainder share of one channel",
    256: "budget: CHANNEL_BUDGET (tissue weights grow with the square of channels; "
    "at 256 one waking tick costs about 3 ms on this host's pinned processors)",
    0.02: "budget: SAMPLER_DUTY (at most 2% of wall time inside kernel reads, equal "
    "share per file)",
    64: "structural: NVML_BLOCK (ids per sweep call; it sets only how many calls the "
    "sweep makes, never which supported id is kept)",
    4: "structural: NVML_QUIET_BLOCKS (the sweep stops after 4 empty blocks in a row, "
    "256 consecutive unsupported ids; it sets only where looking stops, so a gap in "
    "the driver's numbering, such as this host's 6 -> 74, cannot hide what lies past it)",
    -1: "structural: sentinel written to status and kind before every driver call, so "
    "an entry the library left untouched can never read as success",
}


@dataclass(frozen=True)
class Channel:
    """External ledger entry. ``key`` is root-relative so selection is portable."""

    path: str
    row: str
    column: int
    group: str
    key: str


class _Number(ctypes.Union):
    """The library's value union; members are listed in the order of its value kinds."""

    _fields_ = [
        ("d", ctypes.c_double),
        ("ui", ctypes.c_uint),
        ("ul", ctypes.c_ulong),
        ("ull", ctypes.c_ulonglong),
        ("sll", ctypes.c_longlong),
        ("si", ctypes.c_int),
        ("us", ctypes.c_ushort),
    ]


class _Entry(ctypes.Structure):
    """One generic field-value entry: an integer id in, (status, kind, number) out."""

    _fields_ = [
        ("ident", ctypes.c_uint),
        ("scope", ctypes.c_uint),
        ("stamp", ctypes.c_longlong),
        ("latency", ctypes.c_longlong),
        ("kind", ctypes.c_int),
        ("status", ctypes.c_int),
        ("number", _Number),
    ]


_MEMBERS = dict(enumerate(name for name, _ in _Number._fields_))


class _FieldDoor:
    """Generic integer-keyed readings from a driver library. No field is named."""

    def __init__(self, library):
        self._library = ctypes.CDLL(library) if isinstance(library, str) else library
        self._open = False
        if self._library.nvmlInit_v2():
            raise OSError("driver library did not initialise")
        self._open = True
        try:
            found = ctypes.c_uint(0)
            if self._library.nvmlDeviceGetCount_v2(ctypes.byref(found)):
                found.value = 0
            self.fields = {}
            self._handles = {}
            for index in range(found.value):
                handle = ctypes.c_void_p()
                if self._library.nvmlDeviceGetHandleByIndex_v2(
                    ctypes.c_uint(index), ctypes.byref(handle)
                ):
                    continue
                self._handles[index] = handle
                self.fields[index] = self._sweep(index)
        except BaseException:
            self.close()  # initialised but unusable: never leave the library open
            raise

    def query(self, index, idents):
        """ident -> number for one device; NaN unless success with a decodable kind.

        Raises ``OSError`` when the call itself is refused or raises: that is the
        whole object's failed read, not an absent field.
        """
        rows = (_Entry * len(idents))()
        for row, ident in zip(rows, idents, strict=True):
            row.ident, row.status, row.kind = ident, -1, -1
        answer = dict.fromkeys(idents, math.nan)
        try:
            refused = self._library.nvmlDeviceGetFieldValues(
                self._handles[index], ctypes.c_int(len(idents)), rows
            )
        except Exception as exc:
            raise OSError(f"driver call raised {exc!r}") from exc
        if refused:
            raise OSError(f"driver call refused with status {refused}")
        for row in rows:
            member = _MEMBERS.get(row.kind)
            if row.status == 0 and member is not None:
                number = float(getattr(row.number, member))
                answer[row.ident] = number if math.isfinite(number) else math.nan
        return answer

    def _sweep(self, index):
        kept, base, quiet = [], 0, 0
        while quiet != NVML_QUIET_BLOCKS:
            block = tuple(range(base, base + NVML_BLOCK))
            try:
                answer = self.query(index, block)
            except OSError:
                answer = {}  # a refused call found nothing: one more quiet block
            block = [ident for ident in block if not math.isnan(answer.get(ident, math.nan))]
            quiet = 0 if block else quiet + 1
            kept.extend(block)
            base += NVML_BLOCK
        return tuple(kept)

    def close(self):
        if self._open:
            self._open = False
            self._library.nvmlShutdown()


def _numbers(line):
    """(row key, finite numbers) for one text line; the key is the first non-number."""
    key, numbers = None, []
    for token in line.replace(":", " ").replace("/", " ").replace("|", " ").split():
        try:
            value = float(token)
        except ValueError:
            if key is None:
                key = token
            continue
        numbers.append(value if math.isfinite(value) else math.nan)
    return ("" if key is None else key), numbers


def _parse(data):
    """Mapping (row, column) -> value for a whole kernel text file."""
    seen, values = {}, {}
    for line in data.decode(errors="replace").splitlines():
        key, numbers = _numbers(line)
        if not numbers:
            continue
        repeat = seen.get(key, 0)
        seen[key] = repeat + 1
        row = key if not repeat else f"{key}#{repeat}"
        for column, value in enumerate(numbers):
            values[row, column] = value
    return values


def _waterfill(groups, budget):
    """Equal share per group; small groups pass their remainder on; hash order inside."""
    pending = sorted(groups, key=lambda g: (len(groups[g]), g))
    keep, remaining = [], budget
    while pending and len(groups[pending[0]]) <= remaining // len(pending):
        group = pending.pop(0)
        keep.extend(groups[group])
        remaining -= len(groups[group])
    for index, group in enumerate(pending):
        quota = remaining // len(pending) + (index < remaining % len(pending))
        ranked = sorted(groups[group], key=lambda ch: hashlib.sha256(ch.key.encode()).digest())
        keep.extend(ranked[:quota])
    return keep


def normalize_sysfs_anchor(path: str) -> str:
    """Keep the physical parent and attribute, discard the discovery ordinal."""
    return re.sub(r"/(?:hwmon/(?:hwmon[0-9]+|\*)|hwmon[0-9]+)/", "/hwmon/*/", path)


def _name(ch):
    try:
        return Path(ch.group, "name").read_text().strip() or None
    except (OSError, UnicodeError):
        return None


def _anchor(ch):
    if ch.key.startswith("sys/"):
        return normalize_sysfs_anchor(os.path.realpath(ch.path))
    return ch.key


def _pin(candidates, entries):
    # Use only discovered paths for I/O. A saved pathname can be stale, or even
    # point at an unrelated device. Never fall back to a matching class number.
    available = {}
    for ch in candidates:
        available.setdefault(_anchor(ch), []).append(ch)
    siblings = Counter(normalize_sysfs_anchor(e["anchor"]) for e in entries)
    hits = []
    for e in entries:
        key = e["key"]
        is_sys = key.startswith("sys/")
        anchor = normalize_sysfs_anchor(e["anchor"]) if is_sys else key
        options = available.get(anchor, ())
        if is_sys and (e["hwmon_name"] or len(options) > 1 or siblings[anchor] > 1):
            options = [ch for ch in options if e["hwmon_name"] and _name(ch) == e["hwmon_name"]]
        hits.append(options[0] if len(options) == 1 else None)
    # Ambiguity also runs in reverse if only one of two siblings survived.
    repeated, bound = set(), set()
    for ch in hits:
        if ch in bound:
            repeated.add(ch)
        bound.add(ch)
    ledger, missing = [], set()
    for i, (e, ch) in enumerate(zip(entries, hits, strict=True)):
        if ch is None or ch in repeated:
            missing.add(i)
            ch = Channel(e["path"], e["row"], e["column"], e["group"], e["key"])
        ledger.append(replace(ch, key=e["key"]))
    return tuple(ledger), missing


class BodyStream:
    """Anonymous numeric body vector plus real ``dt``; the ledger stays outside."""

    def __init__(
        self,
        *,
        sys_root="/sys",
        proc_root="/proc",
        budget=CHANNEL_BUDGET,
        duty=SAMPLER_DUTY,
        clock=time.monotonic,
        read=None,
        include_nvml=False,
        nvml_library=None,
        pinned_ledger=None,
    ):
        self.clock, self.duty = clock, float(duty)
        self.read = read if read is not None else (lambda path: Path(path).read_bytes())
        sys_root, proc_root = Path(sys_root), Path(proc_root)
        candidates = []
        real = set()
        for pattern in SYSFS_GLOBS:
            for path in sorted(sys_root.glob(pattern)):
                resolved = os.path.realpath(path)
                if resolved in real:
                    continue
                real.add(resolved)
                rel = "sys/" + path.relative_to(sys_root).as_posix()
                candidates.append(Channel(str(path), "", 0, str(path.parent), rel))
        for name in PROC_FILES:
            path = proc_root / name
            try:
                layout = _parse(self.read(path))
            except OSError:
                continue
            for row, column in layout:
                key = f"proc/{name}\0{row}\0{column}"
                candidates.append(Channel(str(path), row, column, str(path), key))
        self._door, self._devices = None, {}
        if include_nvml and nvml_library is not None:
            try:
                self._door = _FieldDoor(nvml_library)
            except (OSError, AttributeError):
                self._door = None  # no such library on this body: nothing to sense there
        if self._door is not None:
            for index, idents in self._door.fields.items():
                name = f"nvml:{index}"
                self._devices[name] = index
                for ident in idents:
                    candidates.append(Channel(name, "", ident, name, f"nvml/{index}\0{ident}"))
        groups = {}
        for ch in candidates:
            groups.setdefault(ch.group, []).append(ch)
        self.discovered = len(candidates)
        self._reads = {}
        self._candidates = candidates
        self._pinned = None
        try:
            if pinned_ledger is None:
                chosen = _waterfill(groups, int(budget))
                self.ledger = tuple(sorted(chosen, key=lambda ch: (ch.path, ch.row, ch.column)))
                self._schedule(set())
            else:
                self.pin(pinned_ledger)
        except BaseException:
            self.close()
            raise

    def pin(self, entries):
        """Bind a saved physical layout before the first sample."""
        saved = tuple(dict(e) for e in entries)
        if saved == self._pinned:
            return
        if self._pinned is not None or any(self._reads.values()):
            raise ValueError("cannot change an active layout")
        self.ledger, missing = _pin(self._candidates, saved)
        self._pinned = saved
        self._schedule(missing)

    def _schedule(self, missing):
        self.unfelt_channels = self.discovered - len(self.ledger) + len(missing)
        self.n = len(self.ledger)
        if not self.n:
            self.close()
            raise ValueError("no numeric body channels found")
        index = {}
        for i, ch in enumerate(self.ledger):
            if i not in missing:
                index.setdefault(ch.path, []).append(i)
        self._files = sorted(index)
        self._members = index
        self._cost = dict.fromkeys(self._files)
        self._due = dict.fromkeys(self._files, -math.inf)
        self._reads = dict.fromkeys(self._files, 0)
        self._failures = dict.fromkeys(self._files, 0)
        self._busy = dict.fromkeys(self._files, 0.0)
        self._spent = 0.0
        self._born = self._last = float(self.clock())

    def ledger_entries(self):
        """Saved coordinates, distinct from this boot's resolved file paths."""
        if self._pinned is not None:
            return [dict(e) for e in self._pinned]
        return [
            dict(
                index=i,
                **asdict(ch),
                anchor=_anchor(ch),
                hwmon_name=_name(ch) if ch.key.startswith("sys/") else None,
            )
            for i, ch in enumerate(self.ledger)
        ]

    def ledger_digest(self):
        """SHA-256 over the ordered channel keys: which body this vector describes."""
        return hashlib.sha256("\n".join(ch.key for ch in self.ledger).encode()).hexdigest()

    def close(self):
        """Release the driver library if one was opened. Safe to call more than once."""
        if self._door is not None:
            self._door.close()

    def files(self):
        """Per-file record for the experimenter: path -> (reads, failures, mean read cost)."""
        return {
            path: (
                self._reads[path],
                self._failures[path],
                self._busy[path] / self._reads[path] if self._reads[path] else None,
            )
            for path in self._files
        }

    @property
    def stamp(self):
        """Monotonic time at which the last tick was taken (construction before any)."""
        return self._last

    def errors(self):
        return sum(self._failures.values())

    def duty_used(self):
        """Fraction of lived wall time this stream spent inside reads."""
        lived = self._last - self._born
        return self._spent / lived if lived > 0 else 0.0

    def sample(self):
        """One tick: (values, dt). ``values`` holds NaN wherever nothing arrived."""
        now = float(self.clock())
        dt = now - self._last
        self._last = now
        values = np.full(self.n, np.nan)
        unknown = 1
        for path in self._files:
            if self._cost[path] is None:
                if not unknown:
                    continue
                unknown -= 1
            elif now < self._due[path]:
                continue
            self._read_into(path, values)
        return values, dt

    def _read_into(self, path, values):
        start = float(self.clock())
        data = parsed = None
        try:
            if path in self._devices:
                wanted = [self.ledger[i].column for i in self._members[path]]
                parsed = {
                    ("", k): v for k, v in self._door.query(self._devices[path], wanted).items()
                }
            else:
                data = self.read(path)
        except OSError:
            data = None
        cost = float(self.clock()) - start
        self._cost[path] = cost
        self._spent += cost
        self._busy[path] += cost
        self._reads[path] += 1
        self._due[path] = self._born + self._busy[path] * len(self._files) / self.duty
        if data is None and parsed is None:
            self._failures[path] += 1
            return
        if parsed is None:
            parsed = _parse(data)
        for i in self._members[path]:
            ch = self.ledger[i]
            values[i] = parsed.get((ch.row, ch.column), math.nan)


__all__ = [
    "CHANNEL_BUDGET",
    "CONSTANT_AUDIT",
    "NVML_BLOCK",
    "NVML_QUIET_BLOCKS",
    "SAMPLER_DUTY",
    "BodyStream",
    "Channel",
    "normalize_sysfs_anchor",
]
