"""Owned exec recorder; default OFF, no production fault/research controls.

service() is off-native and bounded. Native submit uses nonwaiting memory/IPC
and WNOHANG status only. Parent/TTL checks are cooperative: real D-state and
orphan cleanup remain unqualified. No implicit restart or SIGKILL.
"""

from collections import deque
import copy
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import threading
import time

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from core.learning import gateway_ledger as base

old = base
digest = base.digest
MAX_FRAME = 16384


def wire(value):
    raw = base.canonical(value)
    if len(raw) > MAX_FRAME:
        raise ValueError("IPC frame cap")
    return raw


def empty_ledger():
    ledger = base.Ledger.__new__(base.Ledger)
    ledger.model = base.Organ()
    ledger.pending, ledger.receipts, ledger.preseals = {}, {}, {}
    ledger.forecasts = 0
    return ledger


def clone_ledger(source):
    result = empty_ledger()
    for name in ("pending", "receipts", "preseals", "forecasts"):
        setattr(result, name, copy.deepcopy(getattr(source, name)))
    for name in ("cells", "roots", "revisions", "enabled", "deadline", "not_after"):
        setattr(result.model, name, copy.deepcopy(getattr(source.model, name)))
    if hasattr(source, "scope"):
        result.scope = dict(source.scope)
    return result


class _ParentState:
    def __init__(self, scope, generation):
        base.valid_context("first", generation)
        self.generation = generation
        self.scope = dict(scope)
        self.clock = time
        self.enabled = False
        self.closed = self.failed = self.busy = self.alive = False
        self.initialized = False
        self.worker = None
        self.gate = threading.Lock()
        self.commands = deque()
        self.ready = {}
        self.claimed = set()
        self.views = {}
        self.losses = deque(maxlen=32)
        self.admissions = deque(maxlen=32)
        self.capacity = 4
        self.admitted = 0
        self.issued_ns = int(scope["issued_mono"] * 1e9)
        self.deadline = int(scope["deadline_mono"] * 1e9)
        self.issued_at = scope["issued_at"]
        self.not_after = scope["not_after"]
        self.heartbeat = self.issued_ns
        self.path = Path(scope["journal_path"])
        self.published = {}

    def active(self):
        return (
            self.enabled
            and not self.closed
            and not self.failed
            and self.clock.monotonic_ns() < self.deadline
            and self.clock.time() < self.not_after
        )

    def prepare(self, stage, generation=None):
        generation = self.generation if generation is None else generation
        if generation != self.generation:
            self.fail("GENERATION_CHANGED")
            return False
        if not self.active():
            return False
        context = old.valid_context(stage, generation)
        if not self.gate.acquire(False):
            self.losses.append("BUSY_GATE")
            return False
        try:
            if context in self.ready or context in self.claimed:
                return False
            return self._put_locked(("PREPARE", context))
        finally:
            self.gate.release()

    def ticket_available(self, stage, generation=None):
        generation = self.generation if generation is None else generation
        if not self.active() or self.busy or not self.alive or not self.gate.acquire(False):
            return False
        try:
            return old.valid_context(stage, generation) in self.ready
        finally:
            self.gate.release()

    def state(self):
        if not self.gate.acquire(False):
            return {}
        try:
            return copy.deepcopy(self.published)
        finally:
            self.gate.release()

    def packet(self, stage, generation=None):
        generation = self.generation if generation is None else generation
        if not self.active() or not self.alive or self.busy or not self.gate.acquire(False):
            return ""
        try:
            return self.views.get(old.valid_context(stage, generation), "")
        finally:
            self.gate.release()

    def submit(self, gateway, factory, *, generation=None, purpose=None):
        generation = self.generation if generation is None else generation
        if generation != self.generation:
            self.fail("GENERATION_CHANGED")
            return gateway.submit(
                purpose=purpose if purpose is not None else old.current_purpose(),
                run_streaming_fn=factory,
            )
        # Match llm_client.chat: an explicit purpose wins over ambient context.
        # Forward the exact object; native gateway alone coerces/sets priority.
        purpose = purpose if purpose is not None else old.current_purpose()
        if not self.enabled:
            return gateway.submit(purpose=purpose, run_streaming_fn=factory)
        value = getattr(purpose, "value", purpose) if isinstance(purpose, str) else None
        stage = next(
            (s for s, p in old.STAGES.items() if p == (value, old.current_producer())), None
        )
        if stage is None:
            return gateway.submit(purpose=purpose, run_streaming_fn=factory)
        ticket = None
        if (
            not self.active()
            or not self.alive
            or self.busy
            or self.clock.monotonic_ns() - self.heartbeat > 250_000_000
        ):
            self.losses.append("WORKER_UNAVAILABLE")
        elif not self.gate.acquire(False):
            self.losses.append("BUSY_GATE")
        else:
            try:
                context = old.valid_context(stage, generation)
                if context in self.claimed:
                    self.losses.append("OVERLAP")
                elif len(self.commands) >= self.capacity:
                    self.losses.append("QUEUE_FULL")
                elif context not in self.ready:
                    self.losses.append("NO_PRESEAL")
                    self._put_locked(("PREPARE", context))
                else:
                    prepared = self.ready.pop(context)
                    began = self.clock.monotonic_ns()
                    if prepared["sealed_ns"] < began:
                        self.claimed.add(context)
                        self.admitted += 1
                        ticket = dict(
                            prepared,
                            began_ns=began,
                            call_root=digest(["native_gateway_call", prepared["forecast"], began]),
                        )
                        ticket.pop("q")
                        self.admissions.append(dict(ticket))
                    else:
                        self.losses.append("SEAL_CHRONOLOGY")
            except Exception:
                self.losses.append("ADMISSION_FAULT")
            finally:
                self.gate.release()
        status = None
        try:
            value = gateway.submit(purpose=purpose, run_streaming_fn=factory)
            status = "COMPLETE"
            return value
        except old.BrainPreempted:
            status = "CENSORED"
            raise
        except Exception:
            status = "ERROR"
            raise
        finally:
            if ticket and status:
                p = dict(
                    ticket,
                    status=status,
                    ended_ns=self.clock.monotonic_ns(),
                    ended_at=self.clock.time(),
                )
                if not self.active() or not self.alive or not self.gate.acquire(False):
                    self.losses.append("OUTCOME_LOST")
                    self.failed = True
                else:
                    try:
                        if not self._put_locked(("OUTCOME", p)):
                            self.losses.append("OUTCOME_LOST")
                            self.failed = True
                    finally:
                        self.gate.release()


