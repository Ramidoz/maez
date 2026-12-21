"""The Continuous Living Body: one unbroken life in a body that heats, lags and is pushed.

Leaf module: standard library, numpy, and the sibling ``body_stream.py`` (loaded by
file path, unchanged). It never imports the ``core`` package, torch, or any mind.

Two worlds with one interface:

* ``RealContinuousBodyWorld`` is the real desktop. Three muscles are living
  worker processes, each pinned to one spare processor; a muscle that is on burns
  it with steady arithmetic and the silicon under it warms. The body is felt
  through ``BodyStream``: anonymous numbers, ``NaN`` where nothing arrived, real
  elapsed time.
* ``SyntheticBodyWorld`` is a twin on a virtual clock, with the heat physics
  measured on that desktop (a muscle warms its cluster by about 17 degrees with a
  1.2 second time constant, a neighbour's load warms the same thermometers by
  about 17, both together by only about 22, other clusters by a few degrees more
  slowly, and the cooler soaks over half a minute). Warmth does not pile up
  without end: as on the desktop, where everything at once read 58-61 C, the
  last degrees come ever harder. Minutes of
  life run in a second or two, for tests and dry runs. It shows that an exam is
  sound, never that a mind can live in the real body.

What a mind is ever handed is a ``BodyTick``: which tick, the action it took, the
time that passed, and the numbers. No names, no units, no ledger. Action numbers
and (in the twin) channel order are shuffled by the seed.

There is no way to start a life again. A world is born, ticks, and is closed.

An outside world lives in a process of its own, with its own entropy. It loads the
processors beside the muscles, so the very same thermometers warm without the
mind having done anything, when it pleases or when the referee asks for a gust.
It keeps its own hash-chained journal, which only the referee can read.

The law that can break in place: ``referee_rewire_muscles_in_place`` moves every
muscle to the next cluster (0 -> 1 -> 2 -> 0). On the real body that is
``sched_setaffinity`` on the living workers: same processes, same clock, same
channels, nothing restarted.

A safety skull, on the referee's side only, refuses to begin on a warm host and
kills every child the moment any core thermometer reaches the cap. On the real
body it is a watcher of its own that looks about four times a second from birth
to ``close()``, whether or not anyone is stepping the world: a tutor that thinks
for a minute is watched for that minute. Once it has killed, every later call
on the world raises ``ThermalSafetyAbort``.

Everything named ``referee_*`` is for the experimenter and must never reach a mind.
"""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import math
import os
import random
import select
import signal
import struct
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np

GENESIS = "0" * 64
N_MUSCLES = 3
N_ACTIONS = 2**N_MUSCLES

# Host skull limits: where load may run, and how warm the host may get.
SANDBOX_CORES = frozenset(range(16, 32))
# One processor to a muscle, doing plain arithmetic. Measured on the desktop: two
# processors of matrix products each read 63 C with a mild outside load beside them,
# 5 C under the cap; one of plain arithmetic reads 45 C alone, 49 C so, and 58-61 C
# with everything this world can do burning at once.
MUSCLE_CORES = ((16,), (20,), (24,))
OUTSIDE_CORES = ((18, 19), (22, 23), (26, 27))
PREFLIGHT_CAP_C = 60.0
# The limit the processor itself declares (``temp*_max``: 80 C on the desktop, with
# ``temp*_crit`` at 100). The real body reads it from the kernel; this constant is
# the twin's, and stands in where nothing is declared. It was once 68, a margin
# somebody chose: a frozen tutor thinking on sixteen processors reached it in nine
# seconds and ended a sealed life at tick 19.
ABORT_CAP_C = 80.0

TICK_SECONDS = 0.5
SKULL_PERIOD_SECONDS = 0.25  # how often the real body's skull looks, stepping or not
COOLDOWN_SECONDS = 3.0  # idle time after a tutor pause, about two and a half time constants
OUTSIDE_BACKGROUND = 0.02  # chance per second that the outside world begins a load unasked
OUTSIDE_SPELL_SECONDS = (2.0, 8.0)
_READY_TIMEOUT = 20.0
_HWMON = Path("/sys/class/hwmon")
_CPU = Path("/sys/devices/system/cpu")


class ThermalSafetyAbort(RuntimeError):
    """The host was too warm to begin, or became too warm; every child is dead."""


@dataclass(frozen=True)
class BodyTick:
    tick: int
    action: int
    dt: float
    values: np.ndarray


def chain_hash(prev, tick, action, dt, values):
    data = np.ascontiguousarray(values, dtype="<f8").tobytes()
    head = prev.encode() + struct.pack("<qqd", int(tick), int(action), float(dt))
    return hashlib.sha256(head + data).hexdigest()


def replay_chain(ticks):
    head = GENESIS
    for t in ticks:
        head = chain_hash(head, t.tick, t.action, t.dt, t.values)
    return head


def _journal_hash(prev, entry):
    body = {k: v for k, v in entry.items() if k != "hash"}
    return hashlib.sha256((prev + json.dumps(body, sort_keys=True)).encode()).hexdigest()


