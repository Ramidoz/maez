"""The Four Sleeping Writers: a real Linux world with a hidden, order-dependent state.

Four real child processes each hold one open file descriptor. Three opaque actions
exchange the *names* of two neighbouring files with ``renameat2(RENAME_EXCHANGE)``;
four opaque actions wake one writer, which appends through the descriptor it already
holds. An exchange changes nothing anyone can see (the files are byte-identical and
only modification is watched), yet it decides which visible file the next write
lands in. The order of exchanges matters, so the hidden state is a permutation that
can only be learned from consequences.

Under ``physics="reopen"`` every writer reopens its original pathname before each
write instead. Actions and visible files are unchanged; the law underneath is not.

What a learner may see is ``Observation`` and nothing else: no inode, descriptor,
process, pathname or role ever leaves this module except through the ``referee_*``
methods, which exist for the experimenter and must never be handed to a learner.

Standard library only. Everything lives in a private temporary directory that is
removed, with the four children reaped, on ``close()``.
"""

from __future__ import annotations

import ctypes
import os
import random
import shutil
import struct
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass

N_WRITERS = 4
SLOT_NAMES = tuple(f"slot_{i}" for i in range(N_WRITERS))
OUTCOME_IDS = ("none", *SLOT_NAMES)
PHYSICS = ("fd", "reopen")
MAX_PAYLOAD = 1024

_AT_FDCWD = -100
_RENAME_EXCHANGE = 2
_IN_MODIFY = 0x00000002  # the only event watched: an exchange of names must stay silent
_EVENT_HEADER = struct.Struct("iIII")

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


@dataclass(frozen=True)
class Observation:
    """Everything a learner is shown after one action."""

    ok: bool
    outcome_id: str
    file_bytes: tuple[bytes, ...]