class Recorder(_ParentState):
    def __init__(self, scope, generation):
        from core.learning.gateway_recorder_host import validate_scope, read_scope_from

        validate_scope(scope, Path(scope["journal_path"]).parent)
        if read_scope_from(Path(scope["journal_path"]).parent / "OWNER_CONFIG.json") != scope:
            raise ValueError("changed owner authority")
        super().__init__(scope, generation)
        self.owner = os.getpid()
        self.process = self.connection = None
        self.tx_seq = self.rx_seq = self.n = self.raw_size = 0
        self.head = "0" * 64
        self.verifier = empty_ledger()
        self.run_id = secrets.token_hex(16)
        self.launch_ns = time.monotonic_ns()
        self.last_frame = None
        self.startup_seconds = None
        self.io_ns = 0
        self.shutdown = None
        self.enabled = True
        parent, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        parent.setblocking(False)
        self.connection = parent
        self.busy = True
        try:
            self.process = subprocess.Popen(
                [
                    sys.executable,
                    "-I",
                    "-S",
                    "-B",
                    str(Path(__file__).resolve()),
                    "--writer-fd",
                    str(child.fileno()),
                ],
                pass_fds=(child.fileno(),),
                close_fds=True,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env={},
            )
            self.connection.send(wire(dict(run=self.run_id, owner=self.owner, scope=scope)))
            self.alive = True
        except BaseException:
            self.close(timeout=0.05)
            raise
        finally:
            child.close()

    @property
    def initialized(self):
        if hasattr(self, "process"):
            self.service()
        return self._initialized

    @initialized.setter
    def initialized(self, value):
        self._initialized = value

    def fail(self, reason):
        self.failed = True
        self.losses.append(reason)
        self.ready.clear()
        self.views.clear()

    def health(self):
        if self.process is not None and not self.closed and os.getpid() == self.owner:
            if self.process.poll() is not None:
                self.alive = False
                self.fail("WORKER_EXIT_UNKNOWN")

    def active(self):
        return os.getpid() == self.owner and super().active()

    def _put_locked(self, command):
        if os.getpid() != self.owner:
            return False
        if len(self.commands) >= self.capacity:
            self.losses.append("IPC_QUEUE_FULL_UNKNOWN")
            return False
        try:
            frame = dict(run=self.run_id, seq=self.tx_seq, command=command)
            raw = wire(frame)
            if self.connection.send(raw) != len(raw):
                raise OSError("partial IPC packet")
            self.commands.append((self.tx_seq, command))
            self.tx_seq += 1
            self.busy = True
            return True
        except (OSError, ValueError):
            self.fail("IPC_LOST_UNKNOWN")
            return False

    def accept(self, frame):
        """Untrusted closed parser; called only by bounded off-native service()."""
        if self.failed or self.closed:
            return
        try:
            if (
                set(frame) != {"run", "seq", "ack", "kind", "rows", "ticket", "io_ns", "pid"}
                or frame["run"] != self.run_id
                or type(frame["seq"]) is not int
                or frame["seq"] != self.rx_seq
                or frame["pid"] != self.process.pid
                or type(frame["io_ns"]) is not int
                or frame["io_ns"] < self.io_ns
                or not isinstance(frame["rows"], list)
                or len(frame["rows"]) > 8
            ):
                raise ValueError("IPC identity/order/shape")
            wire(frame)
            kind = frame["kind"]
            if kind not in {"BOOT", "INIT", "READY", "DONE"}:
                raise ValueError("IPC kind")
            if kind in {"READY", "DONE"}:
                if not self.commands or frame["ack"] != self.commands[0][0]:
                    raise ValueError("IPC acknowledgement")
                command = self.commands[0][1]
                if (kind == "READY") != (command[0] == "PREPARE"):
                    raise ValueError("IPC stage")
            elif kind in {"BOOT", "INIT"}:
                if frame["ack"] != -1 or self._initialized:
                    raise ValueError("IPC boot")
            candidate = clone_ledger(self.verifier)
            head, n, size = self.head, self.n, self.raw_size
            for row in frame["rows"]:
                raw = base.canonical(row) + b"\n"
                if (
                    set(row) != {"seq", "previous", "kind", "payload"}
                    or row["seq"] != n
                    or row["previous"] != head
                    or n >= old.ROW_CAP
                    or size + len(raw) > old.BYTE_CAP
                    or row["kind"] in base.ROW_BYTES
                    and len(raw) > base.ROW_BYTES[row["kind"]]
                    or n == 0
                    and row["kind"] != "GENESIS"
                    or n > 0
                    and row["kind"] == "GENESIS"
                ):
                    raise ValueError("IPC journal chain")
                identity = digest(row)
                candidate.apply(row["kind"], row["payload"], identity)
                head, n, size = identity, n + 1, size + len(raw)
            ticket = frame["ticket"]
            if kind == "READY" and ticket is not None:
                c = command[1]
                f, seal = candidate.pending[c], candidate.preseals[c]
                if (
                    set(ticket) != {"context", "forecast", "preseal", "sealed_ns", "q"}
                    or ticket["context"] != c
                    or ticket["forecast"] != f["id"]
                    or ticket["preseal"] != seal["id"]
                    or ticket["q"] != f["q"]
                    or type(ticket["sealed_ns"]) is not int
                    or not seal["created_ns"] <= ticket["sealed_ns"] < time.monotonic_ns()
                    or [row["kind"] for row in frame["rows"]] != ["PREPARED_FORECAST", "PRE_SEAL"]
                ):
                    raise ValueError("IPC pre-seal proof")
            elif ticket is not None:
                raise ValueError("unexpected ticket")
            if kind == "DONE":
                kinds = ["SOURCE_RECEIPT"] + (
                    [] if command[1]["status"] == "CENSORED" else ["REVISION"]
                )
                if [row["kind"] for row in frame["rows"]] != kinds or frame["rows"][0][
                    "payload"
                ] != command[1]:
                    raise ValueError("IPC source outcome binding")
            self.verifier, self.head, self.n, self.raw_size = candidate, head, n, size
            self.rx_seq += 1
            self.io_ns = frame["io_ns"]
            self.last_frame = copy.deepcopy(frame)
            if kind in {"READY", "DONE"}:
                self.commands.popleft()
                if kind == "READY" and ticket:
                    self.ready[ticket["context"]] = ticket
                if kind == "DONE":
                    self.claimed.discard(command[1]["context"])
            if kind == "INIT":
                scope = candidate.scope
                if (
                    scope["deadline_ns"] > self.deadline
                    or scope["not_after"] > self.not_after
                    or scope["authority_sha256"] != self.scope["authority_sha256"]
                ):
                    raise ValueError("scope renewal")
                self.issued_ns, self.deadline = scope["issued_ns"], scope["deadline_ns"]
                self.issued_at, self.not_after = scope["issued_at"], scope["not_after"]
                self._initialized = True
                self.startup_seconds = (time.monotonic_ns() - self.launch_ns) / 1e9
            if self._initialized:
                self.published = candidate.model.snapshot()
                self.views = {
                    c: candidate.model.packet(*c.split("@"))
                    for c in set(candidate.model.cells) | set(candidate.pending)
                }
            self.busy = not self._initialized or bool(self.commands)
            self.heartbeat = time.monotonic_ns()
        except Exception:
            self.fail("IPC_REFUSED_UNKNOWN")

    def service(self):
        if not self.enabled or self.closed or os.getpid() != self.owner or self.failed:
            return
        self.health()
        if self.failed or not self.active() or not self.gate.acquire(False):
            return
        try:
            for _ in range(4):
                try:
                    raw = self.connection.recv(MAX_FRAME + 1)
                except BlockingIOError:
                    break
                if not raw:
                    self.fail("IPC_EOF_UNKNOWN")
                    break
                frame = json.loads(raw) if len(raw) <= MAX_FRAME else {}
                if base.canonical(frame) != raw:
                    raise ValueError("noncanonical IPC")
                self.accept(frame)
            self.heartbeat = time.monotonic_ns()
        except Exception:
            self.fail("IPC_REFUSED_UNKNOWN")
        finally:
            self.gate.release()

    def prepare(self, stage, generation=None):
        generation = self.generation if generation is None else generation
        self.service()
        return super().prepare(stage, generation)

    def ticket_available(self, stage, generation=None):
        generation = self.generation if generation is None else generation
        self.service()
        return super().ticket_available(stage, generation)

    def state(self):
        self.service()
        return super().state()

    def packet(self, stage, generation=None):
        generation = self.generation if generation is None else generation
        self.service()
        return super().packet(stage, generation)

    def submit(self, gateway, factory, *, generation=None, purpose=None):
        generation = self.generation if generation is None else generation
        if os.getpid() != self.owner:
            return gateway.submit(
                purpose=purpose if purpose is not None else old.current_purpose(),
                run_streaming_fn=factory,
            )
        self.health()  # WNOHANG poll only, no IPC receive/replay/wait on native path
        return super().submit(gateway, factory, generation=generation, purpose=purpose)

    def close(self, timeout=0.1):
        if os.getpid() != self.owner:
            return "NOT_OWNER"
        self.closed = True
        if self.shutdown is not None:
            # Preserve the original shutdown receipt; a later observation may
            # reap an exited child without retrying termination or restarting.
            return (
                "STOPPED"
                if self.process is None or self.process.poll() is not None
                else "UNREAPED_UNKNOWN"
            )
        started = time.monotonic()
        status = "NO_CHILD"
        uncertain = sorted(f["id"] for f in self.verifier.pending.values())
        if self.process:
            try:
                if self.process.poll() is None:
                    self.connection.send(
                        wire(dict(run=self.run_id, seq=self.tx_seq, command=["STOP", None]))
                    )
            except OSError:
                pass
            try:
                self.process.wait(timeout=timeout)
                status = "GRACEFUL_OR_ALREADY_EXITED"
            except subprocess.TimeoutExpired:
                self.process.terminate()  # ONLY owned Popen child, supervisor path
                try:
                    self.process.wait(timeout=0.3)
                    status = "TERMINATED_REAPED"
                except subprocess.TimeoutExpired:
                    status = "UNREAPED_UNKNOWN"
        if self.connection:
            self.connection.close()
        self.shutdown = dict(
            status=status,
            pid=self.process.pid if self.process else None,
            owner=self.owner,
            reaped=self.process is None or self.process.poll() is not None,
            uncertain=uncertain,
            publication="UNKNOWN_FOR_UNACKNOWLEDGED_WORK",
            seconds=time.monotonic() - started,
        )
        return "STOPPED" if self.shutdown["reaped"] else "UNREAPED_UNKNOWN"