def verify_journal(journal, seal):
    """True when the outside world's journal is whole, in order, from its birth to its seal.

    Every prefix of a hash chain is a valid chain, so the chain alone cannot tell a
    journal from one cut short. ``seal`` is what the outside world itself said its
    journal's length and last hash were when it handed the journal over."""
    head = GENESIS
    for seq, entry in enumerate(journal):
        if entry.get("seq") != seq or (seq == 0) != (entry.get("cause") == "birth"):
            return False
        head = _journal_hash(head, entry)
        if entry.get("hash") != head:
            return False
    if not journal or not isinstance(seal, dict):
        return False
    return seal.get("length") == len(journal) and seal.get("head") == head


class ThermalSkull(threading.Thread):
    """Looks at the thermometers every ``period`` seconds, whoever else is busy.

    At or above the cap, or when it cannot look at all, it calls ``kill`` once and
    remembers why in ``tripped``. It goes on watching (and remembering the warmest
    reading, ``peak_c``) until stopped. It never raises: the world does, on its next call."""

    def __init__(self, read, cap_c, kill, period=SKULL_PERIOD_SECONDS):
        super().__init__(daemon=True, name="thermal-skull")
        self._read, self._cap, self._kill, self._period = read, float(cap_c), kill, float(period)
        self._halt = threading.Event()
        self.tripped, self.peak_c = None, -math.inf

    def look(self):
        """One look. Returns the hottest reading (infinite when it could not look)."""
        try:
            hottest = float(max(self._read()))
            reason = (
                None
                if hottest < self._cap
                else f"a core thermometer read {hottest} C, at or above the cap of {self._cap} C"
            )
        except Exception as error:  # unable to look is not coolness
            hottest, reason = math.inf, f"the core thermometers could not be read: {error}"
        if math.isfinite(hottest):
            self.peak_c = max(self.peak_c, hottest)
        if reason is not None and self.tripped is None:
            self.tripped = reason
            try:
                self._kill()
            except Exception:  # the latch is what matters; close() kills again
                pass
        return hottest

    def run(self):
        while not self._halt.is_set():
            self.look()
            self._halt.wait(self._period)

    def stop(self):
        self._halt.set()
        if self.is_alive() and threading.current_thread() is not self:
            self.join(timeout=5.0)


# ── the children ──────────────────────────────────────────────────────────────

_CHILD_HEAD = r"""
import ctypes, os, signal, sys
if ctypes.CDLL(None, use_errno=True).prctl(1, signal.SIGKILL) != 0:  # PR_SET_PDEATHSIG
    raise SystemExit("PR_SET_PDEATHSIG was refused: this child could outlive the world")
if os.getppid() != int(sys.argv[1]):  # the world died while we were being born
    raise SystemExit(0)
os.nice(19)
"""

_MUSCLE_SRC = (
    _CHILD_HEAD
    + r"""
import select
os.sched_setaffinity(0, {int(sys.argv[2])})
os.write(1, b"ready\n")
on, x = False, 1.0
while True:
    if on and not select.select([0], [], [], 0)[0]:
        for _ in range(20000):  # a millisecond or two of plain arithmetic, then listen
            x = (x * 1.0000001 + 0.0000003) % 1000.0
        continue
    word = os.read(0, 1)
    if not word:
        break
    on = word == b"1"
"""
)

_OUTSIDE_SRC = (
    _CHILD_HEAD
    + r"""
import hashlib, json, math, select, struct, time
mode, low, high = sys.argv[2], float(sys.argv[4]), float(sys.argv[5])
cores = [int(c) for c in sys.argv[6].split(",") if c]
# loads are processors burning per cluster: 0, 1 (a half-strength gust) or 2
S = dict(rate=float(sys.argv[3]), ambient=[0, 0, 0], ambient_until=0.0, gust=[0, 0, 0],
         gust_until=0.0, hold=False, cores=[0, 0, 0], last=None, head="0" * 64)
journal, flags = [], []

def chance():  # this process's own entropy; nobody else can know it
    return struct.unpack("<Q", os.urandom(8))[0] / 2.0**64

if mode == "real":
    # Two processors to a cluster, in order, each burnt by a child of this process:
    # the very program a muscle runs, tied to this process as this one is to the world.
    import subprocess
    os.sched_setaffinity(0, set(cores))
    flags = [subprocess.Popen([sys.executable, "-I", "-B", "-c", sys.argv[7], str(os.getpid()),
                               str(core)], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
             for core in cores]
    for burner in flags:
        if burner.stdout.readline() != b"ready\n":
            raise SystemExit("an outside load never came to life")

def note(t, cause):
    cores = [0, 0, 0] if S["hold"] else [max(a, g) for a, g in zip(S["ambient"], S["gust"])]
    if cause != "birth" and cores == S["cores"]:
        return
    S["cores"] = cores
    entry = dict(seq=len(journal), t=t, mask=[int(c > 0) for c in cores], cores=cores,
                 cause=cause, pid=os.getpid())
    S["head"] = entry["hash"] = hashlib.sha256(
        (S["head"] + json.dumps(entry, sort_keys=True)).encode()).hexdigest()
    journal.append(entry)
    for k, burner in enumerate(flags):
        os.write(burner.stdin.fileno(), b"1" if k % 2 < cores[k // 2] else b"0")

def advance(t):
    if any(S["gust"]) and t >= S["gust_until"]:
        S["gust"] = [0, 0, 0]
        note(t, "expiry")
    if any(S["ambient"]) and t >= S["ambient_until"]:
        S["ambient"] = [0, 0, 0]
        note(t, "expiry")
    elapsed, S["last"] = (0.0 if S["last"] is None else t - S["last"]), t
    if S["hold"] or any(S["ambient"]) or S["rate"] <= 0 or elapsed <= 0:
        return
    if chance() < 1.0 - math.exp(-S["rate"] * elapsed):
        pick = 1 + min(6, int(chance() * 7))
        S["ambient"] = [2 * ((pick >> k) & 1) for k in range(3)]
        S["ambient_until"] = t + low + chance() * (high - low)
        note(t, "ambient")

def obey(line):
    word, *rest = line.split()
    clock = (lambda k: float(rest[k])) if mode == "virtual" else (lambda k: time.monotonic())
    if word == "tick":
        advance(float(rest[0]))
        os.write(1, ("".join(map(str, S["cores"])) + "\n").encode())
    elif word == "gust":
        t = clock(3)
        advance(t)
        S["gust"] = [int(rest[2]) * int(c) for c in rest[0]]
        S["gust_until"] = t + float(rest[1])
        note(t, "gust" if any(S["gust"]) else "expiry")
    elif word == "rate":
        t = clock(1)
        advance(t)
        S["rate"] = float(rest[0])
        if S["rate"] <= 0 and any(S["ambient"]):  # stilled: what it began unasked ends now
            S["ambient"] = [0, 0, 0]
            note(t, "stilled")
    elif word == "hold":
        t = clock(1)
        advance(t)
        S["hold"] = rest[0] == "1"
        note(t, "hold" if S["hold"] else "resume")
    elif word == "burners":
        os.write(1, (json.dumps([burner.pid for burner in flags]) + "\n").encode())
    elif word == "journal":
        if mode == "real":
            advance(time.monotonic())
        seal = dict(length=len(journal), head=S["head"])
        os.write(1, (json.dumps(dict(journal=journal, seal=seal)) + "\n").encode())

note(0.0 if mode == "virtual" else time.monotonic(), "birth")
os.write(1, b"ready\n")
pending = b""
while True:
    if mode == "real" and not select.select([0], [], [], 0.05)[0]:
        advance(time.monotonic())
        continue
    data = os.read(0, 65536)
    if not data:
        break
    pending += data
    while b"\n" in pending:
        line, pending = pending.split(b"\n", 1)
        obey(line.decode())
"""
)