class SleepingWritersEnv:
    def __init__(self, seed: int = 0, physics: str = "fd"):
        self._closed = True
        self._check_physics(physics)
        self._physics = physics
        roles = [("swap", j) for j in range(N_WRITERS - 1)]
        roles += [("write", w) for w in range(N_WRITERS)]
        random.Random(seed).shuffle(roles)
        self._roles = tuple(roles)  # opaque action id -> what it really does
        self._interactions = 0
        self._libc = ctypes.CDLL(None, use_errno=True)
        self._dir = tempfile.mkdtemp(prefix="sleeping_writers_")
        self._paths = tuple(os.path.join(self._dir, name).encode() for name in SLOT_NAMES)
        self._workers, self._inotify = [], -1
        self._closed = False
        try:
            for path in self._paths:
                os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600))
            self._inotify = self._libc.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
            if self._inotify < 0:
                raise OSError(ctypes.get_errno(), "inotify_init1 failed")
            watch = self._libc.inotify_add_watch(self._inotify, self._dir.encode(), _IN_MODIFY)
            if watch < 0:
                raise OSError(ctypes.get_errno(), "inotify_add_watch failed")
            for _ in range(N_WRITERS):
                self._workers.append(
                    subprocess.Popen(
                        [sys.executable, "-I", "-S", "-c", _WRITER_SOURCE],
                        stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.DEVNULL,
                        bufsize=0,
                    )
                )
            self._birth_inodes, self._files = (), ()
            self.reset()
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
    def worker_pids(self) -> tuple[int, ...]:
        return tuple(worker.pid for worker in self._workers)

    @property
    def physics(self) -> str:
        return self._physics

    @property
    def interaction_count(self) -> int:
        """Real ``step`` calls so far, never reset."""
        return self._interactions

    def reset(self, physics: str | None = None) -> Observation:
        """Four empty files, each writer holding its own. ``physics`` (if given) stays."""
        self._alive()
        if physics is not None:
            self._check_physics(physics)
            self._physics = physics
        for path in self._paths:
            os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600))
        for worker, path in zip(self._workers, self._paths, strict=True):
            self._ask(worker, b"open " + path.hex().encode())
        self._drain()
        self._birth_inodes = tuple(os.stat(path).st_ino for path in self._paths)
        self._files = self._read_files()
        if any(self._files):
            raise RuntimeError("reset did not empty the workspace")
        return Observation(True, "none", self._files)

    def step(self, action: int, payload: bytes = b"x") -> Observation:
        self._alive()
        kind, index = self._role(action)
        if not isinstance(payload, bytes) or not 0 < len(payload) <= MAX_PAYLOAD:
            raise ValueError(f"payload must be 1..{MAX_PAYLOAD} bytes")
        self._interactions += 1
        before = self._files
        if kind == "swap":
            self._exchange(self._paths[index], self._paths[index + 1])
            expected = list(before)
            expected[index], expected[index + 1] = expected[index + 1], expected[index]
        elif self._physics == "fd":
            self._ask(self._workers[index], b"write " + payload.hex().encode())
            expected = None
        else:
            path = self._paths[index]
            self._ask(
                self._workers[index],
                b"reopen " + path.hex().encode() + b" " + payload.hex().encode(),
            )
            expected = None
        modified = self._drain()
        self._files = after = self._read_files()
        if kind == "swap":
            if modified or list(after) != expected:
                raise RuntimeError("an exchange of names was not silent")
            return Observation(True, "none", after)
        changed = [i for i in range(N_WRITERS) if after[i] != before[i]]
        if (
            len(modified) != 1
            or [SLOT_NAMES.index(name) for name in modified] != changed
            or after[changed[0]] != before[changed[0]] + payload
        ):
            raise RuntimeError("inotify and the disk disagree about one write")
        return Observation(True, modified[0], after)

    def run_prefix_and_probe(
        self,
        prefix,
        probe_action: int,
        *,
        physics: str | None = None,
        payload: bytes = b"x",
    ) -> Observation:
        """Fresh workspace, ``prefix``, then one probe. ``physics`` applies to this call only."""
        actions = (*prefix, probe_action)
        for action in actions:
            self._role(action)
        with self._temporary_physics(physics):
            self.reset()
            for action in actions[:-1]:
                self.step(action, payload)
            return self.step(probe_action, payload)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        for worker in self._workers:
            try:
                os.write(worker.stdin.fileno(), b"quit\n")
            except OSError:
                pass
            for pipe in (worker.stdin, worker.stdout):
                try:
                    pipe.close()
                except OSError:
                    pass
            try:
                worker.wait(timeout=2)
            except subprocess.TimeoutExpired:
                worker.kill()
                worker.wait()
        if self._inotify >= 0:
            os.close(self._inotify)
            self._inotify = -1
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

    def referee_hidden_permutation(self) -> tuple[int, int, int, int]:
        """Slot -> the writer whose next write lands there, read from real inodes."""
        self._alive()
        if self._physics == "reopen":
            return tuple(range(N_WRITERS))
        return tuple(self._birth_inodes.index(os.stat(path).st_ino) for path in self._paths)

    def referee_swap_actions(self) -> tuple[int, int, int]:
        """Opaque action ids exchanging slots (0,1), (1,2), (2,3)."""
        return tuple(self._roles.index(("swap", j)) for j in range(N_WRITERS - 1))

    def referee_write_actions(self) -> tuple[int, int, int, int]:
        """Opaque action ids waking writers 0..3."""
        return tuple(self._roles.index(("write", w)) for w in range(N_WRITERS))

    def referee_test_b_histories(self) -> tuple[tuple[int, ...], tuple[int, ...]]:
        """Two five-exchange histories with identical action counts and no shared writer."""
        s0, s1, s2 = self.referee_swap_actions()
        return (s0, s1, s2, s0, s1), (s1, s0, s2, s1, s0)

    def referee_verify_mission(
        self,
        start_history,
        planned_actions,
        target_outcomes,
        interleaved_actions,
        *,
        physics: str | None = None,
    ) -> dict:
        """Run a committed plan on a fresh workspace and check every write on disk."""
        planned, targets = list(planned_actions), list(target_outcomes)
        between = [tuple(actions) for actions in interleaved_actions]
        if not len(planned) == len(targets) == len(between):
            raise ValueError("planned actions, targets and interleaved actions must align")
        for action in (*start_history, *planned, *(a for actions in between for a in actions)):
            self._role(action)
        for target in targets:
            if target not in SLOT_NAMES:
                raise ValueError(f"a mission target must be a slot, not {target!r}")
        outcomes, on_disk = [], []
        with self._temporary_physics(physics):
            self.reset()
            for action in start_history:
                self.step(action)
            for k, (action, target) in enumerate(zip(planned, targets, strict=True)):
                payload = f"m{k}".encode()
                obs = self.step(action, payload)
                outcomes.append(obs.outcome_id)
                with open(self._paths[SLOT_NAMES.index(target)], "rb") as handle:
                    on_disk.append(payload in handle.read())
                for extra in between[k]:
                    self.step(extra)
        disk_verified = all(on_disk)
        return {
            "passed": outcomes == targets and disk_verified,
            "step_outcomes": outcomes,
            "disk_verified": disk_verified,
        }

    # ── private ──────────────────────────────────────────────────────────────

    @staticmethod
    def _check_physics(physics):
        if physics not in PHYSICS:
            raise ValueError(f"physics must be one of {PHYSICS}, not {physics!r}")

    @contextmanager
    def _temporary_physics(self, physics):
        if physics is not None:
            self._check_physics(physics)
        saved = self._physics
        if physics is not None:
            self._physics = physics
        try:
            yield
        finally:
            self._physics = saved

    def _alive(self):
        if self._closed:
            raise RuntimeError("this world is closed")

    def _role(self, action):
        if isinstance(action, bool) or not isinstance(action, int):
            raise ValueError(f"an action is an integer id, not {action!r}")
        if not 0 <= action < len(self._roles):
            raise ValueError(f"unknown action id {action}")
        return self._roles[action]

    def _ask(self, worker, command):
        try:
            os.write(worker.stdin.fileno(), command + b"\n")
            reply = os.read(worker.stdout.fileno(), 4096)
        except OSError as exc:
            raise RuntimeError(f"writer {worker.pid} is gone: {exc}") from exc
        if reply != b"ok\n":
            raise RuntimeError(f"writer {worker.pid} failed: {reply!r}")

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

    def _read_files(self):
        contents = []
        for path in self._paths:
            with open(path, "rb") as handle:
                contents.append(handle.read())
        return tuple(contents)


__all__ = [
    "MAX_PAYLOAD",
    "N_WRITERS",
    "OUTCOME_IDS",
    "PHYSICS",
    "SLOT_NAMES",
    "Observation",
    "SleepingWritersEnv",
]