def child_main(fd):
    sock = socket.socket(fileno=fd)
    sock.settimeout(0.1)
    config = json.loads(sock.recv(MAX_FRAME + 1))
    if set(config) != {"run", "owner", "scope"} or config["owner"] != os.getppid():
        raise ValueError("child authority")
    from core.learning.gateway_recorder_host import read_scope_from

    scope = config["scope"]
    path = Path(scope["journal_path"])
    if read_scope_from(path.parent / "OWNER_CONFIG.json") != scope:
        raise ValueError("changed child authority")
    seq = 0
    ack = -1
    io_ns = 0

    def active():
        return (
            os.getppid() == config["owner"]
            and time.monotonic() < scope["deadline_mono"]
            and time.time() < scope["not_after"]
        )

    def emit(kind, rows=None, ticket=None):
        nonlocal seq
        sock.send(
            wire(
                dict(
                    run=config["run"],
                    seq=seq,
                    ack=ack,
                    kind=kind,
                    rows=rows or [],
                    ticket=ticket,
                    io_ns=io_ns,
                    pid=os.getpid(),
                )
            )
        )
        seq += 1

    def fsync(fd):
        nonlocal io_ns
        start = time.monotonic_ns()
        os.fsync(fd)
        io_ns += time.monotonic_ns() - start

    ledger = None
    try:
        ledger = base.Ledger(
            path,
            fsync,
            int(scope["issued_mono"] * 1e9),
            int(scope["deadline_mono"] * 1e9),
            scope["issued_at"],
            scope["not_after"],
            active,
            scope["authority_sha256"],
            scope["max_opportunities"],
        )
        emit("INIT", list(ledger.journal.rows))
        command_seq = 0
        while active():
            try:
                frame = json.loads(sock.recv(MAX_FRAME + 1))
            except socket.timeout:
                continue
            if (
                set(frame) != {"run", "seq", "command"}
                or frame["run"] != config["run"]
                or type(frame["seq"]) is not int
                or frame["seq"] != command_seq
                or not isinstance(frame["command"], list)
                or len(frame["command"]) != 2
            ):
                raise ValueError("child IPC order")
            command_seq += 1
            ack = frame["seq"]
            kind, payload = frame["command"]
            if kind == "STOP":
                break
            before = ledger.journal.n
            if kind == "PREPARE":
                ticket = ledger.prepare(payload)
                emit("READY", ledger.journal.rows[before:], ticket)
            elif kind == "OUTCOME":
                ledger.outcome(payload)
                emit("DONE", ledger.journal.rows[before:])
            else:
                raise ValueError("child command")
    finally:
        if ledger:
            ledger.journal.close()
        sock.close()


def _writer_no_network(event, args):
    # Exec-child only: inherited AF_UNIX IPC needs neither connect nor bind.
    if event in {"socket.connect", "socket.bind"}:
        raise RuntimeError("writer network refused")


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] != "--writer-fd":
        raise SystemExit("explicit inherited writer FD required")
    sys.addaudithook(_writer_no_network)
    child_main(int(sys.argv[2]))
