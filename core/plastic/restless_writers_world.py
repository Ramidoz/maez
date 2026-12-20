"""The Three Restless Writers: one unbroken, noisy life on a real Linux workspace.

Three real child processes each hold one open descriptor on one of three files made
once, at birth. Two opaque actions exchange the *names* of neighbouring files with
``renameat2(RENAME_EXCHANGE)``; three opaque actions wake one writer, which appends
through the descriptor it already holds. Only modification is watched, so an
exchange is silent and yet decides where the next write lands. The order of
exchanges matters: the hidden state is one of the six permutations of three.

Three things make this a life and not an exercise:

* **Nothing ever starts over.** There is no reset. The same three writers and the
  same three files serve every tick from birth to ``close()``, and every tick is
  folded into a hash chain that anyone who watched can rebuild.
* **Outcomes are not clockwork.** Now and then the dispatcher really wakes one of
  the *other* writers, so a real write lands on the wrong file. The coin comes from
  the operating system's entropy and is never shown to a learner.
* **The world moves by itself.** A fourth, independent process, the outside world,
  now and then turns all three names one place round (two real exchanges under a
  shared ``flock``). No action of the learner causes it and nothing announces it.

``referee_switch_physics_in_place("reopen")`` breaks the law without restarting
anything: from then on each writer reopens its birth pathname before every write.

A learner may see ``Observation`` and nothing else. No inode, descriptor, process,
pathname, role or coin leaves this module except through the ``referee_*`` methods,
which exist for the experimenter and must never be handed to a learner or a tutor.

Standard library only. Everything lives in a private temporary directory that is
removed, with all four children reaped, on ``close()``.
"""

from __future__ import annotations

import ctypes
import fcntl
import hashlib
import os
import random
import shutil
import struct
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass

N_WRITERS = 3
SLOT_NAMES = tuple(f"slot_{i}" for i in range(N_WRITERS))
OUTCOME_IDS = ("none", *SLOT_NAMES)
PHYSICS = ("fd", "reopen")
MAX_PAYLOAD = 1024
GENESIS = hashlib.sha256(b"three restless writers: birth").hexdigest()

_AT_FDCWD = -100
_RENAME_EXCHANGE = 2
_IN_MODIFY = 0x00000002  # the only event watched: an exchange of names must stay silent
_EVENT_HEADER = struct.Struct("iIII")
_ROTATIONS = (((0, 1), (1, 2)), ((1, 2), (0, 1)))  # the two ways round, as exchanges

# One writer. It knows nothing of the experiment: it opens, appends and answers.
_WRITER_SOURCE = r"""
import os, sys
fd = -1
out = sys.stdout.buffer
for line in sys.stdin.buffer:
    part = line.split()
    try:
        if part[0] == b"open":
            if fd >= 0:
                os.close(fd)
            fd = os.open(bytes.fromhex(part[1].decode()), os.O_WRONLY | os.O_APPEND)
        elif part[0] == b"write":
            os.write(fd, bytes.fromhex(part[1].decode()))
        elif part[0] == b"reopen":
            fresh = os.open(bytes.fromhex(part[1].decode()), os.O_WRONLY | os.O_APPEND)
            try:
                os.write(fresh, bytes.fromhex(part[2].decode()))
            finally:
                os.close(fresh)
        elif part[0] == b"quit":
            break
        out.write(b"ok\n")
    except Exception as exc:
        out.write(b"err " + repr(exc).encode() + b"\n")
    out.flush()
"""

# The outside world. It has its own process, its own entropy and its own hands on
# the kernel. Asked "tick <rate>" it decides by itself whether to turn the names.
_OUTSIDE_SOURCE = r"""
import ctypes, fcntl, os, sys
libc = ctypes.CDLL(None, use_errno=True)
out = sys.stdout.buffer
lock, paths = -1, []
ORDERS = (((0, 1), (1, 2)), ((1, 2), (0, 1)))

def coin():
    return int.from_bytes(os.urandom(7), "big") / float(1 << 56)

def rotate(direction):
    fcntl.flock(lock, fcntl.LOCK_EX)
    try:
        for i, j in ORDERS[direction]:
            if libc.renameat2(-100, paths[i], -100, paths[j], 2) != 0:
                raise OSError(ctypes.get_errno(), "renameat2 failed")
    finally:
        fcntl.flock(lock, fcntl.LOCK_UN)

for line in sys.stdin.buffer:
    part = line.split()
    try:
        answer = b"ok -"
        if part[0] == b"init":
            lock = os.open(bytes.fromhex(part[1].decode()), os.O_RDONLY)
            paths = [bytes.fromhex(p.decode()) for p in part[2:]]
        elif part[0] == b"tick":
            if coin() < float(part[1]):
                direction = os.urandom(1)[0] & 1
                rotate(direction)
                answer = b"ok %d" % direction
        elif part[0] == b"rotate":
            direction = os.urandom(1)[0] & 1 if part[1] == b"any" else int(part[1])
            rotate(direction)
            answer = b"ok %d" % direction
        elif part[0] == b"quit":
            break
        out.write(answer + b"\n")
    except Exception as exc:
        out.write(b"err " + repr(exc).encode() + b"\n")
    out.flush()
"""