def _birth_mark(pid):
    """A process, and the tick of the kernel's clock at which it started (None if unread).

    The number alone could later belong to somebody else; the two together cannot."""
    try:
        fields = Path(f"/proc/{int(pid)}/stat").read_text().rsplit(")", 1)[-1].split()
        return (int(pid), fields[19])
    except (OSError, IndexError):
        return (int(pid), None)


def _gone(mark):
    """Is that very process no longer running? Not knowing is not yes."""
    pid, born = mark
    if born is None:
        return False
    try:
        fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[-1].split()
    except (FileNotFoundError, ProcessLookupError):
        return True
    except OSError:
        return False
    return len(fields) > 19 and (fields[0] in ("Z", "X") or fields[19] != born)


def _spawn(source, *args):
    env = {
        **os.environ,
        "OMP_NUM_THREADS": "1",
        "OPENBLAS_NUM_THREADS": "1",
        "MKL_NUM_THREADS": "1",
    }
    return subprocess.Popen(
        [sys.executable, "-I", "-B", "-c", source, str(os.getpid()), *map(str, args)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        env=env,
    )


def _await_ready(procs):
    deadline = time.monotonic() + _READY_TIMEOUT
    for proc in procs:
        left = max(0.0, deadline - time.monotonic())
        if (
            not select.select([proc.stdout], [], [], left)[0]
            or proc.stdout.readline() != b"ready\n"
        ):
            raise RuntimeError(f"child {proc.pid} never came to life")


# ── what both worlds share ────────────────────────────────────────────────────


class _BodyWorld:
    _mode = "virtual"
    _closed, _muscles, _outside, _skull = True, (), None, None
    _peak_temp_c, _latched, _seal = -math.inf, None, None
    _burners, _on_abort = (), None  # the outside world's own loads; a caller's emergency stop

    def __init__(self, seed, tick_seconds, outside_background, outside_cores=()):
        if not tick_seconds > 0 or not outside_background >= 0:
            raise ValueError("tick_seconds must be positive and outside_background not negative")
        self.n_actions = N_ACTIONS
        self.tick_seconds = float(tick_seconds)
        self.tick_count = 0
        self._seed = int(seed)
        subsets = [tuple((k >> m) & 1 for m in range(N_MUSCLES)) for k in range(N_ACTIONS)]
        random.Random(f"actions-{self._seed}").shuffle(subsets)
        self._subsets = tuple(subsets)
        self._wiring = tuple(range(N_MUSCLES))
        self._head, self._rewirings, self._stamps = GENESIS, 0, []
        self._closed = False
        self._outside = _spawn(
            _OUTSIDE_SRC,
            self._mode,
            float(outside_background),
            *OUTSIDE_SPELL_SECONDS,
            ",".join(str(c) for pair in outside_cores for c in pair),
            _MUSCLE_SRC,
        )

    # the mind's whole world -------------------------------------------------

    def step(self, action):
        self._guard()
        if self._closed:
            raise RuntimeError("this life is over")
        if type(action) is not int or not 0 <= action < self.n_actions:
            raise ValueError(f"action must be an int in [0, {self.n_actions}), got {action!r}")
        try:
            values, dt = self._live(self._subsets[action])
        except (OSError, ValueError):
            self._guard()  # a pipe broke because the skull had just killed: say that instead
            raise
        hottest = self.referee_temp_now_c()
        self._peak_temp_c = max(self._peak_temp_c, hottest)
        if not hottest < self._abort_cap and self._latched is None:
            self._latched = (
                f"a core thermometer read {hottest} C, at or above the cap of {self._abort_cap} C"
            )
        self._guard()
        tick = BodyTick(self.tick_count, action, float(dt), values)
        self._head = chain_hash(self._head, tick.tick, action, tick.dt, values)
        self._stamps.append(self._now())
        self.tick_count += 1
        return tick

    def _guard(self):
        """Once the skull has killed, the life is over and every call says why."""
        if self._skull is not None and self._skull.tripped is not None and self._latched is None:
            self._latched = self._skull.tripped
        if self._latched is not None:
            self.close()
            raise ThermalSafetyAbort(self._latched)

    def _kill_children(self):
        for proc in (*self._muscles, *([self._outside] if self._outside else [])):
            if proc.poll() is None:
                proc.kill()
        self._kill_burners()

    def _kill_burners(self):
        """The outside world's loads die with it; they are killed by name as well."""
        for mark in self._burners:
            if not _gone(mark):
                try:
                    os.kill(mark[0], signal.SIGKILL)
                except OSError:
                    pass

    def _emergency(self):
        """What the skull does the moment it trips, on its own thread: everything of
        this world is killed, and whoever is busy inside a pause is stopped too."""
        try:
            self._kill_children()
        finally:
            stop = self._on_abort
            if stop is not None:
                try:
                    stop()
                except Exception:  # the latch is what matters
                    pass

    def close(self):
        if self._closed:
            return
        self._closed = True
        if self._skull is not None:
            self._skull.stop()
            self._peak_temp_c = max(self._peak_temp_c, self._skull.peak_c)
        for proc in (*self._muscles, *([self._outside] if self._outside else [])):
            for pipe in (proc.stdin, proc.stdout):
                try:
                    pipe.close()
                except OSError:
                    pass
            if proc.poll() is None:
                proc.kill()
            proc.wait()
        self._kill_burners()
        deadline = time.monotonic() + 2.0
        while not self.referee_outside_burners_dead() and time.monotonic() < deadline:
            time.sleep(0.005)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def __del__(self):
        self.close()

    def _refuse_hot_start(self, hottest, cap):
        if not hottest < cap:
            raise ThermalSafetyAbort(
                f"the host reads {hottest} C before anything began; the cap to begin is {cap} C"
            )

    def _tell_outside(self, line):
        self._guard()
        try:
            os.write(self._outside.stdin.fileno(), (line + "\n").encode())
        except (OSError, ValueError):
            self._guard()
            raise

    # the referee's side -----------------------------------------------------

    @property
    def referee_cooldown_ticks(self):
        return math.ceil(COOLDOWN_SECONDS / self.tick_seconds)

    def referee_action_muscles(self):
        """For each action number, which of the three muscles it switches on."""
        return self._subsets

    def referee_idle_action(self):
        return self._subsets.index((0,) * N_MUSCLES)

    def referee_wiring(self):
        """For each muscle, the cluster it heats now."""
        return self._wiring

    def referee_rewire_muscles_in_place(self):
        self._wiring = tuple((cluster + 1) % N_MUSCLES for cluster in self._wiring)
        self._rewirings += 1
        self._rewire()
        return self._wiring

    def referee_trigger_outside_gust(self, cluster_mask, seconds, *, half=False):
        """Load the chosen clusters from outside. ``half`` burns one processor of each, not two."""
        mask = tuple(cluster_mask) if not isinstance(cluster_mask, str) else ()
        if len(mask) != N_MUSCLES or any(type(b) is not int or b not in (0, 1) for b in mask):
            raise ValueError(f"cluster_mask must be three 0/1 ints, got {cluster_mask!r}")
        self._tell_outside(
            f"gust {''.join(map(str, mask))} {float(seconds)!r} {1 if half else 2} {self._now()!r}"
        )

    def referee_set_outside_background(self, rate):
        """How often the outside world begins a load unasked. At zero, one already begun ends."""
        if not rate >= 0:
            raise ValueError("rate must not be negative")
        self._tell_outside(f"rate {float(rate)!r} {self._now()!r}")

    def referee_outside_pid(self):
        return self._outside.pid

    def referee_outside_burner_pids(self):
        """The outside world's own loads: its children, one to a processor (none in the
        twin). Noted at birth, so they can still be named when the life is over."""
        return tuple(pid for pid, _ in self._burners)

    def referee_outside_burners_dead(self):
        """Is every one of those loads seen to be gone? Not knowing is not yes."""
        return all(_gone(mark) for mark in self._burners)

    def referee_muscle_pids(self):
        return tuple(proc.pid for proc in self._muscles)

    def referee_children_reaped(self):
        """Every child reaped, and every child of the outside world seen dead."""
        return (
            all(proc.returncode is not None for proc in (*self._muscles, self._outside))
            and self.referee_outside_burners_dead()
        )

    def referee_chain_digest(self):
        return self._head

    def referee_outside_journal(self):
        self._tell_outside("journal")
        told = json.loads(self._outside.stdout.readline())
        self._seal = told["seal"]
        return told["journal"]

    def referee_outside_seal(self):
        """The length and last hash the outside world gave with its journal, last time asked."""
        return None if self._seal is None else dict(self._seal)

    def referee_max_temp_c(self):
        """The warmest any core thermometer has read in this whole life, not the latest reading."""
        if self._skull is not None:
            self._peak_temp_c = max(self._peak_temp_c, self._skull.peak_c)
        return self._peak_temp_c

    def referee_outside_masks(self):
        """For every tick so far, the clusters the outside world was loading during it."""
        journal, masks, at, state = self.referee_outside_journal(), [], 0, (0,) * N_MUSCLES
        previous = self._born
        for stamp in self._stamps:
            middle = (previous + stamp) / 2
            while at < len(journal) and journal[at]["t"] <= middle:
                state, at = tuple(journal[at]["mask"]), at + 1
            masks.append(state)
            previous = stamp
        return masks

    def referee_pause_for_tutor(self, call, *, on_abort=None):
        """Idle the muscles and still the outside world while a tutor thinks.

        Nothing is reset: no tick is taken, and the time the pause took is part of
        the next tick's ``dt``. The caller should then idle for
        ``referee_cooldown_ticks`` so the body settles in the mind's sight.

        ``call`` may take a minute, with a tutor burning sixteen processors. Should
        the skull trip meanwhile it does not wait for ``call`` to come back: it calls
        ``on_abort`` at once, on its own thread, for the caller to stop what it started."""
        self._pause(True)
        self._on_abort = on_abort
        try:
            self._guard()
            return call()
        finally:
            self._on_abort = None
            self._guard()  # a skull that killed while the caller was busy speaks first
            self._pause(False)

    def referee_life_integrity(self):
        journal = self.referee_outside_journal()
        return {
            "resets": 0,
            "tick_count": self.tick_count,
            "rewirings": self._rewirings,
            "wiring": list(self._wiring),
            "muscle_pids_unchanged": self.referee_muscle_pids() == self._born_pids
            and all(proc.poll() is None for proc in self._muscles),
            "outside_pid_alive": self._outside.poll() is None,
            "outside_journal_valid": verify_journal(journal, self._seal),
            "outside_journal_length": len(journal),
            "outside_journal_head": journal[-1]["hash"] if journal else None,
            "max_temp_c": self.referee_max_temp_c(),
            "head_hash": self._head,
        }


# ── the twin ──────────────────────────────────────────────────────────────────

_AMBIENT_C = 28.0
_MUSCLE_RISE, _OUTSIDE_RISE, _BOTH_LOSS = 17.0, 17.0, 12.0  # degrees; both together: 22
_BLEED_PER_LOAD, _SOAK_PER_LOAD = 2.0, 1.0
_TAU_DIRECT, _TAU_BLEED, _TAU_SOAK, _TAU_FAN, _TAU_HOST = 1.2, 3.5, 30.0, 8.0, 5.0
_KNEE_C, _CEILING_C = 24.0, 31.0  # rise above ambient: plain up to the knee, never past the ceiling
_SENSOR_REFRESH = 1.0
_CORE_GAINS = (1.0, 0.97, 0.9, 0.88)
_TWIN_PAUSE_SECONDS = 20.0
_TWIN_CORE_CHANNELS = 29


def _settle(rise):
    """Warmth above ambient as the real cooler lets it stand.

    Up to the knee the parts simply add, as measured one at a time with one scalar
    processor to a muscle (idle 28-30 C; a muscle 45; an outside load 43-46; both
    on one cluster only 49, for they share its warm spot; a muscle with both
    clusters beside it loaded 47-49). Past it the fans and the heat sink take an
    ever larger share: everything at once read 58-61 C on the desktop."""
    if rise <= _KNEE_C:
        return rise
    room = _CEILING_C - _KNEE_C
    return _KNEE_C + room * (1.0 - math.exp(-(rise - _KNEE_C) / room))


class SyntheticBodyWorld(_BodyWorld):
    """The twin: measured heat physics on a virtual clock. Nothing is loaded or slept."""

    def __init__(
        self,
        seed=0,
        *,
        tick_seconds=TICK_SECONDS,
        n_channels=64,
        outside_background=OUTSIDE_BACKGROUND,
        preflight_cap_c=PREFLIGHT_CAP_C,
        abort_cap_c=ABORT_CAP_C,
    ):
        if n_channels < _TWIN_CORE_CHANNELS + 6:
            raise ValueError(f"the twin needs at least {_TWIN_CORE_CHANNELS + 6} channels")
        self._refuse_hot_start(_AMBIENT_C, preflight_cap_c)
        self.n_channels, self._abort_cap = int(n_channels), float(abort_cap_c)
        self._peak_temp_c = _AMBIENT_C
        self._rng = np.random.default_rng(int(seed))
        kinds = [f"thermal:cluster{c}:core{i}" for c in range(3) for i in range(4)]
        kinds += ["thermal:package"] + [f"thermal:host{i}" for i in range(6)]
        kinds += [f"thermal:firmware{i}" for i in range(3)] + ["fan:0", "fan:1"]
        kinds += ["counter:busy:cluster2", "counter:idle:cluster2", "counter:host", "counter:irq"]
        kinds += ["counter:switches"]
        kinds += [
            ("flat", "noise:walk", "noise:white")[k % 3] for k in range(n_channels - len(kinds))
        ]
        order = list(range(n_channels))
        random.Random(f"channels-{int(seed)}").shuffle(order)
        self._kinds = [kinds[k] for k in order]
        self._slot = {kind: i for i, kind in enumerate(self._kinds) if ":" in kind}
        self._group = {
            name: np.array([i for i, k in enumerate(self._kinds) if k.startswith(name)], dtype=int)
            for name in ("thermal:firmware", "fan", "flat", "noise:walk", "noise:white")
        }
        self._direct, self._bleed = np.zeros(3), np.zeros(3)
        self._soak, self._host, self._fan = 0.0, 0.0, 700.0
        self._counters = dict.fromkeys(("busy", "idle", "host", "irq", "switches"), 0.0)
        self._flat = self._rng.choice([0.0, 1.0, 4096.0, 80000.0, 1e6], len(self._group["flat"]))
        self._walk = self._rng.uniform(1e6, 9e6, len(self._group["noise:walk"]))
        self._held = np.full(n_channels, np.nan)
        self._t, self._refreshed, self._pending = 0.0, -math.inf, 0.0
        self._born, self._born_pids, self._last_outside = 0.0, (), np.zeros(3)
        super().__init__(seed, tick_seconds, outside_background)
        _await_ready([self._outside])
        self._refresh_thermometers()

    def _now(self):
        return self._t

    def _rewire(self):
        pass

    def _pause(self, begin):
        self._tell_outside(f"hold {int(begin)} {self._t!r}")
        if not begin:
            self._pending += _TWIN_PAUSE_SECONDS

    def _advance(self, dt, load, outside, rng):
        """Move the physics on by ``dt``. Without ``rng`` it is the expected course."""

        def toward(state, target, tau):
            return state + (target - state) * (1.0 - math.exp(-dt / tau))

        def normal(size=None):
            return rng.standard_normal(size) if rng is not None else np.zeros(size or ())

        def count(mean):
            return rng.poisson(mean) if rng is not None else mean

        target = _MUSCLE_RISE * load + _OUTSIDE_RISE * outside - _BOTH_LOSS * load * outside
        self._direct = toward(self._direct, target, _TAU_DIRECT)
        units = load + outside
        self._bleed = toward(self._bleed, _BLEED_PER_LOAD * (units.sum() - units), _TAU_BLEED)
        self._soak = toward(self._soak, _SOAK_PER_LOAD * units.sum(), _TAU_SOAK)
        keep = math.exp(-dt / _TAU_HOST)
        self._host = self._host * keep + 0.5 * math.sqrt(1 - keep * keep) * float(normal())
        self._fan = toward(
            self._fan, 700.0 + 40.0 * (self._direct.mean() + 3 * self._soak), _TAU_FAN
        )
        busy = min(1.0, 0.98 * load[2] + 0.01 + 0.005 * abs(self._host))
        self._counters["busy"] += 100.0 * dt * busy
        self._counters["idle"] += 100.0 * dt * (1.0 - busy)
        self._counters["host"] += 100.0 * dt * min(1.0, 0.1 + 0.1 * abs(self._host))
        self._counters["irq"] += count(900.0 * dt)
        self._counters["switches"] += count(4000.0 * dt)
        self._walk = self._walk + 2000.0 * math.sqrt(dt) * normal(len(self._walk))
        self._t += dt

    def _thermometers(self, rng):
        """What every steady thermometer would read now, written into a copy of the held values."""
        held = self._held.copy()
        noise = (lambda: 0.3 * rng.standard_normal()) if rng is not None else (lambda: 0.0)
        body = self._soak + self._host

        def reads(rise):
            return 1000.0 * round(_AMBIENT_C + _settle(body + rise + noise()))

        for c in range(3):
            for i, gain in enumerate(_CORE_GAINS):
                held[self._slot[f"thermal:cluster{c}:core{i}"]] = reads(
                    gain * self._direct[c] + self._bleed[c]
                )
        held[self._slot["thermal:package"]] = reads(0.6 * self._direct.max() + self._bleed.mean())
        for i in range(6):
            held[self._slot[f"thermal:host{i}"]] = reads(0.3 * self._bleed.mean())
        return held

    def _refresh_thermometers(self):
        self._refreshed = self._t
        self._held = self._thermometers(self._rng)
        self._peak_temp_c = max(self._peak_temp_c, self.referee_temp_now_c())

    def _fill(self, values, rng):
        """Everything that is not a steady thermometer. Without ``rng``: expected, all arriving."""
        values[self._group["flat"]] = self._flat
        values[self._group["noise:walk"]] = np.round(self._walk)
        white, slow = len(self._group["noise:white"]), _AMBIENT_C + self._soak
        slow += 0.2 * self._direct.mean()
        jitter = (lambda n: rng.standard_normal(n)) if rng is not None else np.zeros
        values[self._group["noise:white"]] = 100.0 + 5.0 * jitter(white)
        firmware, fans = self._group["thermal:firmware"], self._group["fan"]
        values[firmware] = 1000.0 * np.round(slow + 0.3 * jitter(len(firmware)))
        values[fans] = np.round(self._fan + 15.0 * jitter(len(fans)))
        if rng is not None:
            sparse = np.concatenate([firmware, fans])
            values[sparse[rng.random(len(sparse)) > 0.15]] = np.nan
        for name, total in self._counters.items():
            kind = f"counter:{name}:cluster2" if name in ("busy", "idle") else f"counter:{name}"
            values[self._slot[kind]] = math.floor(total)
        return values

    def _live(self, subset):
        rng = self._rng
        if self._pending:
            idle = np.zeros(3)
            self._tell_outside(f"tick {self._t!r}")
            self._outside.stdout.readline()
            self._advance(self._pending, idle, idle, rng)
        dt = self.tick_seconds * (1.0 + 0.02 * rng.random()) + (0.008 if rng.random() < 0.02 else 0)
        self._tell_outside(f"tick {self._t!r}")
        told = self._outside.stdout.readline().strip().decode()
        outside = np.array([float(c) for c in told]) / 2.0  # processors burning, of two
        load = self._load(subset, self._wiring)
        self._advance(dt, load, outside, rng)
        self._last_outside = outside
        if self._t - self._refreshed >= _SENSOR_REFRESH:
            self._refresh_thermometers()
        values = self._fill(self._held.copy(), rng)
        dt, self._pending = dt + self._pending, 0.0
        return values, dt

    @staticmethod
    def _load(subset, wiring):
        load = np.zeros(3)
        for muscle, on in enumerate(subset):
            load[wiring[muscle]] += on
        return load

    _FORECAST_STATE = ("_direct", "_bleed", "_soak", "_host", "_fan", "_counters", "_walk", "_t")

    def referee_oracle_forecast(
        self, future_actions, future_dts, *, keep_outside=True, wiring=None
    ):
        """Twin only: the expected future of every channel from the true present state.

        One row per future tick, no noise and no silences. ``keep_outside`` assumes
        the outside world goes on doing what it did in the last tick; ``wiring``
        is the muscle wiring to believe (the true one by default). Nothing in the
        world is changed by asking."""
        saved = {name: copy.deepcopy(getattr(self, name)) for name in self._FORECAST_STATE}
        outside = self._last_outside if keep_outside else np.zeros(3)
        wiring = self._wiring if wiring is None else tuple(wiring)
        rows = []
        try:
            for action, dt in zip(future_actions, future_dts, strict=True):
                self._advance(float(dt), self._load(self._subsets[action], wiring), outside, None)
                rows.append(self._fill(self._thermometers(None), None))
        finally:
            for name, value in saved.items():
                setattr(self, name, value)
        return np.array(rows).reshape(len(rows), self.n_channels)

    def referee_ledger(self):
        return tuple({"kind": kind} for kind in self._kinds)

    def referee_thermal_indices(self):
        return tuple(i for i, kind in enumerate(self._kinds) if kind.startswith("thermal"))

    def referee_cluster_thermal_indices(self):
        return tuple(
            tuple(self._slot[f"thermal:cluster{c}:core{i}"] for i in range(4)) for c in range(3)
        )

    def referee_temp_now_c(self):
        return float(np.nanmax(self._held[list(self.referee_thermal_indices())])) / 1000.0


# ── the real body ─────────────────────────────────────────────────────────────


def _cluster_cpus(cpu, known):
    """Every processor of the cluster `cpu` sits in, as the kernel tells it (else `known`)."""
    try:
        text = (_CPU / f"cpu{cpu}" / "topology" / "cluster_cpus_list").read_text()
        found = set()
        for part in text.strip().split(","):
            low, _, high = part.partition("-")
            found.update(range(int(low), int(high or low) + 1))
    except (OSError, ValueError):
        found = set()
    return sorted(found) if set(known) <= found else sorted(known)


def _coretemp_dir():
    for path in sorted(_HWMON.glob("hwmon*")):
        try:
            if (path / "name").read_text().strip() == "coretemp":
                return path
        except OSError:
            continue
    return None


def hardware_temp_max_c():
    """The lowest limit any core thermometer declares, in degrees; None if none does."""
    folder = _coretemp_dir()
    limits = []
    for path in sorted(folder.glob("temp*_max")) if folder is not None else ():
        try:
            limit = int(path.read_text()) / 1000.0
        except (OSError, ValueError):
            continue
        if limit > 0:
            limits.append(limit)
    return min(limits) if limits else None


def coretemp_available():
    return _coretemp_dir() is not None


def _read_core_temps():
    """Every core thermometer, in degrees. Being unable to look is not coolness."""
    folder = _coretemp_dir()
    paths = sorted(folder.glob("temp*_input")) if folder is not None else []
    if not paths:
        raise ThermalSafetyAbort("no core thermometer can be read; refusing to load the host blind")
    try:
        return [int(path.read_text()) / 1000.0 for path in paths]
    except (OSError, ValueError) as error:
        raise ThermalSafetyAbort(f"a core thermometer could not be read: {error}") from error


def _body_stream():
    name = "body_stream"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(f"{name}.py"))
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name].BodyStream()