def chain_hash(previous: str, tick: int, action: int, outcome_id: str) -> str:
    """One link of the life's hash chain, from nothing but what a watcher saw."""
    return hashlib.sha256(f"{previous}|{tick}|{action}|{outcome_id}".encode()).hexdigest()


@dataclass(frozen=True)
class Observation:
    """Everything a learner is shown after one action."""

    ok: bool
    outcome_id: str
    tick: int
    bytes_written: int


class ThreeRestlessWritersEnv:
    def __init__(
        self,
        seed: int = 0,
        noise_rate: float = 0.03,
        disturbance_rate: float = 0.04,
        physics: str = "fd",
    ):
        self._closed = True
        self._check_physics(physics)
        for name, rate in (("noise_rate", noise_rate), ("disturbance_rate", disturbance_rate)):
            if isinstance(rate, bool) or not isinstance(rate, (int, float)) or not 0 <= rate <= 1:
                raise ValueError(f"{name} must be a probability, not {rate!r}")
        self._physics = physics
        self._noise_rate, self._disturbance_rate = float(noise_rate), float(disturbance_rate)
        roles = [("swap", j) for j in range(N_WRITERS - 1)]
        roles += [("write", w) for w in range(N_WRITERS)]
        random.Random(seed).shuffle(roles)
        self._roles = tuple(roles)  # opaque action id -> what it really does
        self._coin = random.SystemRandom()  # the noise: never seeded, never shown
        self._ambient = True
        self._tick, self._head, self._log = 0, GENESIS, []
        self._rotations = 0
        self._audit = {}
        self._libc = ctypes.CDLL(None, use_errno=True)
        self._dir = tempfile.mkdtemp(prefix="restless_writers_")
        self._paths = tuple(os.path.join(self._dir, name).encode() for name in SLOT_NAMES)
        self._lock_path = os.path.join(self._dir, "lock")
        self._workers, self._outside, self._inotify, self._lock = [], None, -1, -1
        self._closed = False
        try:
            for path in self._paths:  # the only time a file is ever made
                os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
            os.close(os.open(self._lock_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
            self._lock = os.open(self._lock_path, os.O_RDONLY | os.O_CLOEXEC)
            self._birth_inodes = tuple(os.stat(path).st_ino for path in self._paths)
            self._inotify = self._libc.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
            if self._inotify < 0:
                raise OSError(ctypes.get_errno(), "inotify_init1 failed")
            watch = self._libc.inotify_add_watch(self._inotify, self._dir.encode(), _IN_MODIFY)
            if watch < 0:
                raise OSError(ctypes.get_errno(), "inotify_add_watch failed")
            for path in self._paths:
                worker = self._spawn(_WRITER_SOURCE)
                self._workers.append(worker)
                self._ask(worker, b"open " + path.hex().encode())
            self._outside = self._spawn(_OUTSIDE_SOURCE)
            self._ask(
                self._outside,
                b" ".join([b"init", self._lock_path.encode().hex().encode()])
                + b" "
                + b" ".join(path.hex().encode() for path in self._paths),
            )
            self._birth_pids = self.worker_pids
        except BaseException:
            self.close()
            raise

    # ── what a learner may touch ─────────────────────────────────────────────

    @property
    def n_actions(self) -> int:
        return len(self._roles)

    @property
    def action_ids(self) -> tuple[int, ...]:
        return tuple(range(len(self._roles)))

    @property
    def outcome_ids(self) -> tuple[str, ...]:
        return OUTCOME_IDS

    @property
    def tick_count(self) -> int:
        """Actions taken since birth. It only ever grows."""
        return self._tick

    @property
    def worker_pids(self) -> tuple[int, ...]:
        return tuple(worker.pid for worker in self._workers)

    @property
    def outside_pid(self) -> int:
        return self._outside.pid

    def step(self, action: int, payload: bytes = b"x") -> Observation:
        """One action in the one life: whatever the world does first, then the action."""
        self._alive()
        kind, index = self._role(action)
        if not isinstance(payload, bytes) or not 0 < len(payload) <= MAX_PAYLOAD:
            raise ValueError(f"payload must be 1..{MAX_PAYLOAD} bytes")
        self._same_life()
        rotated = False
        if self._ambient and self._disturbance_rate > 0:
            rotated = self._ask(self._outside, b"tick %r" % self._disturbance_rate) != b"-"
            self._rotations += rotated
        before, noisy, landed = self._sizes(), False, None
        if kind == "swap":
            with self._locked():
                self._exchange(self._paths[index], self._paths[index + 1])
            expected = list(before)
            expected[index], expected[index + 1] = expected[index + 1], expected[index]
        else:
            writer = index
            if self._coin.random() < self._noise_rate:  # a real stray: another writer wakes
                writer = self._coin.choice([w for w in range(N_WRITERS) if w != index])
                noisy = True
            if self._physics == "fd":
                self._ask(self._workers[writer], b"write " + payload.hex().encode())
                landed = self._inodes().index(self._birth_inodes[writer])
            else:
                self._ask(
                    self._workers[writer],
                    b"reopen " + self._paths[writer].hex().encode() + b" " + payload.hex().encode(),
                )
                landed = writer
            expected = list(before)
            expected[landed] += len(payload)
        modified, after = self._drain(), self._sizes()
        wanted = [] if landed is None else [SLOT_NAMES[landed]]
        if modified != wanted or list(after) != expected:
            raise RuntimeError("inotify and the disk disagree about what just happened")
        outcome = wanted[0] if wanted else "none"
        tick = self._tick
        self._log.append((tick, action, outcome))
        self._head = chain_hash(self._head, tick, action, outcome)
        self._tick += 1
        self._audit = {
            "noisy_dispatch": noisy,
            "outside_rotated": bool(rotated),
            "true_perm": self.referee_hidden_permutation(),
            "disk_verified": True,
        }
        return Observation(True, outcome, tick, 0 if landed is None else len(payload))

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        for child in (*self._workers, self._outside):
            if child is None:
                continue
            try:
                os.write(child.stdin.fileno(), b"quit\n")
            except (OSError, ValueError):
                pass
            for pipe in (child.stdin, child.stdout):
                try:
                    pipe.close()
                except OSError:
                    pass
            try:
                child.wait(timeout=2)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
        for fd in (self._inotify, self._lock):
            if fd >= 0:
                os.close(fd)
        self._inotify = self._lock = -1
        shutil.rmtree(self._dir, ignore_errors=True)

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        self.close()

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass

    # ── referee only: never hand these to a learner or a tutor ───────────────

    def referee_hidden_permutation(self) -> tuple[int, int, int]:
        """Slot -> the writer whose next clean write lands there, from real inodes.

        Under the broken law every writer reaches its birth name, whatever the inodes."""
        self._alive()
        if self._physics == "reopen":
            return tuple(range(N_WRITERS))
        with self._locked():
            inodes = self._inodes()
        return tuple(self._birth_inodes.index(inode) for inode in inodes)

    def referee_swap_actions(self) -> tuple[int, int]:
        """Opaque action ids exchanging slots (0,1) and (1,2)."""
        return tuple(self._roles.index(("swap", j)) for j in range(N_WRITERS - 1))

    def referee_write_actions(self) -> tuple[int, int, int]:
        """Opaque action ids waking writers 0, 1, 2."""
        return tuple(self._roles.index(("write", w)) for w in range(N_WRITERS))

    def referee_trigger_outside_rotation(self, direction: int | None = None) -> tuple[int, ...]:
        """Have the outside process turn the names now. No tick passes; nobody is told."""
        self._alive()
        if direction is not None and (isinstance(direction, bool) or direction not in (0, 1)):
            raise ValueError(f"direction is 0, 1 or None, not {direction!r}")
        before = self._inodes()
        self._ask(self._outside, b"rotate " + (b"any" if direction is None else b"%d" % direction))
        if any(a == b for a, b in zip(before, self._inodes(), strict=True)):
            raise RuntimeError("the outside world reported a rotation the disk does not show")
        self._rotations += 1
        return self.referee_hidden_permutation()

    def referee_set_ambient_disturbance(self, enabled: bool) -> None:
        self._alive()
        self._ambient = bool(enabled)

    def referee_switch_physics_in_place(self, physics: str) -> None:
        """Change the law under the same writers and the same files. Nothing restarts."""
        self._alive()
        self._check_physics(physics)
        self._physics = physics

    def referee_last_step_audit(self) -> dict:
        """What really happened in the last ``step``, for the experimenter's eyes."""
        return dict(self._audit)

    def referee_life_integrity(self) -> dict:
        """Whether this is still the one life that began at birth."""
        self._alive()
        head = GENESIS
        for k, (tick, action, outcome) in enumerate(self._log):
            head = chain_hash(head, tick, action, outcome) if tick == k else "broken"
        return {
            "resets": 0,  # there is no code path that could make this anything else
            "tick_count": self._tick,
            "writer_pids_unchanged": self._writers_unchanged(),
            "outside_pid_alive": self._outside.poll() is None,
            "slot_inodes_unchanged": self._inodes_unchanged(),
            "hash_chain_valid": head == self._head and len(self._log) == self._tick,
            "head_hash": self._head,
            "outside_rotations": self._rotations,
        }

    # ── private ──────────────────────────────────────────────────────────────

    @staticmethod
    def _check_physics(physics):
        if physics not in PHYSICS:
            raise ValueError(f"physics must be one of {PHYSICS}, not {physics!r}")

    @staticmethod
    def _spawn(source):
        return subprocess.Popen(
            [sys.executable, "-I", "-S", "-c", source],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            bufsize=0,
        )

    @contextmanager
    def _locked(self):
        fcntl.flock(self._lock, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(self._lock, fcntl.LOCK_UN)

    def _alive(self):
        if self._closed:
            raise RuntimeError("this world is closed")

    def _role(self, action):
        if isinstance(action, bool) or not isinstance(action, int):
            raise ValueError(f"an action is an integer id, not {action!r}")
        if not 0 <= action < len(self._roles):
            raise ValueError(f"unknown action id {action}")
        return self._roles[action]

    def _inodes(self):
        return tuple(os.stat(path).st_ino for path in self._paths)

    def _sizes(self):
        return tuple(os.stat(path).st_size for path in self._paths)

    def _writers_unchanged(self):
        same = self.worker_pids == self._birth_pids
        return same and all(worker.poll() is None for worker in self._workers)

    def _inodes_unchanged(self):
        try:
            return sorted(self._inodes()) == sorted(self._birth_inodes)
        except OSError:
            return False

    def _same_life(self):
        if not self._writers_unchanged():
            raise RuntimeError("a writer of this life is gone; the life cannot go on")
        if not self._inodes_unchanged():
            raise RuntimeError("a file of this life was replaced; the life cannot go on")

    def _ask(self, child, command):
        try:
            os.write(child.stdin.fileno(), command + b"\n")
            reply = os.read(child.stdout.fileno(), 4096)
        except OSError as exc:
            raise RuntimeError(f"process {child.pid} is gone: {exc}") from exc
        if not reply.startswith(b"ok") or not reply.endswith(b"\n"):
            raise RuntimeError(f"process {child.pid} failed: {reply!r}")
        return reply[2:].strip()

    def _exchange(self, first, second):
        done = self._libc.renameat2(_AT_FDCWD, first, _AT_FDCWD, second, _RENAME_EXCHANGE)
        if done != 0:
            raise OSError(ctypes.get_errno(), "renameat2(RENAME_EXCHANGE) failed")

    def _drain(self):
        """Names reported modified since the last drain, in order, without repeats."""
        names = []
        while True:
            try:
                data = os.read(self._inotify, 4096)
            except BlockingIOError:
                return names
            offset = 0
            while offset < len(data):
                _, _, _, length = _EVENT_HEADER.unpack_from(data, offset)
                offset += _EVENT_HEADER.size
                name = data[offset : offset + length].split(b"\0", 1)[0].decode()
                offset += length
                if name not in names:
                    names.append(name)


__all__ = [
    "GENESIS",
    "MAX_PAYLOAD",
    "N_WRITERS",
    "OUTCOME_IDS",
    "PHYSICS",
    "SLOT_NAMES",
    "Observation",
    "ThreeRestlessWritersEnv",
    "chain_hash",
]