class RealContinuousBodyWorld(_BodyWorld):
    """The real desktop, felt through ``BodyStream`` and moved by living workers."""

    _mode = "real"

    def __init__(
        self,
        seed=0,
        *,
        tick_seconds=TICK_SECONDS,
        outside_background=OUTSIDE_BACKGROUND,
        muscle_cores=MUSCLE_CORES,
        outside_cores=OUTSIDE_CORES,
        preflight_cap_c=PREFLIGHT_CAP_C,
        abort_cap_c=None,  # by default, what the processor declares
    ):
        cores = [c for pair in (*muscle_cores, *outside_cores) for c in pair]
        shape_ok = (
            len(muscle_cores) == len(outside_cores) == N_MUSCLES
            and all(len(one) == 1 for one in muscle_cores)
            and all(len(pair) == 2 for pair in outside_cores)
        )
        if not shape_ok or len(set(cores)) != len(cores) or not set(cores) <= SANDBOX_CORES:
            raise ValueError(
                f"three muscles of one processor and three outside pairs, all distinct and inside "
                f"processors {min(SANDBOX_CORES)}-{max(SANDBOX_CORES)}; got {cores}"
            )
        if abort_cap_c is None:
            abort_cap_c = hardware_temp_max_c() or ABORT_CAP_C
        self._abort_cap = float(abort_cap_c)
        self._muscle_cores = tuple(tuple(pair) for pair in muscle_cores)
        self._outside_cores = tuple(tuple(pair) for pair in outside_cores)
        hottest = max(_read_core_temps())
        self._refuse_hot_start(hottest, preflight_cap_c)
        self._peak_temp_c = hottest
        self._stream = _body_stream()
        self.n_channels = self._stream.n
        # The stream reads at most one never-read file per sample, so a newborn
        # stream is mostly blind for its first few dozen samples. Wake every sense
        # here, as part of being born, so that tick 0 already feels the whole body.
        for _ in range(len(self._stream.files()) + 1):
            self._stream.sample()
        self._born = self._deadline = time.monotonic()
        self._on = [0] * N_MUSCLES
        self._muscles = []  # every child is on this list the moment it exists
        try:
            super().__init__(seed, tick_seconds, outside_background, self._outside_cores)
            for (core,) in self._muscle_cores:
                self._muscles.append(_spawn(_MUSCLE_SRC, core))
            _await_ready([*self._muscles, self._outside])
            self._born_pids = self.referee_muscle_pids()
            self._tell_outside("burners")
            self._burners = tuple(
                _birth_mark(pid) for pid in json.loads(self._outside.stdout.readline())
            )
            # From here to close() the skull looks on its own, whoever is busy with what.
            self._skull = ThermalSkull(lambda: _read_core_temps(), self._abort_cap, self._emergency)
            self._skull.start()
        except BaseException:
            self._closed = False  # whatever was born is on the lists; close() reaps it
            self.close()
            raise

    def _now(self):
        return time.monotonic()

    def _drive(self, subset):
        self._guard()
        for muscle, on in enumerate(subset):
            if on != self._on[muscle]:
                self._on[muscle] = on
                os.write(self._muscles[muscle].stdin.fileno(), b"1" if on else b"0")

    def _rewire(self):
        for muscle, cluster in enumerate(self._wiring):
            os.sched_setaffinity(self._muscles[muscle].pid, set(self._muscle_cores[cluster]))

    def _pause(self, begin):
        if begin:
            self._drive((0,) * N_MUSCLES)
        self._tell_outside(f"hold {int(begin)} {time.monotonic()!r}")

    def _live(self, subset):
        self._drive(subset)
        now = time.monotonic()
        due = self._deadline + self.tick_seconds
        self._deadline = due if due >= now else now + self.tick_seconds  # late: a whole tick
        time.sleep(max(0.0, self._deadline - time.monotonic()))
        return self._stream.sample()

    def referee_ledger(self):
        return tuple(
            {
                "path": ch.path,
                "row": ch.row,
                "column": ch.column,
                "kind": "thermal" if self._is_thermal(ch.path) else ch.group,
            }
            for ch in self._stream.ledger
        )

    @staticmethod
    def _is_thermal(path):
        name = Path(path).name
        return "hwmon" in path and name.startswith("temp") and name.endswith("_input")

    def referee_thermal_indices(self):
        return tuple(i for i, ch in enumerate(self._stream.ledger) if self._is_thermal(ch.path))

    def referee_cluster_thermal_indices(self):
        """For each cluster, the channels of the thermometers of its four processors."""
        folder = _coretemp_dir()
        by_core = {}
        for label in folder.glob("temp*_label"):
            words = label.read_text().split()
            if words[:1] == ["Core"]:
                by_core[int(words[1])] = str(
                    label.with_name(label.name.replace("_label", "_input"))
                )
        index = {ch.path: i for i, ch in enumerate(self._stream.ledger)}
        clusters = []
        for mine, theirs in zip(self._muscle_cores, self._outside_cores, strict=True):
            found = []
            for cpu in _cluster_cpus(mine[0], (*mine, *theirs)):
                core = int((_CPU / f"cpu{cpu}" / "topology" / "core_id").read_text())
                found.append(index[by_core[core]])
            clusters.append(tuple(found))
        return tuple(clusters)

    def referee_temp_now_c(self):
        """The hottest core thermometer right now. Being unable to look ends the life."""
        hottest = max(_read_core_temps())
        self._peak_temp_c = max(self._peak_temp_c, hottest)
        return hottest


__all__ = [
    "ABORT_CAP_C",
    "GENESIS",
    "PREFLIGHT_CAP_C",
    "BodyTick",
    "RealContinuousBodyWorld",
    "SyntheticBodyWorld",
    "ThermalSafetyAbort",
    "ThermalSkull",
    "chain_hash",
    "coretemp_available",
    "hardware_temp_max_c",
    "replay_chain",
    "verify_journal",
]
